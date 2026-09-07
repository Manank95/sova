**A valid Tiingo token still gets HTTP 403 from the News API — Tiingo gates news behind a per-account approval; request it in the dashboard and treat 403 as "not entitled", not "broken".**

- Context: `check-sources` with real keys: Tiingo prices OK, Tiingo news 403.
- Lesson: entitlement ≠ authentication. Several vendors (Tiingo news, Alpaca
  SIP feed, Massive paid endpoints) return 403 for un-entitled endpoints.
- Apply: adapters map 403 to a SKIP-style check result with the entitlement
  hint, so the owner sees "request access" instead of a scary FAIL.
