"""SQLite 持久化 — 2表设计：events + mappings。"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from us_cn_mapper.config import get_settings
from us_cn_mapper.models import (
    AStockBeneficiary,
    MappingPath,
    MappingResult,
    USStockEvent,
    VerificationStatus,
)

logger = logging.getLogger(__name__)


def _get_db_path() -> str:
    return get_settings().db_path


def _ensure_db(db_path: str) -> None:
    """确保数据库文件和表结构存在。"""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticker TEXT NOT NULL,
                name TEXT NOT NULL DEFAULT '',
                trade_date TEXT NOT NULL,
                close_price REAL NOT NULL,
                change_pct REAL NOT NULL,
                volume INTEGER,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(ticker, trade_date)
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS mappings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                event_id INTEGER NOT NULL,
                mapping_json TEXT NOT NULL,
                verified TEXT NOT NULL DEFAULT 'pending',
                verified_at TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                FOREIGN KEY (event_id) REFERENCES events(id)
            )
        """)
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_mappings_verified ON mappings(verified)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_events_ticker_date ON events(ticker, trade_date)"
        )


@contextmanager
def _auto_conn(db_path: str | None = None):
    """自动管理数据库连接的上下文管理器。"""
    path = db_path or _get_db_path()
    _ensure_db(path)
    conn = sqlite3.connect(path)
    try:
        yield conn
    finally:
        conn.close()


def get_connection(db_path: str | None = None) -> sqlite3.Connection:
    """获取数据库连接，自动建表。"""
    path = db_path or _get_db_path()
    _ensure_db(path)
    return sqlite3.connect(path)


def _row_to_mapping_result(row: tuple) -> MappingResult:
    """将数据库查询行反序列化为 MappingResult。"""
    event = USStockEvent(
        ticker=row[0],
        name=row[1],
        trade_date=date.fromisoformat(row[2]),
        close_price=row[3],
        change_pct=row[4],
        volume=row[5],
    )
    try:
        data = json.loads(row[6])
    except (json.JSONDecodeError, TypeError):
        logger.warning("mapping_json 反序列化失败，返回空映射: %s", str(row[6])[:100])
        data = {}
    return MappingResult(
        us_event=event,
        chain_paths=[MappingPath(**p) for p in data.get("chain_paths", [])],
        a_stocks=[AStockBeneficiary(**s) for s in data.get("a_stocks", [])],
        reasoning=data.get("reasoning", ""),
        verified=VerificationStatus(row[7]),
        verified_at=datetime.fromisoformat(row[8]) if row[8] else None,
    )


def save_event(event: USStockEvent, conn: sqlite3.Connection | None = None) -> int:
    """保存美股异动事件，返回 event_id。已存在则返回已有 id。"""
    with _auto_conn() as auto_conn:
        conn = conn or auto_conn
        row = conn.execute(
            "SELECT id FROM events WHERE ticker = ? AND trade_date = ?",
            (event.ticker, event.trade_date.isoformat()),
        ).fetchone()
        if row:
            return row[0]

        cursor = conn.execute(
            """INSERT INTO events (ticker, name, trade_date, close_price, change_pct, volume)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                event.ticker,
                event.name,
                event.trade_date.isoformat(),
                event.close_price,
                event.change_pct,
                event.volume,
            ),
        )
        return cursor.lastrowid  # type: ignore[return-value]


def save_mapping(
    mapping: MappingResult,
    conn: sqlite3.Connection | None = None,
    _skip_commit: bool = False,
) -> int:
    """保存映射结果，返回 mapping id。

    Args:
        _skip_commit: 内部参数，事务模式下跳过自动 commit。
    """
    with _auto_conn() as auto_conn:
        conn = conn or auto_conn
        event_id = save_event(mapping.us_event, conn)
        mapping_json = json.dumps(
            {
                "chain_paths": [p.model_dump() for p in mapping.chain_paths],
                "a_stocks": [s.model_dump() for s in mapping.a_stocks],
                "reasoning": mapping.reasoning,
            },
            ensure_ascii=False,
        )
        cursor = conn.execute(
            """INSERT INTO mappings (event_id, mapping_json, verified, verified_at)
               VALUES (?, ?, ?, ?)""",
            (
                event_id,
                mapping_json,
                mapping.verified.value,
                mapping.verified_at.isoformat() if mapping.verified_at else None,
            ),
        )
        if not _skip_commit:
            conn.commit()
        return cursor.lastrowid  # type: ignore[return-value]


def find_verified_mapping(
    ticker: str, conn: sqlite3.Connection | None = None
) -> MappingResult | None:
    """查找某美股 ticker 的已验证映射。命中则直接复用。"""
    with _auto_conn() as auto_conn:
        conn = conn or auto_conn
        row = conn.execute(
            """
            SELECT e.ticker, e.name, e.trade_date, e.close_price, e.change_pct, e.volume,
                   m.mapping_json, m.verified, m.verified_at
            FROM mappings m
            JOIN events e ON m.event_id = e.id
            WHERE e.ticker = ? AND m.verified = 'verified'
            ORDER BY m.created_at DESC
            LIMIT 1
            """,
            (ticker,),
        ).fetchone()

        if not row:
            return None

        return _row_to_mapping_result(row)


def update_verified(
    mapping_id: int,
    verified: VerificationStatus,
    conn: sqlite3.Connection | None = None,
) -> None:
    """更新映射的验证状态。"""
    with _auto_conn() as auto_conn:
        conn = conn or auto_conn
        conn.execute(
            "UPDATE mappings SET verified = ?, verified_at = ? WHERE id = ?",
            (
                verified.value,
                datetime.now().isoformat() if verified != VerificationStatus.PENDING else None,
                mapping_id,
            ),
        )
        conn.commit()


def query_mappings_by_date(
    start_date: date, end_date: date | None = None,
    conn: sqlite3.Connection | None = None,
) -> list[MappingResult]:
    """按日期范围查询映射历史。"""
    if end_date is None:
        end_date = start_date

    with _auto_conn() as auto_conn:
        conn = conn or auto_conn
        rows = conn.execute(
            """
            SELECT e.ticker, e.name, e.trade_date, e.close_price, e.change_pct, e.volume,
                   m.mapping_json, m.verified, m.verified_at
            FROM mappings m
            JOIN events e ON m.event_id = e.id
            WHERE e.trade_date BETWEEN ? AND ?
            ORDER BY ABS(e.change_pct) DESC
            """,
            (start_date.isoformat(), end_date.isoformat()),
        ).fetchall()

        return [_row_to_mapping_result(row) for row in rows]
