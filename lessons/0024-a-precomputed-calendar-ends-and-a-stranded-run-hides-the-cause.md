# 0024 — A precomputed calendar ends, and a stranded run hides the cause

**What happened (2026-12-03 to 12-05).** `forecast.daily` failed two nights running with
`DateOutOfBounds: ... cannot be later than the last session of calendar 'XBOM' (2026-12-31)`.
The India calendar in `exchange-calendars` (4.13.2 and 4.13.4 alike) is a precomputed list of
sessions that stops at the end of 2026; `horizon_end_after` asked for a window reaching into
January. The exception left the child run `forecast.persistence` in `running`, so the worker's
heartbeat reported UNHEALTHY for 33 hours with a message about a long-running job, not about a
calendar. Nobody was looking: the session that would have checked ended on 2026-11-23.
Left alone, every India calendar call (fills at the open, session windows, horizons) would
have started raising on 2027-01-01.

**Rules.**
1. A data source with a fixed end date needs a behaviour past that date, decided in advance.
   `sova/knowledge/calendar.py` now treats every weekday past the coverage as a session at the
   exchange's usual hours; `sova doctor` warns 45 days before the end and after it. Holidays
   past the coverage are unknown until the library is upgraded — a holiday then shows up as a
   flat zero-volume bar, which the fill code already skips.
2. An exception between `start_run` and `finish_run` must not leave the run open. Catch per
   item where the neighbours already do; a run stuck in `running` turns a clear error into a
   vague health alarm.
3. Read the FAILED job's error first, then the heartbeat: the heartbeat names the symptom.
4. Check `sova doctor` at the start of every session, before anything else. An unhealthy
   worker outranks whatever the session was opened for.
