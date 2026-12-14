from fastapi import Request, HTTPException
from fastapi.responses import Response

MAX_RESUME_SIZE = 5 * 1024 * 1024  # 5 MiB

async def size_limit_middleware(request: Request, call_next):
    # Only enforce on /auth/* and /api/* endpoints that accept uploads
    if request.url.path.startswith('/auth/') or request.url.path.startswith('/api/'):
        content_length = request.headers.get('content-length')
        if content_length and int(content_length) > MAX_RESUME_SIZE:
            raise HTTPException(status_code=413, detail='Payload exceeds 5 MiB limit')
    response: Response = await call_next(request)
    return response
