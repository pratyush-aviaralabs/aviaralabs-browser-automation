"""Superadmin-only: connect/disconnect/test the Gmail inbox that
receives DealerCenter's MFA codes, and set DealerCenter's own login
credentials — both currently plaintext-in-.env, moved here so an admin
can rotate either without SSH access. No service layer: the only rule
is "superadmin only," already enforced by require_superadmin, same
reasoning as web/organizations.py."""

from datetime import datetime, timezone

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import RedirectResponse
from httpx_oauth.clients.google import GoogleOAuth2
from pydantic import BaseModel

from ..auth.backend import require_superadmin, require_superadmin_via_query_token
from ..auth.users import UserManager, get_user_manager
from ..automation.gmail_mfa import (
    GMAIL_SCOPES,
    GmailMfaCodeProvider,
    await_if_needed,
    extract_code,
    fetch_message_body_and_date,
    fetch_message_headers,
    is_dealercenter_mfa_email,
    list_recent_message_ids,
)
from ..config import AuthConfig, DBConfig
from ..db.engine import get_session_factory
from ..db.models import DealerCenterCredentials, GmailMfaConnection, User

router = APIRouter()

_SESSION_FACTORY = get_session_factory(DBConfig())

_GMAIL_PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"


def _callback_redirect_uri(request: Request) -> str:
    return f"{str(request.base_url).rstrip('/')}/integrations/gmail/callback"


def _build_oauth_client() -> GoogleOAuth2:
    cfg = AuthConfig()
    return GoogleOAuth2(cfg.google_client_id, cfg.google_client_secret, scopes=GMAIL_SCOPES)


class GmailStatusResponse(BaseModel):
    connected: bool
    email: str | None
    connected_at: str | None
    needs_reconnect: bool
    token_expires_at: str | None


class GmailTestMatch(BaseModel):
    received_at: str
    code: str


class GmailTestResponse(BaseModel):
    profile_email: str
    latest_match: GmailTestMatch | None


class DealerCenterCredentialsStatusResponse(BaseModel):
    configured: bool
    username: str | None
    updated_at: str | None


class DealerCenterCredentialsUpdateRequest(BaseModel):
    username: str
    password: str


class DealerCenterCredentialsUpdateResponse(BaseModel):
    username: str
    updated_at: str


@router.get("/integrations/gmail/status", response_model=GmailStatusResponse)
def gmail_status(actor: User = Depends(require_superadmin)):
    with _SESSION_FACTORY() as session:
        row = session.query(GmailMfaConnection).first()
        if row is None:
            return GmailStatusResponse(
                connected=False, email=None, connected_at=None,
                needs_reconnect=False, token_expires_at=None,
            )
        return GmailStatusResponse(
            connected=True, email=row.connected_email, connected_at=row.connected_at.isoformat(),
            needs_reconnect=row.needs_reconnect, token_expires_at=row.token_expires_at.isoformat(),
        )


@router.get("/integrations/gmail/connect")
def gmail_connect(token: str, request: Request, actor: User = Depends(require_superadmin_via_query_token)):
    # Google echoes `state` back verbatim on /callback, below — carrying
    # this same JWT through it is what lets /callback identify the
    # superadmin who started this, since Google's own redirect can't
    # carry an Authorization header either.
    client = _build_oauth_client()
    url = await_if_needed(client.get_authorization_url(
        redirect_uri=_callback_redirect_uri(request),
        state=token,
        extras_params={"access_type": "offline", "prompt": "consent"},
    ))
    return RedirectResponse(url, status_code=307)


@router.get("/integrations/gmail/callback")
def gmail_callback(
    code: str, state: str, request: Request, user_manager: UserManager = Depends(get_user_manager)
):
    # `state` is the same JWT /connect embedded above — Google's redirect
    # here carries no Authorization header, so this is the only way to
    # recover who initiated the connect (confirmed live 2026-12-14:
    # Depends(require_superadmin) 401'd here exactly as it did on
    # /connect, for the same underlying reason). Kept sync (not async
    # def) like every other route here — FastAPI runs a sync route in
    # a worker thread, off the main event loop, which is what makes
    # await_if_needed's asyncio.run() legal; confirmed live
    # (2026-12-14) that making this route `async def` while still
    # bridging through asyncio.run() crashes with "asyncio.run()
    # cannot be called from a running event loop" the moment the real
    # (non-test-double) async Google client methods are hit.
    actor = await_if_needed(require_superadmin_via_query_token(token=state, user_manager=user_manager))
    client = _build_oauth_client()
    token = await_if_needed(client.get_access_token(code, redirect_uri=_callback_redirect_uri(request)))

    profile = httpx.get(_GMAIL_PROFILE_URL, headers={"Authorization": f"Bearer {token['access_token']}"})
    connected_email = profile.json()["emailAddress"]

    with _SESSION_FACTORY() as session:
        session.query(GmailMfaConnection).delete()
        session.add(GmailMfaConnection(
            connected_email=connected_email,
            access_token=token["access_token"],
            refresh_token=token["refresh_token"],
            token_expires_at=datetime.fromtimestamp(token["expires_at"], tz=timezone.utc).replace(tzinfo=None),
            connected_by_user_id=actor.id,
        ))
        session.commit()

    return RedirectResponse("/app-relay/integrations.html", status_code=307)


@router.post("/integrations/gmail/disconnect", status_code=204)
def gmail_disconnect(actor: User = Depends(require_superadmin)):
    with _SESSION_FACTORY() as session:
        row = session.query(GmailMfaConnection).first()
        if row is not None:
            try:
                await_if_needed(_build_oauth_client().revoke_token(row.access_token))
            except Exception:
                pass  # goal is "stop using this," not "guarantee Google's side is clean"
            session.delete(row)
            session.commit()


@router.post("/integrations/gmail/test", response_model=GmailTestResponse)
def gmail_test(actor: User = Depends(require_superadmin)):
    with _SESSION_FACTORY() as session:
        row = session.query(GmailMfaConnection).first()
    if row is None:
        raise HTTPException(status_code=400, detail="Gmail is not connected — connect it first.")

    provider = GmailMfaCodeProvider(emit=lambda payload: None, session_factory=_SESSION_FACTORY)
    access_token = provider._ensure_fresh_token(row)

    profile = httpx.get(_GMAIL_PROFILE_URL, headers={"Authorization": f"Bearer {access_token}"})
    profile_email = profile.json()["emailAddress"]

    latest_match = None
    for message_id in list_recent_message_ids(access_token):
        sender, subject = fetch_message_headers(access_token, message_id)
        if not is_dealercenter_mfa_email(sender, subject):
            continue
        body, internal_date_ms = fetch_message_body_and_date(access_token, message_id)
        code = extract_code(body)
        if code is None:
            continue
        received_at = datetime.fromtimestamp(internal_date_ms / 1000, tz=timezone.utc).isoformat()
        latest_match = GmailTestMatch(received_at=received_at, code=code)
        break

    return GmailTestResponse(profile_email=profile_email, latest_match=latest_match)


@router.get("/integrations/dealercenter-credentials/status", response_model=DealerCenterCredentialsStatusResponse)
def dealercenter_credentials_status(actor: User = Depends(require_superadmin)):
    with _SESSION_FACTORY() as session:
        row = session.query(DealerCenterCredentials).first()
        if row is None:
            return DealerCenterCredentialsStatusResponse(configured=False, username=None, updated_at=None)
        return DealerCenterCredentialsStatusResponse(configured=True, username=row.username, updated_at=row.updated_at.isoformat())


@router.post("/integrations/dealercenter-credentials", response_model=DealerCenterCredentialsUpdateResponse)
def dealercenter_credentials_update(body: DealerCenterCredentialsUpdateRequest, actor: User = Depends(require_superadmin)):
    with _SESSION_FACTORY() as session:
        row = session.query(DealerCenterCredentials).first()
        if row is None:
            row = DealerCenterCredentials(username=body.username, password=body.password, updated_by_user_id=actor.id)
            session.add(row)
        else:
            row.username = body.username
            row.password = body.password
            row.updated_by_user_id = actor.id
            row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)  # no onupdate on the model column
        session.commit()
        return DealerCenterCredentialsUpdateResponse(username=row.username, updated_at=row.updated_at.isoformat())
