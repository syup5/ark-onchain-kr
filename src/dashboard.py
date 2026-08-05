"""
화면 구성
  화면 1 index.html        네트워크 개요   — 핵심 KPI · 블록 생성 · 가스 사용률
  화면 2 transactions.html 트랜잭션 분석   — 처리량 · 타입 분포 · 수수료 · 전송량
  화면 3 network.html      주소·수수료 인사이트 — 상위 주소 · Base Fee · 제안자 집중도

설계 원칙 (dataviz 지침 준수)
  · 색상은 검증된 카테고리 팔레트 슬롯 순서대로 고정 배정(순환 금지)
  · 이중 y축 금지 — 척도가 다른 지표는 별도 차트로 분리
  · 계열 2개 이상이면 범례 상시 노출 + 직접 라벨 병기(색상 단독 식별 금지)
  · 명도 대비 3:1 미만 슬롯(aqua/yellow/magenta)은 표 뷰·직접 라벨로 보정
  · 라이트/다크 모드 각각 별도 검증된 스텝 사용
  · 데이터는 API 우선, 실패 시 페이지에 내장된 스냅샷으로 폴백(정적 호스팅 대응)
"""

from __future__ import annotations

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
store_mod = _M("storage")
metrics_mod = _M("metrics")

PLOTLY_CDN = "https://cdn.plot.ly/plotly-2.35.2.min.js"

# 검증된 카테고리 팔레트 (tools/260804_132000_validate_palette.py 로 계산 검증)
#   light adjacent : CVD ΔE 9.1 / normal ΔE 19.6  → PASS
#   dark  adjacent : CVD ΔE 8.4 / normal ΔE 19.3  → PASS
PALETTE_LIGHT = ["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#4a3aa7", "#e34948"]
PALETTE_DARK = ["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9", "#e66767"]

SCREENS = [
    ("index.html", "네트워크 개요", "화면 1"),
    ("transactions.html", "트랜잭션 분석", "화면 2"),
    ("network.html", "주소·수수료 인사이트", "화면 3"),
]

# --------------------------------------------------------------------------
CSS = """
*,*::before,*::after{box-sizing:border-box}
:root{
  color-scheme:light;
  --surface-0:#f6f6f4; --surface-1:#fcfcfb; --surface-2:#efefec;
  --border:#dedcd6; --border-strong:#c6c4bc;
  --text-primary:#0b0b0b; --text-secondary:#52514e; --text-muted:#807e77;
  --accent:#2a78d6;
  --s1:#2a78d6; --s2:#eb6834; --s3:#1baf7a; --s4:#eda100; --s5:#e87ba4;
  --good:#008300; --warn:#eda100; --crit:#e34948;
  --grid:rgba(11,11,11,.07);
  --shadow:0 1px 2px rgba(0,0,0,.05),0 1px 8px rgba(0,0,0,.04);
  --radius:12px;
}
@media (prefers-color-scheme:dark){
  :root:where(:not([data-theme="light"])){
    color-scheme:dark;
    --surface-0:#121211; --surface-1:#1a1a19; --surface-2:#232322;
    --border:#33332f; --border-strong:#4a4a45;
    --text-primary:#ffffff; --text-secondary:#c3c2b7; --text-muted:#94938a;
    --accent:#3987e5;
    --s1:#3987e5; --s2:#d95926; --s3:#199e70; --s4:#c98500; --s5:#d55181;
    --good:#4caf50; --warn:#c98500; --crit:#e66767;
    --grid:rgba(255,255,255,.09);
    --shadow:0 1px 2px rgba(0,0,0,.4),0 1px 8px rgba(0,0,0,.3);
  }
}
:root[data-theme="dark"]{
  color-scheme:dark;
  --surface-0:#121211; --surface-1:#1a1a19; --surface-2:#232322;
  --border:#33332f; --border-strong:#4a4a45;
  --text-primary:#ffffff; --text-secondary:#c3c2b7; --text-muted:#94938a;
  --accent:#3987e5;
  --s1:#3987e5; --s2:#d95926; --s3:#199e70; --s4:#c98500; --s5:#d55181;
  --good:#4caf50; --warn:#c98500; --crit:#e66767;
  --grid:rgba(255,255,255,.09);
  --shadow:0 1px 2px rgba(0,0,0,.4),0 1px 8px rgba(0,0,0,.3);
}
html{-webkit-text-size-adjust:100%}
body{
  margin:0;background:var(--surface-0);color:var(--text-primary);
  font-family:'Pretendard','Apple SD Gothic Neo','Malgun Gothic','Noto Sans KR',
    system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;
  font-size:15px;line-height:1.6;
  font-feature-settings:'tnum' 1;
}
.wrap{max-width:1280px;margin:0 auto;padding:0 20px 64px}

/* 헤더 ------------------------------------------------------------------ */
header.top{
  position:sticky;top:0;z-index:50;background:var(--surface-1);
  border-bottom:1px solid var(--border);
}
.top-inner{max-width:1280px;margin:0 auto;padding:14px 20px;
  display:flex;align-items:center;gap:16px;flex-wrap:wrap}
.brand{display:flex;align-items:center;gap:10px;font-weight:800;font-size:17px;letter-spacing:-.01em}
.brand .dot{width:22px;height:22px;border-radius:6px;background:var(--accent);
  display:grid;place-items:center;color:#fff;font-size:12px;font-weight:900}
.brand small{display:block;font-weight:500;font-size:11.5px;color:var(--text-muted);letter-spacing:0}
nav.screens{display:flex;gap:4px;flex-wrap:wrap;margin-left:auto}
nav.screens a{
  padding:7px 14px;border-radius:8px;text-decoration:none;font-size:13.5px;font-weight:600;
  color:var(--text-secondary);border:1px solid transparent;white-space:nowrap
}
nav.screens a:hover{background:var(--surface-2);color:var(--text-primary)}
nav.screens a[aria-current="page"]{background:var(--accent);color:#fff}
.theme-btn{
  padding:7px 11px;border-radius:8px;border:1px solid var(--border);
  background:var(--surface-2);color:var(--text-secondary);cursor:pointer;font-size:13px;font-family:inherit
}
.theme-btn:hover{border-color:var(--border-strong);color:var(--text-primary)}

/* 페이지 타이틀 --------------------------------------------------------- */
.page-head{padding:26px 0 18px}
.page-head h1{margin:0 0 6px;font-size:26px;font-weight:800;letter-spacing:-.02em}
.page-head p{margin:0;color:var(--text-secondary);font-size:14px}
.meta-row{display:flex;gap:14px;flex-wrap:wrap;margin-top:12px;
  font-size:12.5px;color:var(--text-muted)}
.meta-row span{display:inline-flex;align-items:center;gap:6px}
.pill{display:inline-flex;align-items:center;gap:6px;padding:3px 10px;border-radius:999px;
  background:var(--surface-2);border:1px solid var(--border);font-size:12px;font-weight:600;
  color:var(--text-secondary)}
.pill.live::before{content:'';width:7px;height:7px;border-radius:50%;background:var(--good)}
.pill.snap::before{content:'';width:7px;height:7px;border-radius:50%;background:var(--warn)}

/* KPI 타일 -------------------------------------------------------------- */
/* minmax의 최소 트랙폭이 컨테이너보다 커지면 가로 오버플로가 발생하므로
   min(px,100%) 으로 상한을 걸어 좁은 화면에서도 절대 넘치지 않게 한다. */
.kpis{display:grid;gap:12px;grid-template-columns:repeat(auto-fit,minmax(min(178px,100%),1fr));
  margin-bottom:22px;min-width:0}
.kpi{background:var(--surface-1);border:1px solid var(--border);border-radius:var(--radius);
  padding:15px 16px;box-shadow:var(--shadow)}
.kpi .label{font-size:12.5px;color:var(--text-secondary);font-weight:600;margin-bottom:7px;
  display:flex;align-items:center;gap:6px}
.kpi .swatch{width:9px;height:9px;border-radius:2px;flex:none}
.kpi .value{font-size:25px;font-weight:800;letter-spacing:-.025em;line-height:1.15;
  font-variant-numeric:tabular-nums}
.kpi .unit{font-size:13px;font-weight:600;color:var(--text-muted);margin-left:3px}
.kpi .sub{font-size:12px;color:var(--text-muted);margin-top:5px}

/* 카드/차트 ------------------------------------------------------------- */
.grid{display:grid;gap:16px;min-width:0}
.grid.two{grid-template-columns:repeat(auto-fit,minmax(min(420px,100%),1fr))}
.grid>*{min-width:0}
.card{background:var(--surface-1);border:1px solid var(--border);border-radius:var(--radius);
  padding:18px;box-shadow:var(--shadow);min-width:0}
.card h2{margin:0 0 3px;font-size:16px;font-weight:700;letter-spacing:-.01em}
.card .desc{margin:0 0 14px;font-size:12.5px;color:var(--text-secondary)}
.chart{width:100%;height:330px}
.chart.tall{height:400px}

/* 표 뷰 (명도대비 보정 · 접근성) ---------------------------------------- */
details.tableview{margin-top:12px;border-top:1px solid var(--border);padding-top:10px}
details.tableview summary{cursor:pointer;font-size:12.5px;color:var(--text-secondary);
  font-weight:600;user-select:none;list-style:none;display:flex;align-items:center;gap:6px}
details.tableview summary::before{content:'▸';transition:transform .15s}
details[open].tableview summary::before{transform:rotate(90deg)}
.tbl-scroll{overflow-x:auto;margin-top:10px;-webkit-overflow-scrolling:touch}
table{border-collapse:collapse;width:100%;font-size:12.5px;min-width:340px}
th,td{padding:7px 10px;text-align:right;border-bottom:1px solid var(--border);white-space:nowrap}
th:first-child,td:first-child{text-align:left}
th{color:var(--text-secondary);font-weight:700;background:var(--surface-2);position:sticky;top:0}
td{font-variant-numeric:tabular-nums;color:var(--text-primary)}
td.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11.5px;color:var(--text-secondary)}
.sw{display:inline-block;width:9px;height:9px;border-radius:2px;margin-right:7px;vertical-align:baseline}

/* 주석/푸터 ------------------------------------------------------------- */
.note{margin-top:12px;padding:10px 12px;border-radius:8px;background:var(--surface-2);
  border:1px solid var(--border);font-size:12px;color:var(--text-secondary);line-height:1.55}
footer.foot{margin-top:36px;padding-top:18px;border-top:1px solid var(--border);
  font-size:12px;color:var(--text-muted);display:flex;justify-content:space-between;
  gap:12px;flex-wrap:wrap}
.err{padding:14px;border-radius:8px;background:rgba(227,73,72,.1);
  border:1px solid var(--crit);color:var(--crit);font-size:13px}

/* 반응형 ---------------------------------------------------------------- */
@media (max-width:900px){
  .grid.two{grid-template-columns:1fr}
  .chart{height:290px}
}
@media (max-width:640px){
  body{font-size:14px}
  .wrap{padding:0 14px 48px}
  .top-inner{padding:11px 14px;gap:10px}
  .brand{font-size:15px}
  nav.screens{width:100%;margin-left:0;order:3;overflow-x:auto;padding-bottom:2px}
  nav.screens a{padding:6px 11px;font-size:12.5px}
  .page-head{padding:18px 0 14px}
  .page-head h1{font-size:20px}
  .kpis{grid-template-columns:repeat(auto-fit,minmax(140px,1fr));gap:9px}
  .kpi{padding:12px 13px}
  .kpi .value{font-size:20px}
  .card{padding:14px}
  .chart{height:250px}
  .chart.tall{height:300px}
}
@media (max-width:380px){ .kpis{grid-template-columns:1fr 1fr} }
@media print{ header.top,nav.screens,.theme-btn{display:none} .card{break-inside:avoid} }
"""

# --------------------------------------------------------------------------
JS_COMMON = r"""
/* ── 공통 유틸 ────────────────────────────────────────────────────────── */
const PAL_L = ['#2a78d6','#eb6834','#1baf7a','#eda100','#e87ba4','#008300','#4a3aa7','#e34948'];
const PAL_D = ['#3987e5','#d95926','#199e70','#c98500','#d55181','#008300','#9085e9','#e66767'];

function isDark(){
  const t = document.documentElement.getAttribute('data-theme');
  if (t === 'dark') return true;
  if (t === 'light') return false;
  return window.matchMedia('(prefers-color-scheme: dark)').matches;
}
const PAL = () => isDark() ? PAL_D : PAL_L;
const INK = () => isDark()
  ? {p:'#ffffff', s:'#c3c2b7', m:'#94938a', grid:'rgba(255,255,255,.09)', surf:'#1a1a19'}
  : {p:'#0b0b0b', s:'#52514e', m:'#807e77', grid:'rgba(11,11,11,.07)',  surf:'#fcfcfb'};

const nf  = (v,d=0) => (v===null||v===undefined||Number.isNaN(v)) ? '—'
                     : Number(v).toLocaleString('ko-KR',{minimumFractionDigits:d,maximumFractionDigits:d});
const shortAddr = a => a ? a.slice(0,8)+'…'+a.slice(-6) : '—';
const FONT = "'Pretendard','Apple SD Gothic Neo','Malgun Gothic','Noto Sans KR',system-ui,sans-serif";

/* 공통 레이아웃 — 억제된 그리드/축, 단일 y축 원칙 유지 */
function layout(opts={}){
  const ink = INK();
  return Object.assign({
    font:{family:FONT, size:12, color:ink.s},
    paper_bgcolor:'rgba(0,0,0,0)',
    plot_bgcolor:'rgba(0,0,0,0)',
    margin:{l:58,r:18,t:14,b:44},
    hovermode:'x unified',
    hoverlabel:{bgcolor:ink.surf, bordercolor:ink.grid, font:{family:FONT,size:12,color:ink.p}},
    xaxis:{gridcolor:ink.grid, zeroline:false, linecolor:ink.grid,
           tickfont:{size:11,color:ink.m}, showspikes:true, spikemode:'across',
           spikethickness:1, spikecolor:ink.m, spikedash:'dot'},
    yaxis:{gridcolor:ink.grid, zeroline:false, linecolor:'rgba(0,0,0,0)',
           tickfont:{size:11,color:ink.m}},
    legend:{orientation:'h', y:-0.18, x:0, font:{size:11.5,color:ink.s},
            bgcolor:'rgba(0,0,0,0)'},
    showlegend:false
  }, opts);
}
const CONFIG = {responsive:true, displayModeBar:false, locale:'ko'};

/* 2px 선 + 8px 마커 규격 */
function lineTrace(x,y,name,slot,extra={}){
  return Object.assign({
    x, y, name, type:'scatter', mode:'lines',
    line:{color:PAL()[slot], width:2, shape:'linear'},
    marker:{size:8},
    hovertemplate:'%{y}<extra>'+name+'</extra>'
  }, extra);
}
/* 데이터 끝 4px 라운딩 + 막대 사이 2px 표면 간격 */
function barTrace(x,y,name,slot,extra={}){
  /* 막대 사이 2px 표면색 간격은 막대가 충분히 두꺼울 때만 유효하다.
     계열이 길어지면 막대 폭이 1px 미만이 되어 자기 테두리에 완전히 가려지므로
     (수백 개 블록을 그리는 시계열이 그렇다) 그 구간에서는 테두리를 뺀다. */
  const dense = Array.isArray(x) && x.length > 60;
  return Object.assign({
    x, y, name, type:'bar',
    marker:{color:PAL()[slot],
            line:dense ? {width:0} : {color:INK().surf, width:2},
            cornerradius:dense ? 0 : 4},
    hovertemplate:'%{y}<extra>'+name+'</extra>'
  }, extra);
}

const CHARTS = [];
function draw(id, traces, lay){
  const el = document.getElementById(id);
  if(!el) return;
  CHARTS.push({id, traces, lay});
  Plotly.newPlot(el, traces, lay, CONFIG);
}
/* 테마 전환 시 팔레트/잉크를 다시 계산해 재렌더 (자동 반전 금지) */
function redrawAll(){
  CHARTS.forEach(c => { if(c.rebuild) c.rebuild(); });
  location.reload();
}

/* ISO8601 → KST 표기. 파싱 불가 시 원문을 그대로 돌려준다. */
function fmtKST(iso){
  if(!iso) return null;
  const d = new Date(iso);
  if(isNaN(d.getTime())) return String(iso);
  const p = {};
  for(const {type, value} of new Intl.DateTimeFormat('en-CA', {
        timeZone:'Asia/Seoul', year:'numeric', month:'2-digit', day:'2-digit',
        hour:'2-digit', minute:'2-digit', second:'2-digit', hour12:false
      }).formatToParts(d)) p[type] = value;
  const hh = p.hour === '24' ? '00' : p.hour;
  return p.year+'-'+p.month+'-'+p.day+' '+hh+':'+p.minute+':'+p.second+' KST';
}
/* 헤더 메타(대상 체인·수집 구간·생성 시각)를 실제 응답 값으로 교체.
   빌드 시점 값은 폴백으로 남겨 두고, 데이터가 오면 그때 덮어쓴다. */
function applyMeta(d){
  if(!d) return;
  const set = (id, v) => {
    const el = document.getElementById(id);
    if(el && v) el.textContent = v;
  };
  const c = d.chain || {}, r = d.range || {};
  if(c.name_ko && c.chain_id != null) set('meta-chain', c.name_ko+' (chainId '+c.chain_id+')');
  if(r.from_block != null && r.to_block != null)
    set('meta-range', '#'+Number(r.from_block).toLocaleString()+' ~ #'+Number(r.to_block).toLocaleString());
  set('meta-built', fmtKST(d.generated_at));
}

/* 데이터 로딩: API 우선 → 실패 시 내장 스냅샷 폴백 */
async function loadData(){
  const badge = document.getElementById('src-badge');
  try{
    const r = await fetch(API_BASE + '/metrics/summary', {cache:'no-store'});
    if(!r.ok) throw new Error('HTTP '+r.status);
    const j = await r.json();
    const s = await fetch(API_BASE + '/metrics/series/blocks?limit=500', {cache:'no-store'});
    j.__series = s.ok ? (await s.json()).items : SNAPSHOT.__series;
    if(badge){ badge.className='pill live'; badge.textContent='실시간 API 연결됨'; }
    applyMeta(j);
    return j;
  }catch(e){
    if(badge){ badge.className='pill snap'; badge.textContent='내장 스냅샷 표시 중'; }
    applyMeta(SNAPSHOT);
    return SNAPSHOT;
  }
}

/* 표 렌더 헬퍼 — 명도대비 보정용 표 뷰 */
function renderTable(id, cols, rows){
  const el = document.getElementById(id); if(!el) return;
  el.innerHTML =
    '<thead><tr>'+cols.map(c=>'<th>'+c+'</th>').join('')+'</tr></thead>'+
    '<tbody>'+rows.map(r=>'<tr>'+r.map(c=>'<td'+(String(c).startsWith('0x')?' class="mono"':'')+'>'+c+'</td>').join('')+'</tr>').join('')+'</tbody>';
}

/* 테마 토글 */
function initTheme(){
  const btn = document.getElementById('theme-btn'); if(!btn) return;
  const saved = localStorage.getItem('ark-theme');
  if(saved) document.documentElement.setAttribute('data-theme', saved);
  const sync = () => btn.textContent = isDark() ? '☀ 라이트' : '☾ 다크';
  sync();
  btn.addEventListener('click', () => {
    const next = isDark() ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    localStorage.setItem('ark-theme', next);
    sync(); location.reload();
  });
}
"""


def _nav(current: str) -> str:
    items = "".join(
        f'<a href="{f}"{" aria-current=\"page\"" if f == current else ""}>{n}</a>'
        for f, t, n in [(f, t, f"{n} · {t}") for f, t, n in SCREENS]
    )
    return f'<nav class="screens">{items}</nav>'


def _shell(filename: str, title: str, subtitle: str, body: str, page_js: str,
           snapshot: dict[str, Any], series: list[dict[str, Any]]) -> str:
    snap = dict(snapshot)
    snap["__series"] = series
    payload = json.dumps(snap, ensure_ascii=False, separators=(",", ":"), default=str)
    built = datetime.now().strftime("%Y-%m-%d %H:%M:%S KST")
    rng = snapshot.get("range", {})
    return f"""<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>{title} · 아크포인트 온체인 지표 대시보드</title>
<meta name="description" content="이더리움 메인넷 온체인 데이터 기반 {title} 대시보드 (국문)">
<meta name="robots" content="noindex">
<script src="{PLOTLY_CDN}" charset="utf-8"></script>
<style>{CSS}</style>
</head>
<body>
<header class="top">
  <div class="top-inner">
    <div class="brand"><span class="dot">A</span>
      <span>아크포인트 온체인 지표<small>Ethereum Mainnet · Layer 1 · 국문 대시보드</small></span>
    </div>
    {_nav(filename)}
    <button class="theme-btn" id="theme-btn" type="button">☾ 다크</button>
  </div>
</header>
<div class="wrap">
  <div class="page-head">
    <h1>{title}</h1>
    <p>{subtitle}</p>
    <div class="meta-row">
      <span class="pill" id="src-badge">데이터 불러오는 중…</span>
      
      <span>대상 체인 · <b id="meta-chain">이더리움 메인넷 (chainId 1)</b></span>
      <span>수집 구간 · <b id="meta-range">#{rng.get('from_block', 0):,} ~ #{rng.get('to_block', 0):,}</b></span>
      <span>생성 시각 · <span id="meta-built">{built}</span></span>
    </div>
  </div>
  {body}
  <footer class="foot">
    <span>발주 · 주식회사 아크포인트 (192-87-02536) &nbsp;|&nbsp; 수행 · 프리콕</span>
    <span>창업사업화 과업 산출물 · 국문 대시보드 {[n for f, t, n in SCREENS if f == filename][0]}</span>
  </footer>
</div>
<script>
const API_BASE = {json.dumps(cfg.API["prefix"])};
const SNAPSHOT = {payload};
{JS_COMMON}
{page_js}
initTheme();
</script>
</body>
</html>
"""


# ==========================================================================
# 화면 1 · 네트워크 개요
# ==========================================================================
def _screen_overview(snap: dict[str, Any]) -> tuple[str, str]:
    body = """
  <div class="kpis" id="kpis"></div>

  <div class="grid two">
    <div class="card">
      <h2>블록 생성 간격</h2>
      <p class="desc">연속 블록 간 타임스탬프 차이(초). 이더리움은 12초 슬롯을 목표로 한다.</p>
      <div class="chart" id="c-interval"></div>
      <div class="note" id="n-interval"></div>
    </div>
    <div class="card">
      <h2>가스 사용률</h2>
      <p class="desc">블록별 gas_used ÷ gas_limit. EIP-1559 목표치는 50%이며, 초과 시 Base Fee가 상승한다.</p>
      <div class="chart" id="c-gas"></div>
      <div class="note" id="n-gas"></div>
    </div>
  </div>

  <div class="grid two" style="margin-top:16px">
    <div class="card">
      <h2>블록당 트랜잭션 수</h2>
      <p class="desc">블록에 포함된 트랜잭션 건수 추이.</p>
      <div class="chart" id="c-txpb"></div>
    </div>
    <div class="card">
      <h2>블록 크기</h2>
      <p class="desc">RPC가 보고한 블록 직렬화 크기(바이트).</p>
      <div class="chart" id="c-size"></div>
    </div>
  </div>

  <div class="card" style="margin-top:16px">
    <h2>구간 요약 통계</h2>
    <p class="desc">수집 구간 전체에 대한 블록 지표 분포. 모든 값은 저장된 원본에서 재현 가능하다.</p>
    <div class="tbl-scroll"><table id="t-stats"></table></div>
  </div>
"""
    js = r"""
(async function(){
  const D = await loadData();
  const S = D.__series || [];
  const H = D.headline_ko || {};
  const B = D.block_metrics || {};

  /* KPI 타일 */
  const kpi = [
    ['수집 블록 수',      nf(H['총_블록수']),                 '개',  '증분 수집 · 중복 제거', 0],
    ['수집 트랜잭션 수',  nf(H['총_트랜잭션수']),             '건',  '블록 내 전체 트랜잭션', 1],
    ['평균 블록 생성 간격', nf(H['평균_블록생성간격_초'],2),   '초',  '목표 슬롯 12초', 2],
    ['평균 가스 사용률',  nf(H['평균_가스사용률_퍼센트'],2),   '%',   'EIP-1559 목표 50%', 3],
    ['평균 Base Fee',     nf(H['평균_BaseFee_Gwei'],4),       'Gwei','블록 기준 수수료', 4],
    ['처리량',            nf(H['처리량_TPS'],2),              'TPS', '구간 tx ÷ 경과 초', 0],
    ['총 소각량',         nf(H['총_소각량_ETH'],6),           'ETH', 'base_fee × gas_used', 1],
    ['활성 주소 수',      nf(H['활성_주소수']),               '개',  '고유 발신·수신 합집합', 2],
  ];
  document.getElementById('kpis').innerHTML = kpi.map(([l,v,u,s,slot])=>
    `<div class="kpi"><div class="label"><span class="swatch" style="background:${PAL()[slot]}"></span>${l}</div>`+
    `<div class="value">${v}<span class="unit">${u}</span></div><div class="sub">${s}</div></div>`).join('');

  const bn = S.map(r=>r.block_number);
  const kst = S.map(r=>(r.ts_kst||'').slice(11,19));

  /* 블록 생성 간격 — 단일 계열이므로 범례 없음(제목이 계열명을 대신함).
     값이 12초에 고정되는 것이 정상이므로 면적 채움 없이 선만 그리고,
     축 상단에 여유를 두어 '평탄함' 자체가 읽히도록 한다. */
  const iv=[]; for(let i=1;i<S.length;i++) iv.push(S[i].block_timestamp - S[i-1].block_timestamp);
  const ivMax = iv.length ? Math.max(...iv) : 12;
  draw('c-interval',
    [lineTrace(bn.slice(1), iv, '블록 간격(초)', 0,
      {customdata:kst.slice(1),
       hovertemplate:'블록 #%{x}<br>%{customdata} KST<br><b>%{y}초</b><extra></extra>'})],
    layout({xaxis:{...layout().xaxis,title:{text:'블록 번호',font:{size:11}}},
            yaxis:{...layout().yaxis,title:{text:'초',font:{size:11}},
                   range:[0, Math.max(ivMax*1.45, 14)]}}));
  const ivStat = B.block_interval_sec||{};
  document.getElementById('n-interval').textContent =
    `평균 ${nf(ivStat.mean,2)}초 · 중앙값 ${nf(ivStat.median,1)}초 · 최소 ${nf(ivStat.min,0)}초 · 최대 ${nf(ivStat.max,0)}초 · 표준편차 ${nf(ivStat.stdev,2)}`;

  /* 가스 사용률 */
  draw('c-gas',
    [lineTrace(bn, S.map(r=>+(r.gas_utilization*100).toFixed(3)), '가스 사용률(%)', 2,
      {customdata:S.map(r=>[r.gas_used,r.gas_limit]),
       hovertemplate:'블록 #%{x}<br><b>%{y:.2f}%</b><br>%{customdata[0]:,} / %{customdata[1]:,} gas<extra></extra>'})],
    layout({yaxis:{...layout().yaxis,title:{text:'%',font:{size:11}},range:[0,100]},
            xaxis:{...layout().xaxis,title:{text:'블록 번호',font:{size:11}}},
            shapes:[{type:'line',xref:'paper',x0:0,x1:1,y0:50,y1:50,
                     line:{color:INK().m,width:1,dash:'dash'}}],
            /* 기준선 라벨이 데이터 선과 겹치지 않도록 표면색 배경을 깔고
               플롯 영역 바깥(상단 여백)에 배치한다. */
            annotations:[{xref:'paper',x:1,yref:'paper',y:1.045,
                          xanchor:'right',yanchor:'bottom',
                          text:'--- EIP-1559 목표 50%',showarrow:false,
                          bgcolor:INK().surf,borderpad:2,
                          font:{size:10.5,color:INK().m}}],
            margin:{l:58,r:18,t:26,b:44}}));
  const gu = B.gas_utilization||{};
  document.getElementById('n-gas').textContent =
    `평균 ${nf(B.gas_utilization_pct_mean,2)}% · 중앙값 ${nf((gu.median||0)*100,2)}% · 최대 ${nf((gu.max||0)*100,2)}% · 목표(50%) 초과 블록은 다음 블록 Base Fee를 상승시킨다.`;

  /* 블록당 트랜잭션 */
  draw('c-txpb',
    [barTrace(bn, S.map(r=>r.tx_count), '트랜잭션 수', 1,
      {hovertemplate:'블록 #%{x}<br><b>%{y}건</b><extra></extra>'})],
    layout({yaxis:{...layout().yaxis,title:{text:'건',font:{size:11}},rangemode:'tozero'},
            xaxis:{...layout().xaxis,title:{text:'블록 번호',font:{size:11}}},
            bargap:0.15}));

  /* 블록 크기 */
  draw('c-size',
    [lineTrace(bn, S.map(r=>r.size_bytes), '블록 크기(B)', 3,
      {hovertemplate:'블록 #%{x}<br><b>%{y:,} bytes</b><extra></extra>'})],
    layout({yaxis:{...layout().yaxis,title:{text:'bytes',font:{size:11}},rangemode:'tozero'},
            xaxis:{...layout().xaxis,title:{text:'블록 번호',font:{size:11}}}}));

  /* 요약 통계 표 */
  const rows = [
    ['블록 생성 간격 (초)', B.block_interval_sec],
    ['블록당 트랜잭션 (건)', B.tx_per_block],
    ['가스 사용률 (비율)', B.gas_utilization],
    ['Base Fee (Gwei)', B.base_fee_gwei],
    ['블록 크기 (bytes)', B.block_size_bytes],
    ['블록당 소각량 (ETH)', B.burned_fee_eth_per_block],
  ].filter(([,s])=>s && s.count).map(([n,s])=>
    [n, nf(s.count), nf(s.mean,4), nf(s.median,4), nf(s.p25,4), nf(s.p75,4), nf(s.p95,4), nf(s.min,4), nf(s.max,4), nf(s.stdev,4)]);
  renderTable('t-stats', ['지표','표본수','평균','중앙값','P25','P75','P95','최소','최대','표준편차'], rows);
})();
"""
    return body, js


# ==========================================================================
# 화면 2 · 트랜잭션 분석
# ==========================================================================
def _screen_transactions(snap: dict[str, Any]) -> tuple[str, str]:
    body = """
  <div class="kpis" id="kpis"></div>

  <div class="grid two">
    <div class="card">
      <h2>트랜잭션 타입 분포</h2>
      <p class="desc">EIP-2718 타입 봉투 기준 분류. 각 막대에 건수를 직접 표기하고 아래 표로 수치를 병기한다.</p>
      <div class="chart" id="c-type"></div>
      <details class="tableview"><summary>표로 보기</summary>
        <div class="tbl-scroll"><table id="t-type"></table></div>
      </details>
    </div>
    <div class="card">
      <h2>컨트랙트 상호작용 구성</h2>
      <p class="desc">입력 데이터 유무와 수신 주소 유무로 구분한 트랜잭션 성격.</p>
      <div class="chart" id="c-mix"></div>
      <details class="tableview"><summary>표로 보기</summary>
        <div class="tbl-scroll"><table id="t-mix"></table></div>
      </details>
    </div>
  </div>

  <div class="grid two" style="margin-top:16px">
    <div class="card">
      <h2>가스 가격 분포</h2>
      <p class="desc">트랜잭션이 실제 지불한 gasPrice(Gwei)의 분위수 요약.</p>
      <div class="chart" id="c-gasdist"></div>
      <div class="note" id="n-gasdist"></div>
    </div>
    <div class="card">
      <h2>블록별 전송량</h2>
      <p class="desc">블록에 포함된 트랜잭션 value 합계(ETH). 0 ETH 트랜잭션은 컨트랙트 호출로 집계된다.</p>
      <div class="chart" id="c-value"></div>
    </div>
  </div>

  <div class="card" style="margin-top:16px">
    <h2>수수료·전송량 분포 상세</h2>
    <p class="desc">가스 가격·우선수수료·전송량·입력 데이터 크기의 분위수 통계.</p>
    <div class="tbl-scroll"><table id="t-dist"></table></div>
    <div class="note">value가 0인 트랜잭션은 자산 이전 없이 컨트랙트를 호출한 경우로, 전송량 분포에서 제외하고 별도 집계한다.</div>
  </div>
"""
    js = r"""
(async function(){
  const D = await loadData();
  const T = D.transaction_metrics || {};
  const S = D.__series || [];
  const H = D.headline_ko || {};
  const mix = T.interaction_mix || {};
  const val = T.value_eth || {};

  const kpi = [
    ['총 트랜잭션',      nf(T.total_transactions),        '건',  '수집 구간 전체', 0],
    ['총 전송량',        nf(val.total,4),                 'ETH', 'value 합계', 1],
    ['중앙값 가스가격',  nf((T.gas_price_gwei||{}).median,4), 'Gwei','실지불 gasPrice', 2],
    ['컨트랙트 호출 비중', nf((mix.contract_call_share||0)*100,2), '%', '입력 데이터 보유', 3],
    ['컨트랙트 생성',    nf(mix.contract_creation),       '건',  'to 주소 없음', 4],
    ['0 ETH 트랜잭션',   nf(val.zero_value_count),        '건',  '자산 이전 없음', 0],
  ];
  document.getElementById('kpis').innerHTML = kpi.map(([l,v,u,s,slot])=>
    `<div class="kpi"><div class="label"><span class="swatch" style="background:${PAL()[slot]}"></span>${l}</div>`+
    `<div class="value">${v}<span class="unit">${u}</span></div><div class="sub">${s}</div></div>`).join('');

  /* 타입 분포 — 직접 라벨 필수(명도대비 보정).
     색상은 정렬 순위가 아니라 EIP-2718 '타입 코드'에 고정 배정한다.
     건수 기준 정렬 순서는 실행마다 바뀔 수 있는데, 순위에 색을 매기면
     같은 타입이 매번 다른 색으로 보여 식별이 깨진다. */
  const td = (T.type_distribution||[]);
  const typeColor = t => PAL()[Math.min(Number(t) || 0, 4)];
  draw('c-type',
    [{x: td.map(d=>d.label), y: td.map(d=>d.count), type:'bar',
      marker:{color: td.map(d=>typeColor(d.type)), line:{color:INK().surf,width:2}, cornerradius:4},
      text: td.map(d=>nf(d.count)+'건<br>'+ (d.share*100).toFixed(1)+'%'),
      textposition:'outside', textfont:{size:11, color:INK().s, family:FONT},
      cliponaxis:false,
      hovertemplate:'%{x}<br><b>%{y:,}건</b><extra></extra>'}],
    layout({margin:{l:58,r:18,t:30,b:70},
            yaxis:{...layout().yaxis,title:{text:'건',font:{size:11}},rangemode:'tozero'},
            xaxis:{...layout().xaxis,tickfont:{size:10.5,color:INK().m}},
            hovermode:'closest', bargap:0.3}));
  renderTable('t-type', ['타입','건수','비중'],
    td.map(d=>[`<span class="sw" style="background:${typeColor(d.type)}"></span>${d.label}`,
                   nf(d.count), (d.share*100).toFixed(3)+'%']));

  /* 상호작용 구성 */
  const mixRows = [
    ['컨트랙트 호출', mix.contract_call||0, 0],
    ['단순 전송',     mix.plain_transfer||0, 1],
    ['컨트랙트 생성', mix.contract_creation||0, 2],
  ];
  const mixTot = mixRows.reduce((a,r)=>a+r[1],0)||1;
  draw('c-mix',
    [{y: mixRows.map(r=>r[0]), x: mixRows.map(r=>r[1]), type:'bar', orientation:'h',
      marker:{color: mixRows.map(r=>PAL()[r[2]]), line:{color:INK().surf,width:2}, cornerradius:4},
      text: mixRows.map(r=>nf(r[1])+'건 ('+(r[1]/mixTot*100).toFixed(1)+'%)'),
      textposition:'outside', textfont:{size:11,color:INK().s,family:FONT}, cliponaxis:false,
      hovertemplate:'%{y}<br><b>%{x:,}건</b><extra></extra>'}],
    layout({margin:{l:110,r:100,t:14,b:44}, hovermode:'closest',
            xaxis:{...layout().xaxis,title:{text:'건',font:{size:11}},rangemode:'tozero'},
            yaxis:{...layout().yaxis,automargin:true}, bargap:0.35}));
  renderTable('t-mix', ['구분','건수','비중'],
    mixRows.map(r=>[`<span class="sw" style="background:${PAL()[r[2]]}"></span>${r[0]}`,
                    nf(r[1]), (r[1]/mixTot*100).toFixed(3)+'%']));

  /* 가스 가격 분위수 — 순서형이므로 단일 색상 계열 */
  const g = T.gas_price_gwei||{};
  const qs = [['최소',g.min],['P25',g.p25],['중앙값',g.median],['P75',g.p75],['P95',g.p95],['최대',g.max]];
  draw('c-gasdist',
    [{x: qs.map(q=>q[0]), y: qs.map(q=>q[1]), type:'bar',
      marker:{color:PAL()[0], line:{color:INK().surf,width:2}, cornerradius:4},
      text: qs.map(q=>nf(q[1],4)), textposition:'outside',
      textfont:{size:10.5,color:INK().s,family:FONT}, cliponaxis:false,
      hovertemplate:'%{x}<br><b>%{y:.6f} Gwei</b><extra></extra>'}],
    layout({margin:{l:64,r:18,t:30,b:44}, hovermode:'closest',
            yaxis:{...layout().yaxis,title:{text:'Gwei',font:{size:11}},rangemode:'tozero'},
            bargap:0.35}));
  document.getElementById('n-gasdist').textContent =
    `표본 ${nf(g.count)}건 · 평균 ${nf(g.mean,6)} Gwei · 표준편차 ${nf(g.stdev,6)} · 우선수수료(팁) 중앙값 ${nf((T.priority_fee_gwei||{}).median,6)} Gwei`;

  /* 블록별 전송량 — 시리즈에 없으면 안내 */
  if (S.length && S[0].value_eth !== undefined){
    draw('c-value', [barTrace(S.map(r=>r.block_number), S.map(r=>r.value_eth), '전송량(ETH)', 1,
      {hovertemplate:'블록 #%{x}<br><b>%{y:,.4f} ETH</b><extra></extra>'})],
      layout({yaxis:{...layout().yaxis,title:{text:'ETH',font:{size:11}},rangemode:'tozero'},
              xaxis:{...layout().xaxis,title:{text:'블록 번호',font:{size:11}}}, bargap:0.15}));
  } else {
    draw('c-value', [barTrace(S.map(r=>r.block_number), S.map(r=>r.tx_count), '트랜잭션 수', 1,
      {hovertemplate:'블록 #%{x}<br><b>%{y}건</b><extra></extra>'})],
      layout({yaxis:{...layout().yaxis,title:{text:'건',font:{size:11}},rangemode:'tozero'},
              xaxis:{...layout().xaxis,title:{text:'블록 번호',font:{size:11}}}, bargap:0.15}));
    const c=document.getElementById('c-value');
    if(c && c.parentElement) c.parentElement.querySelector('.desc').textContent =
      '블록별 트랜잭션 건수 추이. (전송량 시계열은 API 라이브 모드에서 제공)';
  }

  /* 분포 상세 표 */
  const dl = [['가스 가격 (Gwei)',T.gas_price_gwei],['우선수수료 (Gwei)',T.priority_fee_gwei],
              ['전송량 (ETH, >0)',val.distribution],['입력 데이터 (bytes)',T.input_size_bytes]]
    .filter(([,s])=>s&&s.count)
    .map(([n,s])=>[n,nf(s.count),nf(s.mean,6),nf(s.median,6),nf(s.p25,6),nf(s.p75,6),nf(s.p95,6),nf(s.max,6),nf(s.stdev,6)]);
  renderTable('t-dist', ['지표','표본수','평균','중앙값','P25','P75','P95','최대','표준편차'], dl);
})();
"""
    return body, js


# ==========================================================================
# 화면 3 · 주소·수수료 인사이트
# ==========================================================================
def _screen_network(snap: dict[str, Any]) -> tuple[str, str]:
    body = """
  <div class="kpis" id="kpis"></div>

  <div class="card">
    <h2>Base Fee 추이</h2>
    <p class="desc">EIP-1559 블록 기준 수수료(Gwei). 직전 블록의 가스 사용률이 목표(50%)를 넘으면 상승, 밑돌면 하락한다.</p>
    <div class="chart" id="c-basefee"></div>
    <div class="note" id="n-basefee"></div>
  </div>

  <div class="grid two" style="margin-top:16px">
    <div class="card">
      <h2>상위 발신 주소</h2>
      <p class="desc">트랜잭션 건수 기준 상위 발신자. 주소는 사용자와 1:1로 대응하지 않는다.</p>
      <div class="chart tall" id="c-senders"></div>
      <details class="tableview"><summary>표로 보기 (전체 주소)</summary>
        <div class="tbl-scroll"><table id="t-senders"></table></div>
      </details>
    </div>
    <div class="card">
      <h2>상위 수신 주소</h2>
      <p class="desc">트랜잭션 건수 기준 상위 수신자. 대부분 컨트랙트(DEX·브리지·토큰)로 관측된다.</p>
      <div class="chart tall" id="c-receivers"></div>
      <details class="tableview"><summary>표로 보기 (전체 주소)</summary>
        <div class="tbl-scroll"><table id="t-receivers"></table></div>
      </details>
    </div>
  </div>

  <div class="card" style="margin-top:16px">
    <h2>블록 제안자 점유율 및 집중도</h2>
    <p class="desc">수집 구간의 블록을 제안한 주소별 점유율. HHI(허핀달-허시만 지수)는 점유율(%)의 제곱합으로 0~10,000 범위이며 값이 클수록 집중도가 높다.</p>
    <div class="chart" id="c-builders"></div>
    <div class="note" id="n-hhi"></div>
    <details class="tableview"><summary>표로 보기</summary>
      <div class="tbl-scroll"><table id="t-builders"></table></div>
    </details>
  </div>

  <div class="card" style="margin-top:16px">
    <h2>지표 해석 주의사항</h2>
    <div class="note" id="n-caveat"></div>
  </div>
"""
    js = r"""
(async function(){
  const D = await loadData();
  const N = D.network_metrics || {};
  const B = D.block_metrics || {};
  const S = D.__series || [];

  const kpi = [
    ['활성 주소',        nf(N.active_addresses),   '개', '발신∪수신 고유 주소', 0],
    ['고유 발신 주소',   nf(N.unique_senders),     '개', 'from 기준', 1],
    ['고유 수신 주소',   nf(N.unique_receivers),   '개', 'to 기준', 2],
    ['주소당 트랜잭션',  nf(N.tx_per_active_address,3), '건', '총 tx ÷ 활성 주소', 3],
    ['블록 제안자 수',   nf(N.producer_count),     '개', '구간 내 고유 제안자', 4],
    ['제안자 HHI',       nf(N.producer_hhi,1),     '',   N.producer_hhi_grade||'', 0],
  ];
  document.getElementById('kpis').innerHTML = kpi.map(([l,v,u,s,slot])=>
    `<div class="kpi"><div class="label"><span class="swatch" style="background:${PAL()[slot]}"></span>${l}</div>`+
    `<div class="value">${v}<span class="unit">${u}</span></div><div class="sub">${s}</div></div>`).join('');

  /* Base Fee */
  const bf = S.filter(r=>r.base_fee_gwei!==null && r.base_fee_gwei!==undefined);
  draw('c-basefee',
    [lineTrace(bf.map(r=>r.block_number), bf.map(r=>r.base_fee_gwei), 'Base Fee(Gwei)', 0,
      {fill:'tozeroy', fillcolor:isDark()?'rgba(57,135,229,.10)':'rgba(42,120,214,.09)',
       customdata: bf.map(r=>[(r.gas_utilization*100).toFixed(2), r.ts_kst?r.ts_kst.slice(11,19):'']),
       hovertemplate:'블록 #%{x}<br>%{customdata[1]} KST<br><b>%{y:.6f} Gwei</b><br>가스 사용률 %{customdata[0]}%<extra></extra>'})],
    layout({yaxis:{...layout().yaxis,title:{text:'Gwei',font:{size:11}},rangemode:'tozero'},
            xaxis:{...layout().xaxis,title:{text:'블록 번호',font:{size:11}}}}));
  const bfs = B.base_fee_gwei||{};
  document.getElementById('n-basefee').textContent =
    `평균 ${nf(bfs.mean,6)} Gwei · 최소 ${nf(bfs.min,6)} · 최대 ${nf(bfs.max,6)} · 구간 총 소각량 ${nf(B.burned_fee_eth_total,9)} ETH`;

  /* 상위 주소 — 수평 막대 + 직접 라벨 */
  function addrChart(cid, tid, rows, slot, kind){
    const r2 = rows.slice().reverse();
    draw(cid, [{y: r2.map(r=>shortAddr(r.address)), x: r2.map(r=>r.tx_count), type:'bar', orientation:'h',
      marker:{color:PAL()[slot], line:{color:INK().surf,width:2}, cornerradius:4},
      text: r2.map(r=>nf(r.tx_count)+'건'), textposition:'outside',
      textfont:{size:10.5,color:INK().s,family:FONT}, cliponaxis:false,
      customdata: r2.map(r=>[r.address, r.value_eth]),
      hovertemplate:'%{customdata[0]}<br><b>%{x:,}건</b><br>%{customdata[1]:,.4f} ETH<extra></extra>'}],
      layout({margin:{l:132,r:76,t:14,b:44}, hovermode:'closest',
              xaxis:{...layout().xaxis,title:{text:'트랜잭션 건수',font:{size:11}},rangemode:'tozero'},
              yaxis:{...layout().yaxis,automargin:true,tickfont:{size:10,color:INK().m,
                     family:'ui-monospace,SFMono-Regular,Menlo,monospace'}}, bargap:0.3}));
    renderTable(tid, ['순위','주소','트랜잭션 건수','전송량(ETH)'],
      rows.map((r,i)=>[String(i+1), r.address, nf(r.tx_count), nf(r.value_eth,6)]));
  }
  addrChart('c-senders','t-senders', N.top_senders||[], 0, 'from');
  addrChart('c-receivers','t-receivers', N.top_receivers||[], 1, 'to');

  /* 제안자 점유율 — 각 막대의 정체성은 x축 주소 라벨이 담당하므로 색상은 정보를
     싣지 않는다. 계열 색을 순환시키면 '색이 무언가를 뜻한다'는 오독을 부르므로
     단일 색상을 사용한다. */
  const bp = N.block_producers||[];
  draw('c-builders',
    [{x: bp.map(b=>shortAddr(b.address)), y: bp.map(b=>+(b.share*100).toFixed(3)), type:'bar',
      marker:{color: PAL()[0], line:{color:INK().surf,width:2}, cornerradius:4},
      text: bp.map(b=>(b.share*100).toFixed(1)+'%<br>'+b.blocks+'블록'), textposition:'outside',
      textfont:{size:10.5,color:INK().s,family:FONT}, cliponaxis:false,
      customdata: bp.map(b=>b.address),
      hovertemplate:'%{customdata}<br><b>%{y:.2f}%</b><extra></extra>'}],
    layout({margin:{l:58,r:18,t:32,b:66}, hovermode:'closest',
            yaxis:{...layout().yaxis,title:{text:'점유율 %',font:{size:11}},rangemode:'tozero'},
            xaxis:{...layout().xaxis,tickfont:{size:9.5,color:INK().m,
                   family:'ui-monospace,SFMono-Regular,Menlo,monospace'}}, bargap:0.3}));
  document.getElementById('n-hhi').textContent =
    `HHI ${nf(N.producer_hhi,1)} (${N.producer_hhi_grade||'—'}) · 고유 제안자 ${nf(N.producer_count)}개 · 1위 점유율 ${nf((N.producer_top1_share||0)*100,2)}%. `+
    `미국 법무부·연방거래위원회 수평결합 심사 기준상 1,500 미만은 비집중, 1,500~2,500은 중간 집중, 2,500 초과는 고집중으로 분류된다.`;
  renderTable('t-builders', ['순위','제안자 주소','블록 수','점유율'],
    bp.map((b,i)=>[String(i+1), b.address, nf(b.blocks), (b.share*100).toFixed(3)+'%']));

  document.getElementById('n-caveat').innerHTML =
    (N.note_ko||'') + '<br><br>' +
    '· 본 지표는 수집 구간(' + nf((D.range||{}).block_span) + '개 블록)에 한정된 관측값이며 장기 추세를 대표하지 않는다.<br>' +
    '· 블록 제안자 주소는 제안자(proposer) 또는 빌더 지급 주소로, 실제 검증자 운영 주체와 1:1로 대응하지 않을 수 있다.<br>' +
    '· 모든 수치는 저장된 원본 블록 데이터에서 재계산 가능하며, 보정·추정치를 포함하지 않는다.';
})();
"""
    return body, js


# ==========================================================================
def build(engine: Any | None = None, log: Any = print) -> dict[str, Any]:
    """3화면 국문 대시보드를 dist/ 에 생성한다."""
    eng = engine or metrics_mod.MetricsEngine()
    snap = eng.store.latest_snapshot() or eng.summary()
    series = eng.block_series(limit=500)

    builders = {
        "index.html": _screen_overview,
        "transactions.html": _screen_transactions,
        "network.html": _screen_network,
    }
    subtitles = {
        "index.html": "이더리움 메인넷 블록 생성·가스·처리량 핵심 지표를 한 화면에서 확인합니다.",
        "transactions.html": "트랜잭션 타입 구성, 수수료 분포, 컨트랙트 상호작용 비중을 분석합니다.",
        "network.html": "활성 주소, 상위 참여 주소, Base Fee 추이와 블록 제안자 집중도를 조망합니다.",
    }

    written: list[dict[str, Any]] = []
    for filename, title, screen_no in SCREENS:
        body, js = builders[filename](snap)
        html = _shell(filename, title, subtitles[filename], body, js, snap, series)
        out = cfg.DIST_DIR / filename
        out.write_text(html, encoding="utf-8")
        written.append({
            "screen": screen_no,
            "title": title,
            "file": filename,
            "path": str(out),
            "bytes": out.stat().st_size,
        })
        log(f"  ▸ {screen_no} · {title:16s} → dist/{filename} ({out.stat().st_size:,} bytes)")

    return {
        "screens": written,
        "dist_dir": str(cfg.DIST_DIR),
        "data_range": snap.get("range", {}),
        "series_points": len(series),
        "palette_light": PALETTE_LIGHT[:5],
        "palette_dark": PALETTE_DARK[:5],
    }


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=2))
