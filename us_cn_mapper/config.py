"""配置管理 — 从环境变量读取所有配置项。"""

from __future__ import annotations

import functools
import os
from pathlib import Path

from pydantic_settings import BaseSettings


# 美股关注列表 — 约30只核心科技股
US_WATCH_LIST: list[str] = [
    # 半导体
    "NVDA", "AMD", "TSM", "AVGO", "MRVL", "ASML", "INTC", "QCOM", "MU", "AMAT",
    # 大型科技
    "META", "GOOGL", "MSFT", "AMZN", "TSLA", "AAPL", "NFLX",
    # AI/云计算
    "CRM", "NOW", "SNOW", "PLTR",
    # 新能源/电动车
    "RIVN", "NIO",
    # 其他科技
    "COIN", "SQ", "SHOP", "SE", "MELI",
]

# 涨跌幅阈值（绝对值百分比）
DEFAULT_CHANGE_THRESHOLD: float = 3.0

# 数据库默认路径
DEFAULT_DB_PATH: Path = Path(__file__).parent / "data" / "mappings.db"


class Settings(BaseSettings):
    """应用配置，从环境变量或 .env 文件加载。"""

    # LLM 配置 — 支持 Gemini / DeepSeek / OpenAI 兼容接口
    llm_api_key: str = ""
    llm_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai/"
    llm_model: str = "gemini-2.5-flash"

    # 飞书推送
    feishu_webhook_url: str = ""
    feishu_webhook_secret: str = ""

    # 美股异动阈值
    change_threshold: float = DEFAULT_CHANGE_THRESHOLD

    # 数据库路径
    db_path: str = str(DEFAULT_DB_PATH)

    # 调度配置
    schedule_hour: int = 5
    schedule_minute: int = 30
    schedule_timezone: str = "Asia/Shanghai"

    model_config = {
        "env_file": ".env",
        "env_file_encoding": "utf-8",
    }


@functools.lru_cache
def get_settings() -> Settings:
    """获取配置单例（缓存）。"""
    return Settings()
