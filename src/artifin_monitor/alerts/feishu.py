from __future__ import annotations

import base64
import hashlib
import hmac
import time
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel

from artifin_monitor.models import AlertSeverity, Market, ProbeStatus, ProbeType

_CN_TZ = ZoneInfo("Asia/Shanghai")

_SEVERITY_TEMPLATE: dict[AlertSeverity, str] = {
    AlertSeverity.P1: "red",
    AlertSeverity.P2: "orange",
    AlertSeverity.RECOVERY: "green",
}

_SEVERITY_LABEL: dict[AlertSeverity, str] = {
    AlertSeverity.P1: "P1 严重告警",
    AlertSeverity.P2: "P2 预警",
    AlertSeverity.RECOVERY: "恢复通知",
}

_MARKET_LABEL_SHORT: dict[Market, str] = {
    Market.CN: "A股",
    Market.HK: "港股",
    Market.US: "美股",
}

_MARKET_LABEL_FULL: dict[Market, str] = {
    Market.CN: "A股 (CN)",
    Market.HK: "港股 (HK)",
    Market.US: "美股 (US)",
}

_PROBE_LABEL: dict[ProbeType, str] = {
    ProbeType.PLATFORM_STATUS: "平台状态",
    ProbeType.QUOTE: "实时行情",
    ProbeType.CALL_AUCTION: "集合竞价",
    ProbeType.DAILY_COMPLETENESS: "日线完整性",
    ProbeType.DAILY_TIMELINESS: "日线时效",
}

_STATUS_LABEL: dict[ProbeStatus, str] = {
    ProbeStatus.OK: "正常",
    ProbeStatus.DEGRADED: "降级",
    ProbeStatus.FAILED: "异常",
}

_ACTION_LABEL: dict[str, str] = {
    "fire": "首次触发",
    "escalate": "告警升级",
    "renotify": "持续提醒",
    "resolve": "故障恢复",
    "none": "无动作",
}


def format_market_label(market: Market | None, *, short: bool = False) -> str:
    """Format market enum as Chinese display label."""
    if market is None:
        return "全市场"
    mapping = _MARKET_LABEL_SHORT if short else _MARKET_LABEL_FULL
    return mapping.get(market, market.value)


def format_probe_label(probe_type: ProbeType) -> str:
    """Format probe type as Chinese display label."""
    return _PROBE_LABEL.get(probe_type, probe_type.value)


def format_status_label(status: ProbeStatus) -> str:
    """Format probe status as Chinese display label."""
    return _STATUS_LABEL.get(status, status.value)


def format_action_label(action: str) -> str:
    """Format alert state machine action as Chinese display label."""
    return _ACTION_LABEL.get(action, action)


def _format_cn_timestamp(occurred_at: str | None) -> str:
    if not occurred_at or not occurred_at.strip():
        return datetime.now(_CN_TZ).strftime("%Y-%m-%d %H:%M:%S (UTC+8)")
    cleaned = occurred_at.strip()
    try:
        parsed = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
    except ValueError:
        return cleaned
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(_CN_TZ).strftime("%Y-%m-%d %H:%M:%S (UTC+8)")


class FeishuSendResult(BaseModel):
    sent: bool
    dry_run: bool = False
    status_code: int | None = None
    error: str | None = None
    payload: dict[str, Any]


def sign_feishu_payload(timestamp: str | int, secret: str) -> str:
    """Compute Feishu custom bot webhook HMAC-SHA256 signature."""
    string_to_sign = f"{timestamp}\n{secret}"
    digest = hmac.new(string_to_sign.encode("utf-8"), b"", digestmod=hashlib.sha256).digest()
    return base64.b64encode(digest).decode("utf-8")


def build_feishu_card(
    *,
    title: str,
    severity: AlertSeverity,
    summary: str,
    issues: list[str] | None = None,
    metrics: dict[str, str] | None = None,
    dashboard_url: str = "http://localhost:8000",
    market: Market | None = None,
    probe_type: ProbeType | None = None,
    occurred_at: str | None = None,
    is_demo: bool = False,
) -> dict[str, Any]:
    """Build a Feishu interactive message card JSON payload."""
    template = _SEVERITY_TEMPLATE[severity]
    badge = _SEVERITY_LABEL[severity]
    demo_prefix = "[演示] " if is_demo else ""
    header_title = f"{demo_prefix}[{badge}] {title}"
    timestamp_str = _format_cn_timestamp(occurred_at)

    elements: list[dict[str, Any]] = [
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": f"**状态摘要**\n{summary}",
            },
        }
    ]

    meta_fields: list[dict[str, Any]] = []
    if market is not None:
        meta_fields.append(
            {
                "is_short": True,
                "text": {"tag": "lark_md", "content": f"**所属市场**\n{format_market_label(market)}"},
            }
        )
    if probe_type is not None:
        meta_fields.append(
            {
                "is_short": True,
                "text": {"tag": "lark_md", "content": f"**监控项**\n{format_probe_label(probe_type)}"},
            }
        )
    if metrics:
        for key, value in metrics.items():
            meta_fields.append(
                {
                    "is_short": True,
                    "text": {"tag": "lark_md", "content": f"**{key}**\n{value}"},
                }
            )
    if meta_fields:
        elements.append({"tag": "div", "fields": meta_fields})

    issue_list = issues or []
    if issue_list:
        bullets = "\n".join(f"- {item}" for item in issue_list[:10])
        if len(issue_list) > 10:
            bullets += f"\n- ... 另有 {len(issue_list) - 10} 条异常详情"
        elements.append({"tag": "hr"})
        elements.append(
            {
                "tag": "div",
                "text": {
                    "tag": "lark_md",
                    "content": f"**详细诊断**\n{bullets}",
                },
            }
        )

    if dashboard_url.strip():
        elements.append({"tag": "hr"})
        elements.append(
            {
                "tag": "action",
                "actions": [
                    {
                        "tag": "button",
                        "text": {"tag": "plain_text", "content": "查看数据监控看板"},
                        "type": "primary",
                        "url": dashboard_url.strip(),
                    }
                ],
            }
        )

    elements.append(
        {
            "tag": "note",
            "elements": [
                {
                    "tag": "plain_text",
                    "content": f"Artifin 数据状态监控 | {timestamp_str}",
                }
            ],
        }
    )

    return {
        "msg_type": "interactive",
        "card": {
            "config": {"wide_screen_mode": True, "enable_forward": True},
            "header": {
                "template": template,
                "title": {"tag": "plain_text", "content": header_title},
            },
            "elements": elements,
        },
    }


class FeishuNotifier:
    """Async Feishu custom bot webhook sender with optional HMAC signing and dry-run support."""

    def __init__(
        self,
        webhook_url: str = "",
        secret: str = "",
        timeout: float = 8.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._webhook_url = webhook_url.strip()
        self._secret = secret.strip()
        self._timeout = timeout
        self._transport = transport

    @property
    def is_configured(self) -> bool:
        return bool(self._webhook_url)

    async def send_card(
        self,
        card_payload: dict[str, Any],
        *,
        dry_run: bool = False,
        timestamp: int | None = None,
    ) -> FeishuSendResult:
        body = dict(card_payload)
        if self._secret:
            ts = str(timestamp if timestamp is not None else int(time.time()))
            body["timestamp"] = ts
            body["sign"] = sign_feishu_payload(ts, self._secret)

        if dry_run or not self._webhook_url:
            return FeishuSendResult(
                sent=False,
                dry_run=True,
                status_code=None,
                error=None if dry_run else "FEISHU_WEBHOOK_URL not configured (dry-run)",
                payload=body,
            )

        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                transport=self._transport,
            ) as client:
                response = await client.post(self._webhook_url, json=body)
        except httpx.HTTPError as exc:
            return FeishuSendResult(
                sent=False,
                dry_run=False,
                status_code=None,
                error=str(exc),
                payload=body,
            )

        if not (200 <= response.status_code < 300):
            return FeishuSendResult(
                sent=False,
                dry_run=False,
                status_code=response.status_code,
                error=f"HTTP {response.status_code}: {response.text[:200]}",
                payload=body,
            )

        try:
            resp_json = response.json()
        except ValueError:
            resp_json = {}

        code = resp_json.get("code", resp_json.get("StatusCode", 0))
        if code not in (0, None):
            return FeishuSendResult(
                sent=False,
                dry_run=False,
                status_code=response.status_code,
                error=f"Feishu error code {code}: {resp_json.get('msg') or resp_json.get('StatusMessage')}",
                payload=body,
            )

        return FeishuSendResult(
            sent=True,
            dry_run=False,
            status_code=response.status_code,
            error=None,
            payload=body,
        )
