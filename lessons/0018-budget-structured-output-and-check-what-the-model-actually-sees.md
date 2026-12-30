**Budget a structured reply in the prompt AND cap it in code — and verify what the model actually sees: a 12,000-char skill cap silently dropped the one length rule we had.**

- Context: the first full weekly screen of one strategy (2026-11-01, 15 Haiku 4.5 calls) wrote an 874-line / 106 KB
  report: 31,050 output tokens ($0.155 of the $0.279 run), 2,070 tokens per name, reasoning of
  300–470 words, 10–16 evidence items, the same sentence printed once per tag. The role skill's
  only length rule and its
  compact worked example sat past char 11,261 of a 16.6k skill; `load_skills` cuts every skill at
  12,000 chars with a quiet "[truncated for context budget]" marker, so the model never read them.
  The baseline skills (19–24k each) are cut the same way for every agent; seed 08 §8 "Red flags"
  (char 11,356) and §9 "Quality signals" (13,614), both cited by that role skill, are mostly
  cut too. Separately, the role skill + JSON schema (~4.3k tokens, identical for all 15 calls)
  were the LAST system block and therefore never prompt-cached: the "input is the dossier"
  assumption was wrong by 4x.
- Lesson: an LLM's output length is a cost and a latency you must set, not inherit. A prompt
  budget alone is soft; a `max_tokens` cap alone truncates JSON. Use both, and make truncation a
  clean, named failure (`llm_error: ... truncated at the output-token limit (max_tokens=N)`),
  never a retry loop or a half-parsed verdict. And before tuning a prompt, check the bytes the
  model receives (`agent_runs.input` has the dossier but not the system blocks; `load_skills`
  truncation is invisible in the DB).
- Apply: every `call_structured` caller that emits more than a few hundred tokens sets
  `max_tokens` from a config key and states the budget in its skill; the report prints the
  model's compliance ("Output budget" section) so the next run is the check. When a role skill
  exceeds `load_skills`' default cap, load it whole (`role_skill_max_chars`) and cache it
  (`cache_tail=True`). Write reports compact by default and keep the full structured output in
  the DB; re-render on demand instead of printing everything every
  week. Open: `base_skill_max_chars` for that strategy's baseline skills, and
  the same audit for the other agents' skills.
