"""HTTP API：4534 端口输出，全部接口必须携带 token=admin123456。"""
from __future__ import annotations

import json
import re
import threading
import time
import traceback
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

from .dataset import FlightDataset
from .util import fmt_utc, get_access_logger, get_logger, sha256_hex, utcnow

AIRPORT_PATH = re.compile(r"^/api/airports?/([^/]+)$", re.I)
AIRLINE_PATH = re.compile(r"^/api/airlines?/([^/]+)$", re.I)


class AppContext:
    def __init__(self, cfg: dict, dataset: FlightDataset | None = None, updater=None, scheduler=None):
        self.cfg = cfg
        self.log = get_logger("aeroatlas.api", cfg)
        self.access_logger = get_access_logger(cfg)
        self.updater = updater
        self.scheduler = scheduler
        self.lock = threading.RLock()
        self.dataset = dataset
        self.access_lock = threading.Lock()
        self.access_log: deque[dict] = deque(maxlen=1000)

    def record_call(self, entry: dict) -> None:
        """记录一次 API 调用（token 已脱敏）。"""
        with self.access_lock:
            self.access_log.append(entry)
        self.access_logger.info(
            "%s %s %s -> %s (%s ms) ua=%s",
            entry["method"],
            entry["client"],
            entry["path"],
            entry["status"],
            entry["duration_ms"],
            entry.get("user_agent", "")[:120],
        )

    def recent_calls(self, limit: int = 100) -> dict:
        with self.access_lock:
            entries = list(self.access_log)
        return {
            "buffered": len(entries),
            "returned": min(max(1, limit), len(entries)),
            "logs": list(reversed(entries))[: max(1, limit)],
        }

    def reload(self) -> FlightDataset:
        data_dir = Path(self.cfg["paths"]["data_dir"])
        with self.lock:
            raw_bytes = (data_dir / "flights.json").read_bytes()
            raw = json.loads(raw_bytes.decode("utf-8"))
            others_path = data_dir / "others.json"
            others = json.loads(others_path.read_text(encoding="utf-8")) if others_path.exists() else {}
            sha = sha256_hex(raw_bytes)
            if self.updater is not None and self.updater.state.get("last_sha256"):
                sha = self.updater.state["last_sha256"]
            self.dataset = FlightDataset(raw, others, sha)
            self.log.info("数据集已重新加载：%d 条航线", len(self.dataset.routes))
            return self.dataset

    def current(self) -> FlightDataset | None:
        with self.lock:
            return self.dataset


class APIHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "AeroAtlas/1.0"

    @property
    def ctx(self) -> AppContext:
        return self.server.ctx  # type: ignore[attr-defined]

    def log_message(self, fmt: str, *args) -> None:
        self.ctx.log.debug("HTTP %s - %s", self.address_string(), fmt % args)

    def _send(self, status: int, payload: dict) -> None:
        self._last_status = status
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Headers", "X-Token, Content-Type")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _unauthorized(self) -> None:
        self._send(
            403,
            {
                "code": 403,
                "error": "无权限",
                "message": "访问必须携带 token=admin123456，例如 /api/meta?token=admin123456",
            },
        )

    def _params(self) -> dict:
        query = parse_qs(urlsplit(self.path).query, keep_blank_values=True)
        return {key: values[0] for key, values in query.items() if values}

    def _authorized(self) -> bool:
        params = self._params()
        token = params.get("token") or self.headers.get("X-Token")
        return token == self.ctx.cfg["token"]

    def _path(self) -> str:
        path = urlsplit(self.path).path
        return path.rstrip("/") or "/"

    def _safe_path(self) -> str:
        """日志中移除 token，避免把凭据写进文件/控制台。"""
        parts = urlsplit(self.path)
        query = parse_qs(parts.query, keep_blank_values=True)
        query.pop("token", None)
        safe_query = urlencode({key: values[0] for key, values in query.items()})
        return parts.path + ("?" + safe_query if safe_query else "")

    def _finish_call(self, started: float, authorized: bool) -> None:
        forwarded = self.headers.get("X-Forwarded-For")
        client = forwarded.split(",")[0].strip() if forwarded else self.client_address[0]
        entry = {
            "time": fmt_utc(utcnow()),
            "method": self.command,
            "path": self._safe_path(),
            "client": client,
            "status": getattr(self, "_last_status", 500),
            "duration_ms": round((time.perf_counter() - started) * 1000, 2),
            "auth": "ok" if authorized else "denied",
            "user_agent": (self.headers.get("User-Agent") or "")[:200],
        }
        self.ctx.record_call(entry)

    def _dispatch(self, started: float) -> None:
        authorized = self._authorized()
        self._last_status = 200
        try:
            if not authorized:
                self._unauthorized()
                return
            if self.command == "GET":
                self._route_get()
            else:
                self._route_post()
        except Exception as exc:  # noqa: BLE001
            self.ctx.log.error("%s %s 失败: %s\n%s", self.command, self.path, exc, traceback.format_exc())
            self._send(500, {"code": 500, "error": "服务器内部错误", "message": str(exc)})
        finally:
            self._finish_call(started, authorized)

    def do_GET(self) -> None:  # noqa: N802
        self._dispatch(time.perf_counter())

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch(time.perf_counter())

    def _route_get(self) -> None:
        path = self._path()
        params = self._params()
        dataset = self.ctx.current()

        if path == "/":
            self._send(200, self._index())
            return
        if path in ("/api/health", "/api/status"):
            self._send(200, self._health(dataset))
            return
        if path == "/api/meta":
            if not dataset:
                return self._send(503, {"error": "数据集尚未加载"})
            self._send(200, dataset.meta())
            return
        if path in ("/api/routes", "/api/route"):
            if not dataset:
                return self._send(503, {"error": "数据集尚未加载"})
            return self._send(200, dataset.query_routes(params))
        if path == "/api/airports":
            if not dataset:
                return self._send(503, {"error": "数据集尚未加载"})
            return self._send(
                200,
                dataset.search_airports(
                    q=params.get("q"),
                    country=params.get("country"),
                    city=params.get("city"),
                    limit=int(params.get("limit", 50)),
                    offset=int(params.get("offset", 0)),
                    include_others=str(params.get("include_others", "false")).lower() in ("1", "true", "yes"),
                ),
            )
        match = AIRPORT_PATH.match(path)
        if match:
            if not dataset:
                return self._send(503, {"error": "数据集尚未加载"})
            detail = dataset.airport_detail(unquote(match.group(1)))
            return self._send(200, detail) if detail else self._send(404, {"error": "未找到该机场"})
        if path == "/api/airlines":
            if not dataset:
                return self._send(503, {"error": "数据集尚未加载"})
            return self._send(
                200,
                dataset.search_airlines(
                    q=params.get("q"),
                    limit=int(params.get("limit", 50)),
                    offset=int(params.get("offset", 0)),
                ),
            )
        match = AIRLINE_PATH.match(path)
        if match:
            if not dataset:
                return self._send(503, {"error": "数据集尚未加载"})
            detail = dataset.airline_detail(unquote(match.group(1)))
            return self._send(200, detail) if detail else self._send(404, {"error": "未找到该航司"})
        if path == "/api/airline":
            if not dataset:
                return self._send(503, {"error": "数据集尚未加载"})
            value = params.get("name") or params.get("id") or params.get("q")
            detail = dataset.airline_detail(value) if value else None
            return self._send(200, detail) if detail else self._send(404, {"error": "未找到该航司"})
        if path == "/api/countries":
            if not dataset:
                return self._send(503, {"error": "数据集尚未加载"})
            return self._send(200, dataset.list_countries(q=params.get("q"), limit=int(params.get("limit", 300))))
        if path == "/api/cities":
            if not dataset:
                return self._send(503, {"error": "数据集尚未加载"})
            return self._send(200, dataset.list_cities(q=params.get("q"), limit=int(params.get("limit", 100))))
        if path == "/api/admin/logs":
            return self._send(200, self.ctx.recent_calls(int(params.get("limit", 100))))
        if path in ("/api/admin/status", "/api/admin/state"):
            return self._send(200, self._admin_status())
        return self._send(404, {"code": 404, "error": "接口不存在", "path": path})

    def _route_post(self) -> None:
        path = self._path()
        if path == "/api/admin/pull":
            if not self.ctx.scheduler:
                return self._send(503, {"error": "调度器未启用"})
            self.ctx.scheduler.trigger()
            return self._send(202, {"code": 202, "message": "已触发数据检查/拉取，状态见 /api/admin/status"})
        if path == "/api/admin/reload":
            self.ctx.reload()
            return self._send(200, {"code": 200, "message": "数据集已从磁盘重新加载"})
        return self._send(404, {"code": 404, "error": "接口不存在", "path": path})

    def _index(self) -> dict:
        return {
            "project": self.ctx.cfg.get("project_name"),
            "domain": self.ctx.cfg.get("domain"),
            "auth": "所有接口必须带 token=admin123456（也可用请求头 X-Token）",
            "endpoints": [
                "GET /api/health",
                "GET /api/meta",
                "GET /api/routes?from=PEK&to=LAX",
                "GET /api/routes?country_from=CN&country_to=US",
                "GET /api/routes?airline=Air+China",
                "GET /api/airports?q=Beijing",
                "GET /api/airport/PEK",
                "GET /api/airlines?q=Delta",
                "GET /api/airline?name=Air+China",
                "GET /api/countries",
                "GET /api/cities?q=London",
                "GET /api/admin/status",
                "GET /api/admin/logs?limit=100",
                "POST /api/admin/pull",
                "POST /api/admin/reload",
            ],
        }

    def _health(self, dataset) -> dict:
        state = self.ctx.updater.status() if self.ctx.updater else {}
        return {
            "status": "ok" if dataset else "degraded",
            "project": self.ctx.cfg.get("project_name"),
            "data": dataset.meta() if dataset else None,
            "update": {
                "last_check_utc": state.get("last_check_utc"),
                "last_success_utc": state.get("last_success_utc"),
                "last_pull_utc": state.get("last_pull_utc"),
                "last_status": state.get("last_status"),
                "last_week_key": state.get("last_week_key"),
            },
        }

    def _admin_status(self) -> dict:
        state = self.ctx.updater.status() if self.ctx.updater else {}
        checks = None
        if self.ctx.updater:
            try:
                checks = self.ctx.updater.check_ready()
            except Exception as exc:  # noqa: BLE001
                checks = {"ready": None, "error": str(exc)}
        return {
            "state": state,
            "live_check": checks,
            "schedule": self.ctx.cfg.get("schedule"),
            "proxy": self.ctx.cfg.get("proxy_url"),
        }


def serve(ctx: AppContext, host: str, port: int) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), APIHandler)
    server.daemon_threads = True
    server.ctx = ctx  # type: ignore[attr-defined]
    return server
