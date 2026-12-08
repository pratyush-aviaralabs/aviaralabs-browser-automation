"""fastapi-users data-layer wiring: the async session/UserManager this
app's auth routes and dependencies are built on. Deliberately the only
place in the codebase using an async SQLAlchemy session — see
db/engine.py's get_async_engine docstring for why fastapi-users forces
this."""

from collections.abc import AsyncGenerator

from fastapi import Depends, Request
from fastapi_users import BaseUserManager, exceptions
from fastapi_users_db_sqlalchemy import SQLAlchemyUserDatabase
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import AuthConfig, DBConfig
from ..db.engine import get_async_session_factory
from ..db.models import OAuthAccount, User

_ASYNC_SESSION_FACTORY = get_async_session_factory(DBConfig())


class InvalidOAuthLoginError(Exception):
    """Raised when a Google login arrives for an email with no existing
    User row — org membership must be provisioned by an admin/superadmin
    first, there is no self-registration (see the design spec's Auth
    Flow section)."""


async def get_async_session() -> AsyncGenerator[AsyncSession, None]:
    async with _ASYNC_SESSION_FACTORY() as session:
        yield session


async def get_user_db(
    session: AsyncSession = Depends(get_async_session),
) -> AsyncGenerator[SQLAlchemyUserDatabase, None]:
    yield SQLAlchemyUserDatabase(session, User, oauth_account_table=OAuthAccount)


class UserManager(BaseUserManager[User, int]):
    reset_password_token_secret = AuthConfig().jwt_secret.get_secret_value()
    verification_token_secret = AuthConfig().jwt_secret.get_secret_value()

    def parse_id(self, value: str) -> int:
        return int(value)

    async def oauth_callback(
        self,
        oauth_name: str,
        access_token: str,
        account_id: str,
        account_email: str,
        expires_at: int | None = None,
        refresh_token: str | None = None,
        request: Request | None = None,
        *,
        associate_by_email: bool = False,
        is_verified_by_default: bool = False,
    ) -> User:
        try:
            await self.get_by_email(account_email)
        except exceptions.UserNotExists:
            raise InvalidOAuthLoginError(
                f"no account exists for email {account_email!r} — an admin or "
                "superadmin must create it first"
            )
        return await super().oauth_callback(
            oauth_name=oauth_name,
            access_token=access_token,
            account_id=account_id,
            account_email=account_email,
            expires_at=expires_at,
            refresh_token=refresh_token,
            request=request,
            associate_by_email=True,
            is_verified_by_default=is_verified_by_default,
        )


async def get_user_manager(
    user_db: SQLAlchemyUserDatabase = Depends(get_user_db),
) -> AsyncGenerator[UserManager, None]:
    yield UserManager(user_db)
