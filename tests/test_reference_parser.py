from __future__ import annotations

import httpx
import pytest

from artifin_monitor.clients.reference import TencentRefClient, parse_tencent_payload
from artifin_monitor.models import Market


def _make_tencent_line(
    code: str,
    *,
    name: str,
    price: str,
    prev_close: str,
    open_p: str,
    as_of: str,
    high: str,
    low: str,
    pe: str,
) -> str:
    fields = [""] * 45
    fields[0] = "1"
    fields[1] = name
    fields[2] = code
    fields[3] = price
    fields[4] = prev_close
    fields[5] = open_p
    fields[30] = as_of
    fields[33] = high
    fields[34] = low
    fields[39] = pe
    return f'v_{code}="{"~".join(fields)}";'


def test_parse_tencent_payload_cn_hk_us_timestamp_formats() -> None:
    payload = "\n".join(
        [
            _make_tencent_line(
                "sh600519",
                name="贵州茅台",
                price="1528.00",
                prev_close="1512.50",
                open_p="1518.00",
                as_of="20261210140508",
                high="1535.00",
                low="1515.00",
                pe="22.45",
            ),
            _make_tencent_line(
                "hk00700",
                name="腾讯控股",
                price="412.60",
                prev_close="408.00",
                open_p="410.20",
                as_of="2026/12/10 13:50:04",
                high="415.00",
                low="409.00",
                pe="21.10",
            ),
            _make_tencent_line(
                "usAAPL",
                name="苹果",
                price="244.80",
                prev_close="243.00",
                open_p="243.50",
                as_of="2026-12-09 16:00:01",
                high="245.90",
                low="242.80",
                pe="36.20",
            ),
            'v_sh999999="";',
        ]
    )
    code_map = {
        "sh600519": ("600519.SH", Market.CN),
        "hk00700": ("00700.HK", Market.HK),
        "usAAPL": "AAPL",
    }
    parsed = parse_tencent_payload(payload, code_map, "2026-12-10T06:05:10+00:00")
    assert set(parsed.keys()) == {"600519.SH", "00700.HK", "AAPL"}

    cn = parsed["600519.SH"]
    assert cn.market == Market.CN
    assert cn.name == "贵州茅台"
    assert cn.price == 1528.0
    assert cn.prev_close == 1512.5
    assert cn.open == 1518.0
    assert cn.high == 1535.0
    assert cn.low == 1515.0
    assert cn.pe == 22.45
    assert cn.as_of == "2026-12-10T14:05:08+08:00"
    assert cn.fetched_at == "2026-12-10T06:05:10+00:00"

    hk = parsed["00700.HK"]
    assert hk.market == Market.HK
    assert hk.as_of == "2026-12-10T13:50:04+08:00"
    assert hk.price == 412.6

    us = parsed["AAPL"]
    assert us.market == Market.US
    assert us.as_of == "2026-12-09T16:00:01-05:00"
    assert us.price == 244.8


@pytest.mark.asyncio
async def test_tencent_client_decodes_gb18030_response() -> None:
    line = _make_tencent_line(
        "sh600519",
        name="贵州茅台",
        price="1530.00",
        prev_close="1520.00",
        open_p="1522.00",
        as_of="20261210140508",
        high="1533.00",
        low="1519.00",
        pe="22.8",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/q=sh600519"
        return httpx.Response(200, content=line.encode("gb18030"))

    transport = httpx.MockTransport(handler)
    async with TencentRefClient(transport=transport) as client:
        quotes = await client.fetch_quotes({"sh600519": ("600519.SH", Market.CN)})

    assert "600519.SH" in quotes
    assert quotes["600519.SH"].name == "贵州茅台"
    assert quotes["600519.SH"].price == 1530.0
