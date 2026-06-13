"""飞书机器人推送模块 — 通过 Webhook 发送交互式卡片消息。"""

from __future__ import annotations

import hashlib
import hmac
import base64
import json
import logging
import time

import requests

from us_cn_mapper.config import get_settings
from us_cn_mapper.models import MappingResult, PipelineReport, VerificationStatus

logger = logging.getLogger(__name__)

# 飞书消息体大小上限（字节）
_MAX_MESSAGE_BYTES = 20 * 1024

# 验证状态显示映射
_VERIFICATION_STATUS_DISPLAY: dict[VerificationStatus, str] = {
    VerificationStatus.PENDING: "待验证",
    VerificationStatus.VERIFIED: "已验证",
    VerificationStatus.REJECTED: "已否决",
}


def generate_signature(secret: str, timestamp: str) -> str:
    """生成飞书 Webhook 签名。

    Args:
        secret: 飞书自定义机器人加签密钥。
        timestamp: 当前时间戳（秒级字符串）。

    Returns:
        Base64 编码的 HMAC-SHA256 签名字符串。
    """
    string_to_sign = f"{timestamp}\n{secret}"
    hmac_code = hmac.new(
        secret.encode("utf-8"),
        string_to_sign.encode("utf-8"),
        digestmod=hashlib.sha256,
    ).digest()
    return base64.b64encode(hmac_code).decode("utf-8")


def _build_mapping_section(mapping: MappingResult) -> str:
    """构建单个映射结果的 Markdown 区块。"""
    us = mapping.us_event
    lines: list[str] = []

    # 美股信息
    change_sign = "+" if us.change_pct >= 0 else ""
    lines.append(
        f"**🇺🇸 {us.name or us.ticker}（{us.ticker}）"
        f"  {change_sign}{us.change_pct:.2f}%  收盘 ${us.close_price:.2f}**"
    )

    # 产业链路径
    if mapping.chain_paths:
        chain_str = " → ".join(
            f"{p.node}({p.direction})" for p in mapping.chain_paths
        )
        lines.append(f"产业链路径：{chain_str}")

    # A 股受益标的
    if mapping.a_stocks:
        lines.append("**A 股受益标的：**")
        for stock in mapping.a_stocks:
            status_text = _VERIFICATION_STATUS_DISPLAY.get(
                mapping.verified, "待验证"
            )
            lines.append(
                f"• {stock.name}（{stock.ticker}）— {stock.reason} "
                f"[置信度: {stock.confidence:.0%}] [验证: {status_text}]"
            )

    return "\n".join(lines)


def build_card_message(report: PipelineReport) -> dict:
    """构建飞书交互式卡片消息体。

    Args:
        report: 流水线输出报告。

    Returns:
        飞书卡片消息的完整 JSON 负载字典。
    """
    elements: list[dict] = []

    # 各映射分区
    for mapping in report.mappings:
        md_text = _build_mapping_section(mapping)
        elements.append({"tag": "div", "text": {"tag": "lark_md", "content": md_text}})
        elements.append({"tag": "hr"})

    # 风险提示（替换最后一条 hr 或追加）
    if elements and elements[-1]["tag"] == "hr":
        elements.pop()
    elements.append(
        {
            "tag": "div",
            "text": {
                "tag": "lark_md",
                "content": "⚠️ 以上内容仅供参考，不构成投资建议",
            },
        }
    )

    card: dict = {
        "header": {
            "title": {
                "tag": "plain_text",
                "content": f"美股异动映射报告 {report.run_date}",
            },
        },
        "elements": elements,
    }

    message: dict = {
        "msg_type": "interactive",
        "card": card,
    }

    return message


def _truncate_message(message: dict) -> dict:
    """当消息体超过 20KB 时截断，移除最早的映射分区，保留 header 和 footer。

    Args:
        message: 飞书卡片消息字典。

    Returns:
        截断后的消息字典。
    """
    body = json.dumps(message, ensure_ascii=False).encode("utf-8")
    if len(body) <= _MAX_MESSAGE_BYTES:
        return message

    card = message["card"]
    elements = card["elements"]

    # 找出 hr 分隔线的索引（映射分区之间的分隔）
    # 结构: [div, hr, div, hr, ..., div(风险提示)]
    # 策略：从最前面开始移除 (div + hr) 对
    while len(elements) > 2:
        body = json.dumps(message, ensure_ascii=False).encode("utf-8")
        if len(body) <= _MAX_MESSAGE_BYTES:
            break
        # 移除前两个元素（一个映射 div + 一个 hr）
        elements.pop(0)
        if elements and elements[0]["tag"] == "hr":
            elements.pop(0)

    return message


def send_message(report: PipelineReport) -> bool:
    """发送飞书卡片消息。

    Args:
        report: 流水线输出报告。

    Returns:
        发送成功返回 True，失败返回 False。
    """
    settings = get_settings()
    webhook_url = settings.feishu_webhook_url
    if not webhook_url:
        logger.error("飞书 Webhook URL 未配置，跳过推送")
        return False

    message = build_card_message(report)
    message = _truncate_message(message)

    # 签名校验
    if settings.feishu_webhook_secret:
        timestamp = str(int(time.time()))
        sign = generate_signature(settings.feishu_webhook_secret, timestamp)
        message["timestamp"] = timestamp
        message["sign"] = sign

    try:
        resp = requests.post(
            webhook_url,
            json=message,
            timeout=10,
        )
        resp.raise_for_status()
        result = resp.json()
        if result.get("code") == 0 or result.get("StatusCode") == 0:
            logger.info("飞书推送成功")
            return True
        logger.error("飞书推送失败: %s", result)
        return False
    except requests.RequestException as exc:
        logger.error("飞书推送请求异常: %s", exc)
        return False
    except Exception as exc:
        logger.error("飞书推送异常: %s", exc)
        return False
