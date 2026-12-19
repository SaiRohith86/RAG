"""Auth: register, login (password + optional Google), current user, admin user management."""
import logging
import secrets as _secrets
from datetime import datetime
from typing import List, Literal
from urllib.parse import urlencode

import httpx
import jwt as _jwt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, EmailStr, Field
from sqlmodel import Session, func, select

from backend.app.config import get_settings
from backend.app.database import get_session
from backend.app.deps import auth_rate_limit, get_current_user, require_admin
from backend.app.models import User
from backend.app.security import create_access_token, hash_password, verify_password
from backend.app.services.audit import record_audit
from backend.app.services.embeddings import DEMO_SHUTDOWN_MESSAGE

router = APIRouter(prefix="/auth", tags=["auth"])


class UserOut(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    is_active: bool
    created_at: datetime


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(default="", max_length=120)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class UserUpdate(BaseModel):
    role: Literal["admin", "user"] | None = None
    is_active: bool | None = None


def _token_for(user: User) -> TokenOut:
    return TokenOut(access_token=create_access_token(user.email, user.role), user=UserOut(**user.model_dump()))


@router.post("/register", response_model=TokenOut, status_code=201, dependencies=[Depends(auth_rate_limit)])
def register(body: RegisterIn, session: Session = Depends(get_session)):
    if get_settings().DEMO_SHUTDOWN:
        # Manual kill switch: no new accounts while shut down (login for
        # existing users, health and documents keep working).
        from backend.app.services.alerts import notify_owner

        notify_owner("demo_shutdown", "Registration blocked: DEMO_SHUTDOWN is on.")
        raise HTTPException(status_code=503, detail=DEMO_SHUTDOWN_MESSAGE)
    if not get_settings().ALLOW_REGISTRATION:
        raise HTTPException(status_code=403, detail="Self-registration is disabled. Ask an admin for an account.")
    email = body.email.lower()
    if session.exec(select(User).where(User.email == email)).first():
        raise HTTPException(status_code=409, detail="An account with this email already exists")
    # The very first account becomes admin if no admin was bootstrapped from env.
    is_first = session.exec(select(func.count()).select_from(User)).one() == 0
    user = User(email=email, full_name=body.full_name, hashed_password=hash_password(body.password),
                role="admin" if is_first else "user")
    session.add(user)
    session.commit()
    session.refresh(user)
    return _token_for(user)


def _authenticate(session: Session, email: str, password: str) -> User:
    user = session.exec(select(User).where(User.email == email.lower())).first()
    if not user or not verify_password(password, user.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Incorrect email or password")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Account is disabled")
    record_audit(session, user, "auth.login", "user", user.id)
    return user


@router.post("/login", response_model=TokenOut, dependencies=[Depends(auth_rate_limit)])
def login(form: OAuth2PasswordRequestForm = Depends(), session: Session = Depends(get_session)):
    """OAuth2 form login (used by Swagger's Authorize button)."""
    return _token_for(_authenticate(session, form.username, form.password))


@router.post("/login/json", response_model=TokenOut, dependencies=[Depends(auth_rate_limit)])
def login_json(body: LoginIn, session: Session = Depends(get_session)):
    return _token_for(_authenticate(session, body.email, body.password))


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return UserOut(**user.model_dump())


@router.get("/users", response_model=List[UserOut])
def list_users(_: User = Depends(require_admin), session: Session = Depends(get_session)):
    return [UserOut(**u.model_dump()) for u in session.exec(select(User).order_by(User.id)).all()]


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserUpdate, admin: User = Depends(require_admin),
                session: Session = Depends(get_session)):
    user = session.get(User, user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    if user.id == admin.id and (body.role == "user" or body.is_active is False):
        raise HTTPException(status_code=400, detail="You cannot demote or disable yourself")
    if body.role is not None:
        user.role = body.role
    if body.is_active is not None:
        user.is_active = body.is_active
    session.add(user)
    session.commit()
    session.refresh(user)
    record_audit(session, admin, "user.update", "user", user.id,
                 f"role={user.role} is_active={user.is_active}")
    return UserOut(**user.model_dump())


def bootstrap_admin(session: Session) -> None:
    s = get_settings()
    if not (s.ADMIN_EMAIL and s.ADMIN_PASSWORD):
        return
    email = s.ADMIN_EMAIL.lower()
    user = session.exec(select(User).where(User.email == email)).first()
    if user:
        if user.role != "admin":
            user.role = "admin"
            session.add(user)
            session.commit()
        return
    session.add(User(email=email, full_name="Administrator", hashed_password=hash_password(s.ADMIN_PASSWORD),
                     role="admin"))
    session.commit()


# --- Google sign-in (optional) ---------------------------------------------
# Authorization-code flow against Google, no extra dependency: httpx (already
# used for LLM calls) exchanges the code and reads userinfo; the app then
# issues the SAME JWT as password login. The JWT is handed to the SPA via a
# short-lived httpOnly cookie + one exchange call, never in a URL.
# Free: Google Cloud OAuth clients need no billing account or card.
log = logging.getLogger(__name__)

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"
_GOOGLE_COOKIE = "google_login_token"


def google_enabled() -> bool:
    s = get_settings()
    return bool(s.GOOGLE_CLIENT_ID and s.GOOGLE_CLIENT_SECRET)


def _google_redirect_uri(request: Request) -> str:
    configured = get_settings().GOOGLE_REDIRECT_URI.strip()
    if configured:
        return configured
    return str(request.base_url).rstrip("/") + "/api/auth/google/callback"


def _make_state() -> str:
    from datetime import datetime, timedelta, timezone

    s = get_settings()
    now = datetime.now(timezone.utc)
    return _jwt.encode(
        {"purpose": "google_oauth", "nonce": _secrets.token_urlsafe(16),
         "iat": now, "exp": now + timedelta(minutes=10)},
        s.SECRET_KEY, algorithm=s.JWT_ALGORITHM)


def _check_state(state: str) -> bool:
    s = get_settings()
    try:
        payload = _jwt.decode(state, s.SECRET_KEY, algorithms=[s.JWT_ALGORITHM])
    except _jwt.PyJWTError:
        return False
    return payload.get("purpose") == "google_oauth"


def _exchange_code(code: str, redirect_uri: str) -> str:
    """Swap the authorization code for a Google access token."""
    s = get_settings()
    resp = httpx.post(GOOGLE_TOKEN_URL, timeout=15, data={
        "code": code,
        "client_id": s.GOOGLE_CLIENT_ID,
        "client_secret": s.GOOGLE_CLIENT_SECRET,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
    })
    resp.raise_for_status()
    return resp.json()["access_token"]


def _fetch_userinfo(access_token: str) -> dict:
    resp = httpx.get(GOOGLE_USERINFO_URL, timeout=15,
                     headers={"Authorization": f"Bearer {access_token}"})
    resp.raise_for_status()
    return resp.json()


@router.get("/google/status")
def google_status():
    """Lets the login page show the Google button only when configured."""
    return {"enabled": google_enabled()}


@router.get("/google/login", dependencies=[Depends(auth_rate_limit)])
def google_login(request: Request):
    if not google_enabled():
        raise HTTPException(status_code=404, detail="Google sign-in is not configured")
    params = {
        "client_id": get_settings().GOOGLE_CLIENT_ID,
        "redirect_uri": _google_redirect_uri(request),
        "response_type": "code",
        "scope": "openid email profile",
        "state": _make_state(),
        "prompt": "select_account",
    }
    return RedirectResponse(f"{GOOGLE_AUTH_URL}?{urlencode(params)}", status_code=302)


def _google_error_redirect(message: str) -> RedirectResponse:
    # Generic message only: never reflect provider errors or codes to the UI.
    return RedirectResponse(f"/#/?google_error={urlencode({'m': message})[2:]}", status_code=302)


@router.get("/google/callback", dependencies=[Depends(auth_rate_limit)])
def google_callback(request: Request, code: str = "", state: str = "",
                    session: Session = Depends(get_session)):
    if not google_enabled():
        raise HTTPException(status_code=404, detail="Google sign-in is not configured")
    if not code or not _check_state(state):
        return _google_error_redirect("Google sign-in failed. Please try again.")
    try:
        info = _fetch_userinfo(_exchange_code(code, _google_redirect_uri(request)))
    except Exception:
        log.exception("Google sign-in token/userinfo exchange failed")
        return _google_error_redirect("Google sign-in failed. Please try again.")
    email = (info.get("email") or "").lower()
    sub = info.get("sub") or ""
    if not email or not sub or info.get("email_verified") is not True:
        return _google_error_redirect("Google account email is not verified.")

    user = session.exec(select(User).where(User.google_sub == sub)).first()
    if user is None:
        user = session.exec(select(User).where(User.email == email)).first()
    if user is None:
        # New account via Google = registration, so the same gates apply.
        if get_settings().DEMO_SHUTDOWN:
            return _google_error_redirect(DEMO_SHUTDOWN_MESSAGE)
        if not get_settings().ALLOW_REGISTRATION:
            return _google_error_redirect(
                "Self-registration is disabled. Ask an admin for an account.")
        is_first = session.exec(select(func.count()).select_from(User)).one() == 0
        user = User(email=email, full_name=info.get("name") or "",
                    hashed_password=hash_password(_secrets.token_urlsafe(32)),
                    role="admin" if is_first else "user", google_sub=sub)
        session.add(user)
    else:
        # Link an existing password account to this Google identity. Safe
        # because Google verified the email above.
        if not user.google_sub:
            user.google_sub = sub
        if not user.full_name and info.get("name"):
            user.full_name = info["name"]
        session.add(user)
    session.commit()
    session.refresh(user)
    if not user.is_active:
        return _google_error_redirect("Account is disabled.")
    record_audit(session, user, "auth.login", "user", user.id, "provider=google")
    token = _token_for(user)
    response = RedirectResponse("/#/?google=1", status_code=302)
    response.set_cookie(
        _GOOGLE_COOKIE, token.access_token, max_age=120, httponly=True,
        samesite="lax", path="/api/auth/google",
        secure=get_settings().ENVIRONMENT == "production")
    return response


@router.post("/google/exchange", response_model=TokenOut)
def google_exchange(request: Request, session: Session = Depends(get_session)):
    """SPA trades the one-shot httpOnly cookie for the normal JWT payload."""
    from backend.app.security import decode_access_token

    raw = request.cookies.get(_GOOGLE_COOKIE, "")
    try:
        payload = decode_access_token(raw) if raw else {}
    except Exception:
        payload = {}
    user = session.exec(select(User).where(User.email == payload.get("sub"))).first()
    if not user or not user.is_active:
        raise HTTPException(status_code=401, detail="Google sign-in expired. Please try again.")
    response = JSONResponse(_token_for(user).model_dump(mode="json"))
    response.delete_cookie(_GOOGLE_COOKIE, path="/api/auth/google")
    return response
