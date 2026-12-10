from __future__ import annotations

import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import httpx

from artifin_monitor.models import Market, MarketConfig, ReferenceQuote

_LINE_PATTERN = re.compile(r'v_([A-Za-z0-9_.]+)="([^"]*)"')

_MARKET_TIMEZONES: dict[Market, str] = {
    Market.CN: "Asia/Shanghai",
    Market.HK: "Asia/Shanghai",
    Market.US: "America/New_York",
}

_TIMESTAMP_FORMATS: tuple[str, ...] = (
    "%Y%m%d%H%M%S",
    "%Y/%m/%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S",
)


def infer_market_from_tencent_code(code: str) -> Market:
    lower = code.lower()
    if lower.startswith(("sh", "sz", "bj")):
        return Market.CN
    if lower.startswith("hk"):
        return Market.HK
    if lower.startswith("us"):
        return Market.US
    raise ValueError(f"Cannot infer market from Tencent code: {code!r}")


def _parse_float(raw: str | None, *, positive_only: bool = False) -> float | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned or cleaned in {"-", "--", "N/A", "null"}:
        return None
    try:
        value = float(cleaned)
    except ValueError:
        return None
    if positive_only and value <= 0:
        return None
    return value


def parse_tencent_timestamp(raw: str | None, market: Market) -> str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    tz = ZoneInfo(_MARKET_TIMEZONES[market])
    for fmt in _TIMESTAMP_FORMATS:
        try:
            dt = datetime.strptime(cleaned, fmt).replace(tzinfo=tz)
            return dt.isoformat()
        except ValueError:
            continue
    try:
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=tz)
        return parsed.isoformat()
    except ValueError:
        return cleaned


def _resolve_code_mapping(
    code: str,
    mapping_value: str | tuple[str, Market] | tuple[Market, str],
) -> tuple[str, Market]:
    if isinstance(mapping_value, str):
        return mapping_value, infer_market_from_tencent_code(code)
    first, second = mapping_value
    if isinstance(first, Market):
        return str(second), first
    return str(first), second


def parse_tencent_payload(
    text: str,
    code_to_symbol_map: dict[str, str | tuple[str, Market] | tuple[Market, str]],
    fetched_at: str | None = None,
) -> dict[str, ReferenceQuote]:
    """Parse raw qt.gtimg.cn text into ReferenceQuote objects keyed by symbol."""
    resolved_fetched_at = fetched_at or datetime.now(timezone.utc).isoformat()
    results: dict[str, ReferenceQuote] = {}

    for match in _LINE_PATTERN.finditer(text):
        code, body = match.group(1), match.group(2)
        if code not in code_to_symbol_map or not body:
            continue
        parts = body.split("~")
        if len(parts) < 6:
            continue

        symbol, market = _resolve_code_mapping(code, code_to_symbol_map[code])
        name = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None
        price = _parse_float(parts[3] if len(parts) > 3 else None, positive_only=True)
        prev_close = _parse_float(parts[4] if len(parts) > 4 else None, positive_only=True)
        open_price = _parse_float(parts[5] if len(parts) > 5 else None, positive_only=True)
        as_of = parse_tencent_timestamp(parts[30] if len(parts) > 30 else None, market)
        high = _parse_float(parts[33] if len(parts) > 33 else None, positive_only=True)
        low = _parse_float(parts[34] if len(parts) > 34 else None, positive_only=True)
        pe = _parse_float(parts[39] if len(parts) > 39 else None, positive_only=False)

        results[symbol] = ReferenceQuote(
            source="tencent",
            symbol=symbol,
            market=market,
            name=name,
            price=price,
            prev_close=prev_close,
            open=open_price,
            high=high,
            low=low,
            pe=pe,
            as_of=as_of,
            fetched_at=resolved_fetched_at,
        )

    return results


class TencentRefClient:
    """Async benchmark quote client against Tencent Finance (qt.gtimg.cn)."""

    def __init__(
        self,
        *,
        base_url: str = "https://qt.gtimg.cn",
        timeout: float = 8.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            transport=transport,
            headers={"User-Agent": "artifin-data-monitor/0.1"},
        )

    async def __aenter__(self) -> TencentRefClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch_quotes(
        self,
        code_to_symbol_map: dict[str, str | tuple[str, Market] | tuple[Market, str]],
    ) -> dict[str, ReferenceQuote]:
        if not code_to_symbol_map:
            return {}
        codes = ",".join(code_to_symbol_map.keys())
        response = await self._client.get(f"/q={codes}")
        response.raise_for_status()
        try:
            text = response.content.decode("gb18030")
        except UnicodeDecodeError:
            text = response.content.decode("utf-8", errors="replace")
        fetched_at = datetime.now(timezone.utc).isoformat()
        return parse_tencent_payload(text, code_to_symbol_map, fetched_at)

    async def fetch_for_markets(
        self,
        markets: dict[Market, MarketConfig],
        selected_markets: list[Market] | None = None,
    ) -> dict[str, ReferenceQuote]:
        code_map: dict[str, tuple[str, Market]] = {}
        target_markets = selected_markets if selected_markets is not None else list(markets.keys())
        for market in target_markets:
            market_cfg = markets.get(market)
            if market_cfg is None:
                continue
            for sym in market_cfg.symbols:
                if sym.tencent_code:
                    code_map[sym.tencent_code] = (sym.symbol, market)
        return await self.fetch_quotes(code_map)
