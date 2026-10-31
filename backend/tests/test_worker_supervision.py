"""Worker supervision: the heartbeat file, the startup wait-for-DB loop, database-outage
handling in `_record_run`, `sova worker status`, and the cron watchdog script. No network;
the only DB test uses the rolled-back `db_session` and scopes every query by a nonce key
(lessons/0008)."""

from __future__ import annotations

import json
import logging
import os
import stat
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

from sova import cli
from sova.execution import manifest
from sova.worker import heartbeat as hb
from sova.worker import jobs
from sova.worker import main as worker_main
from sova.worker import status as ws
from tests.conftest import requires_db

REPO_ROOT = Path(__file__).resolve().parents[2]
WATCHDOG = REPO_ROOT / "scripts" / "worker-watchdog.sh"
NOW = datetime(2026, 10, 31, 10, 0, tzinfo=UTC)


# ------------------------------------------------------------------ heartbeat file
def test_write_and_read_heartbeat_roundtrip(tmp_path):
    path = tmp_path / "nested" / "worker-heartbeat.json"
    started = NOW - timedelta(minutes=22)
    payload = hb.write_heartbeat(
        path,
        now=NOW,
        started_at=started,
        db_status="up",
        next_runs=[("bars.in", NOW + timedelta(minutes=15)), ("paused.job", None)],
        scheduler_running=True,
    )
    assert path.is_file() and not path.with_name(path.name + ".tmp").exists()
    beat = hb.read_heartbeat(path)
    assert beat == payload
    assert beat["ts"] == "2026-10-31T10:00:00+00:00"
    assert beat["uptime_s"] == 22 * 60
    assert beat["pid"] == os.getpid()
    assert beat["next_runs"] == [
        {"job": "bars.in", "at": "2026-10-31T10:15:00+00:00"},
        {"job": "paused.job", "at": None},
    ]
    assert hb.heartbeat_age(beat, NOW) == timedelta(0)
    assert hb.is_fresh(beat, now=NOW + timedelta(seconds=179))
    assert not hb.is_fresh(beat, now=NOW + timedelta(seconds=181))
    assert not hb.is_fresh(beat, now=NOW - timedelta(minutes=5))  # a beat from the future


def test_read_heartbeat_tolerates_missing_and_garbage(tmp_path):
    assert hb.read_heartbeat(tmp_path / "missing.json") is None
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    assert hb.read_heartbeat(bad) is None
    bad.write_text(json.dumps({"no_ts": 1}))
    assert hb.read_heartbeat(bad) is None
    assert hb.heartbeat_age(None) is None and not hb.is_fresh(None)


def test_check_exit_codes(tmp_path, capsys):
    path = tmp_path / "worker-heartbeat.json"
    assert hb.check(path) == 1
    assert "no heartbeat" in capsys.readouterr().out
    hb.write_heartbeat(path, db_status="up")
    assert hb.check(path) == 0
    assert capsys.readouterr().out.startswith("OK heartbeat")
    hb.write_heartbeat(path, now=datetime.now(UTC) - timedelta(minutes=10))
    assert hb.check(path) == 1
    assert "UNHEALTHY heartbeat" in capsys.readouterr().out


def test_heartbeat_path_honours_data_dir_setting(tmp_path):
    from types import SimpleNamespace

    assert hb.heartbeat_path(SimpleNamespace(data_dir=str(tmp_path))) == (
        tmp_path / "worker-heartbeat.json"
    )
    from sova.config import REPO_ROOT as CFG_ROOT

    assert hb.heartbeat_path(SimpleNamespace(data_dir="")) == (
        CFG_ROOT / "data" / "worker-heartbeat.json"
    )


# ------------------------------------------------------------------ wait for the DB
class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, seconds):
        self.t += seconds


def test_wait_for_db_retries_until_the_engine_answers(caplog):
    clock = FakeClock()
    failures = iter([OperationalError("SELECT 1", {}, Exception("connection refused"))] * 3)

    def ping():
        try:
            raise next(failures)
        except StopIteration:
            return None

    with caplog.at_level(logging.INFO, logger="sova.worker"):
        ok = worker_main.wait_for_db(
            timeout_s=300, interval_s=5, ping=ping, sleep=clock.sleep, clock=clock
        )
    assert ok is True
    assert clock.t == 15  # three failures x 5 s
    assert "reachable after 4 attempts" in caplog.text
    assert "connection refused" in caplog.text
    assert "Traceback" not in caplog.text


def test_wait_for_db_gives_up_after_the_timeout(caplog):
    clock = FakeClock()

    def ping():
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    with caplog.at_level(logging.WARNING, logger="sova.worker"):
        ok = worker_main.wait_for_db(
            timeout_s=30, interval_s=7, ping=ping, sleep=clock.sleep, clock=clock
        )
    assert ok is False
    assert clock.t == pytest.approx(30)  # the last sleep is clipped to the remaining time
    assert "still unreachable after 30s" in caplog.text


def test_record_run_logs_an_unreachable_database_and_returns(monkeypatch, caplog):
    """The scheduler thread must survive: no exception out of `_record_run`, one line."""
    from contextlib import contextmanager

    @contextmanager
    def broken_session():
        raise OperationalError("SELECT 1", {}, Exception("connection refused\nmore detail"))
        yield  # pragma: no cover

    monkeypatch.setattr(jobs, "session_scope", broken_session)
    calls = []
    with caplog.at_level(logging.ERROR, logger="sova.jobs"):
        jobs._record_run("unit.test", "Unit test", lambda s: calls.append(s), _sleep=lambda s: None)
    assert calls == []
    assert "job unit.test skipped: database unreachable" in caplog.text
    assert "more detail" not in caplog.text  # first line only


def test_db_heartbeat_swallows_database_outage(monkeypatch, caplog):
    from contextlib import contextmanager

    @contextmanager
    def broken_session():
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))
        yield  # pragma: no cover

    monkeypatch.setattr(worker_main, "session_scope", broken_session)
    with caplog.at_level(logging.ERROR, logger="sova.worker"):
        worker_main.db_heartbeat()  # must not raise
    assert "database unreachable" in caplog.text


def test_beat_records_db_down_and_never_raises(tmp_path, caplog):
    class Sched:
        running = True

        def next_runs(self):
            return [("x", NOW)]

    def ping():
        raise OperationalError("SELECT 1", {}, Exception("connection refused"))

    path = tmp_path / "worker-heartbeat.json"
    payload = worker_main.beat(path, NOW, Sched(), ping=ping, now=NOW)
    assert payload["db"].startswith("down: OperationalError")
    assert payload["scheduler_running"] is True
    assert payload["health"] == "ok" and payload["problems"] == []  # db down is not "unhealthy"
    assert hb.read_heartbeat(path)["next_runs"] == [{"job": "x", "at": NOW.isoformat()}]

    # an unwritable location is logged, not raised (the loop must go on)
    locked = tmp_path / "locked"
    locked.mkdir()
    locked.chmod(0o500)
    try:
        with caplog.at_level(logging.ERROR, logger="sova.worker"):
            result = worker_main.beat(
                locked / "sub" / "hb.json",
                NOW,
                Sched(),
                ping=lambda: None,
                stuck=lambda now: [],
                now=NOW,
            )
    finally:
        locked.chmod(0o700)
    if os.geteuid() != 0:  # root ignores directory modes
        assert result is None
        assert "not written" in caplog.text


def test_register_jobs_registers_every_worker_job():
    class FakeScheduler:
        def __init__(self):
            self.jobs = {}

        def add_cron_job(self, key, cron, fn):
            self.jobs[key] = (cron, fn)

        def start(self):
            pass

        def shutdown(self):
            pass

    sched = FakeScheduler()
    worker_main.register_jobs(sched)
    expected = {
        "heartbeat",
        "ingest.news",
        "bars.us",
        "bars.in",
        "bars.24x7",
        "bars.24x7.daily",
        "intelligence.pass",  # triage -> embed -> swarms -> decision shadow, one job (S1)
        "score",
        "paper.fill",
        "paper.fill.nse",
        "paper.fill.us",
        "paper.run",
        "predictions.dispatch",
        "crypto_momentum.tick",
        "etf.brief",
        "etf.intraday",
        "etf.flatten",
        "review.weekly",  # P5 M5
        *(job.job for m in manifest.manifests().values() for job in m.schedule),
    }
    assert expected <= set(sched.jobs)
    for gone in ("triage", "embed", "swarm", "decision.shadow"):
        assert gone not in sched.jobs


def test_local_scheduler_next_runs_after_start():
    from sova.providers.scheduler.local import LocalScheduler

    sched = LocalScheduler()
    sched.add_cron_job("b.job", "0 0 1 1 *", lambda: None)
    sched.add_cron_job("a.job", "*/5 * * * *", lambda: None)
    sched.start()
    try:
        assert sched.running is True
        runs = sched.next_runs()
    finally:
        sched.shutdown()
    assert [k for k, _ in runs] == ["a.job", "b.job"]  # soonest first
    assert all(at is not None and at.tzinfo is not None for _, at in runs)


# ------------------------------------------------------------------ sova worker status
def _runs():
    return [
        {
            "key": "ingest.news",
            "status": "succeeded",
            "started_at": NOW - timedelta(minutes=3),
            "finished_at": NOW - timedelta(minutes=2, seconds=41),
            "seconds": 19.0,
            "error": None,
        },
        {
            "key": "triage.job",
            "status": "failed",
            "started_at": NOW - timedelta(hours=8),
            "finished_at": NOW - timedelta(hours=8),
            "seconds": 0.3,
            "error": "OperationalError: connection refused\nsecond line",
        },
    ]


def test_render_fresh_heartbeat(tmp_path):
    path = tmp_path / "worker-heartbeat.json"
    beat = hb.write_heartbeat(
        path,
        now=NOW - timedelta(seconds=20),
        started_at=NOW - timedelta(hours=3),
        db_status="up",
        next_runs=[
            ("bars.in", NOW + timedelta(minutes=15)),
            ("long_term.monitor", NOW + timedelta(minutes=20)),
        ],
        scheduler_running=True,
    )
    text, healthy = ws.render(beat, path, _runs(), now=NOW)
    assert healthy is True
    assert "FRESH" in text and "20 s ago" in text
    assert "database   up" in text
    assert "2026-10-31 10:15:00  bars.in" in text
    assert "2 registered" in text
    assert "ingest.news" in text and "succeeded" in text and "19 s" in text
    assert "triage.job" in text and "OperationalError: connection refused second line" in text
    assert "3.0 h" in text  # uptime


def test_render_stale_and_missing(tmp_path):
    path = tmp_path / "worker-heartbeat.json"
    beat = hb.write_heartbeat(path, now=NOW - timedelta(hours=2), db_status="up")
    text, healthy = ws.render(beat, path, [], now=NOW)
    assert healthy is False
    assert "STALE" in text and "probably down" in text
    assert "no scheduled runs recorded yet" in text
    text, healthy = ws.render(None, path, None, db_error="OperationalError: refused", now=NOW)
    assert healthy is False
    assert "no heartbeat file" in text and "docker compose up -d worker" in text
    assert "database unreachable from here: OperationalError: refused" in text


def test_cli_worker_status_and_health(tmp_path, monkeypatch, capsys):
    path = tmp_path / "worker-heartbeat.json"
    monkeypatch.setattr(hb, "heartbeat_path", lambda settings=None: path)
    monkeypatch.setattr(ws, "last_runs_per_job", lambda session, limit=60: _runs())
    from contextlib import contextmanager

    @contextmanager
    def fake_session():
        yield object()

    monkeypatch.setattr(cli, "session_scope", fake_session)

    assert cli.main(["worker", "status"]) == 1  # no heartbeat yet
    out = capsys.readouterr().out
    assert "no heartbeat file" in out and "ingest.news" in out
    assert cli.main(["worker", "health"]) == 1

    hb.write_heartbeat(path, db_status="up", next_runs=[("x", datetime.now(UTC))])
    assert cli.main(["worker", "status"]) == 0
    out = capsys.readouterr().out
    assert "FRESH" in out and "triage.job" in out
    assert cli.main(["worker", "health"]) == 0
    assert capsys.readouterr().out.startswith("OK heartbeat")


@requires_db
def test_last_runs_per_job_returns_the_latest_scheduled_run(db_session):
    from sova.models import Agent, AgentRun

    key = f"unit.status.{uuid.uuid4().hex[:8]}"
    agent = Agent(key=key, name="status test", kind="ingest", config={})
    db_session.add(agent)
    db_session.flush()
    t0 = NOW - timedelta(hours=2)
    db_session.add_all(
        [
            AgentRun(
                agent_id=agent.id,
                trigger="schedule",
                status="failed",
                started_at=t0,
                finished_at=t0 + timedelta(seconds=2),
                error="boom",
            ),
            AgentRun(
                agent_id=agent.id,
                trigger="schedule",
                status="succeeded",
                started_at=t0 + timedelta(hours=1),
                finished_at=t0 + timedelta(hours=1, seconds=5),
            ),
            AgentRun(
                agent_id=agent.id,
                trigger="manual",
                status="succeeded",
                started_at=t0 + timedelta(hours=2),
            ),  # not a worker run
        ]
    )
    db_session.flush()
    rows = [r for r in ws.last_runs_per_job(db_session, limit=1000) if r["key"] == key]
    assert len(rows) == 1
    assert rows[0]["status"] == "succeeded" and rows[0]["seconds"] == 5.0
    assert rows[0]["started_at"].astimezone(UTC) == t0 + timedelta(hours=1)


# ------------------------------------------------------------------ watchdog script
def test_watchdog_script_is_valid_bash_and_executable():
    assert WATCHDOG.is_file()
    assert WATCHDOG.stat().st_mode & stat.S_IXUSR
    assert subprocess.run(["bash", "-n", str(WATCHDOG)], capture_output=True).returncode == 0


def _stub(bindir: Path, name: str, body: str) -> None:
    p = bindir / name
    p.write_text("#!/usr/bin/env bash\n" + body + "\n")
    p.chmod(0o755)


def test_watchdog_does_nothing_while_a_worker_is_alive(tmp_path):
    """Stubbed `docker` / `pgrep` / `make`: with the compose worker 'running' the script must
    exit 0 without touching make; likewise when pgrep finds a host worker."""
    bindir = tmp_path / "bin"
    bindir.mkdir()
    marker = tmp_path / "make-was-called"
    _stub(bindir, "make", f"touch {marker}")
    _stub(bindir, "pgrep", "exit 1")
    _stub(bindir, "docker", "echo worker")
    env = {
        **os.environ,
        "PATH": f"{bindir}:/usr/bin:/bin",
        "SOVA_WORKER_LOG": str(tmp_path / "w.log"),
    }
    res = subprocess.run(["bash", str(WATCHDOG)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert not marker.exists()

    _stub(bindir, "docker", "exit 1")  # compose not running ...
    _stub(bindir, "pgrep", "exit 0")  # ... but a host worker is
    res = subprocess.run(["bash", str(WATCHDOG)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert not marker.exists()
    assert not (tmp_path / "w.log").exists()


def test_watchdog_starts_make_worker_when_nothing_runs(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    marker = tmp_path / "make-was-called"
    _stub(bindir, "make", f'echo "$@" > {marker}')
    _stub(bindir, "pgrep", "exit 1")
    _stub(bindir, "docker", "exit 1")
    log = tmp_path / "w.log"
    env = {**os.environ, "PATH": f"{bindir}:/usr/bin:/bin", "SOVA_WORKER_LOG": str(log)}
    res = subprocess.run(
        ["bash", str(WATCHDOG)], env=env, capture_output=True, text=True, timeout=30
    )
    assert res.returncode == 0, res.stderr
    # the stub runs in the background; give it a moment
    for _ in range(50):
        if marker.exists():
            break
        import time

        time.sleep(0.1)
    assert marker.read_text().strip() == "worker"
    text = log.read_text()
    assert "watchdog: no worker running; starting" in text and "started pid" in text


# ------------------------------------------------------------------ health verdict
def test_health_problems_flags_a_stalled_scheduler_and_a_wedged_job():
    fresh = [("a", NOW + timedelta(minutes=1)), ("b", NOW + timedelta(hours=3)), ("p", None)]
    assert worker_main.health_problems(NOW, fresh, True, []) == []
    # a job due 4 min ago is inside the grace (APScheduler may be mid-tick)
    assert worker_main.health_problems(NOW, [("a", NOW - timedelta(minutes=4))], True, []) == []
    stalled = worker_main.health_problems(NOW, [("a", NOW - timedelta(minutes=6))], True, [])
    assert len(stalled) == 1 and stalled[0].startswith("scheduler stalled: a was due 6 min ago")
    wedged = worker_main.health_problems(
        NOW, fresh, True, [("triage", NOW - timedelta(hours=4, minutes=30))]
    )
    assert wedged == ["job triage running for 4.5 h since 2026-10-31T05:30:00+00:00"]
    naive = worker_main.health_problems(
        NOW, fresh, True, [("x", (NOW - timedelta(hours=5)).replace(tzinfo=None))]
    )
    assert naive[0].startswith("job x running for 5.0 h")
    assert worker_main.health_problems(NOW, fresh, False, []) == ["scheduler not running"]
    assert worker_main.health_problems(NOW, [], True, []) == []  # nothing registered yet


def test_beat_marks_the_heartbeat_unhealthy_and_the_healthcheck_fails(tmp_path, caplog, capsys):
    class Stalled:
        running = True

        def next_runs(self):
            return [("bars.in", NOW - timedelta(minutes=10)), ("later", NOW + timedelta(hours=1))]

    path = tmp_path / "worker-heartbeat.json"
    with caplog.at_level(logging.ERROR, logger="sova.worker"):
        payload = worker_main.beat(
            path,
            NOW - timedelta(hours=1),
            Stalled(),
            ping=lambda: None,
            stuck=lambda now: [("long_term.screen", now - timedelta(hours=3, minutes=1))],
            now=NOW,
        )
    assert payload["health"] == "unhealthy"
    assert len(payload["problems"]) == 2
    assert payload["problems"][0].startswith("scheduler stalled: bars.in was due 10 min ago")
    assert payload["problems"][1].startswith("job long_term.screen running for 3.0 h")
    assert "UNHEALTHY - scheduler stalled" in caplog.text
    # the compose healthcheck (python -m sova.worker.heartbeat) exits 1 on a FRESH but
    # unhealthy beat; `sova worker status` prints the problems and exits 1 as well
    hb.write_heartbeat(path, db_status="up", problems=payload["problems"])  # fresh now
    assert hb.check(path) == 1
    out = capsys.readouterr().out
    assert out.startswith("UNHEALTHY worker reports: scheduler stalled")
    assert "long_term.screen" in out
    text, healthy = ws.render(hb.read_heartbeat(path), path, [], now=datetime.now(UTC))
    assert healthy is False
    assert "FRESH but UNHEALTHY" in text and "PROBLEM    scheduler stalled" in text
    assert "PROBLEM    job long_term.screen" in text and "watchdog restarts" in text

    # the wedged-job query failing is a warning, never an unhealthy verdict by itself
    def boom(now):
        raise OperationalError("SELECT", {}, Exception("timeout"))

    ok = worker_main.beat(path, NOW, Sched_ok(), ping=lambda: None, stuck=boom, now=NOW)
    assert ok["health"] == "ok" and ok["problems"] == []
    hb.write_heartbeat(path, db_status="up")  # a fresh, problem-free beat passes the check
    assert hb.check(path) == 0
    assert hb.problems_of({"ts": "x", "health": "unhealthy"}) == [
        "worker reported unhealthy without detail"
    ]
    assert hb.problems_of({"ts": "x"}) == []  # a beat from before the health field


class Sched_ok:  # noqa: N801 - test double
    running = True

    def next_runs(self):
        return [("x", NOW + timedelta(minutes=5))]


@requires_db
def test_stuck_runs_lists_only_long_running_rows(db_session):
    from sova.models import Agent, AgentRun

    key = f"unit.stuck.{uuid.uuid4().hex[:8]}"
    agent = Agent(key=key, name="stuck test", kind="ingest", config={})
    db_session.add(agent)
    db_session.flush()
    db_session.add_all(
        [
            AgentRun(
                agent_id=agent.id,
                trigger="schedule",
                status="running",
                started_at=NOW - timedelta(hours=4),
            ),
            AgentRun(
                agent_id=agent.id,
                trigger="schedule",
                status="running",
                started_at=NOW - timedelta(hours=1),
            ),
            AgentRun(
                agent_id=agent.id,
                trigger="schedule",
                status="succeeded",
                started_at=NOW - timedelta(hours=9),
                finished_at=NOW - timedelta(hours=8),
            ),
        ]
    )
    db_session.flush()
    rows = [(k, t) for k, t in worker_main.stuck_runs(db_session, NOW) if k == key]
    assert len(rows) == 1
    assert rows[0][1].astimezone(UTC) == NOW - timedelta(hours=4)
    assert [
        k for k, _ in worker_main.stuck_runs(db_session, NOW, max_age_s=30 * 60) if k == key
    ] == [key, key]


# ------------------------------------------------------------------ watchdog: health + pause
DOCKER_STUB = """
# compose ps -a --services -> the worker exists; ps -aq worker -> a container id;
# inspect -> $HEALTH; compose restart worker -> record the call
case "$*" in
  *"ps -a --services"*) echo worker ;;
  *"ps -aq worker"*) echo cid123 ;;
  *inspect*) echo "${HEALTH:-healthy}" ;;
  *"restart worker"*) echo "$@" > {restart_marker}; echo restarted ;;
  *) exit 1 ;;
esac
"""


def _watchdog_env(tmp_path: Path, bindir: Path, **extra) -> dict:
    return {
        **os.environ,
        "PATH": f"{bindir}:/usr/bin:/bin",
        "SOVA_WORKER_LOG": str(tmp_path / "w.log"),
        "SOVA_WORKER_PAUSE_FILE": str(tmp_path / "worker.paused"),
        **extra,
    }


def test_watchdog_restarts_an_unhealthy_compose_worker_and_logs_it(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    make_marker = tmp_path / "make-was-called"
    restart_marker = tmp_path / "restart-was-called"
    _stub(bindir, "make", f"touch {make_marker}")
    _stub(bindir, "pgrep", "exit 1")
    _stub(bindir, "docker", DOCKER_STUB.replace("{restart_marker}", str(restart_marker)))

    # healthy: nothing happens, no log line
    res = subprocess.run(
        ["bash", str(WATCHDOG)],
        env=_watchdog_env(tmp_path, bindir, HEALTH="healthy"),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert not restart_marker.exists() and not make_marker.exists()
    assert not (tmp_path / "w.log").exists()

    # unhealthy: `docker compose restart worker`, logged; still no host worker
    res = subprocess.run(
        ["bash", str(WATCHDOG)],
        env=_watchdog_env(tmp_path, bindir, HEALTH="unhealthy"),
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stderr
    assert restart_marker.exists() and "restart worker" in restart_marker.read_text()
    assert not make_marker.exists()
    log = (tmp_path / "w.log").read_text()
    assert "compose worker cid123 is unhealthy" in log and "compose worker restarted" in log


def test_watchdog_defers_to_a_compose_worker_in_any_state_and_honours_the_pause_sentinel(tmp_path):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    make_marker = tmp_path / "make-was-called"
    _stub(bindir, "make", f"touch {make_marker}")
    _stub(bindir, "pgrep", "exit 1")
    # an EXITED worker (make worker-down): `ps -a --services` lists it, inspect has no health
    _stub(
        bindir,
        "docker",
        'case "$*" in *"ps -a --services"*) echo worker ;; *"ps -aq worker"*) echo cid9 ;;'
        ' *inspect*) echo "" ;; *) exit 1 ;; esac',
    )
    env = _watchdog_env(tmp_path, bindir)
    res = subprocess.run(["bash", str(WATCHDOG)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert not make_marker.exists()  # compose owns the job even when the container is stopped

    # no compose worker at all, but the pause sentinel exists: nothing starts
    _stub(bindir, "docker", "exit 1")
    Path(env["SOVA_WORKER_PAUSE_FILE"]).write_text("")
    res = subprocess.run(["bash", str(WATCHDOG)], env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr
    assert not make_marker.exists() and not (tmp_path / "w.log").exists()

    # sentinel removed: the host fallback starts
    Path(env["SOVA_WORKER_PAUSE_FILE"]).unlink()
    res = subprocess.run(
        ["bash", str(WATCHDOG)], env=env, capture_output=True, text=True, timeout=30
    )
    assert res.returncode == 0, res.stderr
    import time

    for _ in range(50):
        if make_marker.exists():
            break
        time.sleep(0.1)
    assert make_marker.exists()
    assert "no worker running; starting" in (tmp_path / "w.log").read_text()


def test_makefile_pause_sentinel_targets():
    makefile = (REPO_ROOT / "Makefile").read_text()
    assert "WORKER_PAUSE_FILE := data/worker.paused" in makefile
    for target in ("worker-pause:", "worker-resume:", "worker-down:", "worker-up:"):
        assert target in makefile
    up = makefile.split("worker-up:")[1].split("\n\n")[0]
    assert "rm -f $(WORKER_PAUSE_FILE)" in up
    down = makefile.split("worker-down:")[1].split("\n\n")[0]
    assert "touch $(WORKER_PAUSE_FILE)" in down
