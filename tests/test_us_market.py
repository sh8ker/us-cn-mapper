"""us_market 模块单元测试 — 使用 mock 避免真实 yfinance API 调用。"""

from __future__ import annotations

from datetime import date
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from us_cn_mapper.models import USStockEvent
from us_cn_mapper.us_market import fetch_stock_data, scan_anomalies


# ---------------------------------------------------------------------------
# 辅助工具
# ---------------------------------------------------------------------------

def _make_history(
    closes: list[float],
    volumes: list[int] | None = None,
    dates: list[date] | None = None,
) -> pd.DataFrame:
    """构造 yfinance Ticker.history() 返回格式的 DataFrame。"""
    n = len(closes)
    if dates is None:
        dates = [date(2026, 6, d) for d in range(n - 1, n + 4)][:n]
    if volumes is None:
        volumes = [10_000_000] * n
    idx = pd.DatetimeIndex(dates)
    return pd.DataFrame(
        {
            "Close": closes,
            "Open": closes,
            "High": closes,
            "Low": closes,
            "Volume": volumes,
        },
        index=idx,
    )


def _mock_ticker(history_df: pd.DataFrame, info: dict | None = None):
    """返回一个模拟 yfinance.Ticker 的 MagicMock。"""
    mock = MagicMock()
    mock.history.return_value = history_df
    mock.info = info or {"shortName": "TestCorp"}
    return mock


# ---------------------------------------------------------------------------
# fetch_stock_data 测试
# ---------------------------------------------------------------------------

class TestFetchStockData:
    """fetch_stock_data 单只股票获取测试。"""

    @patch("us_cn_mapper.us_market.yf.Ticker")
    def test_normal_fetch(self, mock_ticker_cls):
        """正常获取单只股票收盘价。"""
        hist = _make_history(
            closes=[100.0, 105.0],
            dates=[date(2026, 6, 10), date(2026, 6, 11)],
        )
        mock_ticker_cls.return_value = _mock_ticker(hist)

        result = fetch_stock_data("NVDA")

        assert result is not None
        assert result.ticker == "NVDA"
        assert result.close_price == 105.0
        assert result.change_pct == 5.0  # (105-100)/100 * 100
        assert result.trade_date == date(2026, 6, 11)

    @patch("us_cn_mapper.us_market.yf.Ticker")
    def test_empty_history_returns_none(self, mock_ticker_cls):
        """yfinance 返回空 DataFrame 时返回 None。"""
        mock_ticker_cls.return_value = _mock_ticker(pd.DataFrame())

        result = fetch_stock_data("BADTICKER")

        assert result is None

    @patch("us_cn_mapper.us_market.time.sleep")
    @patch("us_cn_mapper.us_market.yf.Ticker")
    def test_retry_on_failure(self, mock_ticker_cls, mock_sleep):
        """yfinance 请求失败时触发重试。"""
        # 前两次抛异常，第三次成功
        hist = _make_history(
            closes=[200.0, 210.0],
            dates=[date(2026, 6, 10), date(2026, 6, 11)],
        )
        mock_ticker = _mock_ticker(hist)
        mock_ticker.history = MagicMock(
            side_effect=[Exception("network error"), Exception("timeout"), hist]
        )
        mock_ticker_cls.return_value = mock_ticker

        result = fetch_stock_data("AMD")

        assert result is not None
        assert result.ticker == "AMD"
        # 应该有两次退避 sleep
        assert mock_sleep.call_count >= 2

    @patch("us_cn_mapper.us_market.time.sleep")
    @patch("us_cn_mapper.us_market.yf.Ticker")
    def test_max_retries_exhausted_returns_none(self, mock_ticker_cls, mock_sleep):
        """达到最大重试次数后返回 None。"""
        mock_ticker = MagicMock()
        mock_ticker.history.side_effect = Exception("persistent error")
        mock_ticker_cls.return_value = mock_ticker

        result = fetch_stock_data("NVDA")

        assert result is None
        assert mock_ticker.history.call_count == 3


# ---------------------------------------------------------------------------
# scan_anomalies 测试
# ---------------------------------------------------------------------------

class TestScanAnomalies:
    """scan_anomalies 批量扫描测试。"""

    @patch("us_cn_mapper.us_market.time.sleep")
    @patch("us_cn_mapper.us_market.fetch_stock_data")
    def test_sorted_by_abs_change_pct(self, mock_fetch, mock_sleep):
        """批量扫描结果按 |change_pct| 降序排列。"""
        mock_fetch.side_effect = [
            USStockEvent(ticker="AAPL", trade_date=date(2026, 6, 11),
                         close_price=200.0, change_pct=4.0),
            USStockEvent(ticker="NVDA", trade_date=date(2026, 6, 11),
                         close_price=900.0, change_pct=-7.5),
            USStockEvent(ticker="MSFT", trade_date=date(2026, 6, 11),
                         close_price=400.0, change_pct=5.2),
        ]

        results = scan_anomalies(watch_list=["AAPL", "NVDA", "MSFT"], threshold=3.0)

        assert len(results) == 3
        # |change_pct| 顺序: 7.5 > 5.2 > 4.0
        assert results[0].ticker == "NVDA"
        assert results[1].ticker == "MSFT"
        assert results[2].ticker == "AAPL"

    @patch("us_cn_mapper.us_market.time.sleep")
    @patch("us_cn_mapper.us_market.fetch_stock_data")
    def test_threshold_filtering(self, mock_fetch, mock_sleep):
        """涨跌幅阈值过滤正确。"""
        mock_fetch.side_effect = [
            USStockEvent(ticker="AAPL", trade_date=date(2026, 6, 11),
                         close_price=200.0, change_pct=2.5),   # 低于阈值
            USStockEvent(ticker="NVDA", trade_date=date(2026, 6, 11),
                         close_price=900.0, change_pct=-5.0),  # 超过阈值
            USStockEvent(ticker="MSFT", trade_date=date(2026, 6, 11),
                         close_price=400.0, change_pct=3.01),  # 刚好超过
        ]

        results = scan_anomalies(watch_list=["AAPL", "NVDA", "MSFT"], threshold=3.0)

        # 只有 NVDA 和 MSFT 超过阈值
        tickers = [e.ticker for e in results]
        assert "AAPL" not in tickers
        assert "NVDA" in tickers
        assert "MSFT" in tickers

    @patch("us_cn_mapper.us_market.time.sleep")
    @patch("us_cn_mapper.us_market.fetch_stock_data")
    def test_non_trading_day_returns_empty(self, mock_fetch, mock_sleep):
        """非交易日（所有 fetch 返回 None）返回空列表。"""
        mock_fetch.return_value = None

        results = scan_anomalies(watch_list=["NVDA", "AMD"], threshold=3.0)

        assert results == []

    @patch("us_cn_mapper.us_market.time.sleep")
    @patch("us_cn_mapper.us_market.fetch_stock_data")
    def test_default_watch_list_and_threshold(self, mock_fetch, mock_sleep):
        """不传参数时使用 config 中的默认关注列表和阈值。"""
        # 让所有 fetch 返回低于阈值的事件
        mock_fetch.return_value = USStockEvent(
            ticker="NVDA", trade_date=date(2026, 6, 11),
            close_price=900.0, change_pct=1.0,
        )

        results = scan_anomalies()

        # 默认阈值 3.0，change_pct=1.0 不应入选
        assert results == []
        # 应该对默认关注列表中每只股票都调用了 fetch
        assert mock_fetch.call_count > 0

    @patch("us_cn_mapper.us_market.time.sleep")
    @patch("us_cn_mapper.us_market.fetch_stock_data")
    def test_request_delay_between_calls(self, mock_fetch, mock_sleep):
        """请求之间有 2 秒延迟。"""
        mock_fetch.return_value = USStockEvent(
            ticker="X", trade_date=date(2026, 6, 11),
            close_price=100.0, change_pct=5.0,
        )

        scan_anomalies(watch_list=["A", "B", "C"], threshold=3.0)

        # 第一个 ticker 不 sleep，后续每个 sleep 一次
        sleep_calls = [c for c in mock_sleep.call_args_list
                       if c[0][0] == 2.0]
        assert len(sleep_calls) == 2  # B 和 C 之前各一次
