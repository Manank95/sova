"""TimesFM 2.5 forecast sidecar: FastAPI in front of google/timesfm-2.5-200m-pytorch, CPU.

Runs only inside the `ml` compose service (docker/ml.Dockerfile), published to the host as
127.0.0.1:8100. Keyless and loopback-only by design: the only client is Sova's
`providers/forecast/timesfm_http.py` on the same machine.

  GET  /health    200 {"status": "ok", "model": "google/timesfm-2.5-200m-pytorch@<sha>", ...}
                  503 {"status": "loading"} while the weights download/load (first start:
                  ~925 MB into the HF_HOME volume); 503 {"status": "error", ...} if that failed.
  POST /forecast  {"series": [{"id", "values": [...], "freq": "D"}], "horizon": int,
                   "quantiles": [0.1, ..., 0.9]}
               -> {"model", "horizon", "quantiles", "series": [{"id", "point" (= median path),
                   "mean", "point_head", "quantiles": {"0.1": [...], ...}}], "timing_ms"}

Model notes: TimesFM 2.5 returns ten channels per step - the mean, then the 0.1..0.9
deciles - so only those levels can be requested. `torch_compile=False` on CPU (compile
gives nothing here and costs minutes at start). The context is the last `TIMESFM_MAX_CONTEXT`
(1024) points of each series; horizons up to `TIMESFM_MAX_HORIZON` (128) are decoded in one
output patch. One model instance, loaded once by a background thread; inference is
serialised behind a lock (torch is not re-entrant per model); every call logs sizes and
timings. No timesfm 3.x: its weights are non-commercial (docs/research/
deferred-for-host-limitations.md).
"""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from contextlib import asynccontextmanager
from importlib.metadata import PackageNotFoundError, version as pkg_version
from pathlib import Path
from typing import Any

import numpy as np
from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("timesfm.sidecar")

REPO_ID = os.environ.get("TIMESFM_REPO_ID", "google/timesfm-2.5-200m-pytorch")
MAX_CONTEXT = int(os.environ.get("TIMESFM_MAX_CONTEXT", "1024"))
MAX_HORIZON = int(os.environ.get("TIMESFM_MAX_HORIZON", "128"))
BATCH = int(os.environ.get("TIMESFM_BATCH", "8"))
THREADS = int(os.environ.get("TORCH_NUM_THREADS", "4"))
MAX_SERIES = 256
MAX_POINTS = 8192
MODEL_LEVELS: tuple[float, ...] = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)


def _pkg(name: str) -> str:
    try:
        return pkg_version(name)
    except PackageNotFoundError:
        return "?"


class _State:
    model: Any = None
    version: str | None = None
    loading: bool = True
    error: str | None = None
    load_seconds: float | None = None
    download_seconds: float | None = None
    forecasts: int = 0
    started: float = time.time()
    lock = threading.Lock()


STATE = _State()


def _load_model() -> None:
    """Download (first run) + load + compile + warm up; runs in a daemon thread so /health can
    say "loading" instead of refusing connections."""
    t0 = time.perf_counter()
    try:
        import torch

        torch.set_num_threads(THREADS)
        import timesfm
        from huggingface_hub import snapshot_download

        t_dl = time.perf_counter()
        path = snapshot_download(REPO_ID, allow_patterns=["config.json", "model.safetensors"])
        STATE.download_seconds = round(time.perf_counter() - t_dl, 1)
        sha = Path(path).name[:12]
        log.info("weights at %s (download/verify %.1fs)", path, STATE.download_seconds)
        try:
            model = timesfm.TimesFM_2p5_200M_torch.from_pretrained(path, torch_compile=False)
        except Exception as exc:  # fall back to the hub id (same cache dir)
            log.warning("local-dir load failed (%s: %s); loading via repo id", type(exc).__name__, exc)
            model = timesfm.TimesFM_2p5_200M_torch.from_pretrained(REPO_ID, torch_compile=False)
        model.compile(
            timesfm.ForecastConfig(
                max_context=MAX_CONTEXT,
                max_horizon=MAX_HORIZON,
                normalize_inputs=True,
                use_continuous_quantile_head=True,
                force_flip_invariance=True,
                infer_is_positive=True,
                fix_quantile_crossing=True,
                per_core_batch_size=BATCH,
            )
        )
        t_w = time.perf_counter()
        with STATE.lock:
            model.forecast(horizon=4, inputs=[np.linspace(100.0, 110.0, 256, dtype=np.float32)])
        warm = time.perf_counter() - t_w
        STATE.model = model
        STATE.version = f"{REPO_ID}@{sha}"
        STATE.load_seconds = round(time.perf_counter() - t0, 1)
        log.info(
            "model ready: %s (timesfm %s, torch %s, %d threads, batch %d) load %.1fs warm-up %.1fs",
            STATE.version, _pkg("timesfm"), torch.__version__, THREADS, BATCH, STATE.load_seconds, warm,
        )
    except Exception as exc:
        STATE.error = f"{type(exc).__name__}: {exc}"[:500]
        log.exception("model load failed")
    finally:
        STATE.loading = False


@asynccontextmanager
async def lifespan(app: FastAPI):
    threading.Thread(target=_load_model, name="timesfm-loader", daemon=True).start()
    yield


app = FastAPI(title="Sova TimesFM sidecar", version="1", lifespan=lifespan)


# ------------------------------------------------------------------- schemas
class SeriesIn(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    values: list[float] = Field(min_length=2, max_length=MAX_POINTS)
    freq: str = "D"  # accepted for forward compatibility; TimesFM 2.5 has no frequency input

    @field_validator("values")
    @classmethod
    def _finite(cls, values: list[float]) -> list[float]:
        if any(not math.isfinite(v) for v in values):
            raise ValueError("values must be finite numbers")
        return values


class ForecastIn(BaseModel):
    series: list[SeriesIn] = Field(min_length=1, max_length=MAX_SERIES)
    horizon: int = Field(ge=1, le=MAX_HORIZON)
    quantiles: list[float] = Field(default_factory=lambda: list(MODEL_LEVELS))

    @field_validator("quantiles")
    @classmethod
    def _supported(cls, levels: list[float]) -> list[float]:
        out = sorted({round(float(q), 2) for q in levels})
        bad = [q for q in out if q not in MODEL_LEVELS]
        if bad:
            raise ValueError(f"unsupported quantile levels {bad}; TimesFM 2.5 provides {list(MODEL_LEVELS)}")
        return out or list(MODEL_LEVELS)


# ----------------------------------------------------------------- endpoints
def _status_body() -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": STATE.version,
        "repo_id": REPO_ID,
        "timesfm": _pkg("timesfm"),
        "torch": _pkg("torch"),
        "threads": THREADS,
        "batch": BATCH,
        "max_context": MAX_CONTEXT,
        "max_horizon": MAX_HORIZON,
        "quantiles": list(MODEL_LEVELS),
        "load_seconds": STATE.load_seconds,
        "download_seconds": STATE.download_seconds,
        "forecasts_served": STATE.forecasts,
        "uptime_seconds": round(time.time() - STATE.started, 1),
    }
    if STATE.loading:
        body["status"] = "loading"
    elif STATE.error:
        body["status"], body["error"] = "error", STATE.error
    else:
        body["status"] = "ok"
    return body


@app.get("/health")
def health():
    body = _status_body()
    if body["status"] != "ok":
        return JSONResponse(status_code=503, content=body)
    return body


@app.post("/forecast")
def forecast(req: ForecastIn):
    if STATE.model is None:
        raise HTTPException(status_code=503, detail=_status_body())
    t0 = time.perf_counter()
    inputs = [np.asarray(s.values[-MAX_CONTEXT:], dtype=np.float32) for s in req.series]
    with STATE.lock:
        t1 = time.perf_counter()
        # forecast() pads the list it receives in place: hand it a copy
        point_head, quant = STATE.model.forecast(horizon=req.horizon, inputs=list(inputs))
        infer_ms = int((time.perf_counter() - t1) * 1000)
    quant = np.asarray(quant, dtype=np.float64)  # (n, horizon, 1 + 9): mean, q0.1 .. q0.9
    point_head = np.asarray(point_head, dtype=np.float64)
    if quant.ndim != 3 or quant.shape[0] < len(inputs) or quant.shape[2] != 1 + len(MODEL_LEVELS):
        raise HTTPException(status_code=500, detail=f"unexpected model output shape {quant.shape}")
    if not np.isfinite(quant[: len(inputs), : req.horizon]).all():
        raise HTTPException(status_code=500, detail="model returned non-finite values")
    out = []
    for i, s in enumerate(req.series):
        q = quant[i, : req.horizon]
        out.append(
            {
                "id": s.id,
                "context_used": int(len(inputs[i])),
                "point": q[:, 1 + MODEL_LEVELS.index(0.5)].tolist(),  # median path
                "mean": q[:, 0].tolist(),
                "point_head": point_head[i, : req.horizon].tolist(),
                "quantiles": {
                    f"{lvl:g}": q[:, 1 + MODEL_LEVELS.index(lvl)].tolist() for lvl in req.quantiles
                },
            }
        )
    STATE.forecasts += 1
    total_ms = int((time.perf_counter() - t0) * 1000)
    log.info(
        "forecast: %d series, horizon %d, context %s -> inference %d ms, total %d ms",
        len(req.series), req.horizon, sorted({len(x) for x in inputs}), infer_ms, total_ms,
    )
    return {
        "model": STATE.version,
        "timesfm": _pkg("timesfm"),
        "horizon": req.horizon,
        "quantiles": req.quantiles,
        "series": out,
        "timing_ms": {"inference": infer_ms, "total": total_ms},
    }
