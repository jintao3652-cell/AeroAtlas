#!/usr/bin/env python3
"""离线冒烟测试：不访问网络，仅验证鉴权、索引与主要 API。"""
from __future__ import annotations

import json
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from aeroatlas.api import AppContext, serve  # noqa: E402
from aeroatlas.config import load_config  # noqa: E402
from aeroatlas.updater import parse_atom, parse_actions_page, week_anchor  # noqa: E402
from aeroatlas.util import git_blob_sha, parse_iso  # noqa: E402


def main() -> int:
    cfg = load_config()
    ctx = AppContext(cfg)
    ctx.reload()
    server = serve(ctx, "127.0.0.1", 0)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, name="smoke-http", daemon=True).start()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(path: str, token: bool = True, method: str = "GET"):
        url = f"http://127.0.0.1:{port}{path}"
        if token:
            url += ("&" if "?" in url else "?") + "token=admin123456"
        request = urllib.request.Request(url, method=method, data=b"" if method == "POST" else None)
        try:
            with opener.open(request, timeout=10) as response:
                return response.status, json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    checks = []

    def check(name, condition, detail=""):
        checks.append((name, bool(condition), detail))
        print(("PASS " if condition else "FAIL ") + name + (f" -- {detail}" if detail else ""))

    status, payload = call("/api/meta", token=False)
    check("无 token 返回无权限", status == 403 and payload.get("error") == "无权限", str(payload)[:120])

    status, payload = call("/api/meta")
    check("meta 返回航线数量", status == 200 and payload["counts"]["routes"] > 30000, str(payload.get("counts"))[:120])
    check("数据 SHA256 存在", bool(payload.get("data_sha256")))

    status, payload = call("/api/routes?from=PEK&to=LAX&limit=5")
    codes = {frozenset((r["from"]["code"], r["to"]["code"])) for r in payload.get("routes", [])}
    check("机场到机场航线", status == 200 and frozenset(("PEK", "LAX")) in codes, f"total={payload.get('summary',{}).get('total_routes')}")

    status, payload = call("/api/routes?country_from=CN&country_to=US&limit=3")
    check("国家到国家航线", status == 200 and payload["summary"]["total_routes"] > 0, f"total={payload['summary']['total_routes']}")

    status, payload = call("/api/routes?airline=Air+China&limit=3")
    check("航司网络查询", status == 200 and payload["summary"]["total_routes"] > 0, f"total={payload['summary']['total_routes']}")

    status, payload = call("/api/routes?from=PEK&to=JFK&connections=1&connections_limit=3")
    check("中转航段查询", status == 200 and "connections" in payload and len(payload["connections"]) > 0, f"connections={len(payload.get('connections',[]))}")

    status, payload = call("/api/airport/PEK")
    check("机场详情", status == 200 and payload["code"] == "PEK", payload.get("name", ""))

    status, payload = call("/api/airlines?q=Delta&limit=10")
    check("航司搜索", status == 200 and payload["total"] > 0, str(payload.get("total")))

    status, payload = call("/api/countries?q=China")
    check("国家搜索", status == 200 and payload["total"] > 0, str(payload.get("total")))

    status, payload = call("/api/admin/reload", method="POST")
    check("重载数据集", status == 200 and payload.get("code") == 200)

    status, payload = call("/api/admin/logs?limit=50")
    logs = payload.get("logs", [])
    check("调用日志可查询", status == 200 and len(logs) >= 5, f"buffered={payload.get('buffered')}")
    check("调用日志脱敏 token", all("token=" not in item.get("path", "") for item in logs), str(logs[0].get("path"))[:100] if logs else "empty")
    check("调用日志含授权失败记录", any(item.get("auth") == "denied" and item.get("status") == 403 for item in logs))
    check("调用日志含耗时字段", all("duration_ms" in item for item in logs))

    atom = b"""<feed xmlns="http://www.w3.org/2005/Atom"><entry>
    <id>tag:github.com,2008:Grit::Commit/abcdef0123456789abcdef0123456789abcdef01</id>
    <title>Weekly data rebuild</title><updated>2026-12-07T20:30:38Z</updated>
    <content type="html">&lt;pre&gt;12 routes added&lt;/pre&gt;</content></entry></feed>"""
    entries = parse_atom(atom)
    check(
        "Atom 解析",
        len(entries) == 1 and entries[0]["sha"].startswith("abcdef") and "12 routes" in entries[0]["changes"],
        str(entries[0])[:120] if entries else "empty",
    )
    runs = parse_actions_page(
        b'{"id":"123","state":{"status":"WORKFLOW_RUN_STATUS_COMPLETED",'
        b'"conclusion":"WORKFLOW_RUN_CONCLUSION_SUCCESS"},"createdAt":{"timestamp":"2026-12-07T19:33:54Z"}}'
    )
    check("Actions 状态解析", len(runs) == 1 and runs[0]["conclusion"] == "WORKFLOW_RUN_CONCLUSION_SUCCESS", str(runs)[:120])

    local = (ROOT / "data" / "flights.json").read_bytes()
    check("git blob SHA 与上游一致", git_blob_sha(local) == "840a0ad537b76725711adde207c26b604c1bdf66", git_blob_sha(local))
    monday = parse_iso("2026-12-07T06:17:00Z")
    anchor = week_anchor(parse_iso("2026-12-09T12:00:00Z"), 6, 17)
    check("周一 06:17 UTC 锚点", anchor == monday, str(anchor))

    server.shutdown()
    server.server_close()
    failed = [name for name, ok, _ in checks if not ok]
    print(f"\n{len(checks) - len(failed)}/{len(checks)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
