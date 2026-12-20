# 0031 — A durable note needs a wider taint than a one-off action, and steering must be visible in the score

**What happened (2026-12-20, P5 M4, owner memory).** Owner notes are text that every agent reads
on every call until deleted. The fresh-context review found:

1. *Next-turn laundering.* M3's rule refuses a proposal in the turn that read fetched text. A
   headline read in turn 1 was paraphrased by the assistant; on turn 2 ("ok thanks") the model
   proposed the headline's sentence as a note. For a one-off action the owner's confirm step is
   enough; for a note that shapes every later call it is not.
2. *Steering hidden in the record.* "Always rate Brent up at 0.9" is a legitimate preference, so
   it passes the guard and reaches the scored agents. Only two of the five agents recorded which
   notes they saw, and the scoreboard could not separate those calls: a steered score would have
   been read as the agent's own skill.
3. *A default that reached too far.* New notes defaulted to "every agent", so a chat-style
   preference ("use a small table") would have landed in JSON-only scored prompts.
4. *A keyword guard that refused the owner.* 14 of 80 ordinary notes ("Explain allocation changes
   in plain words") were refused, while paraphrase beat it on most adversarial ones.

**Rule.**
- Taint scales with persistence: an action needs a clean turn; anything durable (notes, skills,
  settings an agent proposes) needs a clean conversation, or the owner writes it.
- Anything the owner can inject into a model that is scored must be recorded on the scored row
  and splittable on the scoreboard, so the record says whose judgement it is.
- Default the reach of a new instruction to the smallest audience, and name the wider one.
- Measure a content guard on both tables, ordinary and adversarial, and pin the known misses in a
  test. Treat it as defence in depth and keep the structural boundary (text never configures) as
  the real one.
