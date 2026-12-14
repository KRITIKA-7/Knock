from fastapi import APIRouter, HTTPException

from backend.app.services.brief_research import load_approved_brief

router = APIRouter(prefix="/startups", tags=["startups"])


@router.get("/{startup_slug}/brief")
def get_startup_brief(startup_slug: str):
    """Serve an approved company brief (0 LLM calls). Unapproved staged briefs return 404."""
    brief = load_approved_brief(startup_slug)
    if brief is None:
        raise HTTPException(
            status_code=404,
            detail=f"No approved company brief available for '{startup_slug}'.",
        )
    return brief
