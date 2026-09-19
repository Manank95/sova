**`AWS_PROFILE` / `AWS_*` in `.env` never reached boto3 — pydantic-settings only reads `SOVA_*` keys, so Bedrock silently used stale `~/.aws/credentials [default]` and failed with `ExpiredTokenException`.**

- Context: `make check-llm` kept failing after the owner set `AWS_PROFILE` in
  `.env`. The error blamed an expired SSO token, but the real cause was that
  the profile was never selected: boto3 saw no `AWS_PROFILE` in `os.environ`
  and fell back to the default credential file entry.
- Lesson: an `env_file` loader with a prefix filter drops every non-prefixed
  key. Anything a third-party SDK reads from the process environment must be
  exported explicitly. Misleading symptom: auth errors that look like the
  credential is bad when the credential was never chosen.
- Apply: `config._export_aws_env()` copies non-blank `AWS_*` keys from the
  repo-root `.env` (then CWD `.env`) into `os.environ` with `setdefault`, so a
  shell export always wins. Covered by `tests/test_config.py`. Diagnose with
  `aws sts get-caller-identity --profile <p>` vs. the region/account that
  `sova check-llm` prints.
