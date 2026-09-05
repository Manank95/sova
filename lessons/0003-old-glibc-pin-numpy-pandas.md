**This dev host (glibc 2.26) has no manylinux_2_28 wheels — pin numpy<2.3 and pandas<2.4 locally; Docker images are unaffected.**

- Context: adding yfinance pulled numpy 2.5, which ships only manylinux_2_28
  wheels; uv fell back to building from source and failed on GCC 7.
- Lesson: same root cause as lessons/0001 (old Amazon Linux 2 userland). Any
  compiled dependency may hit it. `[tool.uv] constraint-dependencies` in
  backend/pyproject.toml pins the affected packages.
- Apply: if `uv sync` starts compiling something, check whether the package
  dropped manylinux2014 wheels before debugging the compiler. The compose
  images (python:3.12-slim, modern glibc) don't need the pins but honour them.
