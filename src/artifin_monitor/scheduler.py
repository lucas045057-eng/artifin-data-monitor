from __future__ import annotations

import logging
from typing import Any

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger

from artifin_monitor.models import Market, ProbeType
from artifin_monitor.service import MonitorService

logger = logging.getLogger(__name__)


class MonitorScheduler:
    """APScheduler job runner aligned to CN, HK, and US trading and post-close windows."""

    def __init__(self, service: MonitorService) -> None:
        self._service = service
        self._scheduler = AsyncIOScheduler(timezone="UTC")
        self._configured = False

    def _register_jobs(self) -> None:
        if self._configured:
            return

        async def _safe_run(probe_type: ProbeType, market: Market | None = None) -> None:
            try:
                await self._service.run_probes(probe_type=probe_type, market=market)
            except Exception:
                logger.exception("Scheduled probe %s (%s) failed", probe_type.value, market)

        async def _safe_daily(market: Market) -> None:
            try:
                await self._service.run_probes(probe_type=ProbeType.DAILY_TIMELINESS, market=market)
                await self._service.run_probes(probe_type=ProbeType.DAILY_COMPLETENESS, market=market)
            except Exception:
                logger.exception("Scheduled daily probe (%s) failed", market)

        self._scheduler.add_job(
            _safe_run,
            trigger=IntervalTrigger(minutes=5),
            kwargs={"probe_type": ProbeType.PLATFORM_STATUS, "market": None},
            id="platform_status_5m",
            replace_existing=True,
            max_instances=1,
            coalesce=True,
        )

        if Market.CN in self._service.config.markets:
            cn_tz = self._service.config.markets[Market.CN].timezone
            self._scheduler.add_job(
                _safe_run,
                trigger=CronTrigger(day_of_week="mon-fri", hour=9, minute="25-35/2", timezone=cn_tz),
                kwargs={"probe_type": ProbeType.CALL_AUCTION, "market": Market.CN},
                id="cn_call_auction",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
            self._scheduler.add_job(
                _safe_run,
                trigger=CronTrigger(day_of_week="mon-fri", hour="9-11,13-15", minute="*/5", timezone=cn_tz),
                kwargs={"probe_type": ProbeType.QUOTE, "market": Market.CN},
                id="cn_quote_session",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
            self._scheduler.add_job(
                _safe_daily,
                trigger=CronTrigger(day_of_week="mon-fri", hour="15-17", minute="*/15", timezone=cn_tz),
                kwargs={"market": Market.CN},
                id="cn_daily_post_close",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        if Market.HK in self._service.config.markets:
            hk_tz = self._service.config.markets[Market.HK].timezone
            self._scheduler.add_job(
                _safe_run,
                trigger=CronTrigger(day_of_week="mon-fri", hour="9-11,13-16", minute="*/5", timezone=hk_tz),
                kwargs={"probe_type": ProbeType.QUOTE, "market": Market.HK},
                id="hk_quote_session",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
            self._scheduler.add_job(
                _safe_daily,
                trigger=CronTrigger(day_of_week="mon-fri", hour="16-18", minute="*/15", timezone=hk_tz),
                kwargs={"market": Market.HK},
                id="hk_daily_post_close",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        if Market.US in self._service.config.markets:
            us_tz = self._service.config.markets[Market.US].timezone
            self._scheduler.add_job(
                _safe_run,
                trigger=CronTrigger(day_of_week="mon-fri", hour="4-16", minute="*/5", timezone=us_tz),
                kwargs={"probe_type": ProbeType.QUOTE, "market": Market.US},
                id="us_quote_session",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
            self._scheduler.add_job(
                _safe_daily,
                trigger=CronTrigger(day_of_week="mon-fri", hour="16-19", minute="*/15", timezone=us_tz),
                kwargs={"market": Market.US},
                id="us_daily_post_close",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )

        self._configured = True

    def start(self) -> None:
        self._register_jobs()
        if not self._scheduler.running:
            self._scheduler.start()

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)

    def list_jobs(self) -> list[dict[str, Any]]:
        self._register_jobs()
        items: list[dict[str, Any]] = []
        for job in self._scheduler.get_jobs():
            next_run = getattr(job, "next_run_time", None)
            items.append(
                {
                    "id": job.id,
                    "trigger": str(job.trigger),
                    "next_run_time": next_run.isoformat() if next_run else None,
                }
            )
        return items
