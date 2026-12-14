import hashlib
import logging
import os
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse, RedirectResponse
import httpx
from sqlalchemy.orm import Session

from backend.app.config import is_development_env, settings
from backend.app.database import get_db
from backend.app.models import Candidate
from backend.app.services.auth import (
    GITHUB_AUTHORIZE_URL,
    OAUTH_STATE_COOKIE_NAME,
    candidate_public_payload,
    clear_oauth_state_cookie,
    clear_session_cookie,
    create_oauth_state_token,
    create_session_token,
    fetch_github_oauth_identity,
    get_base_url,
    get_github_oauth_credentials,
    get_optional_candidate,
    require_authenticated_candidate,
    set_oauth_state_cookie,
    set_session_cookie,
    upsert_oauth_candidate,
    verify_oauth_state_token,
)
from backend.app.services.pipeline import GITHUB_USERNAME_PATTERN

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])


def _oauth_error_response(status_code: int, detail: str) -> JSONResponse:
    resp = JSONResponse({"detail": detail}, status_code=status_code)
    clear_oauth_state_cookie(resp)
    return resp


@router.get("/github/login")
def github_login():
    client_id, _ = get_github_oauth_credentials()
    if not client_id:
        raise HTTPException(status_code=503, detail="GitHub OAuth is not configured.")

    try:
        state, state_token = create_oauth_state_token()
    except RuntimeError as err:
        logger.warning("Session signing configuration error: %s", type(err).__name__)
        raise HTTPException(status_code=503, detail="Authentication service is unavailable.") from err

    redirect_uri = f"{get_base_url()}/auth/github/callback"
    query = urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "scope": "read:user user:email",
            "state": state,
        }
    )
    resp = RedirectResponse(url=f"{GITHUB_AUTHORIZE_URL}?{query}", status_code=302)
    set_oauth_state_cookie(resp, state_token)
    return resp


@router.get("/github/callback")
def github_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    db: Session = Depends(get_db),
):
    cookie_token = request.cookies.get(OAUTH_STATE_COOKIE_NAME)
    if not verify_oauth_state_token(cookie_token, state):
        return _oauth_error_response(400, "Invalid or expired OAuth state.")
    if error or not code:
        return _oauth_error_response(400, "GitHub authorization was denied or incomplete.")

    redirect_uri = f"{get_base_url()}/auth/github/callback"
    try:
        github_user_id, github_username, verified_emails = fetch_github_oauth_identity(
            code, redirect_uri
        )
    except (httpx.HTTPError, ValueError, RuntimeError) as err:
        logger.warning("GitHub OAuth callback failed: %s", type(err).__name__)
        return _oauth_error_response(503, "GitHub authentication failed. Please retry.")

    candidate, session_version = upsert_oauth_candidate(
        db=db,
        github_user_id=github_user_id,
        github_username=github_username,
        verified_emails=verified_emails,
    )
    try:
        session_token = create_session_token(candidate.id, session_version)
    except RuntimeError as err:
        logger.warning("Session token signing failed: %s", type(err).__name__)
        return _oauth_error_response(503, "Authentication service is unavailable.")

    frontend_port = os.environ.get("FRONTEND_PORT", "3003")
    frontend_url = os.environ.get("FRONTEND_URL") or settings.frontend_url
    if not frontend_url or "3000" in frontend_url:
        frontend_url = f"http://localhost:{frontend_port}"
    target_url = f"{frontend_url.rstrip('/')}/app"

    resp = RedirectResponse(url=target_url, status_code=302)
    clear_oauth_state_cookie(resp)
    set_session_cookie(resp, session_token)
    return resp


@router.post("/logout")
def logout(
    response: Response,
    candidate: Candidate | None = Depends(get_optional_candidate),
    db: Session = Depends(get_db),
):
    if candidate is not None:
        candidate.session_version = None
        db.commit()
    clear_session_cookie(response)
    return {"logged_out": True}


@router.get("/me")
def me(candidate: Candidate = Depends(require_authenticated_candidate)):
    return candidate_public_payload(candidate)


@router.get("/dev-login")
def dev_login(
    response: Response,
    user: str = "dev-tester",
    db: Session = Depends(get_db),
):
    if not is_development_env():
        raise HTTPException(status_code=404, detail="Not found")

    clean = user.strip().lstrip("@")
    if not clean or not GITHUB_USERNAME_PATTERN.match(clean):
        raise HTTPException(status_code=400, detail="Invalid user handle")

    fake_github_user_id = 9_000_000_000 + int(
        hashlib.sha256(clean.lower().encode("utf-8")).hexdigest()[:8], 16
    )
    fake_emails = [f"{clean.lower()}@dev.invalid"]
    candidate, session_version = upsert_oauth_candidate(
        db=db,
        github_user_id=fake_github_user_id,
        github_username=clean,
        verified_emails=fake_emails,
    )
    session_token = create_session_token(candidate.id, session_version)
    set_session_cookie(response, session_token)
    return {
        "authenticated": True,
        "dev_bypass": True,
        "candidate": candidate_public_payload(candidate),
    }
