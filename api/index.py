from __future__ import annotations

import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent.parent
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from artifin_monitor.api import create_app
from artifin_monitor.config import AppSettings

_default_db = "/tmp/artifin_monitor.db" if os.environ.get("VERCEL") else "data/monitor.db"
_settings = AppSettings(
    enable_scheduler=False,
    sqlite_db_path=os.environ.get("SQLITE_DB_PATH", _default_db),
    monitor_config_path=str(_ROOT / "config" / "monitors.yaml"),
)
app = create_app(_settings, init_on_startup=False)
