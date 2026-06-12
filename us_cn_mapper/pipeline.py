"""主流水线 — 串联所有模块，执行完整的美股异动→A股映射流程。"""

from __future__ import annotations

import logging
from datetime import date

from us_cn_mapper.config import get_settings
from us_cn_mapper.database import find_verified_mapping, get_connection, save_mapping
from us_cn_mapper.feishu_bot import send_message
from us_cn_mapper.mapping_engine import map_single_stage
from us_cn_mapper.models import MappingResult, PipelineReport, VerificationStatus
from us_cn_mapper.us_market import scan_anomalies
from us_cn_mapper.validator import validate_mapping

logger = logging.getLogger(__name__)


def run_pipeline() -> PipelineReport | None:
    """执行完整流水线：获取数据→识别异动→映射→验证→存储→推送。

    Returns:
        PipelineReport 如果有异动股，否则 None。
    """
    settings = get_settings()
    today = date.today()

    # Step 1: 获取美股数据，识别异动
    logger.info("Step 1: 扫描美股异动...")
    events = scan_anomalies(threshold=settings.change_threshold)
    if not events:
        logger.info("无异动股，跳过推送")
        return None

    logger.info("发现 %d 只异动股: %s", len(events), ", ".join(e.ticker for e in events))

    # Step 2: 对每只异动股进行映射
    mappings: list[MappingResult] = []
    skipped_count = 0

    for event in events:
        # 2a: 查数据库是否已有已验证映射
        verified = find_verified_mapping(event.ticker)
        if verified is not None:
            logger.info("  %s: 命中已验证映射，直接复用", event.ticker)
            # 用当前事件替换，保留映射内容
            result = MappingResult(
                us_event=event,
                chain_paths=verified.chain_paths,
                a_stocks=verified.a_stocks,
                reasoning=verified.reasoning,
                verified=VerificationStatus.VERIFIED,
                verified_at=verified.verified_at,
            )
            mappings.append(result)
            skipped_count += 1
            continue

        # 2b: 调用 LLM 映射
        logger.info("  %s: 调用 LLM 映射...", event.ticker)
        try:
            result = map_single_stage(event)
        except Exception:
            logger.exception("  %s: LLM 映射失败，跳过", event.ticker)
            continue

        # Step 3: 概念板块交叉验证 (best-effort)
        logger.info("  %s: 概念板块交叉验证...", event.ticker)
        try:
            result = validate_mapping(result)
        except Exception:
            logger.warning("  %s: 概念板块验证异常，静默跳过", event.ticker, exc_info=True)

        mappings.append(result)

    if not mappings:
        logger.warning("所有映射均失败，跳过推送")
        return None

    # Step 4: 存入数据库
    logger.info("Step 4: 存入数据库...")
    conn = get_connection()
    try:
        for mapping in mappings:
            try:
                save_mapping(mapping, conn)
            except Exception:
                logger.warning("存储映射失败: %s", mapping.us_event.ticker, exc_info=True)
    finally:
        conn.close()

    # Step 5: 推送飞书
    report = PipelineReport(
        run_date=today,
        events=events,
        mappings=mappings,
        skipped_count=skipped_count,
    )

    logger.info("Step 5: 推送飞书...")
    success = send_message(report)
    if success:
        logger.info("推送成功")
    else:
        logger.warning("推送失败")

    return report
