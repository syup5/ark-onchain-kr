"""
FastAPI 앱 객체에서 OpenAPI 3.1 문서를 추출하여 세 가지 형태로 산출한다.

  1) openapi.json   — 기계 판독용 원본 명세 (Swagger/Postman 임포트 가능)
  2) API명세서.md   — 국문 마크다운 명세서 (검수 제출용)
  3) API명세서.html — 브라우저 열람용 (인쇄 대응)

구현체(코드)에서 직접 추출하므로 명세서와 실제 API가 어긋날 수 없다.
"""

from __future__ import annotations

import html as _html
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any
from importlib import import_module

_SRC = Path(__file__).resolve().parent
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
_M = lambda n: import_module(next(p.stem for p in _SRC.glob(f"*_{n}.py")))  # noqa: E731

cfg = _M("config")

TS = datetime.now().strftime("%y%m%d_%H%M%S")


def _schema_ref_name(obj: Any) -> str:
    if isinstance(obj, dict):
        if "$ref" in obj:
            return str(obj["$ref"]).rsplit("/", 1)[-1]
        if "type" in obj:
            t = obj["type"]
            if t == "array":
                return f"{_schema_ref_name(obj.get('items', {}))}[]"
            return str(t)
        if "anyOf" in obj:
            return " | ".join(_schema_ref_name(o) for o in obj["anyOf"])
    return "object"


def extract(app: Any) -> dict[str, Any]:
    return app.openapi()


# --------------------------------------------------------------------------
def to_markdown(spec: dict[str, Any]) -> str:
    info = spec.get("info", {})
    lines: list[str] = []
    a = lines.append

    a(f"# {info.get('title', 'API')} 명세서")
    a("")
    a(f"- **버전**: {info.get('version', '-')}")
    a(f"- **OpenAPI**: {spec.get('openapi', '-')}")
    a(f"- **기준 경로**: `{cfg.API['prefix']}`")
    a(f"- **발주기관**: {cfg.PROJECT_META['발주기관']}")
    a(f"- **수행기관**: {cfg.PROJECT_META['수행기관']}")
    a(f"- **문서 생성**: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} (KST)")
    a("")
    a("## 1. 개요")
    a("")
    for ln in str(info.get("description", "")).split("\n"):
        a(ln)
    a("")
    a("## 2. 공통 규약")
    a("")
    a("| 항목 | 내용 |")
    a("|---|---|")
    a("| 프로토콜 | HTTPS / HTTP |")
    a("| 요청 방식 | `GET` (조회 전용 API) |")
    a("| 응답 형식 | `application/json; charset=utf-8` |")
    a("| 인증 | 불요 (공개 조회 API) |")
    a("| CORS | 모든 오리진 허용 (`GET`) |")
    a("| 금액 단위 | ETH (원본 Wei는 문자열 필드로 병기) |")
    a("| 가스가격 단위 | Gwei (1 Gwei = 10⁹ Wei) |")
    a("| 시각 형식 | ISO 8601, UTC·KST 병기 |")
    a("| 오류 형식 | `{\"detail\": \"메시지\"}` (FastAPI 표준) |")
    a("")
    a("### 상태 코드")
    a("")
    a("| 코드 | 의미 |")
    a("|---|---|")
    a("| 200 | 정상 |")
    a("| 400 | 잘못된 파라미터 (예: 미지원 버킷) |")
    a("| 404 | 대상 리소스 없음 (예: 미수집 블록) |")
    a("| 422 | 파라미터 검증 실패 |")
    a("| 500 | 서버 내부 오류 |")
    a("")

    # 태그별 분류
    tags = spec.get("tags") or []
    tag_desc = {t["name"]: t.get("description", "") for t in tags}
    by_tag: dict[str, list[tuple[str, str, dict[str, Any]]]] = {}
    for path, methods in spec.get("paths", {}).items():
        for method, op in methods.items():
            if method.lower() not in ("get", "post", "put", "delete", "patch"):
                continue
            for tg in op.get("tags", ["기타"]):
                by_tag.setdefault(tg, []).append((path, method.upper(), op))

    a("## 3. 엔드포인트 목록")
    a("")
    a("| 그룹 | 메서드 | 경로 | 설명 |")
    a("|---|---|---|---|")
    for tg in list(tag_desc) + [t for t in by_tag if t not in tag_desc]:
        for path, method, op in sorted(by_tag.get(tg, [])):
            a(f"| {tg} | `{method}` | `{path}` | {op.get('summary', '')} |")
    a("")

    a("## 4. 엔드포인트 상세")
    a("")
    idx = 0
    for tg in list(tag_desc) + [t for t in by_tag if t not in tag_desc]:
        ops = sorted(by_tag.get(tg, []))
        if not ops:
            continue
        a(f"### 4.{list(tag_desc).index(tg) + 1 if tg in tag_desc else 9}. {tg}")
        if tag_desc.get(tg):
            a("")
            a(f"> {tag_desc[tg]}")
        a("")
        for path, method, op in ops:
            idx += 1
            a(f"#### `{method} {path}`")
            a("")
            a(f"**{op.get('summary', '')}**")
            a("")
            if op.get("description"):
                a(op["description"].strip())
                a("")
            params = op.get("parameters") or []
            if params:
                a("**요청 파라미터**")
                a("")
                a("| 이름 | 위치 | 타입 | 필수 | 기본값 | 설명 |")
                a("|---|---|---|---|---|---|")
                for p in params:
                    sch = p.get("schema", {})
                    default = sch.get("default", "-")
                    rng = []
                    if "minimum" in sch:
                        rng.append(f"≥{sch['minimum']}")
                    if "maximum" in sch:
                        rng.append(f"≤{sch['maximum']}")
                    desc = p.get("description", "") + (f" ({', '.join(rng)})" if rng else "")
                    a(f"| `{p['name']}` | {p.get('in')} | {_schema_ref_name(sch)} | "
                      f"{'예' if p.get('required') else '아니오'} | `{default}` | {desc} |")
                a("")
            else:
                a("**요청 파라미터**: 없음")
                a("")
            a("**응답**")
            a("")
            a("| 코드 | 형식 | 설명 |")
            a("|---|---|---|")
            for code, resp in (op.get("responses") or {}).items():
                ctype = ", ".join((resp.get("content") or {}).keys()) or "-"
                a(f"| {code} | {ctype} | {resp.get('description', '')} |")
            a("")
            example = _example_for(path)
            if example:
                a("**호출 예시**")
                a("")
                a("```bash")
                a(f"curl -s '{cfg.API['public_base_url']}{example}' | jq")
                a("```")
                a("")
    a("## 5. 데이터 사전")
    a("")
    a("정규화 저장소의 주요 필드 정의는 다음과 같다.")
    a("")
    a("### blocks")
    a("")
    a("| 필드 | 타입 | 설명 |")
    a("|---|---|---|")
    for f, t, d in [
        ("block_number", "INTEGER", "블록 번호(기본키)"),
        ("block_hash", "TEXT", "블록 해시(고유)"),
        ("parent_hash", "TEXT", "부모 블록 해시 — 체인 연결성 검증에 사용"),
        ("block_timestamp", "INTEGER", "블록 유닉스 타임스탬프(초)"),
        ("ts_utc / ts_kst", "TEXT", "ISO 8601 UTC / KST 표기"),
        ("miner", "TEXT", "블록 제안자(또는 빌더 지급) 주소, 소문자 정규화"),
        ("gas_used / gas_limit", "INTEGER", "블록이 소비한 가스 / 블록 가스 한도"),
        ("gas_utilization", "REAL", "gas_used ÷ gas_limit (0~1)"),
        ("base_fee_wei / base_fee_gwei", "INTEGER / REAL", "EIP-1559 기준 수수료"),
        ("blob_gas_used / excess_blob_gas", "INTEGER", "EIP-4844 블롭 가스"),
        ("size_bytes", "INTEGER", "블록 직렬화 크기"),
        ("tx_count", "INTEGER", "블록 내 트랜잭션 수"),
        ("burned_fee_eth", "REAL", "base_fee_wei × gas_used ÷ 10¹⁸ (소각량)"),
    ]:
        a(f"| `{f}` | {t} | {d} |")
    a("")
    a("### transactions")
    a("")
    a("| 필드 | 타입 | 설명 |")
    a("|---|---|---|")
    for f, t, d in [
        ("tx_hash", "TEXT", "트랜잭션 해시(기본키)"),
        ("block_number", "INTEGER", "포함 블록 번호(외래키)"),
        ("tx_index", "INTEGER", "블록 내 순번"),
        ("from_addr / to_addr", "TEXT", "발신/수신 주소. to가 NULL이면 컨트랙트 생성"),
        ("value_wei", "TEXT", "전송량 원본(Wei). 64비트 초과 가능하여 문자열 보존"),
        ("value_eth", "REAL", "전송량(ETH) 환산값"),
        ("gas_price_gwei", "REAL", "실지불 가스 가격"),
        ("max_fee_gwei / max_priority_fee_gwei", "REAL", "EIP-1559 상한 수수료 / 우선수수료"),
        ("tx_type", "INTEGER", "EIP-2718 타입 코드 (0/1/2/3/4)"),
        ("tx_type_label", "TEXT", "타입 국문 라벨"),
        ("input_size_bytes", "INTEGER", "calldata 바이트 길이"),
        ("is_contract_creation", "INTEGER", "1이면 컨트랙트 생성"),
        ("is_contract_call", "INTEGER", "1이면 calldata를 가진 컨트랙트 호출"),
    ]:
        a(f"| `{f}` | {t} | {d} |")
    a("")
    a("## 6. 대상 체인")
    a("")
    a("| 항목 | 값 |")
    a("|---|---|")
    for k, v in cfg.CHAIN.items():
        a(f"| {k} | {v} |")
    a("")
    a("---")
    a("")
    a(f"본 명세서는 구현체(FastAPI 앱)의 OpenAPI {spec.get('openapi', '')} 문서에서 자동 생성되었으며, "
      "코드 변경 시 재생성하면 항상 구현과 일치한다.")
    return "\n".join(lines)


def _example_for(path: str) -> str | None:
    p = cfg.API["prefix"]
    return {
        f"{p}/health": f"{p}/health",
        f"{p}/chain/info": f"{p}/chain/info",
        f"{p}/blocks/latest": f"{p}/blocks/latest?limit=5",
        f"{p}/blocks/{{number}}": f"{p}/blocks/25679085?include_tx=true&tx_limit=3",
        f"{p}/metrics/summary": f"{p}/metrics/summary",
        f"{p}/metrics/blocks": f"{p}/metrics/blocks",
        f"{p}/metrics/transactions": f"{p}/metrics/transactions",
        f"{p}/metrics/network": f"{p}/metrics/network",
        f"{p}/metrics/timeseries": f"{p}/metrics/timeseries?bucket=5m",
        f"{p}/metrics/series/blocks": f"{p}/metrics/series/blocks?limit=50",
        f"{p}/metrics/addresses/top": f"{p}/metrics/addresses/top?limit=10",
        f"{p}/ops/runs": f"{p}/ops/runs?limit=5",
        f"{p}/ops/events": f"{p}/ops/events?limit=10",
        f"{p}/ops/integrity": f"{p}/ops/integrity",
    }.get(path)


# --------------------------------------------------------------------------
MD_HTML_CSS = """
:root{color-scheme:light;--bg:#fcfcfb;--fg:#0b0b0b;--sec:#52514e;--mut:#807e77;
  --bd:#dedcd6;--sf:#f2f2ef;--acc:#2a78d6}
@media(prefers-color-scheme:dark){:root:where(:not([data-theme=light])){color-scheme:dark;
  --bg:#1a1a19;--fg:#fff;--sec:#c3c2b7;--mut:#94938a;--bd:#33332f;--sf:#232322;--acc:#3987e5}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);line-height:1.7;font-size:15px;
  font-family:'Pretendard','Apple SD Gothic Neo','Malgun Gothic','Noto Sans KR',system-ui,sans-serif}
.doc{max-width:960px;margin:0 auto;padding:44px 22px 80px}
h1{font-size:29px;font-weight:800;letter-spacing:-.02em;margin:0 0 8px;padding-bottom:14px;border-bottom:2px solid var(--acc)}
h2{font-size:21px;font-weight:750;margin:40px 0 12px;padding-top:14px;border-top:1px solid var(--bd)}
h3{font-size:17px;font-weight:700;margin:28px 0 10px;color:var(--sec)}
h4{font-size:15px;font-weight:700;margin:22px 0 8px;padding:7px 11px;background:var(--sf);
  border-left:3px solid var(--acc);border-radius:0 6px 6px 0;font-family:ui-monospace,Menlo,monospace}
p{margin:9px 0}
ul{margin:9px 0;padding-left:22px}
code{background:var(--sf);padding:1.5px 5px;border-radius:4px;font-size:.88em;
  font-family:ui-monospace,SFMono-Regular,Menlo,monospace}
pre{background:var(--sf);border:1px solid var(--bd);border-radius:8px;padding:13px;
  overflow-x:auto;font-size:12.5px;line-height:1.5}
pre code{background:none;padding:0}
.tw{overflow-x:auto;margin:12px 0}
table{border-collapse:collapse;width:100%;font-size:13px;min-width:420px}
th,td{border:1px solid var(--bd);padding:7px 10px;text-align:left;vertical-align:top}
th{background:var(--sf);font-weight:700;color:var(--sec)}
blockquote{margin:10px 0;padding:9px 14px;border-left:3px solid var(--acc);
  background:var(--sf);color:var(--sec);border-radius:0 6px 6px 0}
hr{border:none;border-top:1px solid var(--bd);margin:32px 0}
@media(max-width:640px){.doc{padding:26px 14px 56px}h1{font-size:22px}h2{font-size:18px}body{font-size:14px}}
@media print{body{background:#fff;color:#000}.doc{max-width:none;padding:0}}
"""


def markdown_to_html(md: str, title: str) -> str:
    """의존성 없는 최소 마크다운 → HTML 변환 (본 문서가 쓰는 문법만 처리)."""
    out: list[str] = []
    lines = md.split("\n")
    i = 0
    in_table = False

    def close_table() -> None:
        nonlocal in_table
        if in_table:
            out.append("</tbody></table></div>")
            in_table = False

    def inline(s: str) -> str:
        s = _html.escape(s)
        # `code`
        parts = s.split("`")
        s = "".join(p if k % 2 == 0 else f"<code>{p}</code>" for k, p in enumerate(parts))
        # **bold**
        while s.count("**") >= 2:
            s = s.replace("**", "<strong>", 1).replace("**", "</strong>", 1)
        return s

    while i < len(lines):
        ln = lines[i]
        if ln.startswith("```"):
            close_table()
            lang = ln[3:].strip()
            block: list[str] = []
            i += 1
            while i < len(lines) and not lines[i].startswith("```"):
                block.append(lines[i])
                i += 1
            out.append(f'<pre><code class="lang-{lang}">' + _html.escape("\n".join(block)) + "</code></pre>")
            i += 1
            continue
        if ln.startswith("|"):
            cells = [c.strip() for c in ln.strip().strip("|").split("|")]
            if i + 1 < len(lines) and set(lines[i + 1].replace("|", "").replace(" ", "")) <= {"-", ":"} and not in_table:
                out.append('<div class="tw"><table><thead><tr>'
                           + "".join(f"<th>{inline(c)}</th>" for c in cells)
                           + "</tr></thead><tbody>")
                in_table = True
                i += 2
                continue
            if in_table:
                out.append("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in cells) + "</tr>")
                i += 1
                continue
        close_table()
        if ln.startswith("#### "):
            out.append(f"<h4>{inline(ln[5:])}</h4>")
        elif ln.startswith("### "):
            out.append(f"<h3>{inline(ln[4:])}</h3>")
        elif ln.startswith("## "):
            out.append(f"<h2>{inline(ln[3:])}</h2>")
        elif ln.startswith("# "):
            out.append(f"<h1>{inline(ln[2:])}</h1>")
        elif ln.startswith("> "):
            out.append(f"<blockquote>{inline(ln[2:])}</blockquote>")
        elif ln.strip() == "---":
            out.append("<hr>")
        elif ln.startswith("- "):
            items = []
            while i < len(lines) and lines[i].startswith("- "):
                items.append(f"<li>{inline(lines[i][2:])}</li>")
                i += 1
            out.append("<ul>" + "".join(items) + "</ul>")
            continue
        elif ln.strip():
            out.append(f"<p>{inline(ln)}</p>")
        i += 1
    close_table()

    return (
        f'<!doctype html><html lang="ko"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width,initial-scale=1">'
        f"<title>{_html.escape(title)}</title><style>{MD_HTML_CSS}</style></head>"
        f'<body><div class="doc">' + "\n".join(out) + "</div></body></html>"
    )


# --------------------------------------------------------------------------
def build(app: Any | None = None, log: Any = print) -> dict[str, Any]:
    if app is None:
        api_mod = _M("api_server")
        app = api_mod.app

    spec = extract(app)
    md = to_markdown(spec)
    html_doc = markdown_to_html(md, f"{cfg.API['title']} 명세서")

    p_json = cfg.REPORT_DIR / f"{TS}_openapi.json"
    p_md = cfg.REPORT_DIR / f"{TS}_API명세서.md"
    p_html = cfg.REPORT_DIR / f"{TS}_API명세서.html"

    p_json.write_text(json.dumps(spec, ensure_ascii=False, indent=2), encoding="utf-8")
    p_md.write_text(md, encoding="utf-8")
    p_html.write_text(html_doc, encoding="utf-8")

    n_paths = len(spec.get("paths", {}))
    n_ops = sum(
        1 for m in spec.get("paths", {}).values()
        for k in m if k.lower() in ("get", "post", "put", "delete", "patch")
    )
    log(f"  ▸ OpenAPI {spec.get('openapi')} · 경로 {n_paths}개 · 오퍼레이션 {n_ops}개")
    for p in (p_json, p_md, p_html):
        log(f"    · {p.name} ({p.stat().st_size:,} bytes)")

    return {
        "openapi_version": spec.get("openapi"),
        "path_count": n_paths,
        "operation_count": n_ops,
        "artifacts": {"json": str(p_json), "markdown": str(p_md), "html": str(p_html)},
        "endpoints": sorted(spec.get("paths", {}).keys()),
    }


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=2))
