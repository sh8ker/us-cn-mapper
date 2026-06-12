---
title: "feat: 美股映射通 MVP 自动化流水线"
date: 2026-06-12
type: feat
origin: STRATEGY.md + ce-ideation + ce-brainstorm dialogue
---

# feat: 美股映射通 MVP 自动化流水线

## Summary

构建一个 Python 自动化流水线，每日美股收盘后识别异动股，用 LLM（DeepSeek）推理产业链映射关系并输出 A 股标的+逻辑链，盘前推送到飞书，映射结果存入 SQLite 数据库。先自用验证，成功后再分享。

## Problem Frame

A股散户（包括我们自己）在美股隔夜大涨后，无法快速找到真正受益的 A 股标的。现有方式（手动搜新闻、看概念股列表、听群消息）在速度和准确性上同时失灵。MVP 目标是先解决自己的问题——每日北京时间 5:30 启动流水线，7:00 前收到一份"美股异动→A 股映射+逻辑链"的推送。

---

## Requirements

- R1. 每日自动获取美股收盘数据，识别涨跌幅超过阈值（默认 3%，可配置）的异动股
- R2. 对每只异动股，用 LLM 推理产业链传导路径，输出 A 股受益标的+逻辑链
- R3. 用 A 股概念板块数据交叉验证 LLM 映射结果（best-effort，失败时静默跳过）
- R4. 将映射结果以结构化卡片消息推送到飞书
- R5. 映射结果存入数据库，人工校验后标记已验证，已验证映射下次直接复用不再调 LLM
- R6. 每日北京时间 5:30 自动执行流水线，7:00 前完成推送

---

## Key Technical Decisions

KTD1. **LLM 选型：DeepSeek V4-Flash 为主力** — 中文产业链推理质量优秀，月成本<$0.20，兼容 OpenAI SDK 格式。复杂多跳推理可升级到 DeepSeek V4-Pro。MVP 阶段先验证 Flash 质量，不足再升级。

KTD2. **数据源：yfinance（美股）+ AKShare（A 股）** — 均免费无需注册，AKShare 提供概念板块数据用于交叉验证。

KTD3. **存储：SQLite，2 表设计** — MVP 阶段使用 `events`（美股异动事件+日期）和 `mappings`（映射结果 JSON + verified 布尔字段）两张表。无需图数据库，后续分享阶段可迁移到 Neo4j。

KTD4. **映射引擎：单阶段 LLM 调用** — MVP 先用单次调用（CoT 推理 + JSON Schema 约束在同一次调用中完成，使用 DeepSeek 的 JSON Mode）。代码结构预留两阶段升级路径（函数分离），如单阶段质量不足再切换。

KTD5. **推送格式：飞书卡片消息** — 支持富文本+分区展示，比纯文本更易读，比富文本更结构化。

KTD6. **调度：APScheduler** — 开发阶段代码内调度，灵活调试。生产环境可迁移到 systemd timer。

---

## High-Level Technical Design

```mermaid
flowchart TD
    A[APScheduler 定时触发<br/>每日 5:30 AM CST] --> B[美股数据获取<br/>yfinance]
    B --> C{异动识别<br/>涨跌幅 > 阈值?}
    C -->|是| D[查数据库<br/>是否已有已验证映射?]
    C -->|否| Z[跳过，无推送]
    D -->|全部已验证| E[直接使用已验证映射]
    D -->|部分或无| F[LLM 单阶段调用<br/>CoT + JSON Schema]
    F --> G[AKShare 概念板块<br/>交叉验证<br/>best-effort]
    E --> H[生成映射报告]
    G --> H
    H --> I[飞书卡片推送]
    H --> J[存入 SQLite]
```

**验证规则：** LLM 映射结果经概念板块交叉验证后，匹配的标记为"待验证"（verified=pending），不匹配的标记置信度降低。人工复盘后手动标记 verified=true/false。已验证映射（verified=true）下次直接复用。

---

## Implementation Units

### U1. 项目骨架与配置 (infrastructure, supports R1-R6)

**Goal:** 创建项目目录结构、配置文件、依赖管理。

**Dependencies:** 无

**Files:**
- `us_cn_mapper/__init__.py`
- `us_cn_mapper/config.py`
- `us_cn_mapper/models.py`
- `pyproject.toml`
- `.env.example`

**Approach:** 使用 pyproject.toml 管理依赖（yfinance, akshare, openai, apscheduler, requests, pydantic）。config.py 从环境变量读取配置（LLM API key、飞书 Webhook URL、涨跌幅阈值等）。models.py 定义 Pydantic 数据模型（USStockEvent, MappingPath, AStockBeneficiary, MappingResult）。关注列表放入 config.py 常量。

**Patterns to follow:** 标准 Python 包结构，Pydantic v2 模型，环境变量配置。

**Test scenarios:**
- 配置从 .env 文件正确加载
- Pydantic 模型验证合法/非法数据
- 缺少必要环境变量时启动报错

**Verification:** `pip install -e .` 成功，`python -c "from us_cn_mapper.config import Settings"` 无报错。

---

### U2. 美股数据获取与异动识别 (R1)

**Goal:** 从 yfinance 获取美股收盘数据，识别涨跌幅超过阈值的异动股。

**Dependencies:** U1

**Files:**
- `us_cn_mapper/us_market.py`
- `tests/test_us_market.py`

**Approach:** 关注列表定义在 config.py 中（约 30 只核心美股：NVDA, AMD, TSM, AVGO, MRVL, ASML, META, GOOGL, MSFT, AMZN, TSLA, AAPL 等）。每日拉取收盘价和涨跌幅，筛选涨跌幅绝对值超过阈值（默认 3%）的个股。处理夏令时/冬令时差异（美东 4PM 收盘 = 北京次日 4/5AM）。加入请求间隔控制（2秒）和重试逻辑。

**Test scenarios:**
- 正常获取单只股票收盘价
- 批量获取关注列表，返回涨跌幅排序
- 涨跌幅阈值过滤正确
- yfinance 请求失败时的重试和降级
- 非交易日返回空列表

**Verification:** `python -m us_cn_mapper.us_market` 输出当日异动股列表。

---

### U3. LLM 产业链映射引擎 (R2)

**Goal:** 用 LLM 推理美股异动→A 股产业链映射，输出结构化结果。

**Dependencies:** U1

**Files:**
- `us_cn_mapper/mapping_engine.py`
- `us_cn_mapper/prompts.py`
- `tests/test_mapping_engine.py`

**Approach:** 单阶段调用：在同一次 LLM 调用中完成 CoT 推理 + JSON Schema 约束输出。使用 DeepSeek API（兼容 OpenAI SDK），temperature=0.3，启用 JSON Mode。prompts.py 存放系统提示词和用户提示词模板。代码结构预留两阶段升级路径（`map_cot` 和 `map_structured` 函数分离，默认走单阶段 `map_single_stage`）。few-shot 注入接口预留（`few_shot_examples` 参数），MVP 阶段初始为空列表。

**Test scenarios:**
- 单只美股异动的完整映射流程
- LLM 返回非法 JSON 时的解析降级
- API 调用失败时的重试
- 多只异动股批量处理

**Verification:** 手动运行映射引擎，检查 NVDA 异动映射结果是否包含中际旭创/新易盛等已知标的。

---

### U4. A 股概念板块交叉验证 (R3)

**Goal:** 用 AKShare 概念板块数据验证 LLM 映射结果的准确性。

**Dependencies:** U1

**Files:**
- `us_cn_mapper/validator.py`
- `tests/test_validator.py`

**Approach:** 对 LLM 输出的每个 A 股标的，查询其所属概念板块（AKShare `stock_board_concept_name_em`），检查是否与 LLM 声称的概念板块匹配。匹配的标记为"待验证"，不匹配的标记置信度降低。**Best-effort 模式：** AKShare 调用失败时静默跳过，不影响主流程。验证结果仅作为置信度标签附加在推送中，不作为过滤条件。不实现遗漏标的补充逻辑（这是优化，不是 MVP 必需）。

**Test scenarios:**
- 已知标的（中际旭创）属于"英伟达概念"板块验证通过
- LLM 幻觉标的不在任何相关概念板块中
- AKShare 请求失败时静默跳过，不抛异常

**Verification:** 运行验证器，检查 NVDA 映射结果的概念板块命中率。

---

### U5. 映射数据持久化 (R5)

**Goal:** 将映射结果存入 SQLite，已验证映射复用不重复调 LLM。

**Dependencies:** U1, U3

**Files:**
- `us_cn_mapper/database.py`
- `tests/test_database.py`

**Approach:** SQLite 存储 2 张表：(1) `events`——美股异动事件（ticker, date, change_pct, reason）；(2) `mappings`——映射结果（event_id FK, mapping_json, verified 默认 pending, verified_at）。每次映射前查 mappings 表中 verified=true 的记录，按 us_ticker 匹配。命中则直接复用整条映射（不做部分合并），未命中则调 LLM。人工复盘后手动更新 verified 字段。支持按日期查询历史映射。

**Test scenarios:**
- 存储和查询映射结果
- 已验证映射命中时跳过 LLM 调用
- 按日期范围查询历史映射
- 数据库文件不存在时自动创建

**Verification:** 存入一条映射→查询→确认可检索→标记验证→下次映射命中复用。

---

### U6. 飞书推送 (R4)

**Goal:** 将映射结果格式化为飞书卡片消息并推送。

**Dependencies:** U1

**Files:**
- `us_cn_mapper/feishu_bot.py`
- `tests/test_feishu_bot.py`

**Approach:** 使用飞书自定义机器人 Webhook，发送 interactive 卡片消息。卡片结构：标题（美股异动映射报告）→ 每只异动股一个分区（美股信息+产业链节点+A 股标的+置信度+验证状态）→ 底部风险提示。支持签名校验。纯 requests 实现，无需额外 SDK。

**Test scenarios:**
- 发送文本消息成功
- 发送卡片消息成功（含 Markdown 格式）
- Webhook URL 无效时的错误处理
- 签名校验正确生成
- 消息体超过 20KB 时的截断处理

**Verification:** 配置真实飞书 Webhook URL，发送测试消息，确认飞书群收到卡片。

---

### U7. 主流水线与定时调度 (R6)

**Goal:** 串联所有模块，实现每日自动执行的完整流水线。

**Dependencies:** U1, U2, U3, U4, U5, U6

**Files:**
- `us_cn_mapper/pipeline.py`
- `us_cn_mapper/__main__.py`

**Approach:** pipeline.py 定义 `run_pipeline()` 函数，按顺序执行：获取美股数据→异动识别→查已验证映射→LLM 映射（未命中部分）→概念板块验证（best-effort）→存数据库→推送飞书。__main__.py 提供命令行入口和 APScheduler 调度配置，支持 `python -m us_cn_mapper` 启动调度器（每日 5:30 AM CST，仅工作日），或 `python -m us_cn_mapper --once` 单次执行。

**Test scenarios:**
- 单次执行完整流水线（`--once` 模式）
- 无异动股时跳过推送
- 部分模块失败时的错误隔离（LLM 失败不影响已验证映射推送）
- 定时调度正确触发
- 时区处理正确（夏令时/冬令时）

**Verification:** `python -m us_cn_mapper --once` 完整执行，飞书收到推送。

---

## Scope Boundaries

### In scope
- 上述 7 个实现单元的全部功能
- 单用户自用场景（无需认证、多租户）
- 飞书单群推送
- 人工复盘验证（手动标记 verified）

### Deferred for later
- Web/移动端 UI
- 多用户系统与认证
- 合规包装（"产业链知识图谱"定位）
- 自动化回测/命中率统计（含次日回溯和批量历史回测）
- Neo4j 图数据库迁移
- 前瞻预案/映射日历功能
- 两阶段 LLM 调用升级
- few-shot 注入优化
- 概念板块遗漏标的补充

### Outside this product's identity
- 实时盘中监控
- 交易执行/下单
- 社交功能（分享、评论）

---

## Open Questions

- Q1. DeepSeek V4-Flash 的产业链推理质量是否足够？MVP 阶段先用 Flash 验证，如质量不足再升级到 V4-Pro 或切换到两阶段调用。
- Q2. 美股关注列表初始选哪些？建议 30 只核心科技股，后续可配置化。
- Q3. 涨跌幅阈值默认 3% 是否合适？可配置，后续根据实际异动频率调整。

---

## Risks and Mitigations

| Risk | Impact | Mitigation |
|------|--------|-----------|
| yfinance API 不稳定 | 无法获取美股数据 | 备用 Finnhub 免费层；本地缓存前日数据 |
| LLM 幻觉 | 映射结果不准确 | 概念板块交叉验证（best-effort）；人工复盘后标记 verified |
| DeepSeek API 限流 | 映射延迟 | 请求间隔控制；降级到 GPT-4o-mini |
| 飞书 Webhook 限流 | 推送失败 | 避开整点发送；消息合并 |
| 夏令时切换 | 调度时间错误 | 使用 pytz 时区感知调度；自动处理 |
| AKShare API 不稳定 | 概念板块验证失败 | best-effort 模式，失败时静默跳过 |

---

## Output Structure

```
us_cn_mapper/
├── __init__.py
├── __main__.py          # CLI 入口 + APScheduler 调度
├── config.py            # 配置管理 + 关注列表
├── models.py            # Pydantic 数据模型
├── us_market.py         # 美股数据获取
├── mapping_engine.py    # LLM 映射引擎
├── prompts.py           # LLM 提示词
├── validator.py         # 概念板块验证 (best-effort)
├── database.py          # SQLite 持久化 (2 表)
├── feishu_bot.py        # 飞书推送
├── pipeline.py          # 主流水线
└── data/
    └── mappings.db      # SQLite 数据库
tests/
├── test_us_market.py
├── test_mapping_engine.py
├── test_validator.py
├── test_database.py
├── test_feishu_bot.py
└── conftest.py
pyproject.toml
.env.example
```
