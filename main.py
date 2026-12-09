#!/usr/bin/env python3
"""AeroAtlas 入口：启动 4534 查询 API，并按 UTC 周一计划检查上游数据。

常用命令：
  python main.py                         # 启动 API + 定时调度
  python main.py --check-now             # 立即检查一次（未更新只记录，不等待）
  python main.py --pull-now              # 立即检查并等待拉取完成
  python main.py --pull-now --force      # 忽略上游状态，强制重拉并覆盖本地数据
  python main.py --port 4534 --proxy http://127.0.0.1:7897
"""
from __future__ import annotations

import argparse
import json
import signal
import sys

from aeroatlas.api import AppContext, serve
from aeroatlas.config import load_config
from aeroatlas.scheduler import Scheduler
from aeroatlas.updater import Updater
from aeroatlas.util import get_logger


def build(args) -> tuple[AppContext, Updater, Scheduler]:
    cfg = load_config(args.config)
    if args.port is not None:
        cfg["listen_port"] = args.port
    if args.proxy is not None:
        cfg["proxy_url"] = args.proxy
    logger = get_logger("aeroatlas", cfg)
    ctx = AppContext(cfg)

    def on_data_updated() -> None:
        ctx.reload()

    updater = Updater(cfg, logger, on_data_updated)
    ctx.updater = updater
    ctx.reload()
    scheduler = Scheduler(cfg, updater, logger)
    ctx.scheduler = scheduler
    return ctx, updater, scheduler


def main() -> int:
    parser = argparse.ArgumentParser(description="AeroAtlas - Flight Atlas 镜像与航线 API")
    parser.add_argument("--config", help="config.json 路径")
    parser.add_argument("--port", type=int, help="覆盖监听端口（默认 4534）")
    parser.add_argument("--proxy", help="覆盖代理地址（默认 http://127.0.0.1:7897）")
    parser.add_argument("--check-now", action="store_true", help="立即检查一次，不等待")
    parser.add_argument("--pull-now", action="store_true", help="立即检查并等待拉取完成")
    parser.add_argument("--force", action="store_true", help="配合 --pull-now 强制重拉")
    parser.add_argument("--no-scheduler", action="store_true", help="只启动 API，不启动定时任务")
    args = parser.parse_args()

    ctx, updater, scheduler = build(args)
    cfg = ctx.cfg

    if args.check_now or args.pull_now:
        result = updater.pull(force=args.force)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result.get("status") in ("updated", "unchanged") else 1

    if not args.no_scheduler:
        scheduler.start()

    server = serve(ctx, cfg["listen_host"], int(cfg["listen_port"]))
    ctx.log.info(
        "API 已启动: http://%s:%s/?token=%s  域名: https://%s",
        cfg["listen_host"],
        cfg["listen_port"],
        cfg["token"],
        cfg["domain"],
    )
    print(f"AeroAtlas API listening on {cfg['listen_host']}:{cfg['listen_port']}")
    print(f"Domain (via EO): https://{cfg['domain']}")
    print(f"Access: /api/meta?token={cfg['token']}")

    def handle_signal(signum, frame):  # noqa: ARG001
        ctx.log.info("收到信号 %s，准备退出", signum)
        scheduler.stop()
        server.shutdown()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, handle_signal)
        except ValueError:
            pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        scheduler.stop()
        server.server_close()
        ctx.log.info("AeroAtlas 已停止")
    return 0


if __name__ == "__main__":
    sys.exit(main())
