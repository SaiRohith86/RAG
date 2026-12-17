"""Auth: register, login (OAuth2 password form + JSON), current user, admin user management."""
from datetime import datetime
from typing import List, Literal

from fastapi import APIRouter, Depends, HTTPException, status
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
