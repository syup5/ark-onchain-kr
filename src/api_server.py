"""
FastAPI 기반. OpenAPI 3.1 명세가 자동 생성되므로 API 명세서 산출물과
구현이 항상 일치한다(/openapi.json, /docs).

정적 자산(국문 대시보드 3화면)도 동일 서버에서 서빙하여 단일 URL로
"공개 접속 가능한 Live URL" 요건을 충족한다.

실행:  python api_server.py
       또는  uvicorn <module>:app --host 0.0.0.0 --port 8010
"""

from __future__ import annotations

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
metrics_mod = _M("metrics")

from fastapi import FastAPI, HTTPException, Query  # noqa: E402
from fastapi.middleware.cors import CORSMiddleware  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

TAGS = [
    {"name": "시스템", "description": "서비스 상태 및 대상 체인 정보"},
    {"name": "블록", "description": "정규화 저장된 블록 원장 조회"},
    {"name": "지표", "description": "수집 데이터 기반 산출 지표"},
    {"name": "운영", "description": "파이프라인 모니터링·무결성(유지보수 단계)"},
]

app = FastAPI(
    title=cfg.API["title"],
    version=cfg.API["version"],
    description=(
        f"{cfg.API['description_ko']}\n\n"
        f"- **대상 체인**: {cfg.CHAIN['name_ko']} ({cfg.CHAIN['name']}, chainId="
        f"{cfg.CHAIN['chain_id']}, {cfg.CHAIN['layer']})\n"
        f"- **발주기관**: {cfg.PROJECT_META['발주기관']}\n"
        f"- **수행기관**: {cfg.PROJECT_META['수행기관']}\n"
        f"- **데이터 원천**: 공개 JSON-RPC 엔드포인트 (인증키 불요)\n"
        f"- **단위 규약**: 금액=ETH, 가스가격=Gwei, 시각=ISO8601(UTC/KST 병기)\n"
    ),
    openapi_tags=TAGS,
    docs_url="/docs",
    redoc_url="/redoc",
)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["GET"], allow_headers=["*"]
)

P = cfg.API["prefix"]

# 대시보드 화면 목록은 생성기(dashboard 모듈)의 정의를 단일 출처로 사용한다.
SCREEN_FILES = _M("dashboard").SCREENS


def _engine() -> Any:
    """요청마다 새 커넥션 — SQLite 스레드 안전성 확보."""
    return metrics_mod.MetricsEngine(store_mod.OnchainStore())


def _snapshot_or_live() -> dict[str, Any]:
    eng = _engine()
    try:
        snap = eng.store.latest_snapshot()
        return snap if snap else eng.summary()
    finally:
        eng.store.close()


# ==========================================================================
# 시스템
# ==========================================================================
@app.get("/health", tags=["시스템"], summary="헬스체크(로드밸런서용)")
@app.get(f"{P}/health", tags=["시스템"], summary="헬스체크")
def health() -> dict[str, Any]:
    """서비스 가동 여부와 저장소 적재 현황을 반환한다."""
    eng = _engine()
    try:
        counts = eng.store.counts()
        lo, hi = eng.store.block_range()
        return {
            "status": "ok" if counts["blocks"] > 0 else "empty",
            "service": cfg.API["title"],
            "version": cfg.API["version"],
            "chain_id": cfg.CHAIN["chain_id"],
            "stored": counts,
            "block_range": {"from": lo, "to": hi},
            "checked_at": store_mod.now_iso(),
        }
    finally:
        eng.store.close()


@app.get(f"{P}/chain/info", tags=["시스템"], summary="대상 체인 정보")
def chain_info() -> dict[str, Any]:
    """계약상 확정된 대상 Layer 1 체인의 메타데이터."""
    return {
        **cfg.CHAIN,
        "rpc_endpoint_count": len(cfg.RPC_ENDPOINTS),
        "collect_policy": {
            "block_window": cfg.COLLECT["block_window"],
            "reorg_safety_depth": cfg.COLLECT["reorg_safety_depth"],
            "include_transactions": cfg.COLLECT["include_transactions"],
        },
    }


# ==========================================================================
# 블록
# ==========================================================================
@app.get(f"{P}/blocks/latest", tags=["블록"], summary="최근 블록 목록")
def blocks_latest(
    limit: int = Query(20, ge=1, le=500, description="반환할 블록 수"),
) -> dict[str, Any]:
    """정규화 저장된 최근 블록을 번호 내림차순으로 반환한다."""
    eng = _engine()
    try:
        rows = eng.store.q(
            "SELECT block_number, block_hash, ts_utc, ts_kst, miner, tx_count, gas_used, "
            "gas_limit, gas_utilization, base_fee_gwei, size_bytes, burned_fee_eth "
            "FROM blocks ORDER BY block_number DESC LIMIT ?", (limit,))
        return {"count": len(rows), "items": [dict(r) for r in rows]}
    finally:
        eng.store.close()


@app.get(f"{P}/blocks/{{number}}", tags=["블록"], summary="블록 단건 조회")
def block_detail(
    number: int,
    include_tx: bool = Query(False, description="트랜잭션 목록 포함 여부"),
    tx_limit: int = Query(50, ge=1, le=1000),
) -> dict[str, Any]:
    """블록 번호로 정규화 레코드를 조회한다."""
    eng = _engine()
    try:
        row = eng.store.one("SELECT * FROM blocks WHERE block_number=?", (number,))
        if row is None:
            raise HTTPException(404, f"블록 #{number} 은(는) 저장소에 없습니다.")
        out: dict[str, Any] = {"block": dict(row)}
        if include_tx:
            txs = eng.store.q(
                "SELECT tx_hash, tx_index, from_addr, to_addr, value_eth, gas_price_gwei, "
                "tx_type, tx_type_label, input_size_bytes, is_contract_creation "
                "FROM transactions WHERE block_number=? ORDER BY tx_index LIMIT ?", (number, tx_limit))
            out["transactions"] = [dict(t) for t in txs]
            out["transaction_count_returned"] = len(txs)
        return out
    finally:
        eng.store.close()


# ==========================================================================
# 지표
# ==========================================================================
@app.get(f"{P}/metrics/summary", tags=["지표"], summary="통합 지표 요약")
def metrics_summary(
    live: bool = Query(False, description="true면 스냅샷 대신 즉시 재계산"),
) -> dict[str, Any]:
    """블록·트랜잭션·네트워크 3개 지표군 통합 요약. 대시보드의 기본 데이터원."""
    if not live:
        return _snapshot_or_live()
    eng = _engine()
    try:
        return eng.summary()
    finally:
        eng.store.close()


@app.get(f"{P}/metrics/blocks", tags=["지표"], summary="블록 지표")
def metrics_blocks() -> dict[str, Any]:
    """블록 생성 간격·가스 사용률·Base Fee·크기·소각량 통계."""
    eng = _engine()
    try:
        return eng.block_metrics()
    finally:
        eng.store.close()


@app.get(f"{P}/metrics/transactions", tags=["지표"], summary="트랜잭션 지표")
def metrics_transactions() -> dict[str, Any]:
    """전송량·수수료 분포·EIP-2718 타입 분포·컨트랙트 상호작용 구성."""
    eng = _engine()
    try:
        return eng.transaction_metrics()
    finally:
        eng.store.close()


@app.get(f"{P}/metrics/network", tags=["지표"], summary="네트워크 지표")
def metrics_network() -> dict[str, Any]:
    """활성 주소·상위 주소·블록 제안자 집중도(HHI)."""
    eng = _engine()
    try:
        return eng.network_metrics()
    finally:
        eng.store.close()


@app.get(f"{P}/metrics/timeseries", tags=["지표"], summary="시계열 롤업")
def metrics_timeseries(
    bucket: str = Query("1m", description="집계 버킷: 1m | 5m | 15m"),
) -> dict[str, Any]:
    """지정 버킷 단위로 블록 지표를 롤업한 시계열."""
    eng = _engine()
    try:
        return eng.timeseries(bucket)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    finally:
        eng.store.close()


@app.get(f"{P}/metrics/series/blocks", tags=["지표"], summary="블록 단위 원시 시계열")
def metrics_block_series(limit: int = Query(200, ge=1, le=2000)) -> dict[str, Any]:
    """차트 렌더링용 블록 단위 시계열(오름차순)."""
    eng = _engine()
    try:
        items = eng.block_series(limit)
        return {"count": len(items), "items": items}
    finally:
        eng.store.close()


@app.get(f"{P}/metrics/addresses/top", tags=["지표"], summary="상위 주소")
def metrics_top_addresses(limit: int = Query(10, ge=1, le=100)) -> dict[str, Any]:
    """트랜잭션 건수 기준 상위 발신/수신 주소."""
    eng = _engine()
    try:
        senders = eng.store.q(
            "SELECT from_addr address, COUNT(*) tx_count, ROUND(SUM(value_eth),6) value_eth "
            "FROM transactions GROUP BY from_addr ORDER BY tx_count DESC LIMIT ?", (limit,))
        receivers = eng.store.q(
            "SELECT to_addr address, COUNT(*) tx_count, ROUND(SUM(value_eth),6) value_eth "
            "FROM transactions WHERE to_addr IS NOT NULL GROUP BY to_addr "
            "ORDER BY tx_count DESC LIMIT ?", (limit,))
        return {"top_senders": [dict(r) for r in senders],
                "top_receivers": [dict(r) for r in receivers]}
    finally:
        eng.store.close()


# ==========================================================================
# 운영 (유지보수·안정화)
# ==========================================================================
@app.get(f"{P}/ops/runs", tags=["운영"], summary="수집 실행 이력")
def ops_runs(limit: int = Query(20, ge=1, le=200)) -> dict[str, Any]:
    eng = _engine()
    try:
        rows = eng.store.q(
            "SELECT run_id, started_at, finished_at, status, from_block, to_block, "
            "blocks_collected, tx_collected, rpc_success_rate, duration_sec, error "
            "FROM collection_runs ORDER BY started_at DESC LIMIT ?", (limit,))
        return {"count": len(rows), "items": [dict(r) for r in rows]}
    finally:
        eng.store.close()


@app.get(f"{P}/ops/events", tags=["운영"], summary="파이프라인 이벤트 로그")
def ops_events(
    severity: str | None = Query(None, description="INFO|WARN|ERROR|CRITICAL"),
    limit: int = Query(50, ge=1, le=500),
) -> dict[str, Any]:
    eng = _engine()
    try:
        if severity:
            rows = eng.store.q(
                "SELECT * FROM pipeline_events WHERE severity=? ORDER BY event_id DESC LIMIT ?",
                (severity.upper(), limit))
        else:
            rows = eng.store.q("SELECT * FROM pipeline_events ORDER BY event_id DESC LIMIT ?", (limit,))
        return {"count": len(rows), "items": [dict(r) for r in rows]}
    finally:
        eng.store.close()


@app.get(f"{P}/ops/integrity", tags=["운영"], summary="저장소 무결성 검사")
def ops_integrity() -> dict[str, Any]:
    """결측 블록·고아 트랜잭션·parent_hash 연결성 검사 결과."""
    eng = _engine()
    try:
        rep = eng.store.integrity_check()
        rep["healthy"] = (
            rep["pragma_integrity_check"] == "ok"
            and rep["orphan_transactions"] == 0
            and not rep["missing_blocks"]
            and not rep["parent_hash_chain_breaks"]
        )
        return rep
    finally:
        eng.store.close()


# ==========================================================================
# 정적 대시보드 서빙
# ==========================================================================
@app.get("/", include_in_schema=False)
def root() -> Any:
    index = cfg.DIST_DIR / "index.html"
    if index.exists():
        return FileResponse(str(index))
    return RedirectResponse("/docs")


# 대시보드 3화면은 루트 경로에서 직접 접근 가능해야 한다.
# (화면 간 내비게이션이 상대 경로 `transactions.html` 형태이므로 루트에 노출한다)
@app.get("/{screen}.html", include_in_schema=False)
def dashboard_screen(screen: str) -> Any:
    allowed = {Path(f).stem for f, _t, _n in SCREEN_FILES}
    if screen not in allowed:
        raise HTTPException(404, f"'{screen}.html' 화면이 없습니다. 가능: {sorted(allowed)}")
    path = cfg.DIST_DIR / f"{screen}.html"
    if not path.exists():
        raise HTTPException(
            404, f"'{screen}.html' 이 아직 생성되지 않았습니다. 대시보드 빌드를 먼저 실행하세요.")
    return FileResponse(str(path))


@app.get("/openapi.ko.json", include_in_schema=False)
def openapi_ko() -> JSONResponse:
    """API 명세서 산출물 생성을 위한 OpenAPI 문서 다운로드 엔드포인트."""
    return JSONResponse(app.openapi())


if cfg.DIST_DIR.exists():
    app.mount("/dashboard", StaticFiles(directory=str(cfg.DIST_DIR), html=True), name="dashboard")


if __name__ == "__main__":
    import uvicorn

    print(f"▶ {cfg.API['title']} v{cfg.API['version']}")
    print(f"  대시보드 : http://localhost:{cfg.API['port']}/")
    print(f"  API 문서  : http://localhost:{cfg.API['port']}/docs")
    uvicorn.run(app, host=cfg.API["host"], port=cfg.API["port"], log_level="info")
