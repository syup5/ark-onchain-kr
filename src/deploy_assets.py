"""
발주처 클라우드 계정에서 즉시 기동할 수 있도록 배포 자산 일체를 생성한다.
  · Dockerfile / docker-compose.yml   컨테이너 기동
  · nginx.conf                        리버스 프록시 + gzip + 캐시
  · systemd unit                      비컨테이너 상시 구동
  · cron 예약                          증분 수집 자동화
  · 배포가이드.md                       단계별 배포 절차 (도메인·TLS 포함)

주의: 실제 공개 URL 발급은 발주처 계정의 클라우드 자원·도메인이 필요하므로,
      본 모듈은 그 자원에 그대로 투입 가능한 자산과 절차를 산출한다.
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

PORT = cfg.API["port"]
SRC_REL = _SRC.name

DOCKERFILE = f"""# 과업 A · 온체인 지표 API + 국문 대시보드
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \\
    PYTHONDONTWRITEBYTECODE=1 \\
    TZ=Asia/Seoul

WORKDIR /app

RUN apt-get update \\
 && apt-get install -y --no-install-recommends ca-certificates curl tzdata \\
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN useradd -m -u 10001 arkapp && chown -R arkapp:arkapp /app
USER arkapp

EXPOSE {PORT}

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \\
  CMD curl -fsS http://localhost:{PORT}/health || exit 1

# 기동 시 지표 스냅샷이 없으면 1회 수집 후 서버 기동
CMD ["sh","-c","python {SRC_REL}/*_run_pipeline.py --window 60 || true; \\
     python -c \\"import glob,runpy,sys; sys.argv=['api']; runpy.run_path(glob.glob('{SRC_REL}/*_api_server.py')[0], run_name='__main__')\\""]
"""

COMPOSE = f"""services:
  ark-onchain-api:
    build: .
    image: arkpoint/onchain-metrics:1.0.0
    container_name: ark-onchain-api
    restart: unless-stopped
    ports:
      - "{PORT}:{PORT}"
    environment:
      ARKA_API_HOST: "0.0.0.0"
      ARKA_API_PORT: "{PORT}"
      ARKA_BLOCK_WINDOW: "80"
      ARKA_PUBLIC_URL: "https://onchain.example.co.kr"   # 발주처 도메인으로 교체
      TZ: "Asia/Seoul"
    volumes:
      - ark-onchain-data:/app/data          # 정규화 DB·원본 보관 영속화
    healthcheck:
      test: ["CMD","curl","-fsS","http://localhost:{PORT}/health"]
      interval: 30s
      timeout: 5s
      retries: 3
    deploy:
      resources:
        limits:
          memory: 1G

  # 증분 수집 스케줄러 (10분 주기)
  ark-onchain-collector:
    image: arkpoint/onchain-metrics:1.0.0
    container_name: ark-onchain-collector
    restart: unless-stopped
    depends_on: [ark-onchain-api]
    environment:
      ARKA_BLOCK_WINDOW: "60"
      TZ: "Asia/Seoul"
    volumes:
      - ark-onchain-data:/app/data
    entrypoint: ["sh","-c","while true; do python {SRC_REL}/*_run_pipeline.py --window 60; sleep 600; done"]

volumes:
  ark-onchain-data:
"""

NGINX = f"""# 과업 A · 국문 대시보드 + 지표 API 리버스 프록시
# 배치: /etc/nginx/conf.d/ark-onchain.conf

upstream ark_onchain {{
    server 127.0.0.1:{PORT};
    keepalive 32;
}}

server {{
    listen 80;
    server_name onchain.example.co.kr;          # 발주처 도메인으로 교체
    # certbot 발급 후 아래 블록으로 리다이렉트
    return 301 https://$host$request_uri;
}}

server {{
    listen 443 ssl http2;
    server_name onchain.example.co.kr;

    ssl_certificate     /etc/letsencrypt/live/onchain.example.co.kr/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/onchain.example.co.kr/privkey.pem;
    ssl_protocols       TLSv1.2 TLSv1.3;

    charset utf-8;
    client_max_body_size 2m;

    gzip on;
    gzip_types text/plain text/css application/json application/javascript text/html;
    gzip_min_length 1024;

    add_header X-Content-Type-Options nosniff always;
    add_header X-Frame-Options SAMEORIGIN always;
    add_header Referrer-Policy strict-origin-when-cross-origin always;

    # 지표 API — 짧은 캐시로 원천 부하 완화
    location /api/ {{
        proxy_pass         http://ark_onchain;
        proxy_http_version 1.1;
        proxy_set_header   Host $host;
        proxy_set_header   X-Real-IP $remote_addr;
        proxy_set_header   X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header   X-Forwarded-Proto $scheme;
        proxy_read_timeout 30s;
        proxy_cache_valid  200 15s;
    }}

    # 대시보드 정적 화면
    location / {{
        proxy_pass         http://ark_onchain;
        proxy_http_version 1.1;
        proxy_set_header   Host $host;
        proxy_set_header   X-Forwarded-Proto $scheme;
    }}

    location /health {{
        proxy_pass http://ark_onchain/health;
        access_log off;
    }}
}}
"""

SYSTEMD = f"""[Unit]
Description=ArkPoint On-chain Metrics API (과업 A · 창업사업화)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=arkapp
WorkingDirectory=/opt/ark-onchain
Environment=ARKA_API_HOST=0.0.0.0
Environment=ARKA_API_PORT={PORT}
Environment=TZ=Asia/Seoul
ExecStart=/opt/ark-onchain/.venv/bin/python -c "import glob,runpy,sys; sys.argv=['api']; runpy.run_path(glob.glob('{SRC_REL}/*_api_server.py')[0], run_name='__main__')"
Restart=always
RestartSec=5
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
"""

CRON = f"""# 과업 A · 증분 수집 및 유지보수 점검 스케줄
# 설치:  crontab -u arkapp /opt/ark-onchain/deploy/*_crontab

# 10분마다 증분 수집 + 지표 재산출 + 대시보드 갱신
*/10 * * * * cd /opt/ark-onchain && .venv/bin/python {SRC_REL}/*_run_pipeline.py --window 60 >> /var/log/ark-onchain/pipeline.log 2>&1

# 매일 09:00 유지보수 점검 및 리포트 갱신
0 9 * * * cd /opt/ark-onchain && .venv/bin/python {SRC_REL}/*_monitor.py >> /var/log/ark-onchain/monitor.log 2>&1

# 매주 월요일 03:00 원본 보관 파일 30일 초과분 정리
0 3 * * 1 find /opt/ark-onchain/data/raw -name '*.json' -mtime +30 -delete
"""

GUIDE = f"""# 배포 가이드 — 과업 A · 국문 온체인 지표 서비스

> 과업지시서 III. 기술요건 「배포: 클라우드 호스팅, 공개 접속 가능한 URL」 이행 절차

## 0. 산출 자산

| 파일 | 용도 |
|---|---|
| `Dockerfile` | 애플리케이션 컨테이너 이미지 |
| `docker-compose.yml` | API 서버 + 증분 수집 스케줄러 동시 기동 |
| `nginx.conf` | 리버스 프록시 · TLS · gzip · 짧은 캐시 |
| `ark-onchain.service` | systemd 상시 구동 유닛(비컨테이너 배포 시) |
| `crontab` | 증분 수집·유지보수 점검 예약 |

## 1. 사전 준비 (발주처 수행)

1. 클라우드 인스턴스 준비 — 최소 사양 **vCPU 1 / RAM 1GB / 디스크 20GB** (Ubuntu 22.04 이상 기준)
2. 도메인 확보 후 A 레코드를 인스턴스 공인 IP로 연결 (예: `onchain.example.co.kr`)
3. 보안 그룹에서 `80/tcp`, `443/tcp` 인바운드 허용

## 2. 컨테이너 배포 (권장)

```bash
git clone <이관받은 저장소> /opt/ark-onchain
cd /opt/ark-onchain

# docker-compose.yml 의 ARKA_PUBLIC_URL 을 발주처 도메인으로 수정
docker compose up -d --build

# 기동 확인
curl -fsS http://localhost:{PORT}/health | jq
docker compose logs -f ark-onchain-api
```

컨테이너는 기동 시 1회 수집을 수행한 뒤 API 서버를 띄우며,
`ark-onchain-collector` 가 10분 주기로 증분 수집·지표 재산출·대시보드 갱신을 반복한다.
정규화 DB와 원본 보관 파일은 `ark-onchain-data` 볼륨에 영속화된다.

## 3. 비컨테이너 배포

```bash
sudo useradd -m -d /opt/ark-onchain arkapp
sudo -u arkapp git clone <저장소> /opt/ark-onchain
cd /opt/ark-onchain
sudo -u arkapp python3 -m venv .venv
sudo -u arkapp .venv/bin/pip install -r requirements.txt
sudo -u arkapp .venv/bin/python {SRC_REL}/*_run_pipeline.py

sudo cp deploy/*_ark-onchain.service /etc/systemd/system/ark-onchain.service
sudo systemctl daemon-reload && sudo systemctl enable --now ark-onchain
sudo mkdir -p /var/log/ark-onchain && sudo chown arkapp /var/log/ark-onchain
sudo crontab -u arkapp deploy/*_crontab
```

## 4. 리버스 프록시 · TLS

```bash
sudo apt install -y nginx certbot python3-certbot-nginx
sudo cp deploy/*_nginx.conf /etc/nginx/conf.d/ark-onchain.conf
# server_name 을 발주처 도메인으로 수정
sudo certbot --nginx -d onchain.example.co.kr
sudo nginx -t && sudo systemctl reload nginx
```

## 5. 공개 접속 확인 (검수 항목)

| 확인 대상 | URL |
|---|---|
| 화면 1 · 네트워크 개요 | `https://<도메인>/` |
| 화면 2 · 트랜잭션 분석 | `https://<도메인>/transactions.html` |
| 화면 3 · 주소·수수료 인사이트 | `https://<도메인>/network.html` |
| 지표 API 요약 | `https://<도메인>/api/v1/metrics/summary` |
| API 문서(Swagger UI) | `https://<도메인>/docs` |
| 헬스체크 | `https://<도메인>/health` |

과업지시서 VI. 검수 기준의 「검수 시점에 서비스가 정상 구동」 요건을 충족하려면
위 6개 URL이 모두 200 응답이어야 하며, 모바일 브라우저에서도 3화면이 정상 표시되어야 한다.

## 6. 운영 점검

```bash
# 6종 자동 점검
.venv/bin/python {SRC_REL}/*_monitor.py

# 무결성 API
curl -fsS https://<도메인>/api/v1/ops/integrity | jq
```

점검 결과와 이슈 로그는 `reports/` 하위에 유지보수 리포트로 자동 축적된다.

## 7. 롤백

```bash
docker compose down
docker compose up -d --build   # 직전 정상 커밋으로 체크아웃 후 재기동
```

정규화 DB는 볼륨에 보존되므로 애플리케이션 롤백 시에도 수집 데이터는 유지된다.
"""


def build(log: Any = print) -> dict[str, Any]:
    ts = datetime.now().strftime("%y%m%d_%H%M%S")
    files = {
        "Dockerfile": DOCKERFILE,
        "docker-compose.yml": COMPOSE,
        f"{ts}_nginx.conf": NGINX,
        f"{ts}_ark-onchain.service": SYSTEMD,
        f"{ts}_crontab": CRON,
        f"{ts}_배포가이드.md": GUIDE,
    }
    written = []
    for name, content in files.items():
        p = cfg.DEPLOY_DIR / name
        p.write_text(content, encoding="utf-8")
        written.append({"file": name, "path": str(p), "bytes": p.stat().st_size})
        log(f"  ▸ deploy/{name} ({p.stat().st_size:,} bytes)")
    return {"deploy_dir": str(cfg.DEPLOY_DIR), "files": written,
            "public_urls_expected": [
                "/", "/transactions.html", "/network.html",
                f"{cfg.API['prefix']}/metrics/summary", "/docs", "/health"]}


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=2))
