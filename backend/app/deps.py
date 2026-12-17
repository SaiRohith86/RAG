"""FastAPI dependencies: current user, role checks, rate limits."""
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from jwt import PyJWTError
from sqlmodel import Session, select

from backend.app.config import get_settings
from backend.app.database import get_session
from backend.app.models import User
from backend.app.ratelimit import client_key, limiter
from backend.app.security import decode_access_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)


def get_current_user(
    request: Request,
    token: str | None = Depends(oauth2_scheme),
    session: Session = Depends(get_session),
) -> User:
    unauthorized = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Not authenticated",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not token:
        raise unauthorized
    try:
        payload = decode_access_token(token)
    except PyJWTError:
        raise unauthorized
    user = session.exec(select(User).where(User.email == payload.get("sub"))).first()
    if not user or not user.is_active:
        raise unauthorized
    limiter.check(f"user:{user.id}", get_settings().RATE_LIMIT_PER_MINUTE)
    request.state.user = user.email
    return user


def require_admin(user: User = Depends(get_current_user)) -> User:
    if user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin role required")
    return user


def chat_rate_limit(user: User = Depends(get_current_user)) -> User:
    limiter.check(f"chat:{user.id}", get_settings().CHAT_RATE_LIMIT_PER_MINUTE)
    return user


def ip_rate_limit(request: Request) -> None:
    limiter.check(f"ip:{client_key(request)}", get_settings().RATE_LIMIT_PER_MINUTE)


def auth_rate_limit(request: Request) -> None:
    """Strict per-IP limit for login/register (credential-stuffing guard)."""
    limiter.check(f"auth:{client_key(request)}", get_settings().AUTH_RATE_LIMIT_PER_MINUTE)
