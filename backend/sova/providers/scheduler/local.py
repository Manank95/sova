from collections.abc import Callable
from datetime import UTC, datetime

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from sova.providers.base import SchedulerPort


class LocalScheduler(SchedulerPort):
    """APScheduler-backed cron. Swappable for EventBridge in an AWS deployment."""

    def __init__(self):
        self._scheduler = BackgroundScheduler(timezone="UTC")

    def add_cron_job(self, key: str, cron: str, fn: Callable[[], None]) -> None:
        self._scheduler.add_job(
            fn, CronTrigger.from_crontab(cron, timezone="UTC"), id=key, replace_existing=True
        )

    def start(self) -> None:
        self._scheduler.start()

    def shutdown(self) -> None:
        self._scheduler.shutdown(wait=False)

    @property
    def running(self) -> bool:
        return bool(self._scheduler.running)

    def next_runs(self) -> list[tuple[str, datetime | None]]:
        """(job id, next fire time in UTC) for every registered job, soonest first; `None`
        means paused. Valid once the scheduler has started (pending jobs have no time yet).
        Feeds the worker heartbeat file and `sova worker status`."""
        far = datetime.max.replace(tzinfo=UTC)
        rows = [(job.id, getattr(job, "next_run_time", None)) for job in self._scheduler.get_jobs()]
        return sorted(rows, key=lambda kv: (kv[1] is None, kv[1] or far, kv[0]))
