"""更新检查与拉取：只在上游 Weekly data rebuild 完成后拉取数据。

检测链（无需 GitHub API Token、不受 API 限流影响）：
  1. commits/main.atom?path=data/flights.json  -> 最新 "Weekly data rebuild" 提交时间与说明
  2. Actions 工作流页面 -> 本周运行是否已完成且成功
  3. raw.githubusercontent.com 下载的数据 -> 自行计算 git blob sha 判断是否真有变化
"""
from __future__ import annotations

import html
import json
import re
import threading
import xml.etree.ElementTree as ET
from datetime import timedelta
from pathlib import Path

from .util import (
    FetchError,
    atomic_write_bytes,
    atomic_write_json,
    fmt_utc,
    git_blob_sha,
    http_get,
    parse_iso,
    sha256_hex,
    utcnow,
)

ATOM_NS = "{http://www.w3.org/2005/Atom}"
COMMIT_RE = re.compile(r"Grit::Commit/([0-9a-f]{40})")
RUN_RE = re.compile(
    r'"id":"(\d+)".{0,400}?"state":\{"status":"([A-Z_]+)","conclusion":(null|"[A-Z_]+")\}'
    r'.{0,200}?"createdAt":\{"timestamp":"([^"]+)"',
    re.S,
)
TAG_RE = re.compile(r"<[^>]+>")


def parse_atom(raw: bytes) -> list[dict]:
    """解析提交 Atom，返回按时间倒序的提交列表。"""
    root = ET.fromstring(raw)
    entries = []
    for entry in root.findall(f"{ATOM_NS}entry"):
        entry_id = entry.findtext(f"{ATOM_NS}id") or ""
        match = COMMIT_RE.search(entry_id)
        content = entry.findtext(f"{ATOM_NS}content") or ""
        changes = TAG_RE.sub("", html.unescape(content)).strip()
        entries.append(
            {
                "sha": match.group(1) if match else "",
                "title": " ".join((entry.findtext(f"{ATOM_NS}title") or "").split()),
                "updated": parse_iso(entry.findtext(f"{ATOM_NS}updated") or ""),
                "changes": changes[:2000],
            }
        )
    return entries


def parse_actions_page(raw: bytes) -> list[dict]:
    """从 GitHub Actions 页面内嵌 JSON 中提取运行结果（无需 API）。"""
    text = raw.decode("utf-8", "replace")
    runs = []
    for run_id, status, conclusion, created in RUN_RE.findall(text):
        runs.append(
            {
                "id": run_id,
                "status": status,
                "conclusion": None if conclusion == "null" else conclusion.strip('"'),
                "created_at": parse_iso(created),
            }
        )
    return runs


def week_anchor(now, hour: int, minute: int):
    """本周锚点：周一 06:17 UTC（或配置的其他时间）。"""
    monday = now.astimezone(now.tzinfo) - timedelta(days=now.weekday())
    return monday.replace(hour=hour, minute=minute, second=0, microsecond=0)


def week_key(now) -> str:
    iso = now.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def validate_flights(data: dict) -> None:
    for key in ("airports", "routes", "airlines", "countries", "sources"):
        if not isinstance(data.get(key), (dict, list)) or not data[key]:
            raise ValueError(f"数据缺少关键字段或为空: {key}")
    airports = data["airports"]
    n = len(airports["code"])
    for key in ("name", "city", "country", "lat", "lon"):
        if key in airports and len(airports[key]) != n:
            raise ValueError(f"airports.{key} 长度 {len(airports[key])} != code 长度 {n}")
    routes = data["routes"]
    m = len(routes["a"])
    for key in ("b", "ab", "ba", "al", "src"):
        if key not in routes or len(routes[key]) != m:
            raise ValueError(f"routes.{key} 长度与 routes.a 不一致")
    airline_count = len(data["airlines"])
    for i in range(m):
        a_i, b_i = routes["a"][i], routes["b"][i]
        if not (0 <= a_i < n and 0 <= b_i < n):
            raise ValueError(f"route {i} 的机场下标越界: {a_i}, {b_i}")
        if routes["ab"][i] < 0 or routes["ba"][i] < 0:
            raise ValueError(f"route {i} 的旅客数异常")
        for airline_id in routes["al"][i] or []:
            if not (0 <= airline_id < airline_count):
                raise ValueError(f"route {i} 的航司下标越界: {airline_id}")


def validate_others(data: dict) -> None:
    n = len(data.get("code", []))
    if not n:
        raise ValueError("others.json 没有机场代码")
    for key in ("name", "city", "country", "lat", "lon"):
        if key in data and len(data[key]) != n:
            raise ValueError(f"others.{key} 长度与 code 不一致")


class Updater:
    def __init__(self, cfg: dict, logger, on_data_updated=None):
        self.cfg = cfg
        self.log = logger
        self.on_data_updated = on_data_updated
        self.lock = threading.RLock()
        self.state_dir = Path(cfg["paths"]["state_dir"])
        self.state_file = self.state_dir / "update_state.json"
        self.data_dir = Path(cfg["paths"]["data_dir"])
        self.state = self._load_state()

    def _load_state(self) -> dict:
        if self.state_file.exists():
            try:
                return json.loads(self.state_file.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                self.log.warning("状态文件损坏，将重建: %s", exc)
        state = {
            "project": self.cfg.get("project_name"),
            "last_check_utc": None,
            "last_success_utc": None,
            "last_pull_utc": None,
            "last_week_key": None,
            "last_commit_sha": None,
            "last_commit_time": None,
            "last_blob_sha": None,
            "last_sha256": None,
            "last_run": None,
            "last_changes": None,
            "last_status": "never_checked",
            "history": [],
        }
        local = self.data_dir / "flights.json"
        if local.exists():
            payload = local.read_bytes()
            state["last_blob_sha"] = git_blob_sha(payload)
            state["last_sha256"] = sha256_hex(payload)
            state["last_status"] = "bootstrapped_from_local"
        return state

    def _save_state(self) -> None:
        atomic_write_json(self.state_file, self.state)

    def _url(self, path: str) -> str:
        return self.cfg["upstream"]["raw_base"].rstrip("/") + "/" + path.lstrip("/")

    def _fetch_blobs(self) -> dict[str, bytes]:
        blobs = {}
        for path in self.cfg["upstream"]["data_files"]:
            blobs[path] = http_get(self._url(path), self.cfg)
        return blobs

    def check_ready(self, now=None) -> dict:
        """判断上游本周数据是否已完成更新。"""
        now = now or utcnow()
        upstream = self.cfg["upstream"]
        schedule = self.cfg["schedule"]
        anchor = week_anchor(
            now,
            int(schedule.get("upstream_rebuild_hour_utc", 6)),
            int(schedule.get("upstream_rebuild_minute_utc", 17)),
        )
        prefix = str(upstream.get("commit_title_prefix", "Weekly data rebuild")).lower()

        entries = parse_atom(http_get(upstream["atom_url"], self.cfg))
        weekly = [e for e in entries if e["title"].lower().startswith(prefix)]
        latest = weekly[0] if weekly else None
        commit_ok = bool(
            latest and latest["updated"] and latest["updated"] >= anchor
        )

        run_info = None
        try:
            runs = parse_actions_page(http_get(upstream["actions_url"], self.cfg))
            week_runs = [r for r in runs if r["created_at"] and r["created_at"] >= anchor]
            run_info = week_runs[0] if week_runs else None
            if run_info:
                run_info = dict(run_info, created_at=fmt_utc(run_info["created_at"]))
        except FetchError as exc:
            self.log.warning("Actions 页面读取失败，仅依据提交判断: %s", exc)

        result = {
            "ready": False,
            "reason": "pending",
            "week_key": week_key(now),
            "anchor_utc": fmt_utc(anchor),
            "commit_sha": latest["sha"] if latest else None,
            "commit_time": fmt_utc(latest["updated"]) if latest and latest["updated"] else None,
            "changes": latest["changes"] if latest else None,
            "run": run_info,
        }
        if commit_ok:
            result.update(ready=True, reason="commit_published")
        elif run_info and run_info.get("status") != "WORKFLOW_RUN_STATUS_COMPLETED":
            result.update(reason="workflow_running")
        elif run_info and run_info.get("conclusion") == "WORKFLOW_RUN_CONCLUSION_SUCCESS":
            # 构建成功但数据无变化（工作流只有 git diff 非空才提交）：视为已更新完成。
            result.update(ready=True, reason="workflow_success_no_data_change")
        elif run_info and run_info.get("conclusion") == "WORKFLOW_RUN_CONCLUSION_FAILURE":
            result.update(reason="workflow_failed")
        else:
            result.update(reason="no_new_commit_yet")
        return result

    def pull(self, force: bool = False, now=None) -> dict:
        """检查并完成拉取；未更新则只记录状态并返回 waiting。"""
        now = now or utcnow()
        with self.lock:
            check = self.check_ready(now)
            self.state["last_check_utc"] = fmt_utc(now)
            self.state["last_run"] = check.get("run")
            if not check["ready"] and not force:
                self.state["last_status"] = "waiting_for_upstream"
                self._save_state()
                return {"status": "waiting", "check": check}

            try:
                blobs = self._fetch_blobs()
            except FetchError as exc:
                self.state["last_status"] = "download_failed"
                self._save_state()
                raise

            primary_path = "data/flights.json"
            primary = blobs.get(primary_path)
            if primary is None:
                raise FetchError("上游缺少 data/flights.json")
            remote_sha = git_blob_sha(primary)
            unchanged = remote_sha == self.state.get("last_blob_sha") and not force
            if unchanged:
                self.state.update(
                    last_success_utc=fmt_utc(now),
                    last_week_key=check["week_key"],
                    last_commit_sha=check.get("commit_sha"),
                    last_commit_time=check.get("commit_time"),
                    last_changes=check.get("changes"),
                    last_status="unchanged",
                )
                self._append_history(now, "unchanged", check, remote_sha)
                self._save_state()
                return {"status": "unchanged", "check": check, "blob_sha": remote_sha}

            validate_flights(json.loads(primary))
            for path, payload in blobs.items():
                if path != primary_path:
                    if path.endswith("others.json"):
                        validate_others(json.loads(payload))
                    atomic_write_bytes(self.data_dir / Path(path).name, payload)
            atomic_write_bytes(self.data_dir / "flights.json", primary)

            self.state.update(
                last_success_utc=fmt_utc(now),
                last_pull_utc=fmt_utc(now),
                last_week_key=check["week_key"],
                last_commit_sha=check.get("commit_sha"),
                last_commit_time=check.get("commit_time"),
                last_blob_sha=remote_sha,
                last_sha256=sha256_hex(primary),
                last_changes=check.get("changes"),
                last_status="updated",
            )
            self._append_history(now, "updated", check, remote_sha)
            self._save_state()
            self.log.info(
                "数据已更新 week=%s commit=%s sha=%s changes=%s",
                check["week_key"],
                check.get("commit_sha"),
                remote_sha[:12],
                (check.get("changes") or "").replace("\n", " ")[:180],
            )
            if self.on_data_updated:
                self.on_data_updated()
            return {
                "status": "updated",
                "check": check,
                "blob_sha": remote_sha,
                "sha256": self.state["last_sha256"],
                "bytes": len(primary),
            }

    def _append_history(self, now, status: str, check: dict, blob_sha: str) -> None:
        history = self.state.setdefault("history", [])
        history.insert(
            0,
            {
                "time": fmt_utc(now),
                "status": status,
                "week": check.get("week_key"),
                "commit_sha": check.get("commit_sha"),
                "blob_sha": blob_sha,
                "reason": check.get("reason"),
            },
        )
        self.state["history"] = history[:30]

    def status(self) -> dict:
        keys = (
            "last_check_utc",
            "last_success_utc",
            "last_pull_utc",
            "last_week_key",
            "last_commit_sha",
            "last_commit_time",
            "last_blob_sha",
            "last_sha256",
            "last_changes",
            "last_status",
            "last_run",
        )
        return {key: self.state.get(key) for key in keys}
