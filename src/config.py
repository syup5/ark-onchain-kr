"""
본 모듈은 대상 체인·엔드포인트·수집 파라미터·경로를 한 곳에서 관리한다.
계약 시 대상 체인이 변경되면 CHAIN / RPC_ENDPOINTS 두 상수만 교체하면 된다.

파일명 규칙: 사용자 전역 규칙(YYMMDD_HHMMSS_<name>.py)을 따른다.
형제 모듈은 `_M("이름")` 헬퍼로 로드한다(숫자로 시작하는 모듈명은 import 문 사용 불가).
"""

from __future__ import annotations

import os
from pathlib import Path

# --------------------------------------------------------------------------
# 경로
# --------------------------------------------------------------------------
SRC_DIR = Path(__file__).resolve().parent
PROJECT_DIR = SRC_DIR.parent
DATA_DIR = PROJECT_DIR / "data"
RAW_DIR = DATA_DIR / "raw"
DIST_DIR = PROJECT_DIR / "dist"
REPORT_DIR = PROJECT_DIR / "reports"
DEPLOY_DIR = PROJECT_DIR / "deploy"

DB_PATH = DATA_DIR / "onchain_metrics.db"          # 과업 A 전용 저장소
RUN_LOG_PATH = DATA_DIR / "pipeline_runs.jsonl"

for _d in (DATA_DIR, RAW_DIR, DIST_DIR, REPORT_DIR, DEPLOY_DIR):
    _d.mkdir(parents=True, exist_ok=True)

# --------------------------------------------------------------------------
# 대상 체인 (Layer 1 · 1종)
# --------------------------------------------------------------------------
CHAIN = {
    "chain_id": 1,
    "key": "ethereum-mainnet",
    "name": "Ethereum Mainnet",
    "name_ko": "이더리움 메인넷",
    "layer": "Layer 1",
    "consensus": "Proof of Stake",
    "native_symbol": "ETH",
    "native_decimals": 18,
    "explorer": "https://etherscan.io",
    "rpc_spec": "https://ethereum.org/en/developers/docs/apis/json-rpc/",
}

# 공개 RPC 엔드포인트 풀.
# 단일 엔드포인트 장애가 곧 수집 중단이 되지 않도록 다중화한다(유지보수·안정화 요건).
RPC_ENDPOINTS = [
    {"name": "publicnode", "url": "https://ethereum-rpc.publicnode.com", "weight": 100},
    {"name": "drpc", "url": "https://eth.drpc.org", "weight": 95},
    {"name": "flashbots", "url": "https://rpc.flashbots.net", "weight": 80},
    {"name": "1rpc", "url": "https://1rpc.io/eth", "weight": 75},
    {"name": "meowrpc", "url": "https://eth.meowrpc.com", "weight": 70},
]

# --------------------------------------------------------------------------
# 수집 파라미터
# --------------------------------------------------------------------------
COLLECT = {
    # 1회 수집 시 최신 블록으로부터 거슬러 올라갈 블록 수
    "block_window": int(os.getenv("ARKA_BLOCK_WINDOW", "80")),
    # 트랜잭션 본문까지 수집할지 여부 (지표 산출에 필요 → 기본 True)
    "include_transactions": True,
    # 체인 재구성(reorg) 회피를 위해 최신 블록에서 뒤로 물러날 블록 수
    "reorg_safety_depth": 3,
    # 단일 RPC 호출 타임아웃(초)
    "timeout_sec": 15.0,
    # 엔드포인트별 최대 재시도 횟수
    "max_retries": 3,
    # 지수 백오프 기본 대기(초)
    "backoff_base_sec": 0.6,
    # 연속 호출 간 최소 간격(초) — 공개 엔드포인트 예의상 레이트리밋
    "min_interval_sec": 0.08,
    # 원본 JSON 보관 여부 (감사 추적)
    "persist_raw": True,
    # 원본 보관 파일당 블록 수
    "raw_chunk_blocks": 20,
}

# --------------------------------------------------------------------------
# 지표 설정
# --------------------------------------------------------------------------
METRICS = {
    "top_address_limit": 10,
    "top_builder_limit": 8,
    # 시계열 롤업 버킷(초). 이더리움 슬롯 12초 기준.
    "timeseries_buckets": {"1m": 60, "5m": 300, "15m": 900},
    "default_bucket": "1m",
    # 트랜잭션 타입 코드 → 국문 라벨 (EIP-2718 typed transaction envelope)
    "tx_type_labels_ko": {
        0: "Legacy (Type 0)",
        1: "EIP-2930 액세스리스트 (Type 1)",
        2: "EIP-1559 동적수수료 (Type 2)",
        3: "EIP-4844 블롭 (Type 3)",
        4: "EIP-7702 위임 (Type 4)",
    },
}

# --------------------------------------------------------------------------
# API 서버
# --------------------------------------------------------------------------
API = {
    "title": "아크포인트 온체인 지표 API",
    "version": "1.0.0",
    "prefix": "/api/v1",
    "host": os.getenv("ARKA_API_HOST", "0.0.0.0"),
    "port": int(os.getenv("ARKA_API_PORT", "8010")),
    "public_base_url": os.getenv("ARKA_PUBLIC_URL", "http://localhost:8010"),
    "description_ko": (
        "이더리움 메인넷(Layer 1) 공개 RPC로 수집·정규화한 블록/트랜잭션 데이터를 "
        "기반으로 네트워크·수수료·트랜잭션·주소 지표를 제공하는 REST API."
    ),
    "contact": {"name": "프리콕", "발주처": "주식회사 아크포인트"},
}

# --------------------------------------------------------------------------
# 유지보수·안정화 임계값 (배포 후 3개월 운영 기준)
# --------------------------------------------------------------------------
SLO = {
    # 최신 블록 지연 허용치(초). 초과 시 데이터 신선도 경보.
    "max_data_lag_sec": 300,
    # RPC 응답시간 경보 임계(ms)
    "rpc_latency_warn_ms": 2000,
    "rpc_latency_crit_ms": 6000,
    # 수집 성공률 하한
    "min_success_rate": 0.95,
    # 결측 블록 허용 개수(수집 구간 내)
    "max_missing_blocks": 0,
}

PROJECT_META = {
    "code": "A",
    "sow_file": "260729_아크포인트_과업지시서_창업사업화.pdf",
    "sow_title": "창업사업화 · 온체인 데이터 분석 서비스 개발·유지보수",
    "발주기관": "주식회사 아크포인트 (192-87-02536)",
    "수행기관": "프리콕",
    "과업기간": "계약일 ~ 2026-08-31",
    "언어": "국문(ko-KR)",
    "산출물_범위": "국문 지표 API + 국문 반응형 대시보드 3화면 + 유지보수 리포트",
    "중복방지_경계": (
        "본 과업(A)은 '국문' 지표 API/대시보드를 산출물로 한다. "
        "해외마케팅 과업(B)의 영문 콘텐츠 발행·글로벌 배포 산출물과 "
        "저장소·스키마·배포 URL·산출 문서를 모두 분리한다."
    ),
}
