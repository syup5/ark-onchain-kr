"""
[과업 A · 창업사업화] 정규화 저장소 (SQLite)
==============================================================
과업지시서 III. 기술요건 > 데이터 수집: "공개 RPC/REST API 연동, 정규화 저장"

RPC가 돌려주는 원본은 16진수 문자열·Wei 단위·중첩 객체가 섞여 있어 그대로는
집계할 수 없다. 본 모듈은 이를 다음 규칙으로 정규화한다.

  hex string  → INTEGER            (예: "0x187d4ca" → 25679050)
  Wei         → ETH REAL 병기      (1 ETH = 10^18 Wei)
  Wei/gas     → Gwei REAL 병기     (1 Gwei = 10^9 Wei)
  unix ts     → ISO8601 UTC/KST 문자열 병기
  tx type     → EIP-2718 타입코드 INTEGER + 국문 라벨

정규화 결과는 SQLite에 UPSERT 저장하여 재수집 시 중복이 발생하지 않는다.
"""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable
from importlib import import_module

_SRC = Path(__file__).resolve().parent
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
_M = lambda n: import_module(next(p.stem for p in _SRC.glob(f"*_{n}.py")))  # noqa: E731

cfg = _M("config")

KST = timezone(timedelta(hours=9))
WEI_PER_ETH = 10**18
WEI_PER_GWEI = 10**9

SCHEMA_VERSION = 1

DDL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

-- 블록 정규화 테이블 -------------------------------------------------------
CREATE TABLE IF NOT EXISTS blocks (
    block_number      INTEGER PRIMARY KEY,
    block_hash        TEXT    NOT NULL UNIQUE,
    parent_hash       TEXT    NOT NULL,
    block_timestamp   INTEGER NOT NULL,
    ts_utc            TEXT    NOT NULL,
    ts_kst            TEXT    NOT NULL,
    miner             TEXT,
    gas_used          INTEGER NOT NULL,
    gas_limit         INTEGER NOT NULL,
    gas_utilization   REAL    NOT NULL,      -- gas_used / gas_limit
    base_fee_wei      INTEGER,
    base_fee_gwei     REAL,
    blob_gas_used     INTEGER,
    excess_blob_gas   INTEGER,
    size_bytes        INTEGER,
    tx_count          INTEGER NOT NULL,
    withdrawal_count  INTEGER DEFAULT 0,
    burned_fee_eth    REAL,                  -- base_fee_wei * gas_used / 1e18 (EIP-1559 소각)
    chain_id          INTEGER NOT NULL,
    ingested_at       TEXT    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_blocks_ts    ON blocks(block_timestamp);
CREATE INDEX IF NOT EXISTS idx_blocks_miner ON blocks(miner);

-- 트랜잭션 정규화 테이블 ---------------------------------------------------
CREATE TABLE IF NOT EXISTS transactions (
    tx_hash               TEXT    PRIMARY KEY,
    block_number          INTEGER NOT NULL,
    tx_index              INTEGER NOT NULL,
    block_timestamp       INTEGER NOT NULL,
    from_addr             TEXT    NOT NULL,
    to_addr               TEXT,                  -- NULL이면 컨트랙트 생성
    value_wei             TEXT    NOT NULL,      -- 2^63 초과 가능 → TEXT 보존
    value_eth             REAL    NOT NULL,
    gas_limit             INTEGER,
    gas_price_wei         INTEGER,
    gas_price_gwei        REAL,
    max_fee_gwei          REAL,
    max_priority_fee_gwei REAL,
    tx_type               INTEGER NOT NULL,
    tx_type_label         TEXT    NOT NULL,
    nonce                 INTEGER,
    input_size_bytes      INTEGER NOT NULL,
    is_contract_creation  INTEGER NOT NULL,      -- 0/1
    is_contract_call      INTEGER NOT NULL,      -- input 데이터 존재 여부
    ingested_at           TEXT    NOT NULL,
    FOREIGN KEY (block_number) REFERENCES blocks(block_number) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_tx_block ON transactions(block_number);
CREATE INDEX IF NOT EXISTS idx_tx_from  ON transactions(from_addr);
CREATE INDEX IF NOT EXISTS idx_tx_to    ON transactions(to_addr);
CREATE INDEX IF NOT EXISTS idx_tx_type  ON transactions(tx_type);
CREATE INDEX IF NOT EXISTS idx_tx_ts    ON transactions(block_timestamp);

-- 수집 실행 이력 (유지보수·모니터링 근거) ---------------------------------
CREATE TABLE IF NOT EXISTS collection_runs (
    run_id            TEXT PRIMARY KEY,
    started_at        TEXT NOT NULL,
    finished_at       TEXT,
    status            TEXT NOT NULL,          -- running|success|partial|failed
    from_block        INTEGER,
    to_block          INTEGER,
    blocks_collected  INTEGER DEFAULT 0,
    tx_collected      INTEGER DEFAULT 0,
    rpc_calls         INTEGER DEFAULT 0,
    rpc_success_rate  REAL,
    duration_sec      REAL,
    endpoint_report   TEXT,                   -- JSON
    error             TEXT
);

-- 파이프라인 이벤트 로그 (이슈·패치 리포트 원천) -------------------------
CREATE TABLE IF NOT EXISTS pipeline_events (
    event_id    INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at TEXT NOT NULL,
    severity    TEXT NOT NULL,               -- INFO|WARN|ERROR|CRITICAL
    component   TEXT NOT NULL,
    code        TEXT NOT NULL,
    message     TEXT NOT NULL,
    detail      TEXT
);
CREATE INDEX IF NOT EXISTS idx_events_at ON pipeline_events(occurred_at);

-- 지표 스냅샷 (API/대시보드가 즉시 읽는 계산 결과) -----------------------
CREATE TABLE IF NOT EXISTS metric_snapshots (
    snapshot_id  INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at   TEXT NOT NULL,
    from_block   INTEGER NOT NULL,
    to_block     INTEGER NOT NULL,
    payload      TEXT NOT NULL               -- JSON
);
CREATE INDEX IF NOT EXISTS idx_snap_at ON metric_snapshots(created_at);

CREATE TABLE IF NOT EXISTS schema_meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


# --------------------------------------------------------------------------
# 정규화 헬퍼
# --------------------------------------------------------------------------
def hex_to_int(v: Any, default: int | None = None) -> int | None:
    """'0x...' 또는 int → int. 실패 시 default."""
    if v is None:
        return default
    if isinstance(v, int):
        return v
    try:
        s = str(v)
        return int(s, 16) if s.startswith(("0x", "0X")) else int(s)
    except (TypeError, ValueError):
        return default


def wei_to_eth(wei: int | None) -> float:
    return 0.0 if wei is None else wei / WEI_PER_ETH


def wei_to_gwei(wei: int | None) -> float | None:
    return None if wei is None else wei / WEI_PER_GWEI


def ts_to_iso(ts: int, tz: timezone = timezone.utc) -> str:
    return datetime.fromtimestamp(ts, tz).isoformat(timespec="seconds")


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def normalize_block(raw: dict[str, Any], chain_id: int) -> dict[str, Any]:
    """RPC 원본 블록 → 정규화 레코드."""
    gas_used = hex_to_int(raw.get("gasUsed"), 0) or 0
    gas_limit = hex_to_int(raw.get("gasLimit"), 0) or 0
    base_fee = hex_to_int(raw.get("baseFeePerGas"))
    ts = hex_to_int(raw.get("timestamp"), 0) or 0
    txs = raw.get("transactions") or []
    return {
        "block_number": hex_to_int(raw.get("number"), 0),
        "block_hash": raw.get("hash", ""),
        "parent_hash": raw.get("parentHash", ""),
        "block_timestamp": ts,
        "ts_utc": ts_to_iso(ts, timezone.utc),
        "ts_kst": ts_to_iso(ts, KST),
        "miner": (raw.get("miner") or "").lower() or None,
        "gas_used": gas_used,
        "gas_limit": gas_limit,
        "gas_utilization": round(gas_used / gas_limit, 6) if gas_limit else 0.0,
        "base_fee_wei": base_fee,
        "base_fee_gwei": round(wei_to_gwei(base_fee), 6) if base_fee is not None else None,
        "blob_gas_used": hex_to_int(raw.get("blobGasUsed")),
        "excess_blob_gas": hex_to_int(raw.get("excessBlobGas")),
        "size_bytes": hex_to_int(raw.get("size")),
        "tx_count": len(txs),
        "withdrawal_count": len(raw.get("withdrawals") or []),
        "burned_fee_eth": round(base_fee * gas_used / WEI_PER_ETH, 9) if base_fee is not None else None,
        "chain_id": chain_id,
        "ingested_at": now_iso(),
    }


def normalize_tx(raw: dict[str, Any], block_ts: int) -> dict[str, Any]:
    """RPC 원본 트랜잭션 → 정규화 레코드."""
    tx_type = hex_to_int(raw.get("type"), 0) or 0
    to_addr = raw.get("to")
    inp = raw.get("input") or "0x"
    input_bytes = max(0, (len(inp) - 2) // 2)
    value_wei = hex_to_int(raw.get("value"), 0) or 0
    gas_price = hex_to_int(raw.get("gasPrice"))
    max_fee = hex_to_int(raw.get("maxFeePerGas"))
    max_prio = hex_to_int(raw.get("maxPriorityFeePerGas"))
    return {
        "tx_hash": raw.get("hash", ""),
        "block_number": hex_to_int(raw.get("blockNumber"), 0),
        "tx_index": hex_to_int(raw.get("transactionIndex"), 0),
        "block_timestamp": block_ts,
        "from_addr": (raw.get("from") or "").lower(),
        "to_addr": to_addr.lower() if to_addr else None,
        "value_wei": str(value_wei),
        "value_eth": round(wei_to_eth(value_wei), 12),
        "gas_limit": hex_to_int(raw.get("gas")),
        "gas_price_wei": gas_price,
        "gas_price_gwei": round(wei_to_gwei(gas_price), 6) if gas_price is not None else None,
        "max_fee_gwei": round(wei_to_gwei(max_fee), 6) if max_fee is not None else None,
        "max_priority_fee_gwei": round(wei_to_gwei(max_prio), 6) if max_prio is not None else None,
        "tx_type": tx_type,
        "tx_type_label": cfg.METRICS["tx_type_labels_ko"].get(tx_type, f"기타 (Type {tx_type})"),
        "nonce": hex_to_int(raw.get("nonce")),
        "input_size_bytes": input_bytes,
        "is_contract_creation": 1 if to_addr is None else 0,
        "is_contract_call": 1 if input_bytes > 0 and to_addr is not None else 0,
        "ingested_at": now_iso(),
    }


# --------------------------------------------------------------------------
# 저장소
# --------------------------------------------------------------------------
class OnchainStore:
    """과업 A 전용 정규화 저장소."""

    def __init__(self, db_path: Path | str | None = None):
        self.db_path = Path(db_path or cfg.DB_PATH)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(DDL)
        self.conn.execute(
            "INSERT INTO schema_meta(key,value) VALUES('schema_version',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(SCHEMA_VERSION),),
        )
        self.conn.execute(
            "INSERT INTO schema_meta(key,value) VALUES('project','A:창업사업화-국문온체인지표') "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
        )
        self.conn.commit()

    # -- 쓰기 ----------------------------------------------------------
    def upsert_blocks(self, rows: Iterable[dict[str, Any]]) -> int:
        rows = list(rows)
        if not rows:
            return 0
        cols = list(rows[0].keys())
        sql = (
            f"INSERT INTO blocks ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
            f"ON CONFLICT(block_number) DO UPDATE SET "
            + ",".join(f"{c}=excluded.{c}" for c in cols if c != "block_number")
        )
        self.conn.executemany(sql, [tuple(r[c] for c in cols) for r in rows])
        self.conn.commit()
        return len(rows)

    def upsert_transactions(self, rows: Iterable[dict[str, Any]]) -> int:
        rows = list(rows)
        if not rows:
            return 0
        cols = list(rows[0].keys())
        sql = (
            f"INSERT INTO transactions ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
            f"ON CONFLICT(tx_hash) DO UPDATE SET "
            + ",".join(f"{c}=excluded.{c}" for c in cols if c != "tx_hash")
        )
        self.conn.executemany(sql, [tuple(r[c] for c in cols) for r in rows])
        self.conn.commit()
        return len(rows)

    def start_run(self, run_id: str, from_block: int, to_block: int) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO collection_runs(run_id,started_at,status,from_block,to_block) "
            "VALUES (?,?,'running',?,?)",
            (run_id, now_iso(), from_block, to_block),
        )
        self.conn.commit()

    def finish_run(self, run_id: str, **kw: Any) -> None:
        allowed = {
            "status", "blocks_collected", "tx_collected", "rpc_calls",
            "rpc_success_rate", "duration_sec", "endpoint_report", "error",
        }
        fields = {k: v for k, v in kw.items() if k in allowed}
        fields["finished_at"] = now_iso()
        if isinstance(fields.get("endpoint_report"), (dict, list)):
            fields["endpoint_report"] = json.dumps(fields["endpoint_report"], ensure_ascii=False)
        sets = ",".join(f"{k}=?" for k in fields)
        self.conn.execute(
            f"UPDATE collection_runs SET {sets} WHERE run_id=?", (*fields.values(), run_id)
        )
        self.conn.commit()

    def log_event(self, severity: str, component: str, code: str, message: str, detail: Any = None) -> None:
        self.conn.execute(
            "INSERT INTO pipeline_events(occurred_at,severity,component,code,message,detail) VALUES (?,?,?,?,?,?)",
            (
                now_iso(), severity, component, code, message,
                json.dumps(detail, ensure_ascii=False, default=str) if detail is not None else None,
            ),
        )
        self.conn.commit()

    def save_snapshot(self, payload: dict[str, Any]) -> int:
        cur = self.conn.execute(
            "INSERT INTO metric_snapshots(created_at,from_block,to_block,payload) VALUES (?,?,?,?)",
            (
                now_iso(),
                payload.get("range", {}).get("from_block", 0),
                payload.get("range", {}).get("to_block", 0),
                json.dumps(payload, ensure_ascii=False, default=str),
            ),
        )
        self.conn.commit()
        return int(cur.lastrowid or 0)

    # -- 읽기 ----------------------------------------------------------
    def q(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, params).fetchall()

    def one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, params).fetchone()

    def scalar(self, sql: str, params: tuple = (), default: Any = None) -> Any:
        row = self.one(sql, params)
        return default if row is None or row[0] is None else row[0]

    def block_range(self) -> tuple[int, int]:
        row = self.one("SELECT MIN(block_number) lo, MAX(block_number) hi FROM blocks")
        if not row or row["lo"] is None:
            return (0, 0)
        return (int(row["lo"]), int(row["hi"]))

    def missing_blocks(self) -> list[int]:
        """저장 구간 내 결측 블록 번호. 유지보수 단계의 핵심 무결성 지표."""
        lo, hi = self.block_range()
        if hi <= lo:
            return []
        have = {int(r["block_number"]) for r in self.q("SELECT block_number FROM blocks")}
        return [n for n in range(lo, hi + 1) if n not in have]

    def latest_snapshot(self) -> dict[str, Any] | None:
        row = self.one("SELECT payload FROM metric_snapshots ORDER BY snapshot_id DESC LIMIT 1")
        return json.loads(row["payload"]) if row else None

    def counts(self) -> dict[str, int]:
        return {
            "blocks": int(self.scalar("SELECT COUNT(*) FROM blocks", default=0)),
            "transactions": int(self.scalar("SELECT COUNT(*) FROM transactions", default=0)),
            "runs": int(self.scalar("SELECT COUNT(*) FROM collection_runs", default=0)),
            "events": int(self.scalar("SELECT COUNT(*) FROM pipeline_events", default=0)),
            "snapshots": int(self.scalar("SELECT COUNT(*) FROM metric_snapshots", default=0)),
        }

    def integrity_check(self) -> dict[str, Any]:
        """DB 무결성 · 참조 일관성 검사 (유지보수 리포트용)."""
        pragma = self.scalar("PRAGMA integrity_check", default="unknown")
        orphan_tx = int(self.scalar(
            "SELECT COUNT(*) FROM transactions t LEFT JOIN blocks b "
            "ON t.block_number=b.block_number WHERE b.block_number IS NULL", default=0))
        tx_mismatch = self.q(
            "SELECT b.block_number, b.tx_count declared, COUNT(t.tx_hash) stored "
            "FROM blocks b LEFT JOIN transactions t ON t.block_number=b.block_number "
            "GROUP BY b.block_number HAVING declared <> stored LIMIT 20"
        )
        broken_chain = self.q(
            "SELECT a.block_number FROM blocks a JOIN blocks b ON b.block_number = a.block_number - 1 "
            "WHERE a.parent_hash <> b.block_hash LIMIT 20"
        )
        return {
            "pragma_integrity_check": pragma,
            "orphan_transactions": orphan_tx,
            "tx_count_mismatch": [dict(r) for r in tx_mismatch],
            "parent_hash_chain_breaks": [int(r["block_number"]) for r in broken_chain],
            "missing_blocks": self.missing_blocks(),
        }

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "OnchainStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


if __name__ == "__main__":
    with OnchainStore() as st:
        print("DB:", st.db_path)
        print("counts:", st.counts())
        print("range :", st.block_range())
