from __future__ import annotations

import base64
import hashlib
import hmac
import json

import httpx
import pytest

from artifin_monitor.alerts.feishu import (
    FeishuNotifier,
    build_feishu_card,
    sign_feishu_payload,
)
from artifin_monitor.models import AlertSeverity, Market, ProbeType


def test_build_feishu_card_templates_and_structure() -> None:
    expected = {
        AlertSeverity.P1: ("red", "P1 严重告警"),
        AlertSeverity.P2: ("orange", "P2 预警"),
        AlertSeverity.RECOVERY: ("green", "恢复通知"),
    }
    for severity, (color, badge) in expected.items():
        card = build_feishu_card(
            title="A股实时行情异常",
            severity=severity,
            summary="2 个标的处于降级状态",
            issues=["600519.SH：行情时间戳过旧", "000001.SZ：请求延迟偏慢"],
            metrics={"可用率": "90.0%", "P95 延迟": "1620ms"},
            dashboard_url="https://monitor.example.com",
            market=Market.CN,
            probe_type=ProbeType.QUOTE,
            occurred_at="2026-12-10T02:30:00+00:00",
            is_demo=False,
        )
        assert card["msg_type"] == "interactive"
        header = card["card"]["header"]
        assert header["template"] == color
        assert header["title"]["content"] == f"[{badge}] A股实时行情异常"

        elements = card["card"]["elements"]
        serialized = json.dumps(elements, ensure_ascii=False)
        assert "**状态摘要**" in serialized
        assert "**所属市场**\\nA股 (CN)" in serialized
        assert "**监控项**\\n实时行情" in serialized
        assert "**详细诊断**" in serialized
        assert "Artifin 数据状态监控 | 2026-12-10 10:30:00 (UTC+8)" in serialized

        action_blocks = [el for el in elements if el.get("tag") == "action"]
        assert len(action_blocks) == 1
        assert action_blocks[0]["actions"][0]["text"]["content"] == "查看数据监控看板"
        assert action_blocks[0]["actions"][0]["url"] == "https://monitor.example.com"


def test_sign_feishu_payload_matches_hmac_sha256_spec() -> None:
    ts = "1733800000"
    secret = "test_feishu_secret"
    expected = base64.b64encode(
        hmac.new(f"{ts}\n{secret}".encode("utf-8"), b"", digestmod=hashlib.sha256).digest()
    ).decode("utf-8")
    assert sign_feishu_payload(ts, secret) == expected


@pytest.mark.asyncio
async def test_feishu_notifier_dry_run_and_signed_delivery() -> None:
    card = build_feishu_card(
        title="Test",
        severity=AlertSeverity.P2,
        summary="Test summary",
        dashboard_url="http://localhost:8000",
    )

    # Empty webhook URL runs as dry-run without making network requests.
    dry_notifier = FeishuNotifier(webhook_url="", secret="")
    dry_res = await dry_notifier.send_card(card)
    assert dry_res.dry_run is True
    assert dry_res.sent is False
    assert dry_res.payload["msg_type"] == "interactive"

    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"code": 0, "msg": "success"})

    notifier = FeishuNotifier(
        webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/test-hook",
        secret="my-secret",
        transport=httpx.MockTransport(handler),
    )
    send_res = await notifier.send_card(card, timestamp=1733800123)
    assert send_res.sent is True
    assert send_res.dry_run is False
    assert send_res.status_code == 200
    body = captured["body"]
    assert isinstance(body, dict)
    assert body["timestamp"] == "1733800123"
    assert body["sign"] == sign_feishu_payload("1733800123", "my-secret")

    # Upstream Feishu API non-zero error code reports failure.
    err_notifier = FeishuNotifier(
        webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/test-hook",
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(200, json={"code": 19021, "msg": "sign match fail"})
        ),
    )
    err_res = await err_notifier.send_card(card)
    assert err_res.sent is False
    assert err_res.error is not None and "19021" in err_res.error
