"""概念板块交叉验证 — 使用 AKShare 验证 LLM 映射结果的准确性。"""

from __future__ import annotations

import logging
import time

import akshare as ak

from us_cn_mapper.models import MappingResult

logger = logging.getLogger(__name__)

_MAX_RETRIES = 2
_REQUEST_DELAY = 1.0  # 秒，AKShare 请求间隔


def get_stock_concepts(ticker: str) -> list[str]:
    """获取 A 股标的所属概念板块名称列表。

    使用 AKShare 的 stock_board_concept_name_em 接口查询。

    Args:
        ticker: A 股代码，6 位数字如 "300308"

    Returns:
        概念板块名称列表

    Raises:
        RuntimeError: 重试耗尽后仍无法获取数据
    """
    last_error: Exception | None = None

    for attempt in range(1, _MAX_RETRIES + 1):
        try:
            df = ak.stock_board_concept_name_em(symbol=ticker)
            if "板块名称" in df.columns:
                return df["板块名称"].tolist()
            # Fallback: 取第一列作为板块名称
            return df.iloc[:, 0].astype(str).tolist()
        except Exception as e:
            last_error = e
            logger.warning(
                "AKShare 概念板块查询失败: ticker=%s, attempt=%d/%d, error=%s",
                ticker,
                attempt,
                _MAX_RETRIES,
                e,
            )
            if attempt < _MAX_RETRIES:
                time.sleep(_REQUEST_DELAY)

    raise RuntimeError(
        f"获取 {ticker} 概念板块失败（已重试 {_MAX_RETRIES} 次）: {last_error}"
    )


def validate_mapping(mapping: MappingResult) -> MappingResult:
    """对映射结果进行概念板块交叉验证（best-effort）。

    对每个 A 股标的，查询其所属概念板块，检查是否与 LLM 声称的
    产业链节点匹配。AKShare 调用失败时设置 concept_match=None
    并继续，不抛异常。

    Args:
        mapping: LLM 映射结果

    Returns:
        更新了 concept_match 字段的映射结果
    """
    claimed_concepts = [p.node for p in mapping.chain_paths]

    for stock in mapping.a_stocks:
        try:
            actual_concepts = get_stock_concepts(stock.ticker)

            # 子串双向匹配：claimed 概念名出现在实际板块名中，或反之
            match_found = any(
                claimed in actual or actual in claimed
                for claimed in claimed_concepts
                for actual in actual_concepts
            )
            stock.concept_match = match_found

            if not match_found:
                logger.info(
                    "概念板块未匹配: ticker=%s, claimed=%s, actual=%s",
                    stock.ticker,
                    claimed_concepts,
                    actual_concepts,
                )
        except Exception as e:
            logger.warning(
                "概念板块验证跳过: ticker=%s, error=%s",
                stock.ticker,
                e,
            )
            stock.concept_match = None

        # 请求间隔，避免触发限流
        time.sleep(_REQUEST_DELAY)

    return mapping
