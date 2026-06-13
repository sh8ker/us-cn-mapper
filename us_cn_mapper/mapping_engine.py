"""LLM 产业链映射引擎 — 调用 LLM 推理美股异动→A股产业链映射。

默认使用 Google Gemini Flash（免费），也支持任何 OpenAI 兼容接口。
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import datetime

from openai import OpenAI

from us_cn_mapper.config import get_settings
from us_cn_mapper.models import (
    AStockBeneficiary,
    MappingPath,
    MappingResult,
    USStockEvent,
    VerificationStatus,
)
from us_cn_mapper.prompts import JSON_SCHEMA, SYSTEM_PROMPT, build_user_prompt

logger = logging.getLogger(__name__)

# 重试次数
_MAX_RETRIES = 3
_RETRY_BACKOFF_BASE = 2  # 秒，指数退避基数

# A 股代码格式：6 位数字
_A_STOCK_TICKER_RE = re.compile(r"^\d{6}$")


def _create_client() -> OpenAI:
    """创建 OpenAI 兼容客户端（默认连接 Gemini API）。"""
    settings = get_settings()
    return OpenAI(
        api_key=settings.llm_api_key,
        base_url=settings.llm_base_url,
        timeout=30.0,
    )


def _parse_llm_response(raw: str, us_event: USStockEvent) -> MappingResult:
    """解析 LLM JSON 响应为 MappingResult。

    解析失败时执行优雅降级，返回空字段的 MappingResult。
    """
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        logger.warning("LLM 返回非法 JSON，执行降级处理: %s", raw[:200])
        return MappingResult(
            us_event=us_event,
            chain_paths=[],
            a_stocks=[],
            reasoning="LLM 返回非法 JSON，解析失败",
        )

    try:
        chain_paths = [
            MappingPath(node=p["node"], direction=p["direction"])
            for p in data.get("chain_paths", [])
        ]
    except (KeyError, TypeError) as exc:
        logger.warning("解析 chain_paths 失败: %s", exc)
        chain_paths = []

    try:
        a_stocks = []
        for s in data.get("a_stocks", []):
            ticker = s.get("ticker", "")
            if not _A_STOCK_TICKER_RE.match(ticker):
                logger.warning("LLM 返回无效 A 股代码 '%s'，已过滤", ticker)
                continue
            try:
                a_stocks.append(AStockBeneficiary(
                    ticker=ticker,
                    name=s.get("name", ""),
                    reason=s.get("reason", ""),
                    confidence=float(s.get("confidence", 0.5)),
                ))
            except (ValueError, TypeError):
                logger.warning("A 股标的解析失败: %s", s)
    except (KeyError, TypeError) as exc:
        logger.warning("解析 a_stocks 失败: %s", exc)
        a_stocks = []

    return MappingResult(
        us_event=us_event,
        chain_paths=chain_paths,
        a_stocks=a_stocks,
        reasoning="",
    )


def map_single_stage(
    us_event: USStockEvent,
    few_shot_examples: list | None = None,
) -> MappingResult:
    """单阶段 LLM 调用：CoT 推理 + JSON Schema 约束输出。

    Args:
        us_event: 美股异动事件
        few_shot_examples: Few-shot 示例（预留接口）

    Returns:
        MappingResult 映射结果，LLM 失败时返回降级结果
    """
    settings = get_settings()

    # API Key 空值检查
    if not settings.llm_api_key:
        logger.error("LLM_API_KEY 未配置，跳过映射")
        return MappingResult(
            us_event=us_event,
            chain_paths=[],
            a_stocks=[],
            reasoning="LLM API Key 未配置",
        )

    client = _create_client()

    user_prompt = build_user_prompt(us_event, few_shot_examples)

    # 在用户提示中追加 JSON Schema 提示
    schema_hint = f"\n请严格按照以下 JSON Schema 输出：\n{json.dumps(JSON_SCHEMA, ensure_ascii=False, indent=2)}"

    full_user_prompt = user_prompt + schema_hint

    last_error: Exception | None = None

    for attempt in range(1, _MAX_RETRIES + 1):
        try:
            # Gemini OpenAI 兼容接口支持 response_format
            response = client.chat.completions.create(
                model=settings.llm_model,
                messages=[
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": full_user_prompt},
                ],
                temperature=0.3,
                response_format={"type": "json_object"},
            )

            raw_content = response.choices[0].message.content or ""
            return _parse_llm_response(raw_content, us_event)

        except Exception as exc:
            last_error = exc
            logger.warning(
                "LLM API 调用失败（第 %d/%d 次）: %s",
                attempt,
                _MAX_RETRIES,
                exc,
            )
            if attempt < _MAX_RETRIES:
                backoff = _RETRY_BACKOFF_BASE ** attempt
                logger.info("等待 %.0f 秒后重试...", backoff)
                time.sleep(backoff)

    logger.error("LLM API 调用全部失败: %s", last_error)
    return MappingResult(
        us_event=us_event,
        chain_paths=[],
        a_stocks=[],
        reasoning=f"LLM API 调用失败（{_MAX_RETRIES}次重试后）: {last_error}",
    )


def map_cot(
    us_event: USStockEvent,
    few_shot_examples: list | None = None,
) -> MappingResult:
    """两阶段升级：第一阶段 CoT 推理（预留）。"""
    raise NotImplementedError("两阶段 CoT 推理尚未实现")


def map_structured(
    us_event: USStockEvent,
    cot_reasoning: str,
) -> MappingResult:
    """两阶段升级：第二阶段结构化输出（预留）。"""
    raise NotImplementedError("两阶段结构化输出尚未实现")
