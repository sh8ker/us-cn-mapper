"""概念板块交叉验证 — 使用 AKShare 验证 LLM 映射结果的准确性。"""

from __future__ import annotations

import logging
import time

import akshare as ak

from us_cn_mapper.models import MappingResult

logger = logging.getLogger(__name__)

_MAX_RETRIES = 2
_REQUEST_DELAY = 1.0  # 秒，AKShare 请求间隔

# 概念匹配最小重叠字符数
_MIN_OVERLAP_CHARS = 2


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


def _concepts_match(claimed: str, actual: str) -> bool:
    """判断两个概念名是否匹配。

    使用最长公共子串匹配，要求重叠部分 >= _MIN_OVERLAP_CHARS 个字符，
    且重叠部分不能是单字符常用词（如"股"、"电"等）。
    """
    # 求最长公共子串长度
    len_claimed = len(claimed)
    len_actual = len(actual)
    max_overlap = 0

    for i in range(len_claimed):
        for j in range(len_actual):
            k = 0
            while (i + k < len_claimed and j + k < len_actual
                   and claimed[i + k] == actual[j + k]):
                k += 1
            max_overlap = max(max_overlap, k)

    return max_overlap >= _MIN_OVERLAP_CHARS


def validate_mapping(mapping: MappingResult) -> MappingResult:
    """对映射结果进行概念板块交叉验证（best-effort）。

    对每个 A 股标的，查询其所属概念板块，检查是否与 LLM 声称的
    产业链节点匹配。AKShare 调用失败时设置 concept_match=None
    并继续，不抛异常。

    Args:
        mapping: LLM 映射结果（深拷贝后修改，不影响原对象）

    Returns:
        更新了 concept_match 字段的映射结果副本
    """
    # 深拷贝，避免修改原对象
    result = mapping.model_copy(deep=True)
    claimed_concepts = [p.node for p in result.chain_paths]

    for stock in result.a_stocks:
        try:
            actual_concepts = get_stock_concepts(stock.ticker)

            # 使用最长公共子串匹配，要求 >= 2 字符重叠
            match_found = any(
                _concepts_match(claimed, actual)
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

    return result
