"""
정규화 저장소(SQLite)를 원천으로 3개 지표군을 산출한다.

  ① 블록 지표   — 블록 생성 간격, 가스 사용률, Base Fee, 블록 크기, 소각량
  ② 트랜잭션 지표 — 건수, 전송량, 수수료 분포, EIP-2718 타입 분포, 컨트랙트 상호작용
  ③ 네트워크 지표 — 활성 주소, 상위 주소, 블록 제안자(빌더) 집중도(HHI)

모든 산출값은 저장된 원본에서 재현 가능하며, 임의 보정이나 추정을 하지 않는다.
데이터가 없으면 0/None을 반환하고 절대 값을 만들어내지 않는다.
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path
from typing import Any
from importlib import import_module

_SRC = Path(__file__).resolve().parent
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
_M = lambda n: import_module(next(p.stem for p in _SRC.glob(f"*_{n}.py")))  # noqa: E731

cfg = _M("config")
store_mod = _M("storage")


def _pct(values: list[float], q: float) -> float | None:
    """선형보간 없는 최근접 순위 백분위수(재현성 우선)."""
    if not values:
        return None
    s = sorted(values)
    idx = min(len(s) - 1, max(0, int(math.ceil(q * len(s))) - 1))
    return round(s[idx], 6)


def _safe_stats(values: list[float]) -> dict[str, float | None]:
    if not values:
        return {"count": 0, "min": None, "max": None, "mean": None, "median": None,
                "p25": None, "p75": None, "p95": None, "stdev": None}
    return {
        "count": len(values),
        "min": round(min(values), 6),
        "max": round(max(values), 6),
        "mean": round(statistics.fmean(values), 6),
        "median": round(statistics.median(values), 6),
        "p25": _pct(values, 0.25),
        "p75": _pct(values, 0.75),
        "p95": _pct(values, 0.95),
        "stdev": round(statistics.pstdev(values), 6) if len(values) > 1 else 0.0,
    }


class MetricsEngine:
    """저장소 위에서 동작하는 지표 산출 엔진."""

    def __init__(self, store: Any | None = None):
        self.store = store or store_mod.OnchainStore()

    # ==================================================================
    # ① 블록 지표
    # ==================================================================
    def block_metrics(self) -> dict[str, Any]:
        rows = self.store.q(
            "SELECT block_number, block_timestamp, gas_used, gas_limit, gas_utilization, "
            "       base_fee_gwei, size_bytes, tx_count, burned_fee_eth, blob_gas_used "
            "FROM blocks ORDER BY block_number"
        )
        if not rows:
            return {"available": False, "reason": "저장된 블록 없음"}

        ts = [int(r["block_timestamp"]) for r in rows]
        intervals = [ts[i] - ts[i - 1] for i in range(1, len(ts)) if ts[i] >= ts[i - 1]]
        util = [float(r["gas_utilization"]) for r in rows]
        base_fee = [float(r["base_fee_gwei"]) for r in rows if r["base_fee_gwei"] is not None]
        sizes = [int(r["size_bytes"]) for r in rows if r["size_bytes"] is not None]
        txc = [int(r["tx_count"]) for r in rows]
        burned = [float(r["burned_fee_eth"]) for r in rows if r["burned_fee_eth"] is not None]
        blob_used = [int(r["blob_gas_used"]) for r in rows if r["blob_gas_used"] is not None]

        return {
            "available": True,
            "block_count": len(rows),
            "block_interval_sec": _safe_stats([float(i) for i in intervals]),
            "gas_utilization": _safe_stats(util),
            "gas_utilization_pct_mean": round(statistics.fmean(util) * 100, 3) if util else None,
            "base_fee_gwei": _safe_stats(base_fee),
            "block_size_bytes": _safe_stats([float(s) for s in sizes]),
            "tx_per_block": _safe_stats([float(t) for t in txc]),
            "burned_fee_eth_total": round(sum(burned), 9) if burned else None,
            "burned_fee_eth_per_block": _safe_stats(burned),
            "blob_gas_used": _safe_stats([float(b) for b in blob_used]) if blob_used else {"count": 0},
            "blocks_with_blobs": sum(1 for b in blob_used if b > 0),
            "throughput_tps": (
                round(sum(txc) / (ts[-1] - ts[0]), 4) if len(ts) > 1 and ts[-1] > ts[0] else None
            ),
        }

    # ==================================================================
    # ② 트랜잭션 지표
    # ==================================================================
    def transaction_metrics(self) -> dict[str, Any]:
        total = int(self.store.scalar("SELECT COUNT(*) FROM transactions", default=0))
        if total == 0:
            return {"available": False, "reason": "저장된 트랜잭션 없음"}

        vals = [float(r["value_eth"]) for r in self.store.q(
            "SELECT value_eth FROM transactions WHERE value_eth > 0")]
        gas_gwei = [float(r["gas_price_gwei"]) for r in self.store.q(
            "SELECT gas_price_gwei FROM transactions WHERE gas_price_gwei IS NOT NULL")]
        prio = [float(r["max_priority_fee_gwei"]) for r in self.store.q(
            "SELECT max_priority_fee_gwei FROM transactions WHERE max_priority_fee_gwei IS NOT NULL")]
        inp = [float(r["input_size_bytes"]) for r in self.store.q(
            "SELECT input_size_bytes FROM transactions")]

        type_rows = self.store.q(
            "SELECT tx_type, tx_type_label, COUNT(*) n FROM transactions GROUP BY tx_type ORDER BY n DESC"
        )
        creations = int(self.store.scalar(
            "SELECT COUNT(*) FROM transactions WHERE is_contract_creation=1", default=0))
        calls = int(self.store.scalar(
            "SELECT COUNT(*) FROM transactions WHERE is_contract_call=1", default=0))
        plain = total - creations - calls

        return {
            "available": True,
            "total_transactions": total,
            "value_eth": {
                "total": round(sum(float(r["value_eth"]) for r in self.store.q(
                    "SELECT value_eth FROM transactions")), 9),
                "nonzero_count": len(vals),
                "zero_value_count": total - len(vals),
                "distribution": _safe_stats(vals),
            },
            "gas_price_gwei": _safe_stats(gas_gwei),
            "priority_fee_gwei": _safe_stats(prio),
            "input_size_bytes": _safe_stats(inp),
            "type_distribution": [
                {
                    "type": int(r["tx_type"]),
                    "label": r["tx_type_label"],
                    "count": int(r["n"]),
                    "share": round(int(r["n"]) / total, 6),
                }
                for r in type_rows
            ],
            "interaction_mix": {
                "contract_creation": creations,
                "contract_call": calls,
                "plain_transfer": plain,
                "contract_call_share": round(calls / total, 6),
                "creation_share": round(creations / total, 6),
            },
        }

    # ==================================================================
    # ③ 네트워크 지표
    # ==================================================================
    def network_metrics(self) -> dict[str, Any]:
        total_tx = int(self.store.scalar("SELECT COUNT(*) FROM transactions", default=0))
        if total_tx == 0:
            return {"available": False, "reason": "저장된 트랜잭션 없음"}

        senders = int(self.store.scalar("SELECT COUNT(DISTINCT from_addr) FROM transactions", default=0))
        receivers = int(self.store.scalar(
            "SELECT COUNT(DISTINCT to_addr) FROM transactions WHERE to_addr IS NOT NULL", default=0))
        active = int(self.store.scalar(
            "SELECT COUNT(*) FROM (SELECT from_addr a FROM transactions "
            "UNION SELECT to_addr FROM transactions WHERE to_addr IS NOT NULL)", default=0))

        lim = cfg.METRICS["top_address_limit"]
        top_senders = [
            {"address": r["from_addr"], "tx_count": int(r["n"]), "value_eth": round(float(r["v"] or 0), 6)}
            for r in self.store.q(
                "SELECT from_addr, COUNT(*) n, SUM(value_eth) v FROM transactions "
                "GROUP BY from_addr ORDER BY n DESC LIMIT ?", (lim,))
        ]
        top_receivers = [
            {"address": r["to_addr"], "tx_count": int(r["n"]), "value_eth": round(float(r["v"] or 0), 6)}
            for r in self.store.q(
                "SELECT to_addr, COUNT(*) n, SUM(value_eth) v FROM transactions "
                "WHERE to_addr IS NOT NULL GROUP BY to_addr ORDER BY n DESC LIMIT ?", (lim,))
        ]

        # 블록 제안자(빌더) 집중도 — HHI = Σ(점유율%)²  (0~10,000)
        prod = self.store.q(
            "SELECT miner, COUNT(*) n FROM blocks WHERE miner IS NOT NULL "
            "GROUP BY miner ORDER BY n DESC")
        nblocks = sum(int(r["n"]) for r in prod) or 1
        shares = [int(r["n"]) / nblocks for r in prod]
        hhi = round(sum((s * 100) ** 2 for s in shares), 2)
        hhi_grade = "낮음(경쟁적)" if hhi < 1500 else ("보통(중간 집중)" if hhi < 2500 else "높음(집중)")

        return {
            "available": True,
            "unique_senders": senders,
            "unique_receivers": receivers,
            "active_addresses": active,
            "tx_per_active_address": round(total_tx / active, 4) if active else None,
            "top_senders": top_senders,
            "top_receivers": top_receivers,
            "block_producers": [
                {"address": r["miner"], "blocks": int(r["n"]), "share": round(int(r["n"]) / nblocks, 6)}
                for r in prod[: cfg.METRICS["top_builder_limit"]]
            ],
            "producer_count": len(prod),
            "producer_hhi": hhi,
            "producer_hhi_grade": hhi_grade,
            "producer_top1_share": round(shares[0], 6) if shares else None,
            "note_ko": (
                "활성 주소는 고유 발신·수신 주소의 합집합이며, 1 주소 = 1 사용자를 의미하지 않는다. "
                "HHI는 점유율(%) 제곱합(0~10,000)으로 값이 클수록 집중도가 높다."
            ),
        }

    # ==================================================================
    # 시계열 롤업
    # ==================================================================
    def timeseries(self, bucket: str | None = None) -> dict[str, Any]:
        bucket = bucket or cfg.METRICS["default_bucket"]
        secs = cfg.METRICS["timeseries_buckets"].get(bucket)
        if secs is None:
            raise ValueError(f"지원하지 않는 버킷: {bucket} (가능: {list(cfg.METRICS['timeseries_buckets'])})")

        rows = self.store.q(
            "SELECT (block_timestamp/?)*? AS bkt, "
            "       COUNT(*) blocks, SUM(tx_count) txs, AVG(gas_utilization) util, "
            "       AVG(base_fee_gwei) base_fee, SUM(burned_fee_eth) burned, "
            "       MIN(block_number) lo, MAX(block_number) hi "
            "FROM blocks GROUP BY bkt ORDER BY bkt",
            (secs, secs),
        )
        points = [
            {
                "bucket_start_unix": int(r["bkt"]),
                "bucket_start_utc": store_mod.ts_to_iso(int(r["bkt"])),
                "bucket_start_kst": store_mod.ts_to_iso(int(r["bkt"]), store_mod.KST),
                "blocks": int(r["blocks"]),
                "transactions": int(r["txs"] or 0),
                "gas_utilization": round(float(r["util"] or 0), 6),
                "base_fee_gwei": round(float(r["base_fee"]), 6) if r["base_fee"] is not None else None,
                "burned_fee_eth": round(float(r["burned"] or 0), 9),
                "block_from": int(r["lo"]),
                "block_to": int(r["hi"]),
            }
            for r in rows
        ]
        return {"bucket": bucket, "bucket_seconds": secs, "point_count": len(points), "points": points}

    def block_series(self, limit: int = 200) -> list[dict[str, Any]]:
        """블록 단위 원시 시계열 (대시보드 차트 원천)."""
        rows = self.store.q(
            "SELECT block_number, block_timestamp, ts_kst, tx_count, gas_used, gas_limit, "
            "       gas_utilization, base_fee_gwei, size_bytes, burned_fee_eth, miner "
            "FROM blocks ORDER BY block_number DESC LIMIT ?", (limit,))
        return [dict(r) for r in reversed(rows)]

    # ==================================================================
    def summary(self) -> dict[str, Any]:
        """대시보드/API가 소비하는 통합 지표 스냅샷."""
        lo, hi = self.store.block_range()
        blk = self.block_metrics()
        tx = self.transaction_metrics()
        net = self.network_metrics()
        counts = self.store.counts()

        first = self.store.one("SELECT ts_utc, ts_kst FROM blocks ORDER BY block_number ASC LIMIT 1")
        last = self.store.one("SELECT ts_utc, ts_kst FROM blocks ORDER BY block_number DESC LIMIT 1")

        headline = {
            "총_블록수": counts["blocks"],
            "총_트랜잭션수": counts["transactions"],
            "평균_블록생성간격_초": (blk.get("block_interval_sec") or {}).get("mean"),
            "평균_블록당_트랜잭션": (blk.get("tx_per_block") or {}).get("mean"),
            "평균_가스사용률_퍼센트": blk.get("gas_utilization_pct_mean"),
            "평균_BaseFee_Gwei": (blk.get("base_fee_gwei") or {}).get("mean"),
            "중앙값_가스가격_Gwei": (tx.get("gas_price_gwei") or {}).get("median"),
            "총_전송량_ETH": (tx.get("value_eth") or {}).get("total"),
            "총_소각량_ETH": blk.get("burned_fee_eth_total"),
            "활성_주소수": net.get("active_addresses"),
            "블록제안자_HHI": net.get("producer_hhi"),
            "처리량_TPS": blk.get("throughput_tps"),
        }

        return {
            "generated_at": store_mod.now_iso(),
            "chain": {
                "chain_id": cfg.CHAIN["chain_id"],
                "name": cfg.CHAIN["name"],
                "name_ko": cfg.CHAIN["name_ko"],
                "layer": cfg.CHAIN["layer"],
                "symbol": cfg.CHAIN["native_symbol"],
            },
            "range": {
                "from_block": lo,
                "to_block": hi,
                "block_span": max(0, hi - lo + 1),
                "first_block_utc": first["ts_utc"] if first else None,
                "first_block_kst": first["ts_kst"] if first else None,
                "last_block_utc": last["ts_utc"] if last else None,
                "last_block_kst": last["ts_kst"] if last else None,
            },
            "headline_ko": headline,
            "block_metrics": blk,
            "transaction_metrics": tx,
            "network_metrics": net,
            "storage_counts": counts,
        }

    def build_and_store_snapshot(self) -> dict[str, Any]:
        snap = self.summary()
        sid = self.store.save_snapshot(snap)
        snap["snapshot_id"] = sid
        return snap


if __name__ == "__main__":
    eng = MetricsEngine()
    s = eng.summary()
    print(json.dumps(s["headline_ko"], ensure_ascii=False, indent=2))
    print("range:", s["range"])
