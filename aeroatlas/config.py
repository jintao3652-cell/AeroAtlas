"""配置加载：config.json 为基准，环境变量可覆盖关键项。

环境变量：
  AEROATLAS_TOKEN       访问令牌（默认 admin123456）
  AEROATLAS_PROXY       代理地址（默认 http://127.0.0.1:7897）
  AEROATLAS_PORT        监听端口（默认 4534）
  AEROATLAS_POLL_MINUTES 未更新时的复查间隔（默认 30）
  AEROATLAS_LOG_LEVEL   日志级别（默认 INFO）
"""
from __future__ import annotations

import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEFAULTS = {
    "project_name": "AeroAtlas",
    "domain": "aeroatlas.cnrpg.top",
    "token": "admin123456",
    "listen_host": "0.0.0.0",
    "listen_port": 4534,
    "proxy_url": "http://127.0.0.1:7897",
    "upstream": {
        "repo": "tjaffee99/flights",
        "branch": "main",
        "raw_base": "https://raw.githubusercontent.com/tjaffee99/flights/main",
        "atom_url": "https://github.com/tjaffee99/flights/commits/main.atom?path=data/flights.json",
        "actions_url": "https://github.com/tjaffee99/flights/actions/workflows/rebuild.yml",
        "data_files": ["data/flights.json", "data/others.json"],
        "commit_title_prefix": "Weekly data rebuild",
    },
    "schedule": {
        "pull_day": "Monday",
        "pull_hour_utc": 7,
        "pull_minute_utc": 0,
        "upstream_rebuild_hour_utc": 6,
        "upstream_rebuild_minute_utc": 17,
        "poll_interval_minutes": 30,
        "max_wait_hours": 24,
        "catch_up_on_start": True,
    },
    "network": {
        "timeout_seconds": 90,
        "retries": 3,
        "user_agent": "AeroAtlas/1.0 (+https://aeroatlas.cnrpg.top)",
    },
    "paths": {
        "data_dir": "data",
        "state_dir": "state",
        "log_dir": "logs",
    },
    "log_level": "INFO",
}


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_config(path: str | Path | None = None) -> dict:
    cfg = json.loads(json.dumps(DEFAULTS))
    config_path = Path(path) if path else ROOT / "config.json"
    if config_path.exists():
        cfg = _deep_merge(cfg, json.loads(config_path.read_text(encoding="utf-8")))

    if os.getenv("AEROATLAS_TOKEN"):
        cfg["token"] = os.environ["AEROATLAS_TOKEN"]
    if os.getenv("AEROATLAS_PROXY"):
        cfg["proxy_url"] = os.environ["AEROATLAS_PROXY"]
    if os.getenv("AEROATLAS_PORT"):
        cfg["listen_port"] = int(os.environ["AEROATLAS_PORT"])
    if os.getenv("AEROATLAS_POLL_MINUTES"):
        cfg["schedule"]["poll_interval_minutes"] = int(os.environ["AEROATLAS_POLL_MINUTES"])
    if os.getenv("AEROATLAS_LOG_LEVEL"):
        cfg["log_level"] = os.environ["AEROATLAS_LOG_LEVEL"]

    cfg["_root"] = str(ROOT)
    for key in ("data_dir", "state_dir", "log_dir"):
        value = Path(cfg["paths"][key])
        cfg["paths"][key] = str(value if value.is_absolute() else ROOT / value)
    return cfg
