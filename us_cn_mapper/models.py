"""Pydantic 数据模型 — 定义流水线中所有核心数据结构。"""

from __future__ import annotations

from datetime import date, datetime, timezone
from enum import Enum
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field


class VerificationStatus(str, Enum):
    """映射验证状态。"""
    PENDING = "pending"
    VERIFIED = "verified"
    REJECTED = "rejected"


class USStockEvent(BaseModel):
    """美股异动事件。"""
    ticker: str = Field(description="美股代码，如 NVDA")
    name: str = Field(default="", description="公司名称")
    trade_date: date = Field(description="交易日期")
    close_price: float = Field(description="收盘价")
    change_pct: float = Field(description="涨跌幅百分比")
    volume: int | None = Field(default=None, description="成交量")


class MappingPath(BaseModel):
    """产业链传导路径节点。"""
    node: str = Field(description="产业链节点名称，如 'GPU芯片设计'")
    direction: str = Field(description="传导方向说明，如 '需求拉动'")


class AStockBeneficiary(BaseModel):
    """A股受益标的。"""
    ticker: str = Field(description="A股代码，如 300308")
    name: str = Field(description="A股名称，如 中际旭创")
    reason: str = Field(description="受益逻辑简述")
    confidence: float = Field(default=0.5, ge=0.0, le=1.0, description="置信度 0-1")
    concept_match: bool | None = Field(
        default=None,
        description="概念板块交叉验证是否匹配，None=未验证",
    )


class MappingResult(BaseModel):
    """单只美股异动的完整映射结果。"""
    us_event: USStockEvent = Field(description="美股异动事件")
    chain_paths: list[MappingPath] = Field(description="产业链传导路径")
    a_stocks: list[AStockBeneficiary] = Field(description="A股受益标的列表")
    reasoning: str = Field(default="", description="LLM 推理过程摘要")
    verified: VerificationStatus = Field(
        default=VerificationStatus.PENDING,
        description="验证状态",
    )
    verified_at: datetime | None = Field(default=None, description="验证时间")
    created_at: datetime = Field(
        default_factory=lambda: datetime.now(tz=ZoneInfo("Asia/Shanghai")),
        description="映射创建时间",
    )


class PipelineReport(BaseModel):
    """流水线输出报告。"""
    run_date: date = Field(description="报告日期")
    events: list[USStockEvent] = Field(description="异动事件列表")
    mappings: list[MappingResult] = Field(description="映射结果列表")
    skipped_count: int = Field(default=0, description="跳过的已验证映射数")
