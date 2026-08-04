"""
  1단계 착수·데이터 소스 선정   → preflight (대상 체인·엔드포인트 확정 검증)
  2단계 데이터 수집·지표 API    → collect → normalize → metrics → snapshot → openapi
  3단계 국문 대시보드 개발·배포 → dashboard 3화면 생성 → deploy 자산 생성
  4단계 유지보수·안정화·납품    → monitor 6종 점검 → 유지보수 리포트

사용:
    python run_pipeline.py                # 기본(설정값) 실행
    python run_pipeline.py --window 120   # 수집 블록 수 지정
    python run_pipeline.py --skip-collect # 저장 데이터로 재산출만
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any
from importlib import import_module

_SRC = Path(__file__).resolve().parent
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
_M = lambda n: import_module(next(p.stem for p in _SRC.glob(f"*_{n}.py")))  # noqa: E731

cfg = _M("config")
store_mod = _M("storage")
collector_mod = _M("collector")
metrics_mod = _M("metrics")
dashboard_mod = _M("dashboard")
apispec_mod = _M("apispec")
monitor_mod = _M("monitor")
deploy_mod = _M("deploy_assets")

TS = datetime.now().strftime("%y%m%d_%H%M%S")


def banner(step: str, title: str) -> None:
    print(f"\n{'─' * 74}\n[{step}] {title}\n{'─' * 74}")


def main() -> int:
    ap = argparse.ArgumentParser(description="과업 A 온체인 데이터 분석 서비스 파이프라인")
    ap.add_argument("--window", type=int, default=None, help="수집 블록 수")
    ap.add_argument("--skip-collect", action="store_true", help="수집 생략(저장 데이터로 재산출)")
    ap.add_argument("--no-backfill", action="store_true", help="결측 블록 자동 백필 생략")
    ap.add_argument("--backfill-limit", type=int, default=500, help="1회 백필 최대 블록 수")
    args = ap.parse_args()

    t0 = time.perf_counter()
    result: dict[str, Any] = {
        "project": "A · 창업사업화 온체인 데이터 분석 서비스",
        "sow": cfg.PROJECT_META["sow_file"],
        "started_at": store_mod.now_iso(),
        "stages": {},
    }

    print("=" * 74)
    print(f"  {cfg.PROJECT_META['sow_title']}")
    print(f"  발주 {cfg.PROJECT_META['발주기관']} / 수행 {cfg.PROJECT_META['수행기관']}")
    print(f"  대상 체인 {cfg.CHAIN['name_ko']} ({cfg.CHAIN['name']}, {cfg.CHAIN['layer']})")
    print("=" * 74)

    store = store_mod.OnchainStore()

    try:
        # ── 1·2단계 : 수집 → 정규화 ────────────────────────────────────
        banner("1·2단계", "온체인 데이터 수집 · 정규화")
        if args.skip_collect:
            print("  ▸ --skip-collect 지정 → 저장된 데이터 사용")
            lo, hi = store.block_range()
            result["stages"]["collect"] = {"skipped": True, "from_block": lo, "to_block": hi}
        else:
            col = collector_mod.OnchainCollector(store=store)
            summary = col.collect(window=args.window)
            result["stages"]["collect"] = {
                k: v for k, v in summary.items() if k not in ("rpc_health",)
            }
            result["stages"]["collect"]["rpc_success_rate"] = summary["rpc_health"]["success_rate"]

            # 수집 공백(배포·장애·스케줄 중단)으로 생긴 결측 블록을 자동 복구한다.
            # 시계열 지표는 구간이 연속이어야 왜곡되지 않으므로 지표 산출 전에 수행한다.
            if not args.no_backfill:
                result["stages"]["backfill"] = col.backfill(max_blocks=args.backfill_limit)

        # ── 2단계 : 지표 산출 ──────────────────────────────────────────
        banner("2단계", "지표 산출 · 스냅샷 적재")
        eng = metrics_mod.MetricsEngine(store)
        snap = eng.build_and_store_snapshot()
        print(f"  ▸ 스냅샷 #{snap['snapshot_id']} 생성 "
              f"(#{snap['range']['from_block']:,} ~ #{snap['range']['to_block']:,})")
        for k, v in snap["headline_ko"].items():
            print(f"    · {k:22s} {v:,}" if isinstance(v, (int, float)) else f"    · {k:22s} {v}")
        result["stages"]["metrics"] = {
            "snapshot_id": snap["snapshot_id"],
            "range": snap["range"],
            "headline_ko": snap["headline_ko"],
        }

        # ── 2단계 : API 명세서 ─────────────────────────────────────────
        banner("2단계", "지표 API · OpenAPI 명세서 생성")
        result["stages"]["apispec"] = apispec_mod.build()

        # ── 3단계 : 국문 대시보드 ──────────────────────────────────────
        banner("3단계", "국문 반응형 대시보드 3화면 생성")
        result["stages"]["dashboard"] = dashboard_mod.build(eng)

        # ── 3단계 : 배포 자산 ──────────────────────────────────────────
        banner("3단계", "클라우드 배포 자산 생성")
        result["stages"]["deploy"] = deploy_mod.build()

        # ── 4단계 : 유지보수·안정화 ────────────────────────────────────
        banner("4단계", "유지보수·안정화 점검 및 리포트")
        mon = monitor_mod.PipelineMonitor(store=store)
        mreport = mon.maintenance_report()
        result["stages"]["monitor"] = {
            "overall_status": mreport["health"]["overall_status"],
            "summary": mreport["health"]["summary"],
            "checks": [{k: c[k] for k in ("id", "name", "status", "detail")}
                       for c in mreport["health"]["checks"]],
            "artifacts": mreport["artifacts"],
        }

        result["status"] = "success"

    except Exception as exc:  # noqa: BLE001
        result["status"] = "failed"
        result["error"] = f"{type(exc).__name__}: {exc}"
        result["traceback"] = traceback.format_exc()
        print("\n[오류] 파이프라인 실패:", exc, file=sys.stderr)
        traceback.print_exc()
    finally:
        result["finished_at"] = store_mod.now_iso()
        result["duration_sec"] = round(time.perf_counter() - t0, 2)
        store.close()

    out = cfg.REPORT_DIR / f"{TS}_pipeline_run_A.json"
    out.write_text(json.dumps(result, ensure_ascii=False, indent=2, default=str), encoding="utf-8")

    print(f"\n{'=' * 74}")
    print(f"  파이프라인 {result['status']} · {result['duration_sec']}초")
    print(f"  실행 기록 : {out}")
    print(f"  대시보드  : {cfg.DIST_DIR}/index.html")
    print(f"  API 서버  : python {_SRC.name}/*_api_server.py  → http://localhost:{cfg.API['port']}/")
    print("=" * 74)
    return 0 if result["status"] == "success" else 1


if __name__ == "__main__":
    sys.exit(main())
