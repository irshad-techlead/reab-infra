import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, HTTPException
from image_moderation_routes import require_internal_token
from services.image_moderation import (REAB_IMAGE_POLICY_INSTRUCTIONS, REAB_POLICY_SCORE_KEYS,
                                       InvalidModerationImage, decode_and_validate_image)
from utils.schema import ImageModerationV2Request, ImageModerationV2Response
from policy import request_body, decide

MODEL = os.environ["BYTEPLUS_PUBLICATION_ENDPOINT_ID"].strip()
KEY = os.environ["MODELARK_API_KEY"].strip()
URL = "https://ark.ap-southeast.bytepluses.com/api/v3/chat/completions"
LOG = logging.getLogger("uvicorn.error")


@asynccontextmanager
async def lifespan(app):
    if not MODEL or not KEY or not os.environ.get("MODERATION_INTERNAL_TOKEN", "").strip():
        raise RuntimeError("missing profile classifier configuration")
    async with httpx.AsyncClient(timeout=6, follow_redirects=False, trust_env=False) as client:
        app.state.client = client
        app.state.capacity = asyncio.Semaphore(2)
        yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/ready")
def ready():
    return {"ready": True}


@app.post("/api/v2/moderate_image", dependencies=[Depends(require_internal_token)],
          response_model=ImageModerationV2Response)
async def moderate(req: ImageModerationV2Request):
    if req.purpose != "profile" or req.media_type != "image/webp":
        raise HTTPException(422, "Expected a normalized profile photo")
    try:
        decode_and_validate_image(req.image_base64, req.media_type)
    except InvalidModerationImage:
        raise HTTPException(422, "Invalid profile image") from None
    if app.state.capacity.locked():
        raise HTTPException(503, "Busy")
    started = time.monotonic()
    status = 0
    async with app.state.capacity:
        try:
            body = request_body(MODEL, "data:image/webp;base64," + req.image_base64,
                                REAB_IMAGE_POLICY_INSTRUCTIONS, REAB_POLICY_SCORE_KEYS)
            response = await asyncio.wait_for(app.state.client.post(
                URL, headers={"Authorization": "Bearer " + KEY}, json=body), timeout=6)
            status = response.status_code
            try:
                payload = response.json()
            except ValueError:
                payload = {}
            decision = decide(status, payload, REAB_POLICY_SCORE_KEYS)
        except (ValueError, KeyError, AttributeError, TypeError, httpx.HTTPError, asyncio.TimeoutError) as exc:
            LOG.warning("profile provider unavailable status=%s type=%s", status, type(exc).__name__)
            raise HTTPException(503, "No provider decision") from None
    ms = round((time.monotonic() - started) * 1000)
    LOG.info("profile provider=byteplus status=%d decision=%s ms=%d", status, decision, ms)
    return ImageModerationV2Response(success=True, decision=decision, service_tier="byteplus",
        safety_duration_ms=ms, policy_duration_ms=ms, total_duration_ms=ms)
