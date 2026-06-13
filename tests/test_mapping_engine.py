"""mapping_engine 单元测试 — 使用 mock 验证 LLM 映射引擎逻辑。"""

from __future__ import annotations

import json
from datetime import date
from unittest.mock import MagicMock, patch

import pytest

from us_cn_mapper.mapping_engine import map_cot, map_single_stage, map_structured
from us_cn_mapper.models import (
    AStockBeneficiary,
    MappingPath,
    MappingResult,
    USStockEvent,
    VerificationStatus,
)


# ── Fixtures ──────────────────────────────────────────────────────────────

@pytest.fixture
def nvda_event() -> USStockEvent:
    """NVDA 异动事件 fixture。"""
    return USStockEvent(
        ticker="NVDA",
        name="NVIDIA Corporation",
        trade_date=date(2026, 6, 11),
        close_price=135.50,
        change_pct=5.23,
        volume=50_000_000,
    )


@pytest.fixture
def valid_llm_json() -> str:
    """合法的 LLM JSON 响应。"""
    return json.dumps({
        "chain_paths": [
            {"node": "GPU芯片设计", "direction": "需求拉动"},
            {"node": "光模块", "direction": "需求拉动"},
            {"node": "AI服务器", "direction": "需求拉动"},
        ],
        "a_stocks": [
            {"ticker": "300308", "name": "中际旭创", "reason": "光模块核心供应商", "confidence": 0.85},
            {"ticker": "300502", "name": "新易盛", "reason": "光模块供应商", "confidence": 0.75},
            {"ticker": "002230", "name": "科大讯飞", "reason": "AI应用端受益", "confidence": 0.55},
        ],
    })


def _make_mock_response(content: str) -> MagicMock:
    """构造 OpenAI API 响应 mock。"""
    mock_msg = MagicMock()
    mock_msg.content = content
    mock_choice = MagicMock()
    mock_choice.message = mock_msg
    mock_response = MagicMock()
    mock_response.choices = [mock_choice]
    return mock_response


# ── 测试：单只美股映射（合法 JSON） ────────────────────────────────────────

@patch("us_cn_mapper.mapping_engine._create_client")
@patch("us_cn_mapper.mapping_engine.get_settings")
def test_map_single_stage_valid_json(mock_settings, mock_create_client, nvda_event, valid_llm_json):
    """单只美股异动的完整映射流程 — LLM 返回合法 JSON。"""
    # 配置 mock
    mock_settings.return_value = MagicMock(
        llm_model="gemini-2.5-flash",
        llm_api_key="test-key",
        llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )
    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = _make_mock_response(valid_llm_json)
    mock_create_client.return_value = mock_client

    # 执行
    result = map_single_stage(nvda_event)

    # 验证结果
    assert isinstance(result, MappingResult)
    assert result.us_event.ticker == "NVDA"
    assert len(result.chain_paths) == 3
    assert result.chain_paths[0].node == "GPU芯片设计"
    assert result.chain_paths[0].direction == "需求拉动"
    assert len(result.a_stocks) == 3
    assert result.a_stocks[0].ticker == "300308"
    assert result.a_stocks[0].name == "中际旭创"
    assert result.a_stocks[0].confidence == 0.85
    assert result.verified == VerificationStatus.PENDING

    # 验证 API 调用参数
    call_args = mock_client.chat.completions.create.call_args
    assert call_args.kwargs["temperature"] == 0.3
    assert call_args.kwargs["response_format"] == {"type": "json_object"}
    assert call_args.kwargs["model"] == "gemini-2.5-flash"


# ── 测试：非法 JSON 触发优雅降级 ──────────────────────────────────────────

@patch("us_cn_mapper.mapping_engine._create_client")
@patch("us_cn_mapper.mapping_engine.get_settings")
def test_map_single_stage_invalid_json(mock_settings, mock_create_client, nvda_event):
    """LLM 返回非法 JSON 时触发优雅降级。"""
    mock_settings.return_value = MagicMock(
        llm_model="gemini-2.5-flash",
        llm_api_key="test-key",
        llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )
    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = _make_mock_response("这不是合法的JSON")
    mock_create_client.return_value = mock_client

    result = map_single_stage(nvda_event)

    assert isinstance(result, MappingResult)
    assert result.us_event.ticker == "NVDA"
    assert result.chain_paths == []
    assert result.a_stocks == []
    assert "非法 JSON" in result.reasoning


# ── 测试：API 调用失败触发重试 ────────────────────────────────────────────

@patch("us_cn_mapper.mapping_engine._create_client")
@patch("us_cn_mapper.mapping_engine.get_settings")
def test_map_single_stage_api_failure_retries(mock_settings, mock_create_client, nvda_event):
    """API 调用失败时触发重试（3次），最终返回降级结果。"""
    mock_settings.return_value = MagicMock(
        llm_model="gemini-2.5-flash",
        llm_api_key="test-key",
        llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )
    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = Exception("API connection error")
    mock_create_client.return_value = mock_client

    result = map_single_stage(nvda_event)

    # 验证重试了3次
    assert mock_client.chat.completions.create.call_count == 3
    # 验证降级结果
    assert isinstance(result, MappingResult)
    assert result.chain_paths == []
    assert result.a_stocks == []
    assert "API 调用失败" in result.reasoning


@patch("us_cn_mapper.mapping_engine._create_client")
@patch("us_cn_mapper.mapping_engine.get_settings")
def test_map_single_stage_retry_then_success(mock_settings, mock_create_client, nvda_event, valid_llm_json):
    """API 前两次失败，第三次成功。"""
    mock_settings.return_value = MagicMock(
        llm_model="gemini-2.5-flash",
        llm_api_key="test-key",
        llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )
    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = [
        Exception("timeout"),
        Exception("rate limit"),
        _make_mock_response(valid_llm_json),
    ]
    mock_create_client.return_value = mock_client

    result = map_single_stage(nvda_event)

    assert mock_client.chat.completions.create.call_count == 3
    assert len(result.chain_paths) == 3
    assert len(result.a_stocks) == 3


# ── 测试：多只异动股批量处理 ──────────────────────────────────────────────

@patch("us_cn_mapper.mapping_engine._create_client")
@patch("us_cn_mapper.mapping_engine.get_settings")
def test_map_multiple_events(mock_settings, mock_create_client, valid_llm_json):
    """多只异动股批量处理。"""
    mock_settings.return_value = MagicMock(
        llm_model="gemini-2.5-flash",
        llm_api_key="test-key",
        llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )

    events = [
        USStockEvent(
            ticker="NVDA",
            name="NVIDIA",
            trade_date=date(2026, 6, 11),
            close_price=135.50,
            change_pct=5.23,
        ),
        USStockEvent(
            ticker="AMD",
            name="AMD",
            trade_date=date(2026, 6, 11),
            close_price=180.00,
            change_pct=-4.10,
        ),
    ]

    # 为 AMD 构造不同的响应
    amd_json = json.dumps({
        "chain_paths": [
            {"node": "CPU/GPU设计", "direction": "需求变化"},
        ],
        "a_stocks": [
            {"ticker": "688981", "name": "中芯国际", "reason": "晶圆代工", "confidence": 0.6},
        ],
    })

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = [
        _make_mock_response(valid_llm_json),
        _make_mock_response(amd_json),
    ]
    mock_create_client.return_value = mock_client

    results = [map_single_stage(e) for e in events]

    assert len(results) == 2
    assert results[0].us_event.ticker == "NVDA"
    assert len(results[0].a_stocks) == 3
    assert results[1].us_event.ticker == "AMD"
    assert len(results[1].a_stocks) == 1
    assert results[1].a_stocks[0].name == "中芯国际"


# ── 测试：两阶段升级函数预留 ──────────────────────────────────────────────

def test_map_cot_not_implemented():
    """map_cot 预留接口应抛出 NotImplementedError。"""
    event = USStockEvent(
        ticker="NVDA",
        trade_date=date(2026, 6, 11),
        close_price=135.50,
        change_pct=5.23,
    )
    with pytest.raises(NotImplementedError):
        map_cot(event)


def test_map_structured_not_implemented():
    """map_structured 预留接口应抛出 NotImplementedError。"""
    with pytest.raises(NotImplementedError):
        map_structured(MagicMock(), "some reasoning")


# ── 测试：部分字段缺失的 JSON 降级 ────────────────────────────────────────

@patch("us_cn_mapper.mapping_engine._create_client")
@patch("us_cn_mapper.mapping_engine.get_settings")
def test_map_single_stage_partial_invalid_json(mock_settings, mock_create_client, nvda_event):
    """LLM 返回的 JSON 中部分字段缺失时，有效部分仍被保留。"""
    mock_settings.return_value = MagicMock(
        llm_model="gemini-2.5-flash",
        llm_api_key="test-key",
        llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
    )

    # chain_paths 中有一个缺少 direction 字段
    partial_json = json.dumps({
        "chain_paths": [
            {"node": "GPU芯片设计", "direction": "需求拉动"},
            {"node": "光模块"},  # 缺少 direction
        ],
        "a_stocks": [
            {"ticker": "300308", "name": "中际旭创", "reason": "光模块核心供应商", "confidence": 0.85},
        ],
    })

    mock_client = MagicMock()
    mock_client.chat.completions.create.return_value = _make_mock_response(partial_json)
    mock_create_client.return_value = mock_client

    result = map_single_stage(nvda_event)

    # chain_paths 解析失败后整体为空（因为遇到异常后 catch）
    # a_stocks 仍然能解析
    assert isinstance(result, MappingResult)
    assert len(result.a_stocks) == 1
    assert result.a_stocks[0].ticker == "300308"
