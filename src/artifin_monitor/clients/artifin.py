from __future__ import annotations

import time
from typing import Any, Generic, TypeVar
from urllib.parse import quote

import httpx
from pydantic import BaseModel, ValidationError

from artifin_monitor.models import AssetClass, CallAuctionRowRaw, DailyBarRaw, QuoteSnapshotRaw


def _encode_symbol(symbol: str) -> str:
    return quote(symbol, safe="")

T = TypeVar("T")


class FetchResult(BaseModel, Generic[T]):
    ok: bool
    status_code: int | None = None
    latency_ms: float = 0.0
    data: T | None = None
    error_code: str | None = None
    error_message: str | None = None


def _extract_error(body: Any, status_code: int | None) -> tuple[str, str]:
    if isinstance(body, dict):
        error_obj = body.get("error")
        if isinstance(error_obj, dict):
            code = str(error_obj.get("code") or f"HTTP_{status_code or 'ERROR'}")
            message = str(error_obj.get("message") or error_obj.get("detail") or code)
            return code, message
        if isinstance(error_obj, str) and error_obj.strip():
            return error_obj.strip(), error_obj.strip()
        detail = body.get("detail")
        if isinstance(detail, dict):
            code = str(detail.get("code") or f"HTTP_{status_code or 'ERROR'}")
            message = str(detail.get("message") or str(detail))
            return code, message
        if isinstance(detail, str) and detail.strip():
            return f"HTTP_{status_code or 'ERROR'}", detail.strip()
        if isinstance(body.get("code"), str):
            return body["code"], str(body.get("message") or body["code"])
    return f"HTTP_{status_code or 'ERROR'}", f"Upstream request failed with HTTP {status_code}"


def _unwrap_envelope(
    body: Any,
    status_code: int | None,
) -> tuple[bool, Any, dict[str, Any], str | None, str | None]:
    """Unwrap ApiResponse {ok, data, error, meta} or pass through direct payloads."""
    meta = body.get("meta") if isinstance(body, dict) and isinstance(body.get("meta"), dict) else {}
    if isinstance(body, dict) and "ok" in body:
        if body.get("ok") is False:
            code, msg = _extract_error(body, status_code)
            return False, None, meta, code, msg
        return True, body.get("data"), meta, None, None
    if isinstance(body, dict) and body.get("error") is not None and "data" not in body:
        code, msg = _extract_error(body, status_code)
        return False, None, meta, code, msg
    return True, body, meta, None, None


def _extract_list_payload(payload: Any, candidate_keys: tuple[str, ...]) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in candidate_keys:
            val = payload.get(key)
            if isinstance(val, list):
                return val
            if isinstance(val, dict):
                for nested_key in candidate_keys:
                    nested_val = val.get(nested_key)
                    if isinstance(nested_val, list):
                        return nested_val
    return []


def _parse_open_trade_dates(payload: Any) -> list[str]:
    rows = _extract_list_payload(payload, ("items", "dates", "calendar", "rows", "data"))
    dates: set[str] = set()
    for item in rows:
        if isinstance(item, str):
            cleaned = item.strip()[:10]
            if len(cleaned) == 10 and cleaned[4] == "-" and cleaned[7] == "-":
                dates.add(cleaned)
            continue
        if not isinstance(item, dict):
            continue
        is_open = item.get("is_open")
        if is_open is None:
            is_open = item.get("open")
        if is_open is not None:
            if isinstance(is_open, bool) and not is_open:
                continue
            if isinstance(is_open, (int, float)) and is_open == 0:
                continue
            if isinstance(is_open, str) and is_open.strip().lower() in {"0", "false", "no", "closed"}:
                continue
        raw_date = item.get("trade_date") or item.get("date") or item.get("cal_date")
        if isinstance(raw_date, str):
            cleaned = raw_date.strip()[:10]
            if len(cleaned) == 10 and cleaned[4] == "-" and cleaned[7] == "-":
                dates.add(cleaned)
    return sorted(dates)


class ArtifinClient:
    """Async HTTP client wrapping data.artifin.ai endpoints with boundary validation."""

    def __init__(
        self,
        base_url: str,
        api_key: str = "",
        timeout: float = 8.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers: dict[str, str] = {
            "Accept": "application/json",
            "User-Agent": "artifin-data-monitor/0.1",
        }
        cleaned_key = api_key.strip()
        if cleaned_key:
            headers["X-API-Key"] = cleaned_key
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            headers=headers,
            transport=transport,
        )

    async def __aenter__(self) -> ArtifinClient:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def _request_json(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        *,
        timeout: float | None = None,
    ) -> FetchResult[Any]:
        start = time.perf_counter()
        try:
            kwargs: dict[str, Any] = {"params": params}
            if timeout is not None:
                kwargs["timeout"] = timeout
            response = await self._client.get(path, **kwargs)
        except httpx.TimeoutException as exc:
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return FetchResult(
                ok=False,
                status_code=None,
                latency_ms=latency_ms,
                error_code="TIMEOUT",
                error_message=str(exc) or "Request timed out",
            )
        except httpx.HTTPError as exc:
            latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
            return FetchResult(
                ok=False,
                status_code=None,
                latency_ms=latency_ms,
                error_code="NETWORK_ERROR",
                error_message=str(exc) or "Network error",
            )

        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        status_code = response.status_code

        try:
            body: Any = response.json()
        except ValueError:
            text_preview = response.text.strip()[:200]
            if 200 <= status_code < 300:
                return FetchResult(
                    ok=True,
                    status_code=status_code,
                    latency_ms=latency_ms,
                    data={"raw_text": text_preview},
                )
            return FetchResult(
                ok=False,
                status_code=status_code,
                latency_ms=latency_ms,
                error_code=f"HTTP_{status_code}",
                error_message=text_preview or f"HTTP {status_code}",
            )

        if not (200 <= status_code < 300):
            code, msg = _extract_error(body, status_code)
            return FetchResult(
                ok=False,
                status_code=status_code,
                latency_ms=latency_ms,
                error_code=code,
                error_message=msg,
            )

        return FetchResult(
            ok=True,
            status_code=status_code,
            latency_ms=latency_ms,
            data=body,
        )

    async def healthz(self) -> FetchResult[dict[str, Any]]:
        raw = await self._request_json("/healthz")
        if not raw.ok:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code=raw.error_code,
                error_message=raw.error_message,
            )
        if not isinstance(raw.data, dict) or "raw_text" in raw.data:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                data=raw.data if isinstance(raw.data, dict) else {"value": raw.data},
                error_code="INVALID_HEALTHZ",
                error_message="Healthz response is not a valid JSON object",
            )
        payload = raw.data
        if payload.get("ok") is False:
            code, msg = _extract_error(payload, raw.status_code)
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                data=payload,
                error_code=code,
                error_message=msg,
            )
        status_val = str(payload.get("status") or "").strip().lower()
        if status_val not in {"ok", "healthy", "pass"}:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                data=payload,
                error_code="UNHEALTHY",
                error_message=f"Unexpected healthz status: {status_val or 'missing'}",
            )
        return FetchResult(
            ok=True,
            status_code=raw.status_code,
            latency_ms=raw.latency_ms,
            data=payload,
        )

    def _parse_quote_result(
        self,
        raw: FetchResult[Any],
        symbol: str,
    ) -> FetchResult[QuoteSnapshotRaw]:
        if not raw.ok:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code=raw.error_code,
                error_message=raw.error_message,
            )
        ok, payload, meta, err_code, err_msg = _unwrap_envelope(raw.data, raw.status_code)
        if not ok or not isinstance(payload, dict):
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code=err_code or "INVALID_QUOTE_PAYLOAD",
                error_message=err_msg or "Quote payload missing or not a JSON object",
            )
        normalized = dict(payload)
        normalized.setdefault("symbol", symbol)
        if not normalized.get("fallback_reason"):
            meta_reason = meta.get("fallback_reason")
            if isinstance(meta_reason, str) and meta_reason.strip():
                normalized["fallback_reason"] = meta_reason.strip()
            elif meta.get("fallback_used") is True:
                normalized["fallback_reason"] = "fallback_used"
        if normalized.get("delay_minutes") is None and meta.get("delay_minutes") is not None:
            normalized["delay_minutes"] = meta.get("delay_minutes")
        try:
            parsed = QuoteSnapshotRaw.model_validate(normalized)
        except ValidationError as exc:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code="VALIDATION_ERROR",
                error_message=str(exc),
            )
        return FetchResult(
            ok=True,
            status_code=raw.status_code,
            latency_ms=raw.latency_ms,
            data=parsed,
        )

    async def get_quote(
        self,
        symbol: str,
        market: str | None = None,
        realtime: bool = True,
    ) -> FetchResult[QuoteSnapshotRaw]:
        params: dict[str, Any] = {"realtime": "true" if realtime else "false"}
        if market:
            params["market"] = market
        encoded = _encode_symbol(symbol)
        raw = await self._request_json(f"/internal/market/quote/{encoded}", params=params)
        return self._parse_quote_result(raw, symbol)

    async def get_realtime_cn_quote(self, symbol: str) -> FetchResult[QuoteSnapshotRaw]:
        encoded = _encode_symbol(symbol)
        raw = await self._request_json(f"/internal/market/realtime/cn/quote/{encoded}")
        return self._parse_quote_result(raw, symbol)

    async def get_call_auction_rows(
        self,
        start_date: str | None = None,
        end_date: str | None = None,
        limit: int = 500,
        subject_key: str | None = None,
        symbol: str | None = None,
        include_total: bool = False,
    ) -> FetchResult[list[CallAuctionRowRaw]]:
        params: dict[str, Any] = {
            "limit": limit,
            "include_total": "true" if include_total else "false",
        }
        if start_date:
            params["start_date"] = start_date
        if end_date:
            params["end_date"] = end_date
        if subject_key:
            params["subject_key"] = subject_key
        if symbol:
            params["symbol"] = symbol
        raw = await self._request_json(
            "/v1/datasets/cn_stock_call_auction/rows",
            params=params,
        )
        if not raw.ok:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code=raw.error_code,
                error_message=raw.error_message,
            )
        ok, payload, _meta, err_code, err_msg = _unwrap_envelope(raw.data, raw.status_code)
        if not ok:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code=err_code,
                error_message=err_msg,
            )
        raw_items = _extract_list_payload(payload, ("items", "rows", "data"))
        rows: list[CallAuctionRowRaw] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            try:
                row = CallAuctionRowRaw.model_validate(item)
                if "." not in row.symbol and row.exchange:
                    row.symbol = f"{row.symbol}.{row.exchange.upper()}"
                rows.append(row)
            except ValidationError:
                continue
        return FetchResult(
            ok=True,
            status_code=raw.status_code,
            latency_ms=raw.latency_ms,
            data=rows,
        )

    def _parse_daily_bars(self, raw: FetchResult[Any]) -> FetchResult[list[DailyBarRaw]]:
        if not raw.ok:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code=raw.error_code,
                error_message=raw.error_message,
            )
        ok, payload, _meta, err_code, err_msg = _unwrap_envelope(raw.data, raw.status_code)
        if not ok:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code=err_code,
                error_message=err_msg,
            )
        raw_items = _extract_list_payload(payload, ("bars", "items", "rows", "data"))
        bars: list[DailyBarRaw] = []
        for item in raw_items:
            if not isinstance(item, dict):
                continue
            normalized = dict(item)
            if "trade_date" not in normalized and "date" in normalized:
                normalized["trade_date"] = normalized["date"]
            try:
                bars.append(DailyBarRaw.model_validate(normalized))
            except ValidationError:
                continue
        return FetchResult(
            ok=True,
            status_code=raw.status_code,
            latency_ms=raw.latency_ms,
            data=bars,
        )

    async def get_daily_bars(
        self,
        symbol: str,
        start_date: str,
        end_date: str,
    ) -> FetchResult[list[DailyBarRaw]]:
        encoded = _encode_symbol(symbol)
        raw = await self._request_json(
            f"/internal/market/daily-bars/{encoded}",
            params={
                "start_date": start_date,
                "end_date": end_date,
                "adjust": "none",
            },
        )
        return self._parse_daily_bars(raw)

    async def get_v1_stock_daily(
        self,
        market: str,
        symbol: str,
        start_date: str,
        end_date: str,
        *,
        asset_class: AssetClass = AssetClass.EQUITY_PROFITABLE,
        limit: int = 500,
    ) -> FetchResult[list[DailyBarRaw]]:
        market_slug = market.lower()
        encoded = _encode_symbol(symbol)
        if market_slug == "cn" and asset_class == AssetClass.ETF:
            path = f"/v1/cn/etf/{encoded}/daily"
            params: dict[str, Any] = {"start_date": start_date, "end_date": end_date, "limit": limit}
        elif market_slug == "cn" and asset_class == AssetClass.INDEX:
            path = f"/v1/cn/index/{encoded}/daily"
            params = {"start": start_date, "end": end_date, "limit": limit}
        else:
            path = f"/v1/{market_slug}/stock/{encoded}/daily"
            params = {"start": start_date, "end": end_date, "limit": limit}
        raw = await self._request_json(path, params=params)
        return self._parse_daily_bars(raw)

    async def get_trade_calendar(
        self,
        market: str,
        start_date: str,
        end_date: str,
    ) -> FetchResult[list[str]]:
        raw = await self._request_json(
            "/internal/market/trade-calendar",
            params={
                "market": market,
                "start_date": start_date,
                "end_date": end_date,
            },
        )
        if not raw.ok:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code=raw.error_code,
                error_message=raw.error_message,
            )
        ok, payload, _meta, err_code, err_msg = _unwrap_envelope(raw.data, raw.status_code)
        if not ok:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code=err_code,
                error_message=err_msg,
            )
        dates = _parse_open_trade_dates(payload)
        return FetchResult(
            ok=True,
            status_code=raw.status_code,
            latency_ms=raw.latency_ms,
            data=dates,
        )

    async def get_data_status(self) -> FetchResult[dict[str, Any]]:
        raw = await self._request_json("/data-status")
        if not raw.ok and raw.status_code in {404, 405}:
            raw = await self._request_json("/internal/market/data-status")
        if not raw.ok:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code=raw.error_code,
                error_message=raw.error_message,
            )
        ok, payload, _meta, err_code, err_msg = _unwrap_envelope(raw.data, raw.status_code)
        if not ok:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code=err_code,
                error_message=err_msg,
            )
        wrapped = payload if isinstance(payload, dict) else {"items": payload}
        return FetchResult(
            ok=True,
            status_code=raw.status_code,
            latency_ms=raw.latency_ms,
            data=wrapped,
        )

    async def get_data_quality(
        self,
        limit: int = 50,
        timeout: float = 4.0,
    ) -> FetchResult[dict[str, Any]]:
        raw = await self._request_json(
            "/internal/market/data-quality",
            params={"limit": limit},
            timeout=timeout,
        )
        if not raw.ok:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code=raw.error_code,
                error_message=raw.error_message,
            )
        ok, payload, _meta, err_code, err_msg = _unwrap_envelope(raw.data, raw.status_code)
        if not ok:
            return FetchResult(
                ok=False,
                status_code=raw.status_code,
                latency_ms=raw.latency_ms,
                error_code=err_code,
                error_message=err_msg,
            )
        wrapped = payload if isinstance(payload, dict) else {"items": payload}
        return FetchResult(
            ok=True,
            status_code=raw.status_code,
            latency_ms=raw.latency_ms,
            data=wrapped,
        )
