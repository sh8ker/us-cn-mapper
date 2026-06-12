"""SQLite 持久化 — 2表设计：events + mappings。"""

from __future__ import annotations

import json
import sqlite3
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


def get_connection(db_path: str | None = None) -> sqlite3.Connection:
    """获取数据库连接，自动建表。"""
    path = db_path or _get_db_path()
    _ensure_db(path)
    return sqlite3.connect(path)


def save_event(event: USStockEvent, conn: sqlite3.Connection | None = None) -> int:
    """保存美股异动事件，返回 event_id。已存在则返回已有 id。"""
    close_conn = False
    if conn is None:
        conn = get_connection()
        close_conn = True

    try:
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
        conn.commit()
        return cursor.lastrowid  # type: ignore[return-value]
    finally:
        if close_conn:
            conn.close()


def save_mapping(mapping: MappingResult, conn: sqlite3.Connection | None = None) -> int:
    """保存映射结果，返回 mapping id。"""
    close_conn = False
    if conn is None:
        conn = get_connection()
        close_conn = True

    try:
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
        conn.commit()
        return cursor.lastrowid  # type: ignore[return-value]
    finally:
        if close_conn:
            conn.close()


def find_verified_mapping(
    ticker: str, conn: sqlite3.Connection | None = None
) -> MappingResult | None:
    """查找某美股 ticker 的已验证映射。命中则直接复用。"""
    close_conn = False
    if conn is None:
        conn = get_connection()
        close_conn = True

    try:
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

        event = USStockEvent(
            ticker=row[0],
            name=row[1],
            trade_date=date.fromisoformat(row[2]),
            close_price=row[3],
            change_pct=row[4],
            volume=row[5],
        )
        data = json.loads(row[6])
        return MappingResult(
            us_event=event,
            chain_paths=[MappingPath(**p) for p in data.get("chain_paths", [])],
            a_stocks=[AStockBeneficiary(**s) for s in data.get("a_stocks", [])],
            reasoning=data.get("reasoning", ""),
            verified=VerificationStatus(row[7]),
            verified_at=datetime.fromisoformat(row[8]) if row[8] else None,
        )
    finally:
        if close_conn:
            conn.close()


def update_verified(
    mapping_id: int,
    verified: VerificationStatus,
    conn: sqlite3.Connection | None = None,
) -> None:
    """更新映射的验证状态。"""
    close_conn = False
    if conn is None:
        conn = get_connection()
        close_conn = True

    try:
        conn.execute(
            "UPDATE mappings SET verified = ?, verified_at = ? WHERE id = ?",
            (
                verified.value,
                datetime.now().isoformat() if verified != VerificationStatus.PENDING else None,
                mapping_id,
            ),
        )
        conn.commit()
    finally:
        if close_conn:
            conn.close()


def query_mappings_by_date(
    start_date: date, end_date: date | None = None,
    conn: sqlite3.Connection | None = None,
) -> list[MappingResult]:
    """按日期范围查询映射历史。"""
    close_conn = False
    if conn is None:
        conn = get_connection()
        close_conn = True

    if end_date is None:
        end_date = start_date

    try:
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

        results = []
        for row in rows:
            event = USStockEvent(
                ticker=row[0],
                name=row[1],
                trade_date=date.fromisoformat(row[2]),
                close_price=row[3],
                change_pct=row[4],
                volume=row[5],
            )
            data = json.loads(row[6])
            results.append(
                MappingResult(
                    us_event=event,
                    chain_paths=[MappingPath(**p) for p in data.get("chain_paths", [])],
                    a_stocks=[AStockBeneficiary(**s) for s in data.get("a_stocks", [])],
                    reasoning=data.get("reasoning", ""),
                    verified=VerificationStatus(row[7]),
                    verified_at=datetime.fromisoformat(row[8]) if row[8] else None,
                )
            )
        return results
    finally:
        if close_conn:
            conn.close()
