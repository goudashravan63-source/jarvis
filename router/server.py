"""OpenAI-compatible HTTP front for the router. Hermes talks to this as one provider."""

import json
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse, StreamingResponse

from router.core import AllProvidersFailed, OpenResult, Router
from router.usage import UsageTracker

MODEL_ID = "jarvis"
PROVIDER_HEADER = "x-jarvis-provider"


def _error(status: int, message: str, kind: str, **extra: Any) -> JSONResponse:
    return JSONResponse(
        status_code=status, content={"error": {"message": message, "type": kind, **extra}}
    )


async def _relay(result: OpenResult) -> AsyncIterator[bytes]:
    try:
        async for chunk in result.response.aiter_raw():
            yield chunk
    finally:
        await result.response.aclose()


def create_app(router: Router, usage: UsageTracker | None = None) -> FastAPI:
    app = FastAPI(title="Jarvis LLM router", docs_url=None, redoc_url=None)

    @app.post("/v1/chat/completions", response_model=None)
    async def chat(request: Request) -> Response:
        # only programs on this laptop may spend the keys: browsers always send Origin
        if "origin" in request.headers:
            return _error(403, "web pages may not use this router", "forbidden")
        try:
            body = json.loads(await request.body())
        except ValueError:
            return _error(400, "request body is not valid JSON", "invalid_request_error")
        if not isinstance(body, dict):
            return _error(400, "request body must be a JSON object", "invalid_request_error")

        try:
            result = await router.open(body)
        except AllProvidersFailed as exc:
            return _error(503, str(exc), "all_providers_failed", attempts=exc.attempts)

        headers = {PROVIDER_HEADER: result.provider}
        if body.get("stream"):
            return StreamingResponse(
                _relay(result), media_type="text/event-stream", headers=headers
            )
        try:
            content = await result.response.aread()
        finally:
            await result.response.aclose()
        return Response(content=content, media_type="application/json", headers=headers)

    @app.get("/v1/models")
    async def models() -> dict[str, Any]:
        model = {"id": MODEL_ID, "object": "model", "owned_by": "jarvis"}
        return {"object": "list", "data": [model]}

    @app.get("/status")
    async def status() -> dict[str, Any]:
        providers = router.status()
        if usage is None:
            return {"providers": providers}
        used = usage.snapshot([p["name"] for p in providers])
        return {
            "providers": [{**p, **used[p["name"]]} for p in providers],
            "warnings": usage.warnings(),
        }

    return app
