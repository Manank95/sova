# TimesFM 3.0 forecast sidecar (compose profile `ml`; docs/research/deferred-for-host-limitations.md,
# docs/research/forecast-timesfm-2026-10.md "2026-11-02: TimesFM 3.0").
#
# LICENCE CONDITION (owner decision 2026-11-02 - read before changing anything here).
# The 3.0 weights (google/timesfm-3.0-pytorch) are under the "TimesFM Non-Commercial License
# v1.0": made "freely available for your non-commercial and non-production use"; a
# "Non-Commercial Purpose" is "testing, evaluation, or research not tied to commercial gain,
# production deployment, or revenue generation". Sova is a one-person, PAPER-ONLY, non-commercial
# research project with no end users and no revenue, which is exactly that purpose. The licence
# also restricts the model's OUTPUTS (forecasts) to non-commercial use.
#   IF SOVA EVER GOES COMMERCIAL OR HOSTED (paid users, client deliverables, live/production
#   trading) THIS IMAGE MUST SWITCH FIRST: either to Google Cloud's managed TimesFM (BigQuery ML /
#   Vertex, under the Google Cloud ToS) or back to the Apache-2.0 TimesFM 2.5 weights
#   (`timesfm[torch]==2.0.2`, `google/timesfm-2.5-200m-pytorch`; git history of this file and
#   docker/ml/app.py, local image tag `fin-claude-ml:timesfm-2.5`).
# The `timesfm` PyPI package (code) is Apache-2.0; only the 3.0 weights carry the restriction.
#
# Why a container: the dev host is Amazon Linux 2 (glibc 2.26) and current torch wheels are
# manylinux_2_28, so inference runs here and the host only talks HTTP (127.0.0.1:8100).
# - CPU only: this host has no GPU. torch comes from the PyTorch CPU index (the PyPI wheel drags
#   ~2.5 GB of CUDA libraries); app.py forces device="cpu".
# - timesfm is pinned to 3.0.2 (pure-python wheel; needs python >= 3.10, torch >= 2.0, so
#   python:3.12-slim still suffices). The 3.0 API lives in the `timesfm3.torch` package.
# - the weights (model.safetensors, ~1.32 GB, 0.3B params in F32) are NOT baked into the image;
#   they download into the `timesfm_weights` volume (HF_HOME) on first start and are loaded once
#   per process. The volume keeps the 2.5 snapshot (925 MB) too until someone prunes it.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/weights \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TOKENIZERS_PARALLELISM=false \
    TIMESFM_REPO_ID=google/timesfm-3.0-pytorch \
    TORCH_NUM_THREADS=4

# torch first (CPU index), then timesfm with its already-satisfied torch requirement so pip
# never resolves the CUDA build from PyPI.
RUN pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.14.1" \
 && pip install "timesfm[torch]==3.0.2" "fastapi>=0.115,<1" "uvicorn>=0.30,<1" \
 && find /usr/local/lib/python3.12/site-packages -name "*.pyc" -path "*/__pycache__/*" -delete \
 && mkdir -p /weights

WORKDIR /app
COPY ml/app.py /app/app.py

EXPOSE 8000
# In-container bind only: compose publishes it as 127.0.0.1:8100 (never a bare host port).
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--log-level", "info"]
