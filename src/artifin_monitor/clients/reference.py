from __future__ import annotations

import asyncio
import math
import re
from datetime import datetime, timezone
from typing import Any, Mapping, Protocol
from zoneinfo import ZoneInfo

import httpx

from artifin_monitor.models import Market, MarketConfig, ReferenceQuote, ReferenceQuotePeer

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


def _parse_float(raw: Any, *, positive_only: bool = False) -> float | None:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        value = float(raw)
    else:
        cleaned = str(raw).strip()
        if not cleaned or cleaned in {"-", "--", "N/A", "null"}:
            return None
        try:
            value = float(cleaned)
        except ValueError:
            return None
    if not math.isfinite(value):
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


class ReferenceQuoteClient(Protocol):
    async def fetch_quotes(
        self,
        code_to_symbol_map: dict[str, str | tuple[str, Market] | tuple[Market, str]],
    ) -> dict[str, ReferenceQuote]: ...

    async def fetch_for_markets(
        self,
        markets: dict[Market, MarketConfig],
        selected_markets: list[Market] | None = None,
    ) -> dict[str, ReferenceQuote]: ...

    async def aclose(self) -> None: ...


def infer_eastmoney_secid(
    symbol: str,
    market: Market,
    explicit_secid: str | None = None,
) -> str | None:
    """Resolve an Eastmoney Push2 secid from explicit config or symbol/market."""
    if explicit_secid and explicit_secid.strip():
        return explicit_secid.strip()
    upper = symbol.strip().upper()
    if not upper:
        return None
    if market == Market.CN:
        if upper.endswith(".SH"):
            return f"1.{upper[:-3]}"
        if upper.endswith(".SZ"):
            return f"0.{upper[:-3]}"
        if upper.endswith(".BJ"):
            return f"0.{upper[:-3]}"
        if upper.isdigit():
            prefix = "1" if upper.startswith(("6", "5", "9")) else "0"
            return f"{prefix}.{upper}"
        return None
    if market == Market.HK:
        code = upper[:-3] if upper.endswith(".HK") else upper
        digits = "".join(ch for ch in code if ch.isdigit())
        return f"116.{digits.zfill(5)}" if digits else None
    if market == Market.US:
        ticker = upper[:-3] if upper.endswith(".US") else upper
        return f"105.{ticker}"
    return None


def _parse_eastmoney_timestamp(raw: Any, market: Market) -> str | None:
    val = _parse_float(raw, positive_only=True)
    if val is None or val <= 1_000_000_000:
        return None
    tz = ZoneInfo(_MARKET_TIMEZONES[market])
    try:
        return datetime.fromtimestamp(val, tz=timezone.utc).astimezone(tz).isoformat()
    except (OverflowError, OSError, ValueError):
        return None


def parse_eastmoney_payload(
    payload: Mapping[str, Any],
    secid_to_symbol_map: dict[str, tuple[str, Market]],
    fetched_at: str | None = None,
) -> dict[str, ReferenceQuote]:
    """Parse Eastmoney Push2 ulist JSON payload into ReferenceQuote objects keyed by symbol."""
    resolved_fetched_at = fetched_at or datetime.now(timezone.utc).isoformat()
    data_obj = payload.get("data")
    if not isinstance(data_obj, Mapping):
        return {}
    diff_raw = data_obj.get("diff")
    if isinstance(diff_raw, list):
        items = diff_raw
    elif isinstance(diff_raw, Mapping):
        items = list(diff_raw.values())
    else:
        return {}

    upper_lookup = {k.upper(): v for k, v in secid_to_symbol_map.items()}
    results: dict[str, ReferenceQuote] = {}

    for item in items:
        if not isinstance(item, Mapping):
            continue
        f13 = item.get("f13")
        f12 = item.get("f12")
        if f13 is None or f12 is None:
            continue
        secid = f"{f13}.{str(f12).strip()}"
        mapping = secid_to_symbol_map.get(secid) or upper_lookup.get(secid.upper())
        if mapping is None:
            continue
        symbol, market = mapping
        raw_name = item.get("f14")
        name = str(raw_name).strip() if raw_name is not None and str(raw_name).strip() else None
        price = _parse_float(item.get("f2"), positive_only=True)
        prev_close = _parse_float(item.get("f18"), positive_only=True)
        open_price = _parse_float(item.get("f17"), positive_only=True)
        high = _parse_float(item.get("f15"), positive_only=True)
        low = _parse_float(item.get("f16"), positive_only=True)
        pe = _parse_float(item.get("f9"), positive_only=False)
        as_of = _parse_eastmoney_timestamp(item.get("f124"), market)

        results[symbol] = ReferenceQuote(
            source="eastmoney",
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


class EastmoneyRefClient:
    """Async backup benchmark quote client against Eastmoney Push2."""

    def __init__(
        self,
        *,
        base_url: str = "https://push2.eastmoney.com",
        timeout: float = 6.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            transport=transport,
            headers={
                "Referer": "https://quote.eastmoney.com/",
                "User-Agent": "Mozilla/5.0",
            },
        )

    async def __aenter__(self) -> EastmoneyRefClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch_by_secids(
        self,
        secid_to_symbol_map: dict[str, tuple[str, Market]],
    ) -> dict[str, ReferenceQuote]:
        if not secid_to_symbol_map:
            return {}
        response = await self._client.get(
            "/api/qt/ulist.np/get",
            params={
                "fltt": 2,
                "invt": 2,
                "fields": "f2,f9,f12,f13,f14,f15,f16,f17,f18,f124",
                "secids": ",".join(secid_to_symbol_map.keys()),
            },
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, Mapping):
            return {}
        fetched_at = datetime.now(timezone.utc).isoformat()
        return parse_eastmoney_payload(payload, secid_to_symbol_map, fetched_at)

    async def fetch_quotes(
        self,
        code_to_symbol_map: dict[str, str | tuple[str, Market] | tuple[Market, str]],
    ) -> dict[str, ReferenceQuote]:
        if not code_to_symbol_map:
            return {}
        secid_map: dict[str, tuple[str, Market]] = {}
        for code, mapping_val in code_to_symbol_map.items():
            symbol, market = _resolve_code_mapping(code, mapping_val)
            secid = infer_eastmoney_secid(symbol, market)
            if secid:
                secid_map[secid] = (symbol, market)
        return await self.fetch_by_secids(secid_map)

    async def fetch_for_markets(
        self,
        markets: dict[Market, MarketConfig],
        selected_markets: list[Market] | None = None,
    ) -> dict[str, ReferenceQuote]:
        secid_map: dict[str, tuple[str, Market]] = {}
        target_markets = selected_markets if selected_markets is not None else list(markets.keys())
        for market in target_markets:
            market_cfg = markets.get(market)
            if market_cfg is None:
                continue
            for sym in market_cfg.symbols:
                secid = infer_eastmoney_secid(sym.symbol, market, sym.eastmoney_secid)
                if secid:
                    secid_map[secid] = (sym.symbol, market)
        return await self.fetch_by_secids(secid_map)


_SINA_LINE_PATTERN = re.compile(r'hq_str_([A-Za-z0-9_]+)="([^"]*)"')

_SOURCE_CANONICAL_ORDER: tuple[str, ...] = ("tencent", "eastmoney", "sina")


def infer_sina_code(
    symbol: str,
    market: Market,
    tencent_code: str | None = None,
) -> str | None:
    """Resolve a Sina Finance code (sh/sz/bj/hk/gb_) from symbol, market, or tencent_code."""
    upper = symbol.strip().upper()
    if market == Market.US:
        ticker = upper[:-3] if upper.endswith(".US") else upper
        clean_ticker = "".join(ch for ch in ticker.lower() if ch.isalnum() or ch == ".")
        return f"gb_{clean_ticker}" if clean_ticker else None
    if tencent_code and tencent_code.strip().lower().startswith(("sh", "sz", "bj", "hk")):
        return tencent_code.strip().lower()
    if market == Market.CN:
        if upper.endswith(".SH"):
            return f"sh{upper[:-3]}"
        if upper.endswith(".SZ"):
            return f"sz{upper[:-3]}"
        if upper.endswith(".BJ"):
            return f"bj{upper[:-3]}"
        if upper.isdigit():
            prefix = "sh" if upper.startswith(("6", "5", "9")) else "sz"
            return f"{prefix}{upper}"
        return None
    if market == Market.HK:
        code = upper[:-3] if upper.endswith(".HK") else upper
        digits = "".join(ch for ch in code if ch.isdigit())
        return f"hk{digits.zfill(5)}" if digits else None
    return None


def _parse_sina_timestamp(
    code: str,
    parts: list[str],
    market: Market,
) -> str | None:
    lower = code.lower()
    if lower.startswith(("sh", "sz", "bj")) and len(parts) > 31:
        raw_dt = f"{parts[30].strip()} {parts[31].strip()}".strip()
        if not raw_dt:
            return None
        tz = ZoneInfo(_MARKET_TIMEZONES[Market.CN])
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
            try:
                return datetime.strptime(raw_dt, fmt).replace(tzinfo=tz).isoformat()
            except ValueError:
                continue
        return None

    if lower.startswith("hk") and len(parts) > 18:
        raw_dt = f"{parts[17].strip()} {parts[18].strip()}".strip()
        if not raw_dt:
            return None
        tz = ZoneInfo(_MARKET_TIMEZONES[Market.HK])
        for fmt in ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M:%S"):
            try:
                return datetime.strptime(raw_dt, fmt).replace(tzinfo=tz).isoformat()
            except ValueError:
                continue
        return None

    if lower.startswith("gb_"):
        us_tz = ZoneInfo(_MARKET_TIMEZONES[Market.US])
        raw_reg = parts[25].strip() if len(parts) > 25 else ""
        if raw_reg:
            cleaned_reg = re.sub(r"\s+(EST|EDT|ET)$", "", raw_reg, flags=re.IGNORECASE).strip()
            year_str = (
                parts[29].strip()
                if len(parts) > 29 and parts[29].strip().isdigit() and len(parts[29].strip()) == 4
                else str(datetime.now(timezone.utc).year)
            )
            candidate = " ".join(f"{year_str} {cleaned_reg}".split())
            try:
                dt = datetime.strptime(candidate, "%Y %b %d %I:%M%p").replace(tzinfo=us_tz)
                return dt.isoformat()
            except ValueError:
                pass
        # Fallback only if parts[25] is absent/unparseable: parts[3] is Asia/Shanghai time.
        raw_bj = parts[3].strip() if len(parts) > 3 else ""
        if raw_bj:
            cn_tz = ZoneInfo(_MARKET_TIMEZONES[Market.CN])
            for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
                try:
                    return (
                        datetime.strptime(raw_bj, fmt)
                        .replace(tzinfo=cn_tz)
                        .astimezone(us_tz)
                        .isoformat()
                    )
                except ValueError:
                    continue
        return None

    return None


def parse_sina_payload(
    text: str,
    sina_code_to_symbol_map: dict[str, tuple[str, Market]],
    fetched_at: str | None = None,
) -> dict[str, ReferenceQuote]:
    """Parse hq.sinajs.cn JS response lines into ReferenceQuote objects keyed by symbol."""
    resolved_fetched_at = fetched_at or datetime.now(timezone.utc).isoformat()
    lower_lookup = {k.lower(): v for k, v in sina_code_to_symbol_map.items()}
    results: dict[str, ReferenceQuote] = {}

    for match in _SINA_LINE_PATTERN.finditer(text):
        code, body = match.group(1), match.group(2)
        mapping = sina_code_to_symbol_map.get(code) or lower_lookup.get(code.lower())
        if mapping is None or not body:
            continue
        symbol, market = mapping
        parts = body.split(",")
        lower = code.lower()

        name: str | None = None
        price: float | None = None
        prev_close: float | None = None
        open_price: float | None = None
        high: float | None = None
        low: float | None = None
        pe: float | None = None

        if lower.startswith(("sh", "sz", "bj")):
            if len(parts) < 6:
                continue
            name = parts[0].strip() or None
            open_price = _parse_float(parts[1], positive_only=True)
            prev_close = _parse_float(parts[2], positive_only=True)
            price = _parse_float(parts[3], positive_only=True)
            high = _parse_float(parts[4], positive_only=True)
            low = _parse_float(parts[5], positive_only=True)
        elif lower.startswith("hk"):
            if len(parts) < 7:
                continue
            name = (parts[1].strip() or parts[0].strip()) or None
            open_price = _parse_float(parts[2], positive_only=True)
            prev_close = _parse_float(parts[3], positive_only=True)
            high = _parse_float(parts[4], positive_only=True)
            low = _parse_float(parts[5], positive_only=True)
            price = _parse_float(parts[6], positive_only=True)
        elif lower.startswith("gb_"):
            if len(parts) < 8:
                continue
            name = parts[0].strip() or None
            price = _parse_float(parts[1], positive_only=True)
            open_price = _parse_float(parts[5], positive_only=True)
            high = _parse_float(parts[6], positive_only=True)
            low = _parse_float(parts[7], positive_only=True)
            pe = _parse_float(parts[14] if len(parts) > 14 else None, positive_only=False)
            prev_close = _parse_float(parts[26] if len(parts) > 26 else None, positive_only=True)
        else:
            continue

        as_of = _parse_sina_timestamp(code, parts, market)
        results[symbol] = ReferenceQuote(
            source="sina",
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


class SinaRefClient:
    """Async cloud-accessible benchmark quote client against Sina Finance (hq.sinajs.cn)."""

    def __init__(
        self,
        *,
        base_url: str = "https://hq.sinajs.cn",
        timeout: float = 4.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            transport=transport,
            headers={
                "Referer": "https://finance.sina.com.cn",
                "User-Agent": "Mozilla/5.0",
            },
        )

    async def __aenter__(self) -> SinaRefClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def fetch_by_sina_codes(
        self,
        sina_code_to_symbol_map: dict[str, tuple[str, Market]],
    ) -> dict[str, ReferenceQuote]:
        if not sina_code_to_symbol_map:
            return {}
        codes = ",".join(sina_code_to_symbol_map.keys())
        response = await self._client.get(f"/list={codes}")
        response.raise_for_status()
        try:
            text = response.content.decode("gb18030")
        except UnicodeDecodeError:
            text = response.content.decode("utf-8", errors="replace")
        fetched_at = datetime.now(timezone.utc).isoformat()
        return parse_sina_payload(text, sina_code_to_symbol_map, fetched_at)

    async def fetch_quotes(
        self,
        code_to_symbol_map: dict[str, str | tuple[str, Market] | tuple[Market, str]],
    ) -> dict[str, ReferenceQuote]:
        if not code_to_symbol_map:
            return {}
        sina_map: dict[str, tuple[str, Market]] = {}
        for code, mapping_val in code_to_symbol_map.items():
            symbol, market = _resolve_code_mapping(code, mapping_val)
            sina_code = infer_sina_code(symbol, market, code)
            if sina_code:
                sina_map[sina_code] = (symbol, market)
        return await self.fetch_by_sina_codes(sina_map)

    async def fetch_for_markets(
        self,
        markets: dict[Market, MarketConfig],
        selected_markets: list[Market] | None = None,
    ) -> dict[str, ReferenceQuote]:
        sina_map: dict[str, tuple[str, Market]] = {}
        target_markets = selected_markets if selected_markets is not None else list(markets.keys())
        for market in target_markets:
            market_cfg = markets.get(market)
            if market_cfg is None:
                continue
            for sym in market_cfg.symbols:
                sina_code = infer_sina_code(sym.symbol, market, sym.tencent_code)
                if sina_code:
                    sina_map[sina_code] = (sym.symbol, market)
        return await self.fetch_by_sina_codes(sina_map)


def _parse_ref_dt(raw: str | None, market: Market) -> datetime | None:
    if not raw or not raw.strip():
        return None
    cleaned = raw.strip().replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(_MARKET_TIMEZONES[market]))
    return parsed.astimezone(timezone.utc)


def merge_reference_quotes(
    by_source: list[dict[str, ReferenceQuote]],
) -> dict[str, ReferenceQuote]:
    """Merge multi-source external quotes with freshest-source priority and peer metadata."""
    grouped: dict[str, list[ReferenceQuote]] = {}
    for source_map in by_source:
        for sym, quote in source_map.items():
            grouped.setdefault(sym, []).append(quote)

    merged: dict[str, ReferenceQuote] = {}
    source_rank = {name: idx for idx, name in enumerate(_SOURCE_CANONICAL_ORDER)}

    for sym, raw_candidates in grouped.items():
        valid_price_candidates = [q for q in raw_candidates if q.price is not None and q.price > 0]
        candidates = valid_price_candidates or raw_candidates
        if not candidates:
            continue

        if len(candidates) == 1:
            q = candidates[0]
            merged[sym] = q.model_copy(
                update={
                    "peers": [
                        ReferenceQuotePeer(
                            source=q.source,
                            price=q.price,
                            prev_close=q.prev_close,
                            open=q.open,
                            as_of=q.as_of,
                        )
                    ]
                }
            )
            continue

        def _sort_key(q: ReferenceQuote) -> tuple[float, int]:
            dt = _parse_ref_dt(q.as_of, q.market)
            ts = dt.timestamp() if dt is not None else -1.0
            return (-ts, source_rank.get(q.source, 99))

        sorted_quotes = sorted(candidates, key=_sort_key)
        primary = sorted_quotes[0]
        primary_dt = _parse_ref_dt(primary.as_of, primary.market)

        timely_quotes: list[ReferenceQuote] = []
        for q in sorted_quotes:
            q_dt = _parse_ref_dt(q.as_of, q.market)
            if (
                primary_dt is None
                or q_dt is None
                or (primary_dt - q_dt).total_seconds() <= 120.0
            ):
                timely_quotes.append(q)
        if not timely_quotes:
            timely_quotes = [primary]

        timely_names = {q.source for q in timely_quotes}
        ordered_names = [s for s in _SOURCE_CANONICAL_ORDER if s in timely_names]
        for q in timely_quotes:
            if q.source not in ordered_names:
                ordered_names.append(q.source)
        source_label = "+".join(ordered_names)

        def _pick(attr: str, pool: list[ReferenceQuote] | None = None) -> Any:
            target_pool = pool if pool is not None else sorted_quotes
            val = getattr(target_pool[0], attr)
            if val is not None:
                return val
            for other in target_pool[1:]:
                alt = getattr(other, attr)
                if alt is not None:
                    return alt
            return None

        peers = [
            ReferenceQuotePeer(
                source=q.source,
                price=q.price,
                prev_close=q.prev_close,
                open=q.open,
                as_of=q.as_of,
            )
            for q in sorted_quotes
        ]

        merged[sym] = ReferenceQuote(
            source=source_label,
            symbol=primary.symbol,
            market=primary.market,
            name=_pick("name"),
            price=_pick("price", timely_quotes),
            prev_close=_pick("prev_close"),
            open=_pick("open"),
            high=_pick("high", timely_quotes),
            low=_pick("low", timely_quotes),
            pe=_pick("pe"),
            as_of=_pick("as_of", timely_quotes),
            fetched_at=primary.fetched_at,
            peers=peers,
        )

    return merged


class CompositeRefClient:
    """Concurrent 3-source benchmark client pairing Tencent Finance, Eastmoney, and Sina Finance."""

    def __init__(
        self,
        *,
        tencent: TencentRefClient | None = None,
        eastmoney: EastmoneyRefClient | None = None,
        sina: SinaRefClient | None = None,
        timeout: float = 6.0,
    ) -> None:
        self._owns_tencent = tencent is None
        self._owns_eastmoney = eastmoney is None
        self._owns_sina = sina is None
        self.tencent = tencent or TencentRefClient(timeout=min(timeout, 5.0))
        self.eastmoney = eastmoney or EastmoneyRefClient(timeout=min(timeout, 3.0))
        self.sina = sina or SinaRefClient(timeout=min(timeout, 4.0))

    async def __aenter__(self) -> CompositeRefClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_tencent:
            await self.tencent.aclose()
        if self._owns_eastmoney:
            await self.eastmoney.aclose()
        if self._owns_sina:
            await self.sina.aclose()

    async def fetch_quotes(
        self,
        code_to_symbol_map: dict[str, str | tuple[str, Market] | tuple[Market, str]],
        *,
        secid_overrides: dict[str, str] | None = None,
    ) -> dict[str, ReferenceQuote]:
        if not code_to_symbol_map:
            return {}
        secid_map: dict[str, tuple[str, Market]] = {}
        sina_map: dict[str, tuple[str, Market]] = {}
        overrides = secid_overrides or {}
        for code, mapping_val in code_to_symbol_map.items():
            symbol, market = _resolve_code_mapping(code, mapping_val)
            secid = infer_eastmoney_secid(symbol, market, overrides.get(symbol))
            if secid:
                secid_map[secid] = (symbol, market)
            sina_code = infer_sina_code(symbol, market, code)
            if sina_code:
                sina_map[sina_code] = (symbol, market)

        tc_res, em_res, sn_res = await asyncio.gather(
            self.tencent.fetch_quotes(code_to_symbol_map),
            self.eastmoney.fetch_by_secids(secid_map),
            self.sina.fetch_by_sina_codes(sina_map),
            return_exceptions=True,
        )
        dicts: list[dict[str, ReferenceQuote]] = []
        for res in (tc_res, em_res, sn_res):
            if isinstance(res, dict):
                dicts.append(res)
        return merge_reference_quotes(dicts)

    async def fetch_for_markets(
        self,
        markets: dict[Market, MarketConfig],
        selected_markets: list[Market] | None = None,
    ) -> dict[str, ReferenceQuote]:
        tc_res, em_res, sn_res = await asyncio.gather(
            self.tencent.fetch_for_markets(markets, selected_markets),
            self.eastmoney.fetch_for_markets(markets, selected_markets),
            self.sina.fetch_for_markets(markets, selected_markets),
            return_exceptions=True,
        )
        dicts: list[dict[str, ReferenceQuote]] = []
        for res in (tc_res, em_res, sn_res):
            if isinstance(res, dict):
                dicts.append(res)
        return merge_reference_quotes(dicts)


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
