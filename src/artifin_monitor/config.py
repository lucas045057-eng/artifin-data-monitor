from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

from artifin_monitor.models import MonitorConfig


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    arti_data_base_url: str = Field(default="https://data.artifin.ai")
    arti_data_api_key: str = Field(default="")
    feishu_webhook_url: str = Field(default="")
    feishu_webhook_secret: str = Field(default="")
    dashboard_public_url: str = Field(default="http://localhost:8000")
    monitor_config_path: str = Field(default="config/monitors.yaml")
    sqlite_db_path: str = Field(default="data/monitor.db")
    enable_scheduler: bool = Field(default=True)
    alert_cooldown_minutes: int = Field(default=30)
    consecutive_failures_to_alert: int = Field(default=1)
    admin_api_token: str = Field(default="")
    host: str = Field(default="0.0.0.0")
    port: int = Field(default=8000)

    @property
    def has_api_key(self) -> bool:
        return bool(self.arti_data_api_key.strip())

    @property
    def has_feishu_webhook(self) -> bool:
        return bool(self.feishu_webhook_url.strip())


def load_monitor_config(path: str | Path) -> MonitorConfig:
    config_path = Path(path)
    if not config_path.is_absolute():
        candidates = (
            Path.cwd() / config_path,
            Path("/app") / config_path,
            Path(__file__).resolve().parents[2] / config_path,
        )
        for candidate in candidates:
            if candidate.exists():
                config_path = candidate
                break
        else:
            config_path = candidates[-1]
    with config_path.open("r", encoding="utf-8") as fh:
        raw = yaml.safe_load(fh) or {}
    return MonitorConfig.model_validate(raw)
