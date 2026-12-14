from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse
from sqlalchemy.orm import Session

from backend.app.database import get_db
from backend.app.models import ProofCardRecord, utcnow
from backend.app.services.proof_cards import (
    PROOF_SECURITY_HEADERS,
    check_proof_view_rate_limit,
    is_valid_proof_token_format,
    render_proof_card_html,
    render_rate_limited_html,
    render_unavailable_proof_html,
)

router = APIRouter(tags=["proof-cards"])


@router.get("/proof/{token}", response_class=HTMLResponse)
def view_public_proof_card(
    token: str,
    request: Request,
    db: Session = Depends(get_db),
):
    client_ip = request.client.host if request.client and request.client.host else "unknown"
    allowed, retry_after = check_proof_view_rate_limit(client_ip)
    if not allowed:
        headers = {**PROOF_SECURITY_HEADERS, "Retry-After": str(retry_after)}
        return HTMLResponse(content=render_rate_limited_html(), status_code=429, headers=headers)

    # Identical 404 HTML response for malformed, unknown, revoked, and expired tokens.
    if not is_valid_proof_token_format(token):
        return HTMLResponse(
            content=render_unavailable_proof_html(),
            status_code=404,
            headers=dict(PROOF_SECURITY_HEADERS),
        )

    rec = (
        db.query(ProofCardRecord)
        .filter(ProofCardRecord.token == token)
        .first()
    )
    now = utcnow()
    if rec is None or rec.revoked_at is not None or now >= rec.expires_at:
        return HTMLResponse(
            content=render_unavailable_proof_html(),
            status_code=404,
            headers=dict(PROOF_SECURITY_HEADERS),
        )

    rec.view_count = int(rec.view_count or 0) + 1
    rec.last_viewed_at = now
    db.commit()
    db.refresh(rec)

    return HTMLResponse(
        content=render_proof_card_html(rec),
        status_code=200,
        headers=dict(PROOF_SECURITY_HEADERS),
    )
