"""U5: 映射数据持久化测试。"""

import json
import tempfile
from datetime import date, datetime
from pathlib import Path

import pytest

from us_cn_mapper.database import (
    find_verified_mapping,
    get_connection,
    query_mappings_by_date,
    save_event,
    save_mapping,
    update_verified,
)
from us_cn_mapper.models import (
    AStockBeneficiary,
    MappingPath,
    MappingResult,
    USStockEvent,
    VerificationStatus,
)


@pytest.fixture
def db_path(tmp_path):
    return str(tmp_path / "test.db")


@pytest.fixture
def conn(db_path):
    c = get_connection(db_path)
    yield c
    c.close()


@pytest.fixture
def sample_event():
    return USStockEvent(
        ticker="NVDA",
        name="NVIDIA Corporation",
        trade_date=date(2026, 6, 12),
        close_price=135.0,
        change_pct=5.2,
        volume=1000000,
    )


@pytest.fixture
def sample_mapping(sample_event):
    return MappingResult(
        us_event=sample_event,
        chain_paths=[
            MappingPath(node="GPU芯片设计", direction="需求拉动"),
            MappingPath(node="光模块", direction="算力需求传导"),
        ],
        a_stocks=[
            AStockBeneficiary(
                ticker="300308",
                name="中际旭创",
                reason="光模块龙头，受益于AI算力需求",
                confidence=0.85,
            ),
            AStockBeneficiary(
                ticker="300502",
                name="新易盛",
                reason="光模块供应商",
                confidence=0.7,
            ),
        ],
        reasoning="NVIDIA GPU需求拉动光模块产业链",
        verified=VerificationStatus.PENDING,
    )


class TestSaveAndQuery:
    def test_save_and_query_event(self, conn, sample_event):
        event_id = save_event(sample_event, conn)
        assert event_id > 0

    def test_save_event_idempotent(self, conn, sample_event):
        id1 = save_event(sample_event, conn)
        id2 = save_event(sample_event, conn)
        assert id1 == id2

    def test_save_and_query_mapping(self, conn, sample_mapping):
        mapping_id = save_mapping(sample_mapping, conn)
        assert mapping_id > 0

    def test_find_verified_mapping_not_found(self, conn, sample_mapping):
        save_mapping(sample_mapping, conn)
        result = find_verified_mapping("NVDA", conn)
        assert result is None  # pending, not verified

    def test_find_verified_mapping_hit(self, conn, sample_mapping):
        sample_mapping.verified = VerificationStatus.VERIFIED
        sample_mapping.verified_at = datetime.now()
        save_mapping(sample_mapping, conn)
        result = find_verified_mapping("NVDA", conn)
        assert result is not None
        assert result.us_event.ticker == "NVDA"
        assert len(result.a_stocks) == 2
        assert result.verified == VerificationStatus.VERIFIED

    def test_query_by_date_range(self, conn, sample_mapping):
        save_mapping(sample_mapping, conn)
        results = query_mappings_by_date(date(2026, 6, 12), conn=conn)
        assert len(results) == 1
        assert results[0].us_event.ticker == "NVDA"

    def test_query_by_date_range_empty(self, conn, sample_mapping):
        save_mapping(sample_mapping, conn)
        results = query_mappings_by_date(date(2025, 1, 1), date(2025, 12, 31), conn=conn)
        assert len(results) == 0


class TestVerifiedMapping:
    def test_update_verified_status(self, conn, sample_mapping):
        mapping_id = save_mapping(sample_mapping, conn)
        update_verified(mapping_id, VerificationStatus.VERIFIED, conn)

        result = find_verified_mapping("NVDA", conn)
        assert result is not None
        assert result.verified == VerificationStatus.VERIFIED
        assert result.verified_at is not None

    def test_rejected_mapping_not_returned(self, conn, sample_mapping):
        mapping_id = save_mapping(sample_mapping, conn)
        update_verified(mapping_id, VerificationStatus.REJECTED, conn)

        result = find_verified_mapping("NVDA", conn)
        assert result is None  # rejected should not be returned


class TestAutoCreate:
    def test_db_auto_created(self, tmp_path):
        db_path = str(tmp_path / "subdir" / "test.db")
        conn = get_connection(db_path)
        assert Path(db_path).exists()
        conn.close()
