from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, ClassVar, Protocol, TypeVar

from artifin_monitor.clients.artifin import ArtifinClient
from artifin_monitor.clients.reference import ReferenceQuoteClient
from artifin_monitor.models import Market, MonitorConfig, ProbeRunRecord, ProbeType, ReferenceQuote


class TimelinessStoreProtocol(Protocol):
    def record_timeliness_observation(
        self,
        market: Market,
        trade_date: str,
        *,
        finality: str | None,
        observed_at: str,
        ingested_at: str | None = None,
    ) -> dict[str, Any]: ...

    def get_timeliness_observation(
        self,
        market: Market,
        trade_date: str,
    ) -> dict[str, Any] | None: ...


@dataclass
class ProbeContext:
    artifin_client: ArtifinClient
    ref_client: ReferenceQuoteClient
    config: MonitorConfig
    has_api_key: bool
    now_utc: datetime
    store: TimelinessStoreProtocol | None = None
    ref_quotes_cache: dict[str, ReferenceQuote] = field(default_factory=dict)
    trade_calendar_cache: dict[Market, set[str]] = field(default_factory=dict)


class BaseProbe(Protocol):
    probe_type: ClassVar[ProbeType]

    async def run(
        self,
        ctx: ProbeContext,
        market: Market | None = None,
    ) -> list[ProbeRunRecord]: ...


PROBE_REGISTRY: dict[ProbeType, type[BaseProbe]] = {}

TProbe = TypeVar("TProbe", bound=BaseProbe)


def register_probe(probe_cls: type[TProbe]) -> type[TProbe]:
    PROBE_REGISTRY[probe_cls.probe_type] = probe_cls
    return probe_cls


def get_probe(probe_type: ProbeType) -> BaseProbe:
    probe_cls = PROBE_REGISTRY.get(probe_type)
    if probe_cls is None:
        raise KeyError(f"No probe registered for {probe_type.value!r}")
    return probe_cls()
