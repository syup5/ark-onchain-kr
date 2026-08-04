"""
점검 항목
  C1 RPC 가용성      — 엔드포인트별 응답 성공/지연
  C2 데이터 신선도    — 체인 헤드 대비 저장 최신 블록 지연(초)
  C3 수집 무결성      — 결측 블록, parent_hash 연결성, 고아 트랜잭션
  C4 저장소 건전성    — SQLite integrity_check, 선언 tx_count 대 실제 저장 수
  C5 수집 성공률      — 최근 실행 이력의 RPC 성공률
  C6 API 응답        — 지표 엔진이 예외 없이 스냅샷을 산출하는지

각 점검은 config.SLO 임계값과 비교해 OK / WARN / CRITICAL 로 판정하며,
결과는 pipeline_events 에 적재되어 유지보수 리포트의 이슈 로그가 된다.
"""

from __future__ import annotations

import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable
from importlib import import_module

_SRC = Path(__file__).resolve().parent
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
_M = lambda n: import_module(next(p.stem for p in _SRC.glob(f"*_{n}.py")))  # noqa: E731

cfg = _M("config")
store_mod = _M("storage")
rpcmod = _M("rpc_client")
metrics_mod = _M("metrics")

TS = datetime.now().strftime("%y%m%d_%H%M%S")

OK, WARN, CRIT = "OK", "WARN", "CRITICAL"
_RANK = {OK: 0, WARN: 1, CRIT: 2}


def _check(cid: str, name: str, status: str, detail: str, data: Any = None) -> dict[str, Any]:
    return {"id": cid, "name": name, "status": status, "detail": detail, "data": data}


class PipelineMonitor:
    def __init__(self, store: Any | None = None, client: Any | None = None,
                 logger: Callable[[str], None] = print):
        self.store = store or store_mod.OnchainStore()
        self.client = client or rpcmod.JsonRpcClient(logger=lambda m: None)
        self.log = logger

    # ------------------------------------------------------------------
    def c1_rpc_availability(self) -> dict[str, Any]:
        results: list[dict[str, Any]] = []
        for ep in cfg.RPC_ENDPOINTS:
            single = rpcmod.JsonRpcClient([ep], max_retries=1, logger=lambda m: None)
            t0 = time.perf_counter()
            try:
                bn = single.block_number()
                ms = round((time.perf_counter() - t0) * 1000, 1)
                st = (CRIT if ms > cfg.SLO["rpc_latency_crit_ms"]
                      else WARN if ms > cfg.SLO["rpc_latency_warn_ms"] else OK)
                results.append({"endpoint": ep["name"], "status": st, "latency_ms": ms, "head": bn})
            except Exception as exc:  # noqa: BLE001
                results.append({"endpoint": ep["name"], "status": CRIT,
                                "latency_ms": None, "error": f"{type(exc).__name__}: {str(exc)[:90]}"})

        alive = [r for r in results if r["status"] != CRIT]
        if not alive:
            status, detail = CRIT, "가용 엔드포인트 없음 — 수집 중단 위험"
        elif len(alive) < 2:
            status, detail = WARN, f"가용 엔드포인트 {len(alive)}/{len(results)} — 이중화 여유 부족"
        else:
            avg = round(sum(r["latency_ms"] for r in alive) / len(alive), 1)
            status, detail = OK, f"가용 {len(alive)}/{len(results)} · 평균 응답 {avg}ms"
        return _check("C1", "RPC 엔드포인트 가용성", status, detail, results)

    # ------------------------------------------------------------------
    def c2_data_freshness(self) -> dict[str, Any]:
        try:
            head = self.client.block_number()
        except Exception as exc:  # noqa: BLE001
            return _check("C2", "데이터 신선도", CRIT, f"체인 헤드 조회 실패: {exc}", None)

        row = self.store.one(
            "SELECT block_number, block_timestamp FROM blocks ORDER BY block_number DESC LIMIT 1")
        if row is None:
            return _check("C2", "데이터 신선도", CRIT, "저장된 블록이 없음", {"head": head})

        lag_blocks = head - int(row["block_number"])
        lag_sec = int(time.time()) - int(row["block_timestamp"])
        st = (CRIT if lag_sec > cfg.SLO["max_data_lag_sec"] * 4
              else WARN if lag_sec > cfg.SLO["max_data_lag_sec"] else OK)
        return _check("C2", "데이터 신선도", st,
                      f"최신 저장 블록 #{int(row['block_number']):,} · 체인 헤드 대비 {lag_blocks}블록 "
                      f"/ {lag_sec}초 지연 (임계 {cfg.SLO['max_data_lag_sec']}초)",
                      {"head": head, "stored_head": int(row["block_number"]),
                       "lag_blocks": lag_blocks, "lag_sec": lag_sec})

    # ------------------------------------------------------------------
    def c3_collection_integrity(self) -> dict[str, Any]:
        rep = self.store.integrity_check()
        missing = rep["missing_blocks"]
        breaks = rep["parent_hash_chain_breaks"]
        if len(missing) > cfg.SLO["max_missing_blocks"] or breaks:
            st = CRIT if breaks else WARN
            detail = f"결측 블록 {len(missing)}개, parent_hash 단절 {len(breaks)}건"
        else:
            st, detail = OK, "결측 블록 없음 · 블록 연결성 정상"
        return _check("C3", "수집 무결성", st, detail,
                      {"missing_count": len(missing), "missing_sample": missing[:20],
                       "chain_breaks": breaks[:20]})

    # ------------------------------------------------------------------
    def c4_storage_health(self) -> dict[str, Any]:
        rep = self.store.integrity_check()
        counts = self.store.counts()
        problems = []
        if rep["pragma_integrity_check"] != "ok":
            problems.append(f"integrity_check={rep['pragma_integrity_check']}")
        if rep["orphan_transactions"]:
            problems.append(f"고아 트랜잭션 {rep['orphan_transactions']}건")
        if rep["tx_count_mismatch"]:
            problems.append(f"tx_count 불일치 블록 {len(rep['tx_count_mismatch'])}개")
        st = CRIT if rep["pragma_integrity_check"] != "ok" else (WARN if problems else OK)
        detail = " · ".join(problems) if problems else (
            f"정상 · 블록 {counts['blocks']:,} / 트랜잭션 {counts['transactions']:,}건 적재")
        db = Path(self.store.db_path)
        return _check("C4", "저장소 건전성", st, detail,
                      {**rep, "counts": counts,
                       "db_size_bytes": db.stat().st_size if db.exists() else 0})

    # ------------------------------------------------------------------
    def c5_collection_success(self) -> dict[str, Any]:
        rows = self.store.q(
            "SELECT run_id,status,rpc_success_rate,blocks_collected,tx_collected,duration_sec "
            "FROM collection_runs ORDER BY started_at DESC LIMIT 10")
        if not rows:
            return _check("C5", "수집 성공률", WARN, "수집 실행 이력 없음", [])
        rates = [float(r["rpc_success_rate"]) for r in rows if r["rpc_success_rate"] is not None]
        avg = sum(rates) / len(rates) if rates else 0.0
        failed = [r["run_id"] for r in rows if r["status"] == "failed"]
        st = (CRIT if failed else WARN if avg < cfg.SLO["min_success_rate"] else OK)
        return _check("C5", "수집 성공률", st,
                      f"최근 {len(rows)}회 평균 RPC 성공률 {avg:.1%} · 실패 실행 {len(failed)}건 "
                      f"(하한 {cfg.SLO['min_success_rate']:.0%})",
                      {"avg_success_rate": round(avg, 4), "failed_runs": failed,
                       "recent": [dict(r) for r in rows]})

    # ------------------------------------------------------------------
    def c6_metrics_engine(self) -> dict[str, Any]:
        t0 = time.perf_counter()
        try:
            eng = metrics_mod.MetricsEngine(self.store)
            snap = eng.summary()
            ms = round((time.perf_counter() - t0) * 1000, 1)
            missing_keys = [k for k, v in (snap.get("headline_ko") or {}).items() if v is None]
            st = WARN if missing_keys else OK
            return _check("C6", "지표 엔진 응답", st,
                          f"스냅샷 산출 {ms}ms · 미산출 지표 {len(missing_keys)}개"
                          + (f" ({', '.join(missing_keys[:4])})" if missing_keys else ""),
                          {"elapsed_ms": ms, "null_metrics": missing_keys})
        except Exception as exc:  # noqa: BLE001
            return _check("C6", "지표 엔진 응답", CRIT, f"{type(exc).__name__}: {str(exc)[:150]}", None)

    # ==================================================================
    def run(self) -> dict[str, Any]:
        self.log("  ▸ 유지보수 점검 6항목 실행")
        checks = [
            self.c1_rpc_availability(),
            self.c2_data_freshness(),
            self.c3_collection_integrity(),
            self.c4_storage_health(),
            self.c5_collection_success(),
            self.c6_metrics_engine(),
        ]
        overall = max(checks, key=lambda c: _RANK[c["status"]])["status"]
        for c in checks:
            mark = {"OK": "✓", "WARN": "!", "CRITICAL": "✗"}[c["status"]]
            self.log(f"    {mark} [{c['id']}] {c['name']:18s} {c['status']:8s} {c['detail']}")
            self.store.log_event(
                {"OK": "INFO", "WARN": "WARN", "CRITICAL": "CRITICAL"}[c["status"]],
                "monitor", f"CHECK_{c['id']}", f"{c['name']}: {c['detail']}", c["data"])

        return {
            "checked_at": store_mod.now_iso(),
            "overall_status": overall,
            "checks": checks,
            "slo": cfg.SLO,
            "summary": {
                "ok": sum(1 for c in checks if c["status"] == OK),
                "warn": sum(1 for c in checks if c["status"] == WARN),
                "critical": sum(1 for c in checks if c["status"] == CRIT),
            },
        }

    # ==================================================================
    def maintenance_report(self, health: dict[str, Any] | None = None) -> dict[str, Any]:
        """유지보수 리포트(이슈·패치 로그) 산출 — 검수 제출용 Markdown/HTML."""
        health = health or self.run()

        events = self.store.q(
            "SELECT occurred_at,severity,component,code,message FROM pipeline_events "
            "ORDER BY event_id DESC LIMIT 200")
        runs = self.store.q(
            "SELECT run_id,started_at,finished_at,status,from_block,to_block,blocks_collected,"
            "tx_collected,rpc_success_rate,duration_sec,error FROM collection_runs "
            "ORDER BY started_at DESC LIMIT 50")
        counts = self.store.counts()

        sev_counts: dict[str, int] = {}
        for r in events:
            sev_counts[r["severity"]] = sev_counts.get(r["severity"], 0) + 1

        md: list[str] = []
        a = md.append
        a("# 유지보수·안정화 리포트")
        a("")
        a(f"- **과업**: {cfg.PROJECT_META['sow_title']}")
        a(f"- **발주기관**: {cfg.PROJECT_META['발주기관']}")
        a(f"- **수행기관**: {cfg.PROJECT_META['수행기관']}")
        a(f"- **작성 시각**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} (KST)")
        a(f"- **종합 판정**: **{health['overall_status']}** "
          f"(정상 {health['summary']['ok']} · 주의 {health['summary']['warn']} · 심각 {health['summary']['critical']})")
        a("")
        a("## 1. 점검 결과")
        a("")
        a("| ID | 점검 항목 | 판정 | 상세 |")
        a("|---|---|---|---|")
        for c in health["checks"]:
            a(f"| {c['id']} | {c['name']} | **{c['status']}** | {c['detail']} |")
        a("")
        a("## 2. 서비스 수준 목표(SLO)")
        a("")
        a("| 항목 | 임계값 |")
        a("|---|---|")
        for k, v in cfg.SLO.items():
            a(f"| `{k}` | {v} |")
        a("")
        a("## 3. 데이터 파이프라인 실행 이력")
        a("")
        a("| 실행 ID | 시작 | 상태 | 블록 구간 | 블록 | 트랜잭션 | RPC 성공률 | 소요(초) |")
        a("|---|---|---|---|---|---|---|---|")
        for r in runs[:20]:
            rate = f"{float(r['rpc_success_rate']):.1%}" if r["rpc_success_rate"] is not None else "-"
            a(f"| `{r['run_id']}` | {r['started_at']} | {r['status']} | "
              f"#{r['from_block']:,}~#{r['to_block']:,} | {r['blocks_collected']:,} | "
              f"{r['tx_collected']:,} | {rate} | {r['duration_sec']} |")
        a("")
        a("## 4. 이슈 로그")
        a("")
        a(f"수집·모니터링 과정에서 기록된 이벤트 총 **{counts['events']:,}건** "
          f"({', '.join(f'{k} {v}건' for k, v in sorted(sev_counts.items()))}).")
        a("")
        issues = [r for r in events if r["severity"] in ("WARN", "ERROR", "CRITICAL")]
        if issues:
            a("| 발생 시각 | 심각도 | 구성요소 | 코드 | 내용 |")
            a("|---|---|---|---|---|")
            for r in issues[:40]:
                a(f"| {r['occurred_at']} | **{r['severity']}** | {r['component']} | "
                  f"`{r['code']}` | {r['message']} |")
        else:
            a("> 본 리포트 작성 시점까지 WARN 이상 등급의 이슈가 기록되지 않았다.")
        a("")
        a("## 5. 안정화 조치 내역")
        a("")
        a("배포 후 3개월 유지보수 기간에 대응하기 위해 다음 안정화 장치를 구현 단계에서 반영하였다.")
        a("")
        a("| 구분 | 조치 | 구현 위치 |")
        a("|---|---|---|")
        for kind, action, where in [
            ("가용성", "공개 RPC 엔드포인트 5중화 + 헬스 점수 기반 자동 failover", "rpc_client.JsonRpcClient"),
            ("가용성", "지수 백오프 재시도 및 엔드포인트 쿨다운", "rpc_client.JsonRpcClient.call"),
            ("호환성", "JSON-RPC 배치 미지원 엔드포인트 자동 순차 강등", "rpc_client.JsonRpcClient.batch"),
            ("정합성", "체인 재구성 회피용 안전 깊이(reorg_safety_depth) 적용", "collector.collect"),
            ("정합성", "블록·트랜잭션 UPSERT로 재수집 시 중복 차단", "storage.upsert_*"),
            ("정합성", "parent_hash 연결성·결측 블록·고아 트랜잭션 상시 검사", "storage.integrity_check"),
            ("효율", "기수집 블록 스킵(증분 수집)으로 RPC 호출량 절감", "collector.collect"),
            ("가용성", "대시보드 API 실패 시 내장 스냅샷 폴백", "dashboard.loadData"),
            ("추적성", "원본 RPC 응답 JSON 보관(검수 시 원천 대조)", "collector._persist_raw"),
            ("관측성", "수집 실행 이력·이벤트 로그 및 6종 점검 자동화", "monitor.PipelineMonitor"),
        ]:
            a(f"| {kind} | {action} | `{where}` |")
        a("")
        a("## 6. 3개월 운영 점검 계획")
        a("")
        a("| 주기 | 점검 항목 | 실행 방법 |")
        a("|---|---|---|")
        for cyc, item, how in [
            ("상시(수집 시)", "RPC 성공률·결측 블록", "수집 파이프라인 내장 검사"),
            ("일 1회", "6종 자동 점검(C1~C6)", "`python <src>/*_monitor.py`"),
            ("일 1회", "데이터 신선도·저장소 무결성", "`GET /api/v1/ops/integrity`"),
            ("주 1회", "이슈 로그 검토 및 유지보수 리포트 갱신", "`monitor.maintenance_report()`"),
            ("주 1회", "대시보드 3화면 렌더링·반응형 확인", "PC/모바일 브라우저 육안 점검"),
            ("월 1회", "공개 RPC 엔드포인트 목록 유효성 재검증", "`config.RPC_ENDPOINTS` 갱신"),
            ("월 1회", "디스크 사용량 및 원본 보관 정책 점검", "`data/raw` 용량 확인"),
            ("이슈 발생 시", "원인 분석 → 패치 → 회귀 점검", "이슈 로그에 조치 결과 기록"),
        ]:
            a(f"| {cyc} | {item} | {how} |")
        a("")
        a("---")
        a("")
        a(f"본 리포트는 `monitor.py` 가 저장소의 실제 실행 이력·이벤트 로그에서 자동 생성한 것으로, "
          f"기재된 모든 수치는 `{Path(self.store.db_path).name}` 에서 재현 가능하다.")

        md_text = "\n".join(md)
        apispec = _M("apispec")
        html_doc = apispec.markdown_to_html(md_text, "유지보수·안정화 리포트")

        p_md = cfg.REPORT_DIR / f"{TS}_유지보수리포트.md"
        p_html = cfg.REPORT_DIR / f"{TS}_유지보수리포트.html"
        p_json = cfg.REPORT_DIR / f"{TS}_health_check.json"
        p_md.write_text(md_text, encoding="utf-8")
        p_html.write_text(html_doc, encoding="utf-8")
        p_json.write_text(json.dumps(health, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

        self.log(f"  ▸ 유지보수 리포트: {p_md.name} / {p_html.name}")
        return {"health": health, "artifacts": {"markdown": str(p_md), "html": str(p_html),
                                                "json": str(p_json)}}


if __name__ == "__main__":
    m = PipelineMonitor()
    out = m.maintenance_report()
    print(json.dumps(out["health"]["summary"], ensure_ascii=False, indent=2))
