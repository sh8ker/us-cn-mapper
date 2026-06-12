"""飞书推送模块单元测试。"""

from __future__ import annotations

import json
from datetime import date, datetime
from unittest.mock import MagicMock, patch

import pytest

from us_cn_mapper.feishu_bot import (
    _MAX_MESSAGE_BYTES,
    _truncate_message,
    build_card_message,
    generate_signature,
    send_message,
)
from us_cn_mapper.models import (
    AStockBeneficiary,
    MappingPath,
    MappingResult,
    PipelineReport,
    USStockEvent,
    VerificationStatus,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


def _make_us_event(
    ticker: str = "NVDA",
    name: str = "NVIDIA",
    change_pct: float = 5.2,
    close_price: float = 120.5,
) -> USStockEvent:
    return USStockEvent(
        ticker=ticker,
        name=name,
        trade_date=date(2026, 6, 12),
        close_price=close_price,
        change_pct=change_pct,
    )


def _make_mapping(
    us_event: USStockEvent | None = None,
    verified: VerificationStatus = VerificationStatus.PENDING,
    n_stocks: int = 2,
) -> MappingResult:
    if us_event is None:
        us_event = _make_us_event()
    stocks = [
        AStockBeneficiary(
            ticker=f"30030{i}",
            name=f"测试A股{i}",
            reason=f"受益原因{i}",
            confidence=0.7 + i * 0.1,
        )
        for i in range(n_stocks)
    ]
    return MappingResult(
        us_event=us_event,
        chain_paths=[
            MappingPath(node="GPU芯片设计", direction="需求拉动"),
            MappingPath(node="光模块", direction="订单增长"),
        ],
        a_stocks=stocks,
        verified=verified,
    )


def _make_report(n_mappings: int = 1) -> PipelineReport:
    mappings = [_make_mapping() for _ in range(n_mappings)]
    events = [m.us_event for m in mappings]
    return PipelineReport(
        run_date=date(2026, 6, 12),
        events=events,
        mappings=mappings,
    )


# ---------------------------------------------------------------------------
# Tests: build_card_message
# ---------------------------------------------------------------------------


class TestBuildCardMessage:
    """构建卡片消息测试。"""

    def test_basic_structure(self):
        """卡片消息包含 msg_type、header、elements。"""
        report = _make_report()
        msg = build_card_message(report)

        assert msg["msg_type"] == "interactive"
        assert "card" in msg
        card = msg["card"]
        assert card["header"]["title"]["content"] == "美股异动映射报告 2026-06-12"
        assert isinstance(card["elements"], list)
        assert len(card["elements"]) > 0

    def test_mapping_section_content(self):
        """映射分区包含美股信息、产业链路径、A 股标的。"""
        report = _make_report()
        msg = build_card_message(report)
        elements = msg["card"]["elements"]

        # 第一个元素是映射 div
        first_div = elements[0]
        assert first_div["tag"] == "div"
        content = first_div["text"]["content"]
        assert "NVDA" in content
        assert "GPU芯片设计" in content
        assert "测试A股0" in content
        assert "置信度" in content

    def test_beneficiary_line_format(self):
        """A 股标的行格式正确，包含置信度和验证状态。"""
        mapping = _make_mapping(verified=VerificationStatus.PENDING)
        report = PipelineReport(
            run_date=date(2026, 6, 12),
            events=[mapping.us_event],
            mappings=[mapping],
        )
        msg = build_card_message(report)
        content = msg["card"]["elements"][0]["text"]["content"]

        assert "• 测试A股0（300300）— 受益原因0 [置信度: 70%] [验证: 待验证]" in content

    def test_verification_status_display(self):
        """不同验证状态显示正确中文。"""
        for status, display in [
            (VerificationStatus.PENDING, "待验证"),
            (VerificationStatus.VERIFIED, "已验证"),
            (VerificationStatus.REJECTED, "已否决"),
        ]:
            mapping = _make_mapping(verified=status)
            report = PipelineReport(
                run_date=date(2026, 6, 12),
                events=[mapping.us_event],
                mappings=[mapping],
            )
            msg = build_card_message(report)
            content = msg["card"]["elements"][0]["text"]["content"]
            assert f"[验证: {display}]" in content

    def test_risk_disclaimer(self):
        """卡片末尾包含风险提示。"""
        report = _make_report()
        msg = build_card_message(report)
        elements = msg["card"]["elements"]
        last = elements[-1]
        assert last["tag"] == "div"
        assert "⚠️ 以上内容仅供参考，不构成投资建议" in last["text"]["content"]

    def test_negative_change_display(self):
        """跌幅显示带负号。"""
        us_event = _make_us_event(change_pct=-4.3)
        mapping = _make_mapping(us_event=us_event)
        report = PipelineReport(
            run_date=date(2026, 6, 12),
            events=[us_event],
            mappings=[mapping],
        )
        msg = build_card_message(report)
        content = msg["card"]["elements"][0]["text"]["content"]
        assert "-4.30%" in content


# ---------------------------------------------------------------------------
# Tests: generate_signature
# ---------------------------------------------------------------------------


class TestGenerateSignature:
    """签名生成测试。"""

    def test_signature_format(self):
        """签名是 Base64 编码字符串，非空。"""
        sig = generate_signature("my_secret", "1718197200")
        assert isinstance(sig, str)
        assert len(sig) > 0
        # Base64 字符集
        import re
        assert re.match(r'^[A-Za-z0-9+/]+=*$', sig)

    def test_signature_deterministic(self):
        """相同输入产生相同签名。"""
        sig1 = generate_signature("secret123", "1718197200")
        sig2 = generate_signature("secret123", "1718197200")
        assert sig1 == sig2

    def test_signature_differs_with_different_inputs(self):
        """不同输入产生不同签名。"""
        sig1 = generate_signature("secret_a", "1718197200")
        sig2 = generate_signature("secret_b", "1718197200")
        assert sig1 != sig2


# ---------------------------------------------------------------------------
# Tests: send_message
# ---------------------------------------------------------------------------


class TestSendMessage:
    """发送消息测试。"""

    @patch("us_cn_mapper.feishu_bot.requests.post")
    @patch("us_cn_mapper.feishu_bot.get_settings")
    def test_send_success(self, mock_settings, mock_post):
        """成功发送返回 True。"""
        mock_settings.return_value = MagicMock(
            feishu_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/test",
            feishu_webhook_secret="",
        )
        mock_response = MagicMock()
        mock_response.json.return_value = {"code": 0, "msg": "ok"}
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        report = _make_report()
        assert send_message(report) is True
        mock_post.assert_called_once()

    @patch("us_cn_mapper.feishu_bot.requests.post")
    @patch("us_cn_mapper.feishu_bot.get_settings")
    def test_send_with_signature(self, mock_settings, mock_post):
        """配置了密钥时消息体包含 timestamp 和 sign。"""
        mock_settings.return_value = MagicMock(
            feishu_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/test",
            feishu_webhook_secret="my_secret",
        )
        mock_response = MagicMock()
        mock_response.json.return_value = {"code": 0, "msg": "ok"}
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        report = _make_report()
        assert send_message(report) is True

        call_args = mock_post.call_args
        body = call_args[1]["json"] if "json" in call_args[1] else call_args[0][1]
        assert "timestamp" in body
        assert "sign" in body

    @patch("us_cn_mapper.feishu_bot.requests.post")
    @patch("us_cn_mapper.feishu_bot.get_settings")
    def test_send_webhook_url_invalid(self, mock_settings, mock_post):
        """Webhook URL 无效时返回 False。"""
        mock_settings.return_value = MagicMock(
            feishu_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/test",
            feishu_webhook_secret="",
        )
        mock_post.side_effect = Exception("connection error")

        report = _make_report()
        assert send_message(report) is False

    @patch("us_cn_mapper.feishu_bot.get_settings")
    def test_send_no_webhook_url(self, mock_settings):
        """未配置 Webhook URL 时返回 False。"""
        mock_settings.return_value = MagicMock(
            feishu_webhook_url="",
            feishu_webhook_secret="",
        )

        report = _make_report()
        assert send_message(report) is False

    @patch("us_cn_mapper.feishu_bot.requests.post")
    @patch("us_cn_mapper.feishu_bot.get_settings")
    def test_send_api_returns_error_code(self, mock_settings, mock_post):
        """飞书 API 返回非零 code 时返回 False。"""
        mock_settings.return_value = MagicMock(
            feishu_webhook_url="https://open.feishu.cn/open-apis/bot/v2/hook/test",
            feishu_webhook_secret="",
        )
        mock_response = MagicMock()
        mock_response.json.return_value = {"code": 19001, "msg": "invalid webhook"}
        mock_response.raise_for_status = MagicMock()
        mock_post.return_value = mock_response

        report = _make_report()
        assert send_message(report) is False


# ---------------------------------------------------------------------------
# Tests: message truncation
# ---------------------------------------------------------------------------


class TestTruncateMessage:
    """消息体截断测试。"""

    def test_no_truncation_when_small(self):
        """小消息不被截断。"""
        report = _make_report(n_mappings=1)
        msg = build_card_message(report)
        original_elements = list(msg["card"]["elements"])
        result = _truncate_message(msg)
        assert result["card"]["elements"] == original_elements

    def test_truncation_removes_oldest_mappings(self):
        """超过 20KB 时移除最早的映射分区。"""
        # 构建大量映射使消息超过 20KB
        mappings = []
        events = []
        for i in range(50):
            us_event = USStockEvent(
                ticker=f"TICK{i}",
                name=f"Company {i} with a very long name to increase message size",
                trade_date=date(2026, 6, 12),
                close_price=100.0 + i,
                change_pct=5.0,
            )
            stocks = [
                AStockBeneficiary(
                    ticker=f"60000{i}{j}",
                    name=f"长名称A股标的{j}号用于增加消息体大小",
                    reason=f"受益逻辑说明{j}，这是一段很长的受益原因描述",
                    confidence=0.8,
                )
                for j in range(5)
            ]
            mapping = MappingResult(
                us_event=us_event,
                chain_paths=[
                    MappingPath(
                        node=f"产业链节点{k}—增加消息体积的描述文字",
                        direction="需求拉动方向说明文字",
                    )
                    for k in range(3)
                ],
                a_stocks=stocks,
                verified=VerificationStatus.PENDING,
            )
            mappings.append(mapping)
            events.append(us_event)

        report = PipelineReport(
            run_date=date(2026, 6, 12),
            events=events,
            mappings=mappings,
        )
        msg = build_card_message(report)

        # 确认原始消息超过 20KB
        original_size = len(json.dumps(msg, ensure_ascii=False).encode("utf-8"))
        assert original_size > _MAX_MESSAGE_BYTES, (
            f"原始消息 {original_size} 字节，未超过 20KB 上限"
        )

        truncated = _truncate_message(msg)
        truncated_size = len(
            json.dumps(truncated, ensure_ascii=False).encode("utf-8")
        )
        assert truncated_size <= _MAX_MESSAGE_BYTES, (
            f"截断后消息 {truncated_size} 字节，仍超过 20KB 上限"
        )

        # 风险提示仍在
        last = truncated["card"]["elements"][-1]
        assert "⚠️" in last["text"]["content"]

        # header 仍在
        assert truncated["card"]["header"]["title"]["content"] == "美股异动映射报告 2026-06-12"
