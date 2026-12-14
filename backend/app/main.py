from contextlib import asynccontextmanager
import os
from urllib.parse import urlparse
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from backend.app.config import is_development_env, settings
from backend.app.database import init_db
from backend.app.routers import auth, candidates, proof, sessions, startups
from backend.app.middleware.size_limit import size_limit_middleware
from backend.app.services.auth import get_base_url

from backend.app.services.domain_taxonomy import get_selectable_domains
from backend.app.services.offline_stubs import install_offline_stubs
from backend.app.services.pipeline import mark_interrupted_analyses

init_db()

_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _should_enable_offline_stubs() -> bool:
    if not is_development_env():
        return False
    raw = os.environ.get("OFFLINE_STUBS")
    if raw is not None:
        return raw.strip() in ("1", "true", "yes")
    return bool(settings.offline_stubs)


def _extract_origin(raw_url: str | None) -> str | None:
    if not raw_url:
        return None
    parsed = urlparse(raw_url.strip())
    if parsed.scheme and parsed.netloc:
        return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
    return None


def _allowed_origins() -> set[str]:
    origins: set[str] = set()
    for candidate_url in (get_base_url(), os.environ.get("FRONTEND_URL") or settings.frontend_url):
        origin = _extract_origin(candidate_url)
        if origin:
            origins.add(origin)
    if is_development_env():
        origins.update(
            {
                "http://localhost:3000",
                "http://127.0.0.1:3000",
                "http://localhost:3001",
                "http://127.0.0.1:3001",
                "http://localhost:3002",
                "http://127.0.0.1:3002",
                "http://localhost:3003",
                "http://127.0.0.1:3003",
                "http://localhost:8000",
                "http://127.0.0.1:8000",
            }
        )
    return origins


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    mark_interrupted_analyses()
    if _should_enable_offline_stubs():
        install_offline_stubs()
    yield


if _should_enable_offline_stubs():
    install_offline_stubs()

app = FastAPI(lifespan=lifespan)


app.middleware('http')(size_limit_middleware)

@app.middleware('http')
async def verify_request_origin(request: Request, call_next):
    if request.method.upper() in _UNSAFE_METHODS:
        allowed = _allowed_origins()
        origin_header = request.headers.get('origin')
        referer_header = request.headers.get('referer')
        sec_fetch_site = (request.headers.get('sec-fetch-site') or '').strip().lower()

        if origin_header is not None:
            origin = _extract_origin(origin_header)
            if origin is None or origin not in allowed:
                return JSONResponse({'detail': 'Origin not allowed.'}, status_code=403)
        elif referer_header is not None:
            ref_origin = _extract_origin(referer_header)
            if ref_origin is None or ref_origin not in allowed:
                return JSONResponse({'detail': 'Origin not allowed.'}, status_code=403)
        elif sec_fetch_site == 'cross-site':
            return JSONResponse({'detail': 'Origin not allowed.'}, status_code=403)
    return await call_next(request)


app.include_router(auth.router)
app.include_router(candidates.router)
app.include_router(sessions.router)
app.include_router(startups.router)
app.include_router(proof.router)


@app.get("/health")
def health():
    dev = is_development_env()
    return {
        "status": "ok",
        "env": "development" if dev else "production",
        "dev_login_enabled": dev,
    }


@app.get("/domains")
def list_domains():
    return {"domains": list(get_selectable_domains())}
