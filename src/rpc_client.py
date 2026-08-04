"""
설계 요점
  1) 다중 공개 엔드포인트 풀 + 헬스 점수 기반 자동 failover
  2) 지수 백오프 재시도 (일시적 5xx / 타임아웃 / 레이트리밋 대응)
  3) JSON-RPC 배치 호출 지원 (미지원 엔드포인트는 순차 호출로 자동 강등)
  4) 호출 통계 수집 → 유지보수·안정화 단계의 모니터링 근거로 사용

외부 의존성 없이 표준 라이브러리(urllib)만 사용한다.
공개 RPC는 인증키가 필요 없으므로 자격증명 관리 이슈가 없다.
"""

from __future__ import annotations

import json
import random
import ssl
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Iterable
from importlib import import_module

_SRC = Path(__file__).resolve().parent
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
_M = lambda n: import_module(next(p.stem for p in _SRC.glob(f"*_{n}.py")))  # noqa: E731

cfg = _M("config")

USER_AGENT = "ArkPoint-OnchainMetrics/1.0 (+contract:192-87-02536)"


class RpcError(RuntimeError):
    """RPC 응답이 JSON-RPC error 객체를 반환한 경우."""

    def __init__(self, code: int, message: str, method: str):
        super().__init__(f"[{method}] RPC error {code}: {message}")
        self.code = code
        self.message = message
        self.method = method


class AllEndpointsFailed(RuntimeError):
    """풀의 모든 엔드포인트가 실패한 경우 — 수집 중단 사유."""


@dataclass
class EndpointStat:
    name: str
    url: str
    weight: int
    ok: int = 0
    fail: int = 0
    latency_ms: list[float] = field(default_factory=list)
    last_error: str | None = None
    cooldown_until: float = 0.0

    @property
    def success_rate(self) -> float:
        total = self.ok + self.fail
        return 1.0 if total == 0 else self.ok / total

    @property
    def avg_latency_ms(self) -> float:
        return round(sum(self.latency_ms) / len(self.latency_ms), 1) if self.latency_ms else 0.0

    @property
    def p95_latency_ms(self) -> float:
        if not self.latency_ms:
            return 0.0
        s = sorted(self.latency_ms)
        return round(s[min(len(s) - 1, int(len(s) * 0.95))], 1)

    def health_score(self) -> float:
        """가중치 · 성공률 · 지연시간을 결합한 선택 점수(높을수록 우선)."""
        if time.time() < self.cooldown_until:
            return -1.0
        latency_penalty = min(self.avg_latency_ms / 1000.0, 5.0)
        return self.weight * self.success_rate - latency_penalty * 10.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "url": self.url,
            "ok": self.ok,
            "fail": self.fail,
            "success_rate": round(self.success_rate, 4),
            "avg_latency_ms": self.avg_latency_ms,
            "p95_latency_ms": self.p95_latency_ms,
            "last_error": self.last_error,
        }


class JsonRpcClient:
    """공개 JSON-RPC 엔드포인트 풀에 대한 failover 클라이언트."""

    def __init__(
        self,
        endpoints: Iterable[dict[str, Any]] | None = None,
        timeout: float | None = None,
        max_retries: int | None = None,
        min_interval: float | None = None,
        logger: Callable[[str], None] | None = None,
    ):
        eps = list(endpoints or cfg.RPC_ENDPOINTS)
        self.stats: list[EndpointStat] = [
            EndpointStat(name=e["name"], url=e["url"], weight=e.get("weight", 50)) for e in eps
        ]
        self.timeout = timeout if timeout is not None else cfg.COLLECT["timeout_sec"]
        self.max_retries = max_retries if max_retries is not None else cfg.COLLECT["max_retries"]
        self.min_interval = min_interval if min_interval is not None else cfg.COLLECT["min_interval_sec"]
        self.log = logger or (lambda m: None)
        self._last_call_at = 0.0
        self._req_id = 0
        self._batch_unsupported: set[str] = set()
        self._ssl_ctx = ssl.create_default_context()

    # ------------------------------------------------------------------
    # 내부 유틸
    # ------------------------------------------------------------------
    def _next_id(self) -> int:
        self._req_id += 1
        return self._req_id

    def _throttle(self) -> None:
        gap = time.time() - self._last_call_at
        if gap < self.min_interval:
            time.sleep(self.min_interval - gap)
        self._last_call_at = time.time()

    def _ordered_endpoints(self) -> list[EndpointStat]:
        ranked = sorted(self.stats, key=lambda s: s.health_score(), reverse=True)
        live = [s for s in ranked if s.health_score() >= 0]
        return live or ranked  # 전부 쿨다운이면 그래도 시도한다

    def _post(self, ep: EndpointStat, payload: Any) -> Any:
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            ep.url,
            data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": USER_AGENT,
            },
            method="POST",
        )
        self._throttle()
        t0 = time.perf_counter()
        with urllib.request.urlopen(req, timeout=self.timeout, context=self._ssl_ctx) as resp:
            raw = resp.read()
        elapsed = (time.perf_counter() - t0) * 1000.0
        ep.latency_ms.append(elapsed)
        return json.loads(raw)

    # ------------------------------------------------------------------
    # 단건 호출
    # ------------------------------------------------------------------
    def call(self, method: str, params: list[Any] | None = None) -> Any:
        """JSON-RPC 단건 호출. 모든 엔드포인트가 실패하면 AllEndpointsFailed."""
        payload = {"jsonrpc": "2.0", "id": self._next_id(), "method": method, "params": params or []}
        errors: list[str] = []

        for ep in self._ordered_endpoints():
            for attempt in range(self.max_retries):
                try:
                    data = self._post(ep, payload)
                    if isinstance(data, dict) and "error" in data:
                        err = data["error"]
                        code = int(err.get("code", -1))
                        msg = str(err.get("message", ""))
                        # -32000대(서버측 일시 오류/인증) → 엔드포인트 강등 후 다음으로
                        ep.fail += 1
                        ep.last_error = f"{code}: {msg[:120]}"
                        ep.cooldown_until = time.time() + 30
                        errors.append(f"{ep.name}: {ep.last_error}")
                        break
                    ep.ok += 1
                    return data.get("result")
                except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
                    ep.fail += 1
                    ep.last_error = f"{type(exc).__name__}: {str(exc)[:120]}"
                    wait = cfg.COLLECT["backoff_base_sec"] * (2**attempt) + random.uniform(0, 0.25)
                    self.log(f"  [rpc] {ep.name} {method} 실패({attempt + 1}/{self.max_retries}) → {wait:.2f}s 대기")
                    if attempt < self.max_retries - 1:
                        time.sleep(wait)
            else:
                errors.append(f"{ep.name}: {ep.last_error}")
                ep.cooldown_until = time.time() + 20

        raise AllEndpointsFailed(f"'{method}' 호출 실패 — 모든 엔드포인트 소진. 원인: {' | '.join(errors[:5])}")

    # ------------------------------------------------------------------
    # 배치 호출
    # ------------------------------------------------------------------
    def batch(self, calls: list[tuple[str, list[Any]]]) -> list[Any]:
        """
        JSON-RPC 배치 호출. 결과는 요청 순서대로 정렬해 반환한다.
        배치를 지원하지 않는 엔드포인트는 자동으로 순차 호출로 강등한다.
        """
        if not calls:
            return []

        payload = [
            {"jsonrpc": "2.0", "id": i, "method": m, "params": p or []}
            for i, (m, p) in enumerate(calls)
        ]

        for ep in self._ordered_endpoints():
            if ep.name in self._batch_unsupported:
                continue
            try:
                data = self._post(ep, payload)
                if not isinstance(data, list) or len(data) != len(calls):
                    self._batch_unsupported.add(ep.name)
                    continue
                out: list[Any] = [None] * len(calls)
                bad = False
                for item in data:
                    idx = item.get("id")
                    if not isinstance(idx, int) or not (0 <= idx < len(calls)):
                        bad = True
                        break
                    if "error" in item:
                        bad = True
                        break
                    out[idx] = item.get("result")
                if bad:
                    ep.fail += 1
                    self._batch_unsupported.add(ep.name)
                    continue
                ep.ok += 1
                return out
            except Exception as exc:  # noqa: BLE001 — 배치 실패는 순차 호출로 복구 가능
                ep.fail += 1
                ep.last_error = f"batch {type(exc).__name__}: {str(exc)[:100]}"
                self._batch_unsupported.add(ep.name)

        self.log("  [rpc] 배치 미지원 → 순차 호출로 강등")
        return [self.call(m, p) for m, p in calls]

    # ------------------------------------------------------------------
    # 편의 래퍼
    # ------------------------------------------------------------------
    def chain_id(self) -> int:
        return int(self.call("eth_chainId"), 16)

    def block_number(self) -> int:
        return int(self.call("eth_blockNumber"), 16)

    def gas_price_wei(self) -> int:
        return int(self.call("eth_gasPrice"), 16)

    def syncing(self) -> Any:
        return self.call("eth_syncing")

    def get_block(self, number: int, full_tx: bool = True) -> dict[str, Any] | None:
        return self.call("eth_getBlockByNumber", [hex(number), full_tx])

    def get_blocks(self, numbers: list[int], full_tx: bool = True) -> list[dict[str, Any] | None]:
        return self.batch([("eth_getBlockByNumber", [hex(n), full_tx]) for n in numbers])

    # ------------------------------------------------------------------
    def health_report(self) -> dict[str, Any]:
        total_ok = sum(s.ok for s in self.stats)
        total_fail = sum(s.fail for s in self.stats)
        return {
            "endpoints": [s.to_dict() for s in self.stats],
            "total_calls": total_ok + total_fail,
            "total_ok": total_ok,
            "total_fail": total_fail,
            "success_rate": round(total_ok / (total_ok + total_fail), 4) if (total_ok + total_fail) else 0.0,
            "batch_unsupported": sorted(self._batch_unsupported),
        }


if __name__ == "__main__":  # 단독 점검용
    c = JsonRpcClient(logger=print)
    print("chain_id     :", c.chain_id())
    print("block_number :", c.block_number())
    print("gas_price    :", c.gas_price_wei() / 1e9, "Gwei")
    print(json.dumps(c.health_report(), indent=2, ensure_ascii=False))
