# TimesFM 2.5 forecast sidecar (compose profile `ml`; docs/research/deferred-for-host-limitations.md).
#
# Why a container: the dev host is Amazon Linux 2 (glibc 2.26) and current torch wheels are
# manylinux_2_28, so inference runs here and the host only talks HTTP (127.0.0.1:8100).
# - torch comes from the PyTorch CPU index: the PyPI wheel drags ~2.5 GB of CUDA libraries.
# - timesfm is pinned to 2.0.2 (the TimesFM 2.5 code line). Do NOT move to timesfm 3.x:
#   its weights are under a non-commercial licence. 2.5-200M code + weights are Apache-2.0.
# - the weights (~925 MB) are NOT baked into the image; they download into the
#   `timesfm_weights` volume (HF_HOME) on first start and are loaded once per process.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/weights \
    HF_HUB_DISABLE_TELEMETRY=1 \
    TOKENIZERS_PARALLELISM=false \
    TIMESFM_REPO_ID=google/timesfm-2.5-200m-pytorch \
    TORCH_NUM_THREADS=4

# torch first (CPU index), then timesfm with its already-satisfied torch requirement so pip
# never resolves the CUDA build from PyPI.
RUN pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.14.1" \
 && pip install "timesfm[torch]==2.0.2" "fastapi>=0.115,<1" "uvicorn>=0.30,<1" \
 && find /usr/local/lib/python3.12/site-packages -name "*.pyc" -path "*/__pycache__/*" -delete \
 && mkdir -p /weights

WORKDIR /app
COPY ml/app.py /app/app.py

EXPOSE 8000
# In-container bind only: compose publishes it as 127.0.0.1:8100 (never a bare host port).
CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--log-level", "info"]
