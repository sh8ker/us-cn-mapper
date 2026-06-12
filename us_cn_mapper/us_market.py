"""美股数据获取与异动识别 — 使用 yfinance 获取收盘数据，筛选涨跌幅超阈值的异动股。"""

from __future__ import annotations

import logging
import time
from datetime import date

import yfinance as yf

from us_cn_mapper.config import DEFAULT_CHANGE_THRESHOLD, US_WATCH_LIST
from us_cn_mapper.models import USStockEvent

logger = logging.getLogger(__name__)

# 请求间隔（秒），避免 yfinance 限流
_REQUEST_DELAY: float = 2.0

# 重试配置
_MAX_RETRIES: int = 3
_RETRY_BACKOFF_BASE: float = 2.0  # 指数退避基数（秒）


def fetch_stock_data(ticker: str) -> USStockEvent | None:
    """获取单只股票最近交易日的收盘数据。

    Args:
        ticker: 美股代码，如 "NVDA"

    Returns:
        USStockEvent 或 None（数据不可用时）
    """
    for attempt in range(1, _MAX_RETRIES + 1):
        try:
            stock = yf.Ticker(ticker)
            hist = stock.history(period="5d")

            if hist.empty:
                logger.warning("ticker=%s 无历史数据（可能非交易日或代码无效）", ticker)
                return None

            # 取最后一行（最近交易日）
            last_row = hist.iloc[-1]
            prev_close = hist["Close"].iloc[-2] if len(hist) >= 2 else last_row["Close"]

            close_price = float(last_row["Close"])
            change_pct = round(
                (close_price - float(prev_close)) / float(prev_close) * 100, 2
            )
            volume = int(last_row["Volume"]) if last_row["Volume"] > 0 else None

            # 从 yfinance 获取公司名称（best-effort）
            name = ""
            try:
                info = stock.info
                name = info.get("shortName", info.get("longName", ""))
            except Exception:
                pass

            # 获取交易日期
            trade_date = last_row.name.date() if hasattr(last_row.name, "date") else date.today()

            return USStockEvent(
                ticker=ticker,
                name=name,
                trade_date=trade_date,
                close_price=close_price,
                change_pct=change_pct,
                volume=volume,
            )

        except Exception as exc:
            logger.warning(
                "ticker=%s 获取失败 (attempt %d/%d): %s",
                ticker,
                attempt,
                _MAX_RETRIES,
                exc,
            )
            if attempt < _MAX_RETRIES:
                backoff = _RETRY_BACKOFF_BASE ** attempt
                logger.info("ticker=%s 等待 %.1f 秒后重试", ticker, backoff)
                time.sleep(backoff)
            else:
                logger.error("ticker=%s 达到最大重试次数，跳过", ticker)
                return None

    return None


def scan_anomalies(
    watch_list: list[str] | None = None,
    threshold: float | None = None,
) -> list[USStockEvent]:
    """扫描关注列表，返回涨跌幅绝对值超过阈值的异动股。

    结果按 |change_pct| 降序排列。

    Args:
        watch_list: 关注列表，默认使用 config.US_WATCH_LIST
        threshold: 涨跌幅阈值（%），默认使用 config.DEFAULT_CHANGE_THRESHOLD

    Returns:
        异动股列表，非交易日或无数据时返回空列表
    """
    tickers = watch_list if watch_list is not None else US_WATCH_LIST
    thresh = threshold if threshold is not None else DEFAULT_CHANGE_THRESHOLD

    anomalies: list[USStockEvent] = []

    for i, ticker in enumerate(tickers):
        if i > 0:
            time.sleep(_REQUEST_DELAY)

        event = fetch_stock_data(ticker)
        if event is None:
            continue

        if abs(event.change_pct) > thresh:
            anomalies.append(event)

    # 按 |change_pct| 降序排列
    anomalies.sort(key=lambda e: abs(e.change_pct), reverse=True)
    return anomalies


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    results = scan_anomalies()
    if not results:
        print("今日无异动股。")
    else:
        print(f"今日异动股（共 {len(results)} 只）：")
        for ev in results:
            direction = "↑" if ev.change_pct > 0 else "↓"
            print(
                f"  {ev.ticker:6s} {ev.name:20s} {direction}{abs(ev.change_pct):6.2f}%  "
                f"收盘 ${ev.close_price:.2f}  日期 {ev.trade_date}"
            )
