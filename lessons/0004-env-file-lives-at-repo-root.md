**Settings must load `.env` from the repo root, not the current directory — commands run from `backend/` and silently saw no keys.**

- Context: the owner filled `.env` at the repo root (where `.env.example` is)
  and `sova check-sources` reported every keyed source as unconfigured.
- Lesson: pydantic-settings resolves `env_file=".env"` relative to CWD. Any
  CLI that is normally run from a subdirectory needs an absolute anchor.
- Apply: `Settings.model_config.env_file = (REPO_ROOT/".env", ".env")` —
  repo-root first, CWD override second. `make check-sources` etc. wrap the
  `cd backend && uv run sova ...` so the owner never has to think about it.
