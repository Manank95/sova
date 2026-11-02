**Budget a structured reply in the prompt AND cap it in code — and verify what the model actually sees: a 12,000-char skill cap silently dropped the one length rule we had.**

- Lesson: an LLM's output length is a cost and a latency you must set, not inherit. A prompt
  budget alone is soft; a `max_tokens` cap alone truncates JSON. Use both, and make truncation a
  clean, named failure (`llm_error: ... truncated at the output-token limit (max_tokens=N)`),
  never a retry loop or a half-parsed verdict. And before tuning a prompt, check the bytes the
  model receives (`agent_runs.input` has the dossier but not the system blocks; `load_skills`
  truncation is invisible in the DB).
