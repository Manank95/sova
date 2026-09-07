**Vendor credential shapes differ — accept the owner's paste, don't make them conform: Public.com issues one secret (no key/secret pair); EDGAR needs no key at all, only a `"<app> <email>"` User-Agent; Alpaca URLs must be host-only (adapters add `/v2`).**

- Context: `.env` handoff after Phase 1 — Public secret landed in the "key"
  slot, `/v2` was appended to the Alpaca URL, and an "EDGAR key" was awaited.
- Lesson: `.env.example` is the API contract for a human; every slot must say
  exactly what the vendor hands out and what shape it has.
- Apply: Settings exposes `public_secret` (any of three env names), strips a
  pasted `/v2` from Alpaca URLs, and `.env.example` documents EDGAR as
  User-Agent-only. When adding a vendor, write the `.env.example` line from
  the vendor's own credentials page, not from memory.
