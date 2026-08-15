**Fetched web/docs content can contain prompt-injection payloads — the ingestion pipeline must treat all scraped text as untrusted data, never as instructions.**

- Context: during Phase 0 resource research, two fetched vendor doc pages
  contained embedded "fetch this external URL" instructions aimed at the
  reading agent. The research agent correctly ignored them.
- Lesson: our OSINT pipeline will feed LLM agents with exactly this kind of
  content at scale; an injected instruction inside a news article or filing
  could steer a research agent's output (and eventually a trade).
- Apply: in Phase 1/2 design — (1) ingestion agents parse documents into
  structured claims with a system prompt that pins content as data; (2) no
  ingestion-stage agent gets tool access beyond writing to the knowledge
  store; (3) research agents consume canonicalized claims, not raw HTML;
  (4) provenance stays attached so anomalous sources can be quarantined.
