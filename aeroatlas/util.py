"""通用工具：日志、HTTP（经 Clash 代理）、原子写入、SHA 计算。"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path

_LOG_CACHE: dict[str, logging.Logger] = {}
_OPENER_CACHE: dict[str, urllib.request.OpenerDirector] = {}


class FetchError(RuntimeError):
    """上游抓取失败。"""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso(value: str) -> datetime | None:
    """解析 GitHub 的 ISO-8601 时间（Z 结尾）。"""
    if not value:
        return None
    try:
        text = value.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except (ValueError, TypeError):
        return None


def fmt_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def git_blob_sha(data: bytes) -> str:
    """与 GitHub contents API 返回的 sha 一致：sha1('blob <len>\\0' + content)。"""
    header = b"blob " + str(len(data)).encode("ascii") + b"\x00"
    return hashlib.sha1(header + data).hexdigest()


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def get_logger(name: str, cfg: dict) -> logging.Logger:
    if name in _LOG_CACHE:
        return _LOG_CACHE[name]
    logger = logging.getLogger(name)
    logger.setLevel(getattr(logging, str(cfg.get("log_level", "INFO")).upper(), logging.INFO))
    logger.propagate = False

    fmt = logging.Formatter("%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s")
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    logger.addHandler(stream)

    try:
        log_dir = Path(cfg["paths"]["log_dir"])
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_dir / "aeroatlas.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)
    except OSError as exc:  # 只读目录时仍可 stdout 输出
        print(f"WARN: cannot create log file: {exc}", file=sys.stderr)

    _LOG_CACHE[name] = logger
    return logger


def get_access_logger(cfg: dict) -> logging.Logger:
    """独立的调用日志：同时输出到控制台和 logs/access.log。"""
    name = "aeroatlas.access"
    if name in _LOG_CACHE:
        return _LOG_CACHE[name]
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(fmt)
    logger.addHandler(stream)

    try:
        log_dir = Path(cfg["paths"]["log_dir"])
        log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_dir / "access.log", maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"
        )
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)
    except OSError as exc:
        print(f"WARN: cannot create access log: {exc}", file=sys.stderr)

    _LOG_CACHE[name] = logger
    return logger


def _opener(cfg: dict) -> urllib.request.OpenerDirector:
    proxy = str(cfg.get("proxy_url") or "").strip()
    key = proxy or "<direct>"
    if key in _OPENER_CACHE:
        return _OPENER_CACHE[key]
    if not proxy:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    elif proxy.lower().startswith("socks5"):
        raise FetchError(
            "socks5:// 代理不受 urllib 原生支持；Clash 的混合端口请写 http://127.0.0.1:7897"
        )
    else:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy})
        )
    _OPENER_CACHE[key] = opener
    return opener


def http_get(
    url: str,
    cfg: dict,
    headers: dict[str, str] | None = None,
    timeout: float | None = None,
) -> bytes:
    """带重试的 GET；代理由 config.json 的 proxy_url 指定（Clash 7897）。"""
    net = cfg.get("network", {})
    retries = max(1, int(net.get("retries", 3)))
    limit = float(timeout or net.get("timeout_seconds", 90))
    merged = {"User-Agent": net.get("user_agent", "AeroAtlas/1.0"), "Accept": "*/*"}
    merged.update(headers or {})
    opener = _opener(cfg)
    last_error: Exception | None = None
    for attempt in range(1, retries + 1):
        try:
            request = urllib.request.Request(url, headers=merged)
            with opener.open(request, timeout=limit) as response:
                return response.read()
        except Exception as exc:  # noqa: BLE001 - 网络异常种类较多，统一重试
            last_error = exc
            if attempt < retries:
                time.sleep(0.8 * attempt)
    raise FetchError(f"GET {url} 失败（重试 {retries} 次）: {last_error}")


def atomic_write_bytes(path: str | Path, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    with open(tmp, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, target)


def atomic_write_json(path: str | Path, payload: dict) -> None:
    atomic_write_bytes(path, (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
