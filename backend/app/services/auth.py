import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import time
import uuid

from fastapi import Depends, HTTPException, Request, Response
import httpx
from sqlalchemy.orm import Session

from backend.app.config import is_development_env, is_production_env, settings
from backend.app.database import get_db
from backend.app.models import Candidate, utcnow

logger = logging.getLogger(__name__)

SESSION_COOKIE_NAME = "knock_session"
OAUTH_STATE_COOKIE_NAME = "knock_oauth_state"

GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_USER_URL = "https://api.github.com/user"
GITHUB_EMAILS_URL = "https://api.github.com/user/emails"

_EPHEMERAL_DEV_SECRET: str | None = None


def _get_session_secret() -> bytes:
    global _EPHEMERAL_DEV_SECRET
    raw = os.environ.get("SESSION_SECRET") or settings.session_secret
    if raw and raw.strip():
        return raw.strip().encode("utf-8")
    if is_development_env():
        if _EPHEMERAL_DEV_SECRET is None:
            _EPHEMERAL_DEV_SECRET = secrets.token_hex(32)
        return _EPHEMERAL_DEV_SECRET.encode("utf-8")
    raise RuntimeError("SESSION_SECRET must be configured")


def get_base_url() -> str:
    raw = os.environ.get("BASE_URL") or settings.base_url
    return raw.strip().rstrip("/")


def get_github_oauth_credentials() -> tuple[str, str]:
    client_id = (os.environ.get("GITHUB_CLIENT_ID") or settings.github_client_id).strip()
    client_secret = (os.environ.get("GITHUB_CLIENT_SECRET") or settings.github_client_secret).strip()
    return client_id, client_secret


def _b64_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii")


def _b64_decode(raw: str) -> bytes:
    return base64.urlsafe_b64decode(raw.encode("ascii"))


def _sign_payload(payload: dict) -> str:
    secret = _get_session_secret()
    body = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    body_b64 = _b64_encode(body)
    sig = hmac.new(secret, body_b64.encode("ascii"), hashlib.sha256).digest()
    return f"{body_b64}.{_b64_encode(sig)}"


def _verify_signed_token(token: str | None) -> dict | None:
    if not token or "." not in token:
        return None
    body_b64, sig_b64 = token.split(".", 1)
    try:
        secret = _get_session_secret()
        expected_sig = hmac.new(secret, body_b64.encode("ascii"), hashlib.sha256).digest()
        provided_sig = _b64_decode(sig_b64)
        if not hmac.compare_digest(expected_sig, provided_sig):
            return None
        payload = json.loads(_b64_decode(body_b64).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or exp < time.time():
        return None
    return payload


def create_oauth_state_token() -> tuple[str, str]:
    state = secrets.token_urlsafe(32)
    payload = {
        "purpose": "oauth_state",
        "state": state,
        "exp": int(time.time()) + settings.oauth_state_ttl_seconds,
    }
    return state, _sign_payload(payload)


def verify_oauth_state_token(cookie_token: str | None, query_state: str | None) -> bool:
    if not cookie_token or not query_state:
        return False
    payload = _verify_signed_token(cookie_token)
    if not payload or payload.get("purpose") != "oauth_state":
        return False
    expected_state = payload.get("state")
    if not isinstance(expected_state, str) or not expected_state:
        return False
    return hmac.compare_digest(expected_state, query_state)


def create_session_token(candidate_id: str, session_version: str) -> str:
    payload = {
        "purpose": "session",
        "cid": candidate_id,
        "sv": session_version,
        "exp": int(time.time()) + settings.session_ttl_seconds,
    }
    return _sign_payload(payload)


def verify_session_token(token: str | None) -> tuple[str, str] | None:
    payload = _verify_signed_token(token)
    if not payload or payload.get("purpose") != "session":
        return None
    cid = payload.get("cid")
    sv = payload.get("sv")
    if not isinstance(cid, str) or not cid or not isinstance(sv, str) or not sv:
        return None
    return cid, sv


def set_oauth_state_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=OAUTH_STATE_COOKIE_NAME,
        value=token,
        max_age=settings.oauth_state_ttl_seconds,
        httponly=True,
        samesite="lax",
        secure=is_production_env(),
        path="/",
    )


def clear_oauth_state_cookie(response: Response) -> None:
    response.delete_cookie(
        key=OAUTH_STATE_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=is_production_env(),
    )


def set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=settings.session_ttl_seconds,
        httponly=True,
        samesite="lax",
        secure=is_production_env(),
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        samesite="lax",
        secure=is_production_env(),
    )


def upsert_oauth_candidate(
    db: Session,
    github_user_id: int,
    github_username: str,
    verified_emails: list[str],
) -> tuple[Candidate, str]:
    clean_emails = sorted(
        {
            email.strip().lower()
            for email in verified_emails
            if isinstance(email, str) and email.strip()
        }
    )
    candidate = (
        db.query(Candidate)
        .filter(Candidate.github_user_id == github_user_id)
        .first()
    )
    session_version = str(uuid.uuid4())
    if candidate is None:
        candidate = Candidate(
            github_user_id=github_user_id,
            github_username=github_username,
            verified_emails=clean_emails,
            session_version=session_version,
            processing_notice_accepted=False,
            processing_notice_accepted_at=None,
            notice_version=None,
            data_consent=False,
            consent_at=None,
            consent_withdrawn_at=None,
            created_at=utcnow(),
        )
        db.add(candidate)
    else:
        candidate.github_username = github_username
        candidate.verified_emails = clean_emails
        candidate.session_version = session_version

    db.commit()
    db.refresh(candidate)
    return candidate, session_version


def fetch_github_oauth_identity(code: str, redirect_uri: str) -> tuple[int, str, list[str]]:
    client_id, client_secret = get_github_oauth_credentials()
    if not client_id or not client_secret:
        raise RuntimeError("GitHub OAuth credentials are not configured")

    access_token = ""
    try:
        with httpx.Client(timeout=15.0, follow_redirects=True) as client:
            token_resp = client.post(
                GITHUB_TOKEN_URL,
                headers={"Accept": "application/json"},
                data={
                    "client_id": client_id,
                    "client_secret": client_secret,
                    "code": code,
                    "redirect_uri": redirect_uri,
                },
            )
            token_resp.raise_for_status()
            token_json = token_resp.json()
            access_token = token_json.get("access_token") or ""
            if not access_token:
                raise ValueError("Missing access_token in OAuth exchange")

            auth_headers = {
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/vnd.github+json",
                "User-Agent": "Knock-App",
            }
            user_resp = client.get(GITHUB_USER_URL, headers=auth_headers)
            user_resp.raise_for_status()
            user_json = user_resp.json()

            user_id = user_json.get("id")
            username = user_json.get("login")
            if not isinstance(user_id, int) or not isinstance(username, str) or not username.strip():
                raise ValueError("Invalid GitHub user payload")

            emails_resp = client.get(GITHUB_EMAILS_URL, headers=auth_headers)
            emails_resp.raise_for_status()
            emails_json = emails_resp.json()
            if not isinstance(emails_json, list):
                raise ValueError("Invalid GitHub emails payload")

            verified_emails = sorted(
                {
                    item["email"].strip().lower()
                    for item in emails_json
                    if isinstance(item, dict)
                    and item.get("verified") is True
                    and isinstance(item.get("email"), str)
                    and item["email"].strip()
                }
            )
            return user_id, username.strip(), verified_emails
    finally:
        access_token = ""


def candidate_public_payload(candidate: Candidate) -> dict:
    return {
        "id": candidate.id,
        "github_user_id": candidate.github_user_id,
        "github_username": candidate.github_username,
        "verified_emails": candidate.verified_emails or [],
        "confirmed_email_source": "github-verified",
        "candidate_confirmed_emails": candidate.candidate_confirmed_emails or [],
        "candidate_confirmed_email_source": "candidate-confirmed",
        "interest_domains": candidate.interest_domains or [],
        "tag_corrections_used": candidate.tag_correction_count or 0,
        "max_tag_corrections": settings.max_tag_corrections,
        "processing_notice_accepted": candidate.processing_notice_accepted,
        "processing_notice_accepted_at": (
            candidate.processing_notice_accepted_at.isoformat()
            if candidate.processing_notice_accepted_at
            else None
        ),
        "notice_version": candidate.notice_version,
        "data_consent": candidate.data_consent,
        "consent_at": candidate.consent_at.isoformat() if candidate.consent_at else None,
        "consent_withdrawn_at": (
            candidate.consent_withdrawn_at.isoformat()
            if candidate.consent_withdrawn_at
            else None
        ),
        "analysis_status": candidate.analysis_status or "not_started",
        "created_at": candidate.created_at.isoformat(),
    }


def get_optional_candidate(request: Request, db: Session = Depends(get_db)) -> Candidate | None:
    parsed = verify_session_token(request.cookies.get(SESSION_COOKIE_NAME))
    if parsed is None:
        return None
    candidate_id, session_version = parsed
    candidate = db.query(Candidate).filter(Candidate.id == candidate_id).first()
    if candidate is None or not candidate.session_version:
        return None
    if not hmac.compare_digest(candidate.session_version, session_version):
        return None
    return candidate


def require_authenticated_candidate(
    candidate: Candidate | None = Depends(get_optional_candidate),
) -> Candidate:
    if candidate is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    return candidate


def require_owned_candidate(
    candidate_id: str,
    current_candidate: Candidate = Depends(require_authenticated_candidate),
) -> Candidate:
    if candidate_id != current_candidate.id:
        raise HTTPException(status_code=404, detail=f"Candidate {candidate_id} not found")
    return current_candidate
