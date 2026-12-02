"""User accounts and credential checks (argon2id)."""

from dataclasses import dataclass

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from innova_agent import audit
from innova_agent.models import Role, User
from innova_agent.roles import stored_role

MIN_PASSWORD_LENGTH = 12
_hasher = PasswordHasher()
# Verified against when the email is unknown, so timing does not reveal which emails exist.
_DUMMY_HASH = _hasher.hash("timing-equaliser-not-a-password")


@dataclass(frozen=True)
class AuthenticatedUser:
    id: int
    email: str
    display_name: str
    role: Role


def normalise_email(email: str) -> str:
    return email.strip().lower()


def create_user(
    session: Session, *, email: str, display_name: str, role: Role, password: str, actor: str
) -> User:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    normalised = normalise_email(email)
    if "@" not in normalised:
        raise ValueError("email is not valid")
    existing = session.scalar(select(User).where(User.email == normalised))
    if existing is not None:
        raise ValueError("a user with this email already exists")
    user = User(
        email=normalised,
        display_name=display_name.strip(),
        role=stored_role(role),
        password_hash=_hasher.hash(password),
    )
    session.add(user)
    session.flush()
    audit.record(
        session,
        actor=actor,
        action="user.create",
        entity_type="user",
        entity_id=str(user.id),
        details={"role": stored_role(role).value},
    )
    return user


def _to_authenticated(user: User) -> AuthenticatedUser:
    return AuthenticatedUser(
        id=user.id, email=user.email, display_name=user.display_name, role=user.role
    )


def find_user_id(session: Session, email: str) -> int | None:
    return session.scalar(select(User.id).where(User.email == normalise_email(email)))


def get_active_user(session: Session, user_id: int) -> AuthenticatedUser | None:
    user = session.get(User, user_id)
    return _to_authenticated(user) if user is not None and user.is_active else None


def get_active_user_by_email(session: Session, email: str) -> AuthenticatedUser | None:
    """The active account with this email (any case), for a sign-in the identity provider has
    already proven (Google): no password involved, and never an account created on the fly."""
    user = session.scalar(
        select(User).where(func.lower(User.email) == normalise_email(email), User.is_active)
    )
    return _to_authenticated(user) if user is not None else None


def verify_credentials(session: Session, email: str, password: str) -> AuthenticatedUser | None:
    user = session.scalar(
        select(User).where(func.lower(User.email) == normalise_email(email), User.is_active)
    )
    try:
        _hasher.verify(user.password_hash if user else _DUMMY_HASH, password)
    except (VerificationError, InvalidHashError):
        return None
    if user is None:
        return None
    return _to_authenticated(user)
