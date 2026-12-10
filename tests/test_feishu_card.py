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
    expected_colors = {
        AlertSeverity.P1: "red",
        AlertSeverity.P2: "orange",
        AlertSeverity.RECOVERY: "green",
    }
    for severity, color in expected_colors.items():
        card = build_feishu_card(
            title="CN Quote Probe Alert",
            severity=severity,
            summary="2 symbols degraded",
            issues=["600519.SH: stale quote", "000001.SZ: high latency"],
            metrics={"Availability": "90.0%", "P95": "1620ms"},
            dashboard_url="https://monitor.example.com",
            market=Market.CN,
            probe_type=ProbeType.QUOTE,
            is_demo=False,
        )
        assert card["msg_type"] == "interactive"
        assert card["card"]["header"]["template"] == color
        elements = card["card"]["elements"]
        action_blocks = [el for el in elements if el.get("tag") == "action"]
        assert len(action_blocks) == 1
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
