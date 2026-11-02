"""TimesFM 3.0 forecast sidecar: FastAPI in front of google/timesfm-3.0-pytorch, CPU.

Runs only inside the `ml` compose service (docker/ml.Dockerfile), published to the host as
127.0.0.1:8100. Keyless and loopback-only by design: the only client is Sova's
`providers/forecast/timesfm_http.py` on the same machine.

LICENCE: the 3.0 weights are under the TimesFM Non-Commercial License v1.0 (non-commercial,
non-production use only; see the Dockerfile header). Sova is one person's paper-only research;
if it ever goes commercial or hosted this sidecar must move to Google Cloud's managed TimesFM
or back to the Apache-2.0 2.5 weights. /health reports `license` so nobody forgets.

  GET  /health    200 {"status": "ok", "model": "google/timesfm-3.0-pytorch@<sha>", "license",
                  "timesfm", "torch", "device", ...}
                  503 {"status": "loading"} while the weights download/load (first start:
                  ~1.32 GB into the HF_HOME volume); 503 {"status": "error", ...} if that failed.
  POST /forecast  {"series": [{"id", "values": [...], "freq": "D"}], "horizon": int,
                   "quantiles": [0.1, ..., 0.9]}
               -> {"model", "timesfm", "horizon", "quantiles", "series": [{"id", "context_used",
                   "point" (= median path), "mean" (null: 3.0 has no mean head), "point_head",
                   "quantiles": {"0.1": [...], ...}}], "timing_ms"}
  The wire shape is unchanged from the 2.5 sidecar so the backend needs no change; the only
  value-level difference is `mean`, which 2.5 produced and 3.0 cannot (-> null).

Model notes (timesfm 3.0.2, `timesfm3.torch`): `predict_batch(..., return_quantiles=True)`
yields one `ForecastOutput` per series whose `.quantiles` is (horizon, 9) for the deciles
0.1..0.9 (median at index 4) - only those levels can be requested. No frequency input. The
model's own hard cap is 15 360 context points (`timesfm3.torch._MAX_CONTEXT_LENGTH`); this
sidecar truncates each series tail-first to the last `TIMESFM_MAX_CONTEXT` (default 1024, the
same window the 2.5 sidecar used, so the two model generations see identical inputs) and
reports `context_used`. Horizons are decoded in 64-step output patches; `TIMESFM_MAX_HORIZON`
(128) = two patches. Inference options mirror the 2.5 ForecastConfig flags we ran with:
`use_symmetric_averaging` (<- force_flip_invariance), `make_positive` (<- infer_is_positive),
`sort_quantiles` (<- fix_quantile_crossing); `use_znorm` stays off because 3.0 normalises
internally (CPM iterative RevIN). Deterministic: eval mode, dropout off, inference_mode, fixed
seed, fixed thread count. One model instance loaded once by a background thread; inference is
serialised behind a lock (torch is not re-entrant per model); every call logs sizes and timings.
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


def _env_flag(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


REPO_ID = os.environ.get("TIMESFM_REPO_ID", "google/timesfm-3.0-pytorch")
LICENSE = "non-commercial (TimesFM 3.0)"
LICENSE_URL = "https://huggingface.co/google/timesfm-3.0-pytorch/blob/main/LICENSE"
DEVICE = "cpu"  # the host has no GPU; never let timesfm3 auto-pick cuda
MODEL_MAX_CONTEXT = 15360  # timesfm3.torch._MAX_CONTEXT_LENGTH; the model truncates beyond it
MAX_CONTEXT = min(int(os.environ.get("TIMESFM_MAX_CONTEXT", "1024")), MODEL_MAX_CONTEXT)
MAX_HORIZON = int(os.environ.get("TIMESFM_MAX_HORIZON", "128"))
BATCH = int(os.environ.get("TIMESFM_BATCH", "8"))
THREADS = int(os.environ.get("TORCH_NUM_THREADS", "4"))
SYMMETRIC_AVERAGING = _env_flag("TIMESFM_SYMMETRIC_AVERAGING", True)
MAKE_POSITIVE = _env_flag("TIMESFM_MAKE_POSITIVE", True)
MAX_SERIES = 256
MAX_POINTS = 8192
MODEL_LEVELS: tuple[float, ...] = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
MEDIAN_INDEX = MODEL_LEVELS.index(0.5)
INFERENCE_OPTIONS: dict[str, Any] = {
    "return_quantiles": True,
    "use_symmetric_averaging": SYMMETRIC_AVERAGING,
    "make_positive": MAKE_POSITIVE,
    "sort_quantiles": True,
    "use_znorm": False,
    "padding_mode": "none",
}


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
    model_config: dict[str, Any] = {}
    forecasts: int = 0
    started: float = time.time()
    lock = threading.Lock()


STATE = _State()


def _predict(model: Any, inputs: list[np.ndarray], horizon: int, ids: list[str]) -> list[Any]:
    """One serialised predict_batch call; returns the ForecastOutput list in input order."""
    return list(
        model.predict_batch(contexts=inputs, horizon=horizon, ts_ids=ids, **INFERENCE_OPTIONS)
    )


def _load_model() -> None:
    """Download (first run) + load + warm up; runs in a daemon thread so /health can say
    "loading" instead of refusing connections."""
    t0 = time.perf_counter()
    try:
        import torch

        torch.set_num_threads(THREADS)
        torch.manual_seed(0)
        from huggingface_hub import snapshot_download
        from timesfm3.torch import ModelConfig, TimesFM3Evaluator

        t_dl = time.perf_counter()
        # LICENSE is fetched alongside the weights so the terms sit next to them in the volume.
        path = snapshot_download(
            REPO_ID, allow_patterns=["config.json", "model.safetensors", "LICENSE"]
        )
        STATE.download_seconds = round(time.perf_counter() - t_dl, 1)
        sha = Path(path).name[:12]
        log.info("weights at %s (download/verify %.1fs)", path, STATE.download_seconds)
        try:
            model = TimesFM3Evaluator(
                ModelConfig(checkpoint_path=path, per_core_batch_size=BATCH, device=DEVICE)
            )
        except Exception as exc:  # fall back to the hub id (same cache dir)
            log.warning("local-dir load failed (%s: %s); loading via repo id", type(exc).__name__, exc)
            model = TimesFM3Evaluator(
                ModelConfig(checkpoint_path=REPO_ID, per_core_batch_size=BATCH, device=DEVICE)
            )
        levels = tuple(round(float(q), 2) for q in model.config.quantiles)
        if levels != MODEL_LEVELS or int(model.config.median_quantile_index) != MEDIAN_INDEX:
            raise RuntimeError(
                f"checkpoint quantiles {levels} (median index {model.config.median_quantile_index}) "
                f"differ from the deciles this sidecar serves {MODEL_LEVELS}"
            )
        STATE.model_config = {
            "input_patch_len": int(model.config.input_patch_length),
            "output_patch_len": int(model.config.output_patch_length),
            "model_max_context": int(model.global_context),
            "device": str(model.device),
        }
        t_w = time.perf_counter()
        with STATE.lock:
            _predict(model, [np.linspace(100.0, 110.0, 256, dtype=np.float32)], 4, ["warmup"])
        warm = time.perf_counter() - t_w
        STATE.model = model
        STATE.version = f"{REPO_ID}@{sha}"
        STATE.load_seconds = round(time.perf_counter() - t0, 1)
        log.info(
            "model ready: %s (timesfm %s, torch %s, %s, %d threads, batch %d, %s) load %.1fs "
            "warm-up %.1fs; licence: %s",
            STATE.version, _pkg("timesfm"), torch.__version__, STATE.model_config["device"],
            THREADS, BATCH, STATE.model_config, STATE.load_seconds, warm, LICENSE,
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


app = FastAPI(title="Sova TimesFM sidecar", version="2", lifespan=lifespan)


# ------------------------------------------------------------------- schemas
class SeriesIn(BaseModel):
    id: str = Field(min_length=1, max_length=80)
    values: list[float] = Field(min_length=2, max_length=MAX_POINTS)
    freq: str = "D"  # accepted for forward compatibility; TimesFM 2.5/3.0 have no frequency input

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
            raise ValueError(f"unsupported quantile levels {bad}; TimesFM 3.0 provides {list(MODEL_LEVELS)}")
        return out or list(MODEL_LEVELS)


# ----------------------------------------------------------------- endpoints
def _status_body() -> dict[str, Any]:
    body: dict[str, Any] = {
        "model": STATE.version,
        "repo_id": REPO_ID,
        "license": LICENSE,
        "license_url": LICENSE_URL,
        "timesfm": _pkg("timesfm"),
        "torch": _pkg("torch"),
        "device": STATE.model_config.get("device", DEVICE),
        "threads": THREADS,
        "batch": BATCH,
        "max_context": MAX_CONTEXT,
        "model_max_context": STATE.model_config.get("model_max_context", MODEL_MAX_CONTEXT),
        "input_patch_len": STATE.model_config.get("input_patch_len"),
        "output_patch_len": STATE.model_config.get("output_patch_len"),
        "max_horizon": MAX_HORIZON,
        "quantiles": list(MODEL_LEVELS),
        "inference": INFERENCE_OPTIONS,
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
    # tail-first truncation: the model sees the most recent MAX_CONTEXT points of each series
    inputs = [np.asarray(s.values[-MAX_CONTEXT:], dtype=np.float32) for s in req.series]
    ids = [s.id for s in req.series]
    with STATE.lock:
        t1 = time.perf_counter()
        try:
            outputs = _predict(STATE.model, inputs, req.horizon, ids)
        except Exception as exc:
            log.exception("inference failed")
            raise HTTPException(status_code=500, detail=f"inference failed: {type(exc).__name__}: {exc}"[:300])
        infer_ms = int((time.perf_counter() - t1) * 1000)
    if len(outputs) != len(inputs):
        raise HTTPException(status_code=500, detail=f"model returned {len(outputs)} outputs for {len(inputs)} series")
    out = []
    for i, s in enumerate(req.series):
        fo = outputs[i]
        q = None if fo.quantiles is None else np.asarray(fo.quantiles, dtype=np.float64)
        if q is None or q.ndim != 2 or q.shape[0] < req.horizon or q.shape[1] != len(MODEL_LEVELS):
            raise HTTPException(
                status_code=500,
                detail=f"unexpected model output shape {None if q is None else q.shape} for {s.id!r}",
            )
        q = q[: req.horizon]
        if not np.isfinite(q).all():
            raise HTTPException(status_code=500, detail=f"model returned non-finite values for {s.id!r}")
        point_head = np.asarray(fo.forecast, dtype=np.float64)[: req.horizon]
        out.append(
            {
                "id": s.id,
                "context_used": int(len(inputs[i])),
                "point": q[:, MEDIAN_INDEX].tolist(),  # median path
                "mean": None,  # TimesFM 3.0 has no mean head (2.5 did); the backend tolerates null
                "point_head": point_head.tolist(),  # 3.0's point forecast = the median quantile
                "quantiles": {f"{lvl:g}": q[:, MODEL_LEVELS.index(lvl)].tolist() for lvl in req.quantiles},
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
