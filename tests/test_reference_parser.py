from __future__ import annotations

import httpx
import pytest

from artifin_monitor.clients.reference import (
    CompositeRefClient,
    EastmoneyRefClient,
    SinaRefClient,
    TencentRefClient,
    infer_eastmoney_secid,
    infer_sina_code,
    parse_eastmoney_payload,
    parse_sina_payload,
    parse_tencent_payload,
)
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


def test_parse_eastmoney_payload_cn_hk_us_and_secid_inference() -> None:
    assert infer_eastmoney_secid("600519.SH", Market.CN) == "1.600519"
    assert infer_eastmoney_secid("000001.SZ", Market.CN) == "0.000001"
    assert infer_eastmoney_secid("00700.HK", Market.HK) == "116.00700"
    assert infer_eastmoney_secid("AAPL", Market.US) == "105.AAPL"
    assert infer_eastmoney_secid("BABA", Market.US, explicit_secid="106.BABA") == "106.BABA"

    payload = {
        "data": {
            "diff": [
                {
                    "f13": 1,
                    "f12": "600519",
                    "f14": "贵州茅台",
                    "f2": 1530.47,
                    "f17": 1538.68,
                    "f18": 1525.52,
                    "f15": 1538.68,
                    "f16": 1510.60,
                    "f9": "-",
                    "f124": 1796959336,  # 2026-12-11T11:22:16+08:00
                },
                {
                    "f13": 116,
                    "f12": "00700",
                    "f14": "腾讯控股",
                    "f2": 342.2,
                    "f17": 345.8,
                    "f18": 349.4,
                    "f15": 346.6,
                    "f16": 339.2,
                    "f9": 21.5,
                    "f124": 1796959336,
                },
                {
                    "f13": 105,
                    "f12": "AAPL",
                    "f14": "苹果",
                    "f2": 341.43,
                    "f17": 348.2,
                    "f18": 352.27,
                    "f15": 351.78,
                    "f16": 340.87,
                    "f124": 1796936400,
                },
            ]
        }
    }
    secid_map = {
        "1.600519": ("600519.SH", Market.CN),
        "116.00700": ("00700.HK", Market.HK),
        "105.AAPL": ("AAPL", Market.US),
    }
    parsed = parse_eastmoney_payload(payload, secid_map, "2026-12-11T03:22:18+00:00")
    assert set(parsed.keys()) == {"600519.SH", "00700.HK", "AAPL"}
    assert parsed["600519.SH"].source == "eastmoney"
    assert parsed["600519.SH"].price == 1530.47
    assert parsed["600519.SH"].pe is None  # "-" normalized safely
    assert parsed["600519.SH"].as_of == "2026-12-11T11:22:16+08:00"
    assert parsed["00700.HK"].pe == 21.5
    assert parsed["AAPL"].as_of is not None and "-05:00" in parsed["AAPL"].as_of


@pytest.mark.asyncio
async def test_composite_ref_client_failover_freshest_hk_and_dual_merge() -> None:
    tc_body = "\n".join(
        [
            _make_tencent_line(
                "sh600519",
                name="贵州茅台",
                price="1530.50",
                prev_close="1525.52",
                open_p="1538.68",
                as_of="20261211112215",
                high="1538.68",
                low="1510.60",
                pe="23.2",
            ),
            _make_tencent_line(
                "hk00700",
                name="腾讯控股",
                price="340.00",
                prev_close="349.40",
                open_p="345.80",
                as_of="2026/12/11 11:05:00",  # 17 minutes behind Eastmoney
                high="346.60",
                low="339.20",
                pe="21.5",
            ),
        ]
    )
    em_payload = {
        "data": {
            "diff": [
                {
                    "f13": 1,
                    "f12": "600519",
                    "f14": "贵州茅台",
                    "f2": 1530.47,
                    "f17": 1538.68,
                    "f18": 1525.52,
                    "f15": 1538.68,
                    "f16": 1510.60,
                    "f124": 1796959336,  # 11:22:16+08:00 (within 1s of Tencent)
                },
                {
                    "f13": 116,
                    "f12": "00700",
                    "f14": "腾讯控股",
                    "f2": 342.20,
                    "f17": 345.80,
                    "f18": 349.40,
                    "f15": 346.60,
                    "f16": 339.20,
                    "f124": 1796959336,  # 11:22:16+08:00 real-time
                },
            ]
        }
    }

    tc_mode = {"fail": False}
    em_mode = {"fail": False}

    def tc_handler(_req: httpx.Request) -> httpx.Response:
        if tc_mode["fail"]:
            return httpx.Response(500, text="tc down")
        return httpx.Response(200, content=tc_body.encode("gb18030"))

    def em_handler(_req: httpx.Request) -> httpx.Response:
        if em_mode["fail"]:
            raise httpx.ReadTimeout("em timeout")
        return httpx.Response(200, json=em_payload)

    comp = CompositeRefClient(
        tencent=TencentRefClient(transport=httpx.MockTransport(tc_handler)),
        eastmoney=EastmoneyRefClient(transport=httpx.MockTransport(em_handler)),
        sina=SinaRefClient(transport=httpx.MockTransport(lambda _r: httpx.Response(503, text="disabled"))),
    )
    code_map = {
        "sh600519": ("600519.SH", Market.CN),
        "hk00700": ("00700.HK", Market.HK),
    }
    try:
        merged = await comp.fetch_quotes(code_map)
        assert merged["600519.SH"].source == "tencent+eastmoney"
        assert len(merged["600519.SH"].peers) == 2
        assert merged["00700.HK"].source == "eastmoney"  # fresher HK wins over stale Tencent
        assert merged["00700.HK"].price == 342.20
        assert len(merged["00700.HK"].peers) == 2

        # Tencent 500 -> seamless failover to Eastmoney
        tc_mode["fail"] = True
        failover_em = await comp.fetch_quotes(code_map)
        assert failover_em["600519.SH"].source == "eastmoney"
        assert failover_em["600519.SH"].price == 1530.47

        # Eastmoney timeout -> seamless failover to Tencent
        tc_mode["fail"] = False
        em_mode["fail"] = True
        failover_tc = await comp.fetch_quotes(code_map)
        assert failover_tc["600519.SH"].source == "tencent"
        assert failover_tc["600519.SH"].price == 1530.50
    finally:
        await comp.aclose()


def test_parse_sina_payload_cn_hk_us() -> None:
    assert infer_sina_code("600519.SH", Market.CN, "sh600519") == "sh600519"
    assert infer_sina_code("00700.HK", Market.HK, "hk00700") == "hk00700"
    assert infer_sina_code("AAPL", Market.US, "usAAPL") == "gb_aapl"

    us_fields = [""] * 38
    us_fields[0] = "苹果"
    us_fields[1] = "341.4300"
    us_fields[3] = "2026-12-11 11:33:28"  # Beijing-time extended quote (must NOT override parts[25])
    us_fields[5] = "348.2000"
    us_fields[6] = "351.7800"
    us_fields[7] = "340.8700"
    us_fields[14] = "37.890000"
    us_fields[25] = "Dec 10 04:00PM EST"
    us_fields[26] = "352.2700"
    us_fields[29] = "2026"

    cn_fields = [""] * 34
    cn_fields[0] = "贵州茅台"
    cn_fields[1] = "1538.680"
    cn_fields[2] = "1525.520"
    cn_fields[3] = "1533.410"
    cn_fields[4] = "1538.680"
    cn_fields[5] = "1510.600"
    cn_fields[30] = "2026-12-11"
    cn_fields[31] = "11:30:00"

    hk_fields = [""] * 19
    hk_fields[0] = "TENCENT"
    hk_fields[1] = "腾讯控股"
    hk_fields[2] = "345.800"
    hk_fields[3] = "349.400"
    hk_fields[4] = "346.600"
    hk_fields[5] = "339.200"
    hk_fields[6] = "341.600"
    hk_fields[17] = "2026/12/11"
    hk_fields[18] = "11:07"

    raw_text = "\n".join(
        [
            f'var hq_str_sh600519="{",".join(cn_fields)}";',
            f'var hq_str_hk00700="{",".join(hk_fields)}";',
            f'var hq_str_gb_aapl="{",".join(us_fields)}";',
        ]
    )
    sina_map = {
        "sh600519": ("600519.SH", Market.CN),
        "hk00700": ("00700.HK", Market.HK),
        "gb_aapl": ("AAPL", Market.US),
    }
    parsed = parse_sina_payload(raw_text, sina_map, "2026-12-11T03:33:00+00:00")
    assert set(parsed.keys()) == {"600519.SH", "00700.HK", "AAPL"}
    assert parsed["600519.SH"].source == "sina"
    assert parsed["600519.SH"].price == 1533.41
    assert parsed["600519.SH"].as_of == "2026-12-11T11:30:00+08:00"
    assert parsed["00700.HK"].price == 341.6
    assert parsed["00700.HK"].as_of == "2026-12-11T11:07:00+08:00"
    assert parsed["AAPL"].price == 341.43
    assert parsed["AAPL"].prev_close == 352.27
    assert parsed["AAPL"].pe == 37.89
    assert parsed["AAPL"].as_of == "2026-12-10T16:00:00-05:00"


@pytest.mark.asyncio
async def test_composite_ref_client_3source_merge_and_cloud_failover() -> None:
    tc_body = "\n".join(
        [
            _make_tencent_line(
                "sh600519",
                name="贵州茅台",
                price="1533.41",
                prev_close="1525.52",
                open_p="1538.68",
                as_of="20261211113000",
                high="1538.68",
                low="1510.60",
                pe="23.2",
            ),
            _make_tencent_line(
                "hk00700",
                name="腾讯控股",
                price="341.60",
                prev_close="349.40",
                open_p="345.80",
                as_of="2026/12/11 11:15:00",
                high="346.60",
                low="339.20",
                pe="21.5",
            ),
        ]
    )
    em_payload = {
        "data": {
            "diff": [
                {
                    "f13": 1,
                    "f12": "600519",
                    "f14": "贵州茅台",
                    "f2": 1533.41,
                    "f17": 1538.68,
                    "f18": 1525.52,
                    "f15": 1538.68,
                    "f16": 1510.60,
                    "f124": 1796959800,  # 2026-12-11 11:30:00+08:00
                },
                {
                    "f13": 116,
                    "f12": "00700",
                    "f14": "腾讯控股",
                    "f2": 343.80,
                    "f17": 345.80,
                    "f18": 349.40,
                    "f15": 346.60,
                    "f16": 339.20,
                    "f124": 1796959810,  # 2026-12-11 11:30:10+08:00 real-time
                },
            ]
        }
    }
    cn_fields = [""] * 34
    cn_fields[0], cn_fields[1], cn_fields[2], cn_fields[3], cn_fields[4], cn_fields[5] = (
        "贵州茅台", "1538.68", "1525.52", "1533.41", "1538.68", "1510.60"
    )
    cn_fields[30], cn_fields[31] = "2026-12-11", "11:30:00"
    hk_fields = [""] * 19
    hk_fields[1], hk_fields[2], hk_fields[3], hk_fields[4], hk_fields[5], hk_fields[6] = (
        "腾讯控股", "345.80", "349.40", "346.60", "339.20", "341.60"
    )
    hk_fields[17], hk_fields[18] = "2026/12/11", "11:15"
    sina_body = "\n".join(
        [
            f'var hq_str_sh600519="{",".join(cn_fields)}";',
            f'var hq_str_hk00700="{",".join(hk_fields)}";',
        ]
    )

    state = {"tc_fail": False, "em_fail": False}

    def tc_handler(_req: httpx.Request) -> httpx.Response:
        if state["tc_fail"]:
            return httpx.Response(503, text="tc down")
        return httpx.Response(200, content=tc_body.encode("gb18030"))

    def em_handler(_req: httpx.Request) -> httpx.Response:
        if state["em_fail"]:
            raise httpx.ReadTimeout("em blocked")
        return httpx.Response(200, json=em_payload)

    def sn_handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=sina_body.encode("gb18030"))

    comp = CompositeRefClient(
        tencent=TencentRefClient(transport=httpx.MockTransport(tc_handler)),
        eastmoney=EastmoneyRefClient(transport=httpx.MockTransport(em_handler)),
        sina=SinaRefClient(transport=httpx.MockTransport(sn_handler)),
    )
    code_map = {
        "sh600519": ("600519.SH", Market.CN),
        "hk00700": ("00700.HK", Market.HK),
    }
    try:
        # 1. All 3 healthy -> CN gets 3-source label, HK gets real-time eastmoney (still keeps 3 peers)
        res_all = await comp.fetch_quotes(code_map)
        assert res_all["600519.SH"].source == "tencent+eastmoney+sina"
        assert len(res_all["600519.SH"].peers) == 3
        assert res_all["00700.HK"].source == "eastmoney"
        assert res_all["00700.HK"].price == 343.80
        assert len(res_all["00700.HK"].peers) == 3

        # 2. Eastmoney times out (Vercel overseas cloud IP) -> CN/HK keep dual-source tencent+sina
        state["em_fail"] = True
        res_cloud = await comp.fetch_quotes(code_map)
        assert res_cloud["600519.SH"].source == "tencent+sina"
        assert len(res_cloud["600519.SH"].peers) == 2
        assert res_cloud["00700.HK"].source == "tencent+sina"

        # 3. Both Tencent and Eastmoney fail -> seamless failover to Sina alone
        state["tc_fail"] = True
        res_sina = await comp.fetch_quotes(code_map)
        assert res_sina["600519.SH"].source == "sina"
        assert res_sina["600519.SH"].price == 1533.41
    finally:
        await comp.aclose()
