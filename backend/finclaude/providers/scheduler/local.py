from collections.abc import Callable

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from finclaude.providers.base import SchedulerPort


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
