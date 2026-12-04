"""Client for Inclusive Hub Maps (§13).

The main site contains NO Gemini logic. All AI goes through the AI service:
  Frontend → Main Backend → Inclusive Hub Maps → Gemini → JSON → DB → Frontend.

If the AI service is unavailable, callers raise AIServiceUnavailable; the rest
of the site (map, objects, existing reports) keeps working.
"""

from __future__ import annotations

import logging

import httpx

from .config import get_settings

logger = logging.getLogger("kedergisiz.ai")


class AIServiceUnavailable(RuntimeError):
    """Inclusive Hub Maps is down/misconfigured; site must degrade gracefully."""


class AIServiceError(RuntimeError):
    """AI service responded with an error (e.g. bad image, not configured)."""


class InclusiveHubMapsClient:
    def __init__(self, base_url: str, token: str | None, timeout_seconds: float) -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout_seconds

    def _headers(self) -> dict[str, str]:
        h = {"Accept": "application/json"}
        if self.token:
            h["X-Service-Token"] = self.token
        return h

    async def health(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.get(f"{self.base_url}/api/health", headers=self._headers())
            resp.raise_for_status()
            return resp.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise AIServiceUnavailable(f"AI service health check failed: {type(exc).__name__}") from exc

    async def analyze_image(self, *, data: bytes, filename: str, content_type: str,
                            element: str = "other", store: bool = True) -> dict:
        form = {"element": element}
        if not store:  # pictures from external sources are not to be kept by the AI service
            form["store"] = "false"
        return await self._post("/api/analyze-image",
                                {"file": (filename, data, content_type or "application/octet-stream")},
                                self.timeout, form)

    async def _post(self, path: str, files, timeout: float, form: dict) -> dict:
        url = f"{self.base_url}{path}"
        try:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(url, headers=self._headers(), files=files, data=form)
        except httpx.HTTPError as exc:
            raise AIServiceUnavailable(f"AI service unreachable: {type(exc).__name__}") from exc
        if resp.status_code == 503:
            raise AIServiceUnavailable(_detail(resp) or "AI service not configured.")
        if resp.status_code == 429:
            raise AIServiceUnavailable("AI service rate limit reached. Try later.")
        if resp.status_code >= 400:
            raise AIServiceError(f"AI service error {resp.status_code}: {_detail(resp)}")
        try:
            return resp.json()
        except ValueError as exc:
            raise AIServiceError("AI service returned invalid JSON.") from exc


def _detail(resp: httpx.Response) -> str:
    try:
        body = resp.json()
        return str(body.get("detail") or body)[:300]
    except ValueError:
        return resp.text[:300]


def get_ai_client() -> InclusiveHubMapsClient:
    s = get_settings()
    return InclusiveHubMapsClient(
        base_url=s.inclusive_hub_maps_url,
        token=s.inclusive_hub_maps_token,
        timeout_seconds=s.inclusive_hub_maps_timeout_seconds,
    )
