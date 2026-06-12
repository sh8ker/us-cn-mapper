"""CLI 入口 + APScheduler 调度 — 支持 python -m us_cn_mapper 启动。"""

from __future__ import annotations

import argparse
import logging
import sys

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from us_cn_mapper.config import get_settings


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def run_once() -> None:
    """单次执行流水线。"""
    from us_cn_mapper.pipeline import run_pipeline

    report = run_pipeline()
    if report is None:
        print("无异动股，流水线结束")
    else:
        print(f"流水线完成: {len(report.mappings)} 条映射, {report.skipped_count} 条复用已验证映射")


def run_scheduler() -> None:
    """启动定时调度器。"""
    settings = get_settings()

    scheduler = BlockingScheduler(timezone=settings.schedule_timezone)
    scheduler.add_job(
        run_once,
        CronTrigger(
            day_of_week="mon-fri",
            hour=settings.schedule_hour,
            minute=settings.schedule_minute,
        ),
        id="us_cn_mapper_daily",
        name="美股映射通每日流水线",
        misfire_grace_time=3600,
    )

    print(
        f"调度器已启动: 每工作日 {settings.schedule_hour:02d}:{settings.schedule_minute:02d} "
        f"({settings.schedule_timezone}) 执行"
    )
    print("按 Ctrl+C 退出")

    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        print("调度器已停止")


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="us_cn_mapper",
        description="美股映射通 — 美股异动→A股产业链映射工具",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="单次执行，不启动调度器",
    )
    args = parser.parse_args()

    setup_logging()

    if args.once:
        run_once()
    else:
        run_scheduler()


if __name__ == "__main__":
    main()
