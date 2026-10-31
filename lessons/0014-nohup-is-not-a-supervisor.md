**`nohup make worker &` is not a supervisor — the host rebooted on 2026-10-14, Docker brought the database back, nothing brought the worker back, and the platform sat idle for 17 days.**

- Context: the owner started the worker with nohup on 2026-10-12. After a reboot the
  `db` container returned (compose `restart: unless-stopped`); the worker process had
  no owner and simply did not exist any more. Cost and activity dashboards looked
  "quiet" rather than "broken"; the gap was noticed only on 2026-10-31.
- Lesson: a long-running process needs something that owns its lifecycle and restarts
  it: Docker, systemd, or at minimum a cron watchdog. On this host systemd user
  services are unavailable, so Docker Compose is the owner. "Quiet" must be
  distinguishable from "dead": a heartbeat with an age check is the cheapest tell.
- Apply: `make worker-up` (compose service with healthcheck, heartbeat file every
  60 s, wait-for-DB on start, json-file log rotation, `restart: unless-stopped`);
  `make worker-status` must show a FRESH heartbeat — anything else is an outage. The
  cron watchdog (`make worker-watchdog-install`) is the fallback for the host venv.
  New long-running pieces (the TimesFM sidecar, a future chat agent) follow the same
  pattern: compose service, healthcheck, heartbeat.
