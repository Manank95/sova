**The Ollama native binary fails on hosts with old glibc (Amazon Linux 2) — run it via Docker instead.**

- Context: Phase 0 environment setup; `ollama --version` failed with
  `GLIBC_2.27 not found`.
- Lesson: this dev host cannot run Ollama natively; the official
  `ollama/ollama` Docker image carries its own libc and works fine.
- Apply: use `make ollama-up` (compose `llm` profile) and point
  `FINCLAUDE_OLLAMA_HOST` at `http://localhost:11434`. The same applies to any
  prebuilt binary that fails with GLIBC errors here — reach for the container.
