"""概念板块交叉验证模块单元测试。"""

from datetime import date
from unittest.mock import patch

import pandas as pd
import pytest

from us_cn_mapper.models import (
    AStockBeneficiary,
    MappingPath,
    MappingResult,
    USStockEvent,
)
from us_cn_mapper.validator import get_stock_concepts, validate_mapping


# ---- Helpers ----


def _make_mapping(
    a_stocks: list[AStockBeneficiary],
    chain_paths: list[MappingPath] | None = None,
) -> MappingResult:
    """构建测试用 MappingResult。"""
    return MappingResult(
        us_event=USStockEvent(
            ticker="NVDA",
            name="NVIDIA",
            trade_date=date(2026, 6, 12),
            close_price=135.0,
            change_pct=5.2,
        ),
        chain_paths=chain_paths or [MappingPath(node="英伟达概念", direction="需求拉动")],
        a_stocks=a_stocks,
        reasoning="test reasoning",
    )


# ---- get_stock_concepts 测试 ----


@patch("us_cn_mapper.validator.time.sleep", return_value=None)
@patch("us_cn_mapper.validator.ak")
def test_get_stock_concepts_success(mock_ak, _mock_sleep):
    """AKShare 正常返回概念板块列表。"""
    mock_ak.stock_board_concept_name_em.return_value = pd.DataFrame(
        {"板块名称": ["英伟达概念", "光模块", "CPO概念"]}
    )

    result = get_stock_concepts("300308")

    assert result == ["英伟达概念", "光模块", "CPO概念"]
    mock_ak.stock_board_concept_name_em.assert_called_once_with(symbol="300308")


@patch("us_cn_mapper.validator.time.sleep", return_value=None)
@patch("us_cn_mapper.validator.ak")
def test_get_stock_concepts_retry_then_success(mock_ak, _mock_sleep):
    """AKShare 第一次失败，重试后成功。"""
    mock_ak.stock_board_concept_name_em.side_effect = [
        Exception("network error"),
        pd.DataFrame({"板块名称": ["光模块"]}),
    ]

    result = get_stock_concepts("300308")

    assert result == ["光模块"]
    assert mock_ak.stock_board_concept_name_em.call_count == 2


@patch("us_cn_mapper.validator.time.sleep", return_value=None)
@patch("us_cn_mapper.validator.ak")
def test_get_stock_concepts_all_retries_fail(mock_ak, _mock_sleep):
    """AKShare 两次重试均失败，抛出 RuntimeError。"""
    mock_ak.stock_board_concept_name_em.side_effect = Exception("timeout")

    with pytest.raises(RuntimeError, match="300308"):
        get_stock_concepts("300308")

    assert mock_ak.stock_board_concept_name_em.call_count == 2


# ---- validate_mapping 测试 ----


@patch("us_cn_mapper.validator.time.sleep", return_value=None)
@patch("us_cn_mapper.validator.ak")
def test_validate_mapping_concept_match_true(mock_ak, _mock_sleep):
    """已知标的（300308 中际旭创）属于英伟达概念板块 → concept_match=True。"""
    mock_ak.stock_board_concept_name_em.return_value = pd.DataFrame(
        {"板块名称": ["英伟达概念", "光模块", "CPO概念", "5G"]}
    )

    mapping = _make_mapping(
        a_stocks=[
            AStockBeneficiary(
                ticker="300308",
                name="中际旭创",
                reason="光模块龙头，受益于英伟达GPU需求",
                confidence=0.85,
            ),
        ],
        chain_paths=[MappingPath(node="英伟达概念", direction="需求拉动")],
    )

    result = validate_mapping(mapping)

    assert result.a_stocks[0].concept_match is True


@patch("us_cn_mapper.validator.time.sleep", return_value=None)
@patch("us_cn_mapper.validator.ak")
def test_validate_mapping_concept_match_false(mock_ak, _mock_sleep):
    """LLM 幻觉标的不在任何相关概念板块 → concept_match=False。"""
    mock_ak.stock_board_concept_name_em.return_value = pd.DataFrame(
        {"板块名称": ["白酒", "食品饮料", "消费龙头"]}
    )

    mapping = _make_mapping(
        a_stocks=[
            AStockBeneficiary(
                ticker="000858",
                name="五粮液",
                reason="LLM 幻觉：声称受益于英伟达芯片需求",
                confidence=0.3,
            ),
        ],
        chain_paths=[MappingPath(node="英伟达概念", direction="需求拉动")],
    )

    result = validate_mapping(mapping)

    assert result.a_stocks[0].concept_match is False


@patch("us_cn_mapper.validator.time.sleep", return_value=None)
@patch("us_cn_mapper.validator.ak")
def test_validate_mapping_akshare_failure_concept_match_none(mock_ak, _mock_sleep):
    """AKShare 请求失败 → concept_match=None（未验证），不抛异常。"""
    mock_ak.stock_board_concept_name_em.side_effect = Exception("API error")

    mapping = _make_mapping(
        a_stocks=[
            AStockBeneficiary(
                ticker="300308",
                name="中际旭创",
                reason="光模块龙头",
                confidence=0.85,
            ),
        ],
    )

    result = validate_mapping(mapping)

    assert result.a_stocks[0].concept_match is None


@patch("us_cn_mapper.validator.time.sleep", return_value=None)
@patch("us_cn_mapper.validator.ak")
def test_validate_mapping_mixed_results(mock_ak, _mock_sleep):
    """多只标的混合结果：一只匹配、一只不匹配、一只验证失败。"""

    def side_effect(symbol):
        if symbol == "300308":
            return pd.DataFrame({"板块名称": ["英伟达概念", "光模块"]})
        if symbol == "000858":
            return pd.DataFrame({"板块名称": ["白酒", "食品饮料"]})
        raise Exception("API error")

    mock_ak.stock_board_concept_name_em.side_effect = side_effect

    mapping = _make_mapping(
        a_stocks=[
            AStockBeneficiary(
                ticker="300308", name="中际旭创", reason="光模块", confidence=0.85
            ),
            AStockBeneficiary(
                ticker="000858", name="五粮液", reason="幻觉", confidence=0.3
            ),
            AStockBeneficiary(
                ticker="600519", name="贵州茅台", reason="幻觉2", confidence=0.2
            ),
        ],
        chain_paths=[MappingPath(node="英伟达概念", direction="需求拉动")],
    )

    result = validate_mapping(mapping)

    assert result.a_stocks[0].concept_match is True  # 300308 匹配
    assert result.a_stocks[1].concept_match is False  # 000858 不匹配
    assert result.a_stocks[2].concept_match is None  # 600519 AKShare 失败
