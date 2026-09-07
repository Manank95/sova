**Run `ruff format` before writing string-replacement patch scripts — a formatter pass between authoring and patching silently changes the exact text, and every exact-match replacement fails.**

- Context: Phase 1 hardening — a patch script asserted on strings that ruff
  had re-wrapped; two rounds of "why didn't the fix apply".
- Lesson: exact-match patching is brittle against formatters. Either grep the
  live text first, patch at the token level, or rewrite the whole function.
- Apply: `uv run ruff format` is part of the pre-commit routine; patch scripts
  must check each replacement's match count and fail loudly, never `assert`
  midway and leave half the edits unapplied.
