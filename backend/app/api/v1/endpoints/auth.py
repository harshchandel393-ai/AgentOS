from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.rate_limit import AUTH_SCOPE, client_rate_limit
from app.core.security import access_token_subject, create_access_token
from app.models.user import User
from app.schemas.auth import (
    LoginRequest,
    LogoutResponse,
    OrganizationSummary,
    RefreshRequest,
    TokenResponse,
    UserRegister,
    UserResponse,
)
from app.services.auth.login import authenticate_user
from app.services.auth.registration import register_user
from app.services.auth.tokens import (
    RefreshError,
    issue_refresh_token,
    revoke_refresh_token,
    rotate_refresh_token,
)
from app.services.membership_service import list_user_memberships

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _refresh_cookie_max_age() -> int:
    return settings.REFRESH_TOKEN_EXPIRE_DAYS * 24 * 60 * 60


def _set_refresh_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        value=token,
        max_age=_refresh_cookie_max_age(),
        httponly=True,
        secure=settings.ENVIRONMENT == "production",
        samesite="strict",
        path=settings.REFRESH_COOKIE_PATH,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        key=settings.REFRESH_COOKIE_NAME,
        path=settings.REFRESH_COOKIE_PATH,
    )


def _refresh_token_from_request(
    request: Request,
    payload: RefreshRequest | None,
) -> str | None:
    if payload is not None and payload.refresh_token:
        return payload.refresh_token
    return request.cookies.get(settings.REFRESH_COOKIE_NAME)


async def _issue_refresh_for_access_token(
    response: Response,
    access_token: str,
    db: AsyncSession,
) -> None:
    """Attach a freshly minted refresh cookie for a just-issued access token.

    The owner id is derived from the signed token itself, never from client
    input. If the token cannot be decoded we simply skip issuing a refresh
    token rather than failing the login.
    """

    subject = access_token_subject(access_token)
    if subject is None:
        return

    refresh_token = await issue_refresh_token(db, user_id=UUID(subject))
    _set_refresh_cookie(response, refresh_token)


@router.post(
    "/register",
    response_model=UserResponse,
    status_code=status.HTTP_201_CREATED,
)
async def register(
    user_data: UserRegister,
    _rate_limit: None = Depends(client_rate_limit(AUTH_SCOPE)),
    db: AsyncSession = Depends(get_db),
):
    try:
        user = await register_user(db, user_data)
        return UserResponse(
            id=str(user.id),
            full_name=user.full_name,
            email=user.email,
            is_active=user.is_active,
            is_verified=user.is_verified,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except IntegrityError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        ) from None


@router.post("/login", response_model=TokenResponse)
async def login(
    credentials: LoginRequest,
    response: Response,
    _rate_limit: None = Depends(client_rate_limit(AUTH_SCOPE)),
    db: AsyncSession = Depends(get_db),
):
    token = await authenticate_user(
        db,
        str(credentials.email),
        credentials.password,
    )

    if token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    await _issue_refresh_for_access_token(response, token, db)

    return TokenResponse(access_token=token)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    request: Request,
    response: Response,
    payload: RefreshRequest | None = None,
    _rate_limit: None = Depends(client_rate_limit(AUTH_SCOPE)),
    db: AsyncSession = Depends(get_db),
):
    """Exchange a rotating refresh token for a new access token.

    The token is read from the HttpOnly refresh cookie, or (for non-browser
    clients) from the optional ``refresh_token`` body field. The presented
    token is revoked and a replacement is issued on every call.
    """

    presented = _refresh_token_from_request(request, payload)

    if not presented:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="A refresh token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        new_refresh_token, user_id = await rotate_refresh_token(
            db,
            presented_token=presented,
        )
    except RefreshError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=str(exc),
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    _set_refresh_cookie(response, new_refresh_token)

    return TokenResponse(access_token=create_access_token(str(user_id)))


@router.post("/logout", response_model=LogoutResponse)
async def logout(
    request: Request,
    response: Response,
    payload: RefreshRequest | None = None,
    _rate_limit: None = Depends(client_rate_limit(AUTH_SCOPE)),
    db: AsyncSession = Depends(get_db),
):
    """Revoke the presented refresh token and clear the refresh cookie.

    Idempotent: always returns success, even when the token is absent, unknown
    or already revoked.
    """

    presented = _refresh_token_from_request(request, payload)

    if presented:
        await revoke_refresh_token(db, presented_token=presented)

    _clear_refresh_cookie(response)

    return LogoutResponse()


@router.get("/me", response_model=UserResponse)
async def get_me(
    current_user: User = Depends(get_current_user),
):
    return UserResponse(
        id=str(current_user.id),
        full_name=current_user.full_name,
        email=current_user.email,
        is_active=current_user.is_active,
        is_verified=current_user.is_verified,
    )


@router.get("/organizations", response_model=list[OrganizationSummary])
async def list_my_organizations(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """List the organizations the authenticated user actively belongs to.

    Every organization-scoped route requires an ``organization_id`` the client
    cannot otherwise obtain, so this powers organization discovery. The query
    is scoped to the caller, so it can never expose another user's
    organizations. Only active memberships in active organizations are returned.
    """

    rows = await list_user_memberships(db, user_id=current_user.id)

    return [
        OrganizationSummary(
            id=organization.id,
            name=organization.name,
            slug=organization.slug,
            role=membership.role,
            is_active=organization.is_active,
        )
        for organization, membership in rows
    ]
