"""Refuse oversized request bodies while they arrive.

The framework reads a multipart body (spooling files to disk) before the endpoint and its
dependencies run, so size limits and the panorama login check have to sit in front of it.
"""

from __future__ import annotations

import jwt
from fastapi import HTTPException
from fastapi.responses import JSONResponse

from .config import get_settings

SLACK = 2 * 1024 * 1024  # multipart boundaries and text fields
PHOTOS_PER_REQUEST = 5
TOO_LARGE = "Запрос слишком большой."


def body_limit(path: str) -> int:
    settings = get_settings()
    if path.rstrip("/") == "/api/panoramas":
        return settings.pano_max_set_bytes + SLACK
    return PHOTOS_PER_REQUEST * settings.max_file_size_bytes + SLACK


def _valid_token(header: str) -> bool:
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        return False
    settings = get_settings()
    try:
        jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError:
        return False
    return True


class BodyLimit:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] not in ("POST", "PUT", "PATCH"):
            return await self.app(scope, receive, send)
        headers = {k.decode("latin-1"): v.decode("latin-1") for k, v in scope["headers"]}
        path = scope["path"]
        if path.rstrip("/") == "/api/panoramas" and not _valid_token(headers.get("authorization", "")):
            return await JSONResponse({"detail": "Authentication required."}, 401)(scope, receive, send)
        limit = body_limit(path)
        declared = headers.get("content-length", "")
        if declared.isdigit() and int(declared) > limit:
            return await JSONResponse({"detail": TOO_LARGE}, 413)(scope, receive, send)
        seen = 0

        async def counted():  # a chunked body declares no length
            nonlocal seen
            message = await receive()
            seen += len(message.get("body", b""))
            if seen > limit:
                raise HTTPException(status_code=413, detail=TOO_LARGE)
            return message

        await self.app(scope, counted, send)
