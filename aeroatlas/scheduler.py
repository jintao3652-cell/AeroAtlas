"""UTC 定时任务：每周一 07:00 检查；上游未更新则每 30 分钟复查一次。"""
from __future__ import annotations

import threading
from datetime import timedelta

from .updater import week_key
from .util import fmt_utc, utcnow


class Scheduler:
    def __init__(self, cfg: dict, updater, logger, stop_event: threading.Event | None = None):
        self.cfg = cfg
        self.updater = updater
        self.log = logger
        self.stop_event = stop_event or threading.Event()
        self.thread: threading.Thread | None = None
        self.last_attempt_week: str | None = None
        self.running = False

    def next_target(self, now):
        schedule = self.cfg["schedule"]
        target = (now - timedelta(days=now.weekday())).replace(
            hour=int(schedule.get("pull_hour_utc", 7)),
            minute=int(schedule.get("pull_minute_utc", 0)),
            second=0,
            microsecond=0,
        )
        if target <= now:
            target += timedelta(weeks=1)
        return target

    def start(self) -> None:
        if self.running:
            return
        self.running = True
        self.thread = threading.Thread(target=self._loop, name="aeroatlas-scheduler", daemon=True)
        self.thread.start()
        self.log.info(
            "调度器已启动：每周一 %02d:%02d UTC 检查，未完成时每 %s 分钟复查",
            self.cfg["schedule"].get("pull_hour_utc", 7),
            self.cfg["schedule"].get("pull_minute_utc", 0),
            self.cfg["schedule"].get("poll_interval_minutes", 30),
        )

    def stop(self) -> None:
        self.stop_event.set()
        self.running = False

    def _loop(self) -> None:
        while not self.stop_event.is_set():
            now = utcnow()
            schedule = self.cfg["schedule"]
            target = self.next_target(now)
            if schedule.get("catch_up_on_start", True) and now.weekday() == 0:
                weekly_target = (now - timedelta(days=now.weekday())).replace(
                    hour=int(schedule.get("pull_hour_utc", 7)),
                    minute=int(schedule.get("pull_minute_utc", 0)),
                    second=0,
                    microsecond=0,
                )
                key = week_key(now)
                if now >= weekly_target and self.last_attempt_week != key and self.updater.state.get("last_week_key") != key:
                    self.last_attempt_week = key
                    self.process()

            wait_seconds = max(1.0, (target - utcnow()).total_seconds())
            # 每小时醒来一次，便于捕捉服务刚启动时的补跑场景
            if self.stop_event.wait(min(wait_seconds, 3600)):
                break

    def process(self, force: bool = False) -> dict:
        """执行一次检查；未完成则按 30 分钟间隔轮询直到完成或到达等待上限。"""
        schedule = self.cfg["schedule"]
        poll_seconds = max(60, int(schedule.get("poll_interval_minutes", 30)) * 60)
        max_hours = int(schedule.get("max_wait_hours", 24))
        start = utcnow()
        deadline = start + timedelta(hours=max_hours) if max_hours > 0 else None
        attempt = 0
        while not self.stop_event.is_set():
            attempt += 1
            try:
                result = self.updater.pull(force=force if attempt == 1 else False)
            except Exception as exc:  # noqa: BLE001 - 调度线程不能退出
                self.log.error("拉取失败（将在下次复查重试）: %s", exc)
                result = {"status": "error", "error": str(exc)}
            if result.get("status") != "waiting":
                self.log.info("本轮处理完成 status=%s attempts=%d", result.get("status"), attempt)
                return result
            self.log.info(
                "上游尚未完成更新，%s 分钟后复查（第 %d 次）",
                poll_seconds // 60,
                attempt,
            )
            if deadline and utcnow() >= deadline:
                self.log.warning("已达到等待上限 %s 小时，停止本轮复查", max_hours)
                return {"status": "timeout", "attempts": attempt, "checked_at": fmt_utc(utcnow())}
            if self.stop_event.wait(poll_seconds):
                break
        return {"status": "stopped", "attempts": attempt}

    def trigger(self) -> threading.Thread:
        """供 API 手动触发，异步执行，不阻塞 HTTP 请求。"""
        thread = threading.Thread(target=self.process, name="aeroatlas-manual-pull", daemon=True)
        thread.start()
        return thread
