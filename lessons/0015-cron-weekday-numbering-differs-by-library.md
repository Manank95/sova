**Every "Mon–Fri" job fired Tue–Sat for three weeks: crontab numbers weekdays 0=Sunday, APScheduler's `CronTrigger.from_crontab` numbers them 0=Monday, and nothing had ever asserted a next-fire time against a calendar.**

- Context: the worker's cron strings (`15 10 * * 1-5`, `0 3 * * 0`) were written in standard
  crontab convention and passed straight to `CronTrigger.from_crontab`. The verifier noticed
  a Mon–Fri job running on a Saturday and a "Sunday" one scheduled for Monday; the
  database confirmed zero Monday runs for any weekday-only job since the worker first started.
- Lesson: a schedule string is only as correct as the parser's convention. Two widely used
  tools disagree on the most basic field, and the error is invisible in unit tests that
  compare strings or count registrations. The only test that catches it computes the next
  fire time from a known date and checks the weekday.
- Apply: `LocalScheduler.add_cron_job` translates the day-of-week field from crontab
  numbering (0/7 = Sunday) to APScheduler's before building the trigger; named days pass
  through. Tests assert "`15 10 * * 1-5` after Saturday 2026-10-31 → Monday 2026-11-02" and
  "no weekday-only job has a Saturday next fire". Any new scheduler backend (EventBridge
  later) gets the same next-fire tests before its first deploy.
