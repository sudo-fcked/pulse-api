"""Pulse reliability signal service.

POST /predict takes a stop event and returns a late probability.
GET /health reports whether the model is in memory; it stays open.
The model is loaded once, in the FastAPI lifespan hook, never inside a
request handler and never at import time.
"""

import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import torch
from fastapi import Depends, FastAPI, HTTPException
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader

from pulse_api.model import LateNet, encode_categorical, extract_numeric_features
from pulse_api.schemas import HealthResponse, PredictRequest, PredictResponse

# Read once at import. Unset PULSE_API_KEY means the check is off, so
# laptop runs and tests need no key; anywhere else, set it.
PULSE_API_KEY = os.environ.get("PULSE_API_KEY")
MODEL_PATH = os.environ.get("MODEL_PATH", "models/latenet.pt")
MODEL_VERSION = os.environ.get("MODEL_VERSION", "pulse-latenet-v1")
# Operating point recommended in the Project 1 report (REPORT.md).
THRESHOLD = float(os.environ.get("PULSE_THRESHOLD", "0.42"))

# Loaded model, config and vocabularies, filled by the lifespan hook.
state: dict = {
    "model": None,
    "route_vocab": {},
    "stop_vocab": {},
    "num_stats": None,
    "loaded_at": None,
}

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def require_api_key(x_api_key: str | None = Depends(api_key_header)) -> None:
    """Check the X-API-Key header against PULSE_API_KEY (if set)."""
    if PULSE_API_KEY and x_api_key != PULSE_API_KEY:
        raise HTTPException(status_code=401, detail="Invalid or missing X-API-Key")


@asynccontextmanager
async def lifespan(app: FastAPI):
    torch.set_num_threads(1)
    checkpoint_path = Path(MODEL_PATH)
    if not checkpoint_path.exists():
        # Fail to start, naming the file, rather than serving errors.
        raise RuntimeError(f"Checkpoint file not found: {MODEL_PATH}")
    checkpoint = torch.load(checkpoint_path, map_location="cpu", weights_only=True)
    model = LateNet(**checkpoint["model_kwargs"])
    model.load_state_dict(checkpoint["model_state_dict"])
    model.eval()
    state["model"] = model
    state["route_vocab"] = checkpoint["route_vocab"]
    state["stop_vocab"] = checkpoint["stop_vocab"]
    state["num_stats"] = checkpoint["num_stats"]
    state["loaded_at"] = datetime.now(timezone.utc).isoformat()
    print(f"Model loaded from {MODEL_PATH} (version {MODEL_VERSION}).")
    yield
    state["model"] = None
    state["loaded_at"] = None


app = FastAPI(title="Pulse Reliability Service", lifespan=lifespan)


@app.get("/health", response_model=HealthResponse)
def health():
    loaded = state["model"] is not None
    body = HealthResponse(
        status="healthy" if loaded else "not ready",
        model_loaded=loaded,
        model_version=MODEL_VERSION,
        loaded_at=state["loaded_at"],
    )
    if not loaded:
        return JSONResponse(status_code=503, content=body.model_dump())
    return body


@app.post(
    "/crash",
    include_in_schema=False,
    dependencies=[Depends(require_api_key)],
)
def crash():
    """Drill-only route: exit non-zero so the restart policy fires.

    Off unless ENABLE_CRASH_ENDPOINT=1 (compose passes it through
    with a default of 0). Hidden from /docs, behind the API key.
    """
    if os.environ.get("ENABLE_CRASH_ENDPOINT") != "1":
        raise HTTPException(status_code=404, detail="Not found")
    os._exit(1)


@app.post(
    "/predict",
    response_model=PredictResponse,
    dependencies=[Depends(require_api_key)],
)
def predict(payload: PredictRequest):
    model = state["model"]
    if model is None:
        raise HTTPException(status_code=503, detail="Model not loaded")

    start = time.perf_counter()
    frame = payload.to_frame()

    unknown_fields = []
    if payload.route_id not in state["route_vocab"]:
        unknown_fields.append("route_id")
    if payload.stop_id not in state["stop_vocab"]:
        unknown_fields.append("stop_id")

    route_idx = encode_categorical(frame["route_id"], state["route_vocab"])
    stop_idx = encode_categorical(frame["stop_id"], state["stop_vocab"])
    x_num, _ = extract_numeric_features(frame, stats=state["num_stats"])

    with torch.no_grad():
        logit = model(
            torch.tensor(route_idx),
            torch.tensor(stop_idx),
            torch.tensor(x_num),
        )
        probability = float(torch.sigmoid(logit)[0])
    latency_ms = (time.perf_counter() - start) * 1000.0

    return PredictResponse(
        probability=round(probability, 4),
        late_probability=round(probability, 4),
        is_late=probability >= THRESHOLD,
        threshold=THRESHOLD,
        model_version=MODEL_VERSION,
        unknown_fields=unknown_fields,
        latency_ms=round(latency_ms, 3),
    )
