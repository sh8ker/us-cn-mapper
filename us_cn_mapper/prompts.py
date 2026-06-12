"""LLM 提示词模板 — 产业链映射的系统提示、用户提示构建和 JSON Schema 定义。"""

from __future__ import annotations

from us_cn_mapper.models import USStockEvent

SYSTEM_PROMPT = """\
你是一位供应链分析专家，擅长将美股异动映射到A股受益标的。

你的核心能力：
1. 深刻理解全球科技产业链的上下游关系
2. 精准识别美股异动对A股的传导路径
3. 区分直接供应商、间接供应商、替代品供应商等不同受益逻辑
4. 给出置信度评估（0-1），区分强逻辑和弱逻辑

映射原则：
- 优先映射有明确供应链关系的标的（如NVDA→光模块供应商）
- 传导路径需说明每个节点和方向（如"GPU需求拉动→光模块需求增长"）
- 置信度>0.7表示强逻辑（直接供应链关系），0.4-0.7表示中等逻辑（间接/预期驱动），<0.4表示弱逻辑（概念炒作）
- 每只美股异动至少给出2个传导节点和3个A股标的
- A股代码必须是6位数字（如300308），名称必须准确

请严格按照JSON格式输出。\
"""


def build_user_prompt(us_event: USStockEvent, few_shot_examples: list | None = None) -> str:
    """根据美股异动事件构建用户提示词。

    Args:
        us_event: 美股异动事件
        few_shot_examples: Few-shot 示例（预留接口，MVP阶段暂不使用）

    Returns:
        完整的用户提示词字符串
    """
    parts: list[str] = []

    # Few-shot 示例注入（预留）
    if few_shot_examples:
        parts.append("## 参考示例\n")
        for ex in few_shot_examples:
            parts.append(f"- {ex}\n")
        parts.append("\n")

    parts.append(f"## 美股异动事件\n")
    parts.append(f"- 股票代码: {us_event.ticker}")
    if us_event.name:
        parts.append(f"- 公司名称: {us_event.name}")
    parts.append(f"- 交易日期: {us_event.trade_date}")
    parts.append(f"- 收盘价: ${us_event.close_price:.2f}")
    parts.append(f"- 涨跌幅: {us_event.change_pct:+.2f}%")
    if us_event.volume is not None:
        parts.append(f"- 成交量: {us_event.volume:,}")

    parts.append("\n## 任务\n")
    parts.append("请分析该美股异动对A股的产业链传导影响，输出：\n")
    parts.append("1. **chain_paths**: 产业链传导路径，每个节点包含 node（节点名称）和 direction（传导方向说明）\n")
    parts.append("2. **a_stocks**: A股受益标的列表，每个标的包含 ticker（6位代码）、name（名称）、reason（受益逻辑）、confidence（置信度0-1）\n")
    parts.append("\n请以JSON格式输出，严格遵循以下结构：\n")

    return "".join(parts)


JSON_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "chain_paths": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "node": {
                        "type": "string",
                        "description": "产业链节点名称，如 'GPU芯片设计'",
                    },
                    "direction": {
                        "type": "string",
                        "description": "传导方向说明，如 '需求拉动'",
                    },
                },
                "required": ["node", "direction"],
            },
        },
        "a_stocks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "ticker": {
                        "type": "string",
                        "description": "A股代码，6位数字，如 300308",
                    },
                    "name": {
                        "type": "string",
                        "description": "A股名称，如 中际旭创",
                    },
                    "reason": {
                        "type": "string",
                        "description": "受益逻辑简述",
                    },
                    "confidence": {
                        "type": "number",
                        "description": "置信度，0-1之间",
                    },
                },
                "required": ["ticker", "name", "reason", "confidence"],
            },
        },
    },
    "required": ["chain_paths", "a_stocks"],
}
