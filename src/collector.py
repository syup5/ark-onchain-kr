"""
"Layer 1 블록체인 1종의 공개 RPC/REST API를
연동하여 블록·트랜잭션 데이터를 수집하고, 정규화 후 지표를 산출하는 API를 개발"

수집 절차
  1. 체인 헬스체크 (chainId / blockNumber / syncing)
  2. reorg 안전 깊이만큼 물러난 지점부터 block_window 개 블록 대상 확정
  3. 이미 저장된 블록은 건너뛰고 결측 블록만 배치 조회 (증분 수집)
  4. 원본 JSON 보관(감사 추적) → 정규화 → UPSERT 저장
  5. 수집 실행 이력·이벤트 로그 기록
"""

from __future__ import annotations

import json
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from importlib import import_module

_SRC = Path(__file__).resolve().parent
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
_M = lambda n: import_module(next(p.stem for p in _SRC.glob(f"*_{n}.py")))  # noqa: E731

cfg = _M("config")
rpcmod = _M("rpc_client")
store_mod = _M("storage")


class OnchainCollector:
    def __init__(
        self,
        store: Any | None = None,
        client: Any | None = None,
        logger: Callable[[str], None] = print,
    ):
        self.log = logger
        self.store = store or store_mod.OnchainStore()
        self.client = client or rpcmod.JsonRpcClient(logger=logger)

    # ------------------------------------------------------------------
    def preflight(self) -> dict[str, Any]:
        """수집 전 체인·엔드포인트 상태 점검."""
        t0 = time.perf_counter()
        chain_id = self.client.chain_id()
        head = self.client.block_number()
        syncing = self.client.syncing()
        gas_price = self.client.gas_price_wei()
        latency_ms = round((time.perf_counter() - t0) * 1000, 1)

        expected = cfg.CHAIN["chain_id"]
        if chain_id != expected:
            self.store.log_event(
                "CRITICAL", "collector", "CHAIN_ID_MISMATCH",
                f"기대 chainId={expected}, 응답 chainId={chain_id}",
                {"expected": expected, "actual": chain_id},
            )
            raise RuntimeError(f"대상 체인 불일치: 기대 {expected}, 실제 {chain_id}")

        if syncing not in (False, None):
            self.store.log_event("WARN", "collector", "NODE_SYNCING",
                                 "노드가 동기화 중 — 최신 데이터가 불완전할 수 있음", {"syncing": syncing})

        info = {
            "chain_id": chain_id,
            "chain_name": cfg.CHAIN["name"],
            "head_block": head,
            "syncing": bool(syncing) if syncing not in (False, None) else False,
            "gas_price_gwei": round(gas_price / 1e9, 4),
            "preflight_latency_ms": latency_ms,
            "checked_at": store_mod.now_iso(),
        }
        self.log(f"  ▸ 체인 확인: {cfg.CHAIN['name']} (chainId={chain_id}) / head={head:,} / {latency_ms}ms")
        return info

    # ------------------------------------------------------------------
    def _persist_raw(self, run_id: str, blocks: list[dict[str, Any]]) -> list[str]:
        """원본 JSON을 청크 단위로 보관한다(검수 시 원천 대조용)."""
        if not cfg.COLLECT["persist_raw"] or not blocks:
            return []
        chunk = cfg.COLLECT["raw_chunk_blocks"]
        paths: list[str] = []
        for i in range(0, len(blocks), chunk):
            part = blocks[i : i + chunk]
            lo = store_mod.hex_to_int(part[0].get("number"), 0)
            hi = store_mod.hex_to_int(part[-1].get("number"), 0)
            p = cfg.RAW_DIR / f"{datetime.now().strftime('%y%m%d_%H%M%S')}_raw_blocks_{lo}_{hi}.json"
            p.write_text(json.dumps(part, ensure_ascii=False), encoding="utf-8")
            paths.append(str(p.relative_to(cfg.PROJECT_DIR)))
        return paths

    # ------------------------------------------------------------------
    def collect(self, window: int | None = None, batch_size: int = 10) -> dict[str, Any]:
        """최신 구간 블록·트랜잭션을 수집·정규화·저장한다."""
        window = window or cfg.COLLECT["block_window"]
        run_id = f"run_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:6]}"
        t_start = time.perf_counter()

        chain_info = self.preflight()
        head = chain_info["head_block"]
        to_block = head - cfg.COLLECT["reorg_safety_depth"]
        from_block = max(0, to_block - window + 1)

        self.store.start_run(run_id, from_block, to_block)
        self.log(f"  ▸ 수집 구간: #{from_block:,} ~ #{to_block:,} ({to_block - from_block + 1} 블록)")

        existing = {
            int(r["block_number"])
            for r in self.store.q(
                "SELECT block_number FROM blocks WHERE block_number BETWEEN ? AND ?",
                (from_block, to_block),
            )
        }
        targets = [n for n in range(from_block, to_block + 1) if n not in existing]
        if existing:
            self.log(f"  ▸ 기수집 {len(existing)}건 스킵 → 신규 대상 {len(targets)}건 (증분 수집)")

        raw_blocks: list[dict[str, Any]] = []
        block_rows: list[dict[str, Any]] = []
        tx_rows: list[dict[str, Any]] = []
        failed: list[int] = []

        for i in range(0, len(targets), batch_size):
            batch = targets[i : i + batch_size]
            try:
                results = self.client.get_blocks(batch, full_tx=cfg.COLLECT["include_transactions"])
            except rpcmod.AllEndpointsFailed as exc:
                self.store.log_event("ERROR", "collector", "BATCH_FAILED", str(exc), {"blocks": batch})
                failed.extend(batch)
                continue

            for num, raw in zip(batch, results):
                if not raw:
                    failed.append(num)
                    self.store.log_event("WARN", "collector", "EMPTY_BLOCK_RESPONSE",
                                         f"블록 #{num} 응답 없음", {"block": num})
                    continue
                raw_blocks.append(raw)
                brow = store_mod.normalize_block(raw, chain_info["chain_id"])
                block_rows.append(brow)
                for t in raw.get("transactions") or []:
                    if isinstance(t, dict):
                        tx_rows.append(store_mod.normalize_tx(t, brow["block_timestamp"]))

            done = min(i + batch_size, len(targets))
            self.log(f"    · {done}/{len(targets)} 블록 수집 (누적 tx {len(tx_rows):,})")

        raw_paths = self._persist_raw(run_id, raw_blocks)

        # 블록 먼저 저장해야 트랜잭션 외래키가 성립한다.
        n_blocks = self.store.upsert_blocks(block_rows)
        n_tx = self.store.upsert_transactions(tx_rows)

        health = self.client.health_report()
        duration = time.perf_counter() - t_start
        status = "success" if not failed else ("partial" if block_rows else "failed")

        self.store.finish_run(
            run_id,
            status=status,
            blocks_collected=n_blocks,
            tx_collected=n_tx,
            rpc_calls=health["total_calls"],
            rpc_success_rate=health["success_rate"],
            duration_sec=round(duration, 3),
            endpoint_report=health,
            error=f"{len(failed)}개 블록 수집 실패: {failed[:10]}" if failed else None,
        )
        self.store.log_event(
            "INFO" if status == "success" else "WARN",
            "collector", "RUN_FINISHED",
            f"수집 완료 status={status} blocks={n_blocks} tx={n_tx} ({duration:.1f}s)",
            {"run_id": run_id, "failed_blocks": failed[:20]},
        )

        summary = {
            "run_id": run_id,
            "status": status,
            "chain": chain_info,
            "from_block": from_block,
            "to_block": to_block,
            "requested": len(targets),
            "blocks_stored": n_blocks,
            "tx_stored": n_tx,
            "skipped_existing": len(existing),
            "failed_blocks": failed,
            "duration_sec": round(duration, 3),
            "rpc_health": health,
            "raw_artifacts": raw_paths,
        }
        self.log(
            f"  ▸ 저장 완료: 블록 {n_blocks:,} · 트랜잭션 {n_tx:,} "
            f"· RPC 성공률 {health['success_rate']:.1%} · {duration:.1f}s"
        )
        return summary


    # ------------------------------------------------------------------
    def backfill(self, max_blocks: int = 500, batch_size: int = 10) -> dict[str, Any]:
        """
        저장 구간 내 결측 블록을 메운다.

        수집이 중단되었다가 재개되면(배포·장애·스케줄 공백) 저장 구간 안에 구멍이 생긴다.
        모니터링 C3(수집 무결성)가 이를 탐지하므로, 탐지된 결측을 실제로 복구하는
        경로가 필요하다. 시계열 지표는 구간이 연속이어야 왜곡되지 않는다.
        """
        t_start = time.perf_counter()
        missing = self.store.missing_blocks()
        if not missing:
            self.log("  ▸ 결측 블록 없음 — 백필 불필요")
            return {"status": "success", "missing_found": 0, "filled": 0, "remaining": 0}

        targets = missing[:max_blocks]
        self.log(f"  ▸ 결측 블록 {len(missing)}개 탐지 → {len(targets)}개 백필 시도")
        run_id = f"bfl_{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:6]}"
        self.store.start_run(run_id, targets[0], targets[-1])

        chain_id = self.client.chain_id()
        block_rows: list[dict[str, Any]] = []
        tx_rows: list[dict[str, Any]] = []
        failed: list[int] = []

        for i in range(0, len(targets), batch_size):
            batch = targets[i : i + batch_size]
            try:
                results = self.client.get_blocks(batch, full_tx=cfg.COLLECT["include_transactions"])
            except rpcmod.AllEndpointsFailed as exc:
                self.store.log_event("ERROR", "collector", "BACKFILL_BATCH_FAILED", str(exc),
                                     {"blocks": batch})
                failed.extend(batch)
                continue
            for num, raw in zip(batch, results):
                if not raw:
                    failed.append(num)
                    continue
                brow = store_mod.normalize_block(raw, chain_id)
                block_rows.append(brow)
                for t in raw.get("transactions") or []:
                    if isinstance(t, dict):
                        tx_rows.append(store_mod.normalize_tx(t, brow["block_timestamp"]))
            self.log(f"    · {min(i + batch_size, len(targets))}/{len(targets)} 블록 백필")

        n_blocks = self.store.upsert_blocks(block_rows)
        n_tx = self.store.upsert_transactions(tx_rows)
        remaining = self.store.missing_blocks()
        health = self.client.health_report()
        duration = time.perf_counter() - t_start

        self.store.finish_run(
            run_id,
            status="success" if not failed else "partial",
            blocks_collected=n_blocks, tx_collected=n_tx,
            rpc_calls=health["total_calls"], rpc_success_rate=health["success_rate"],
            duration_sec=round(duration, 3), endpoint_report=health,
            error=f"{len(failed)}개 실패" if failed else None,
        )
        self.store.log_event(
            "INFO" if not remaining else "WARN", "collector", "BACKFILL_FINISHED",
            f"백필 완료 blocks={n_blocks} tx={n_tx} 잔여결측={len(remaining)}",
            {"run_id": run_id, "failed": failed[:20]})

        self.log(f"  ▸ 백필 완료: 블록 {n_blocks:,} · 트랜잭션 {n_tx:,} · "
                 f"잔여 결측 {len(remaining)}개 · {duration:.1f}s")
        return {"status": "success" if not remaining else "partial",
                "missing_found": len(missing), "filled": n_blocks, "tx_filled": n_tx,
                "remaining": len(remaining), "failed_blocks": failed,
                "duration_sec": round(duration, 3)}


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser()
    ap.add_argument("--backfill", action="store_true", help="결측 블록 백필만 수행")
    a = ap.parse_args()
    c = OnchainCollector()
    out = c.backfill() if a.backfill else c.collect()
    print(json.dumps({k: v for k, v in out.items() if k != "rpc_health"},
                     ensure_ascii=False, indent=2))
