# worker-queue

Redis 기반 워커-큐 운영 템플릿.
**Producer (목록 모니터) → Redis Queue → Worker (수집/파싱) → PostgreSQL** 파이프라인을
바로 띄울 수 있는 골격 + 네이버 뉴스 실시간 수집 예제를 포함합니다.

```
 ┌──────────────┐  enqueue   ┌─────────┐  reserve   ┌──────────┐  UPSERT  ┌────────────┐
 │   Producer   │ ─────────▶ │  Redis  │ ─────────▶ │  Worker  │ ───────▶ │ PostgreSQL │
 │  (poll 35s±) │            │  Queue  │            │ (daemon) │          │            │
 └──────────────┘            └─────────┘            └──────────┘          └────────────┘
        │                          ▲                      │
        └──── Dedup (SET NX EX) ───┘──── retry/DLQ ◄───────┘
```

- **목표**: 새 기사 노출 → DB 적재까지 **평균 35~50초, p95 1분 이내**
- **확장**: Worker만 컨테이너 수를 늘리면 처리량 증가 (`--scale worker=N`)
- **신뢰성**: at-least-once + 재시도 + DLQ + 크래시 시 in-flight 자동 복구
- **적재**: 매 수집 한 건마다 `INSERT ... ON CONFLICT (url) DO UPDATE` (UPSERT)

## 빠른 시작

```bash
cp .env.example .env
docker compose up --build
```

확인:

```bash
docker compose exec postgres psql -U news -d news -c \
  "SELECT count(*), max(collected_at) FROM news_articles;"
```

워커 늘리기:

```bash
docker compose up -d --scale worker=4
```

## 폴더 구조

```
worker-queue/
├── template/                # 도메인 무관한 코어 (큐/dedup/HTTP/PG/베이스 클래스)
├── examples/
│   └── naver_news/          # 네이버 뉴스 예제 (PG로 적재)
├── docs/
│   ├── ONBOARDING.md        # 신입용 30분 온보딩
│   ├── ARCHITECTURE.md      # 컴포넌트 책임 / 실패 복구 시나리오
│   └── TEMPLATE_GUIDE.md    # 새 도메인 추가 5단계 가이드
├── docker-compose.yml       # redis + postgres + producer + worker
├── Dockerfile
├── requirements.txt
└── .env.example
```

## 어디부터 읽어야 하나요?

- 처음이라면 → [`docs/ONBOARDING.md`](./docs/ONBOARDING.md)
- 새 도메인을 추가하려면 → [`docs/TEMPLATE_GUIDE.md`](./docs/TEMPLATE_GUIDE.md)
- 운영 시 실패 시나리오/한계는 → [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md)
- 네이버 예제 자체는 → [`examples/naver_news/README.md`](./examples/naver_news/README.md)

## 핵심 동작 요약

| 측면        | 어떻게                                                                                                    |
| ----------- | --------------------------------------------------------------------------------------------------------- |
| 큐          | Redis LIST + `BRPOPLPUSH`로 atomic reserve, 워커별 `processing` 리스트로 in-flight 추적                   |
| 재시도      | `jobs:delayed` ZSET에 `run_at` 스코어로 보관, Worker가 매 루프 promote                                    |
| DLQ         | `MAX_RETRIES` 도달 또는 `PermanentError` 시 `jobs:dead` 리스트로 이동                                     |
| Dedup       | URL의 SHA1을 키로 `SET NX EX <ttl>`. Producer 단에서 1차 차단                                             |
| 정중함      | UA 로테이션, 0.5~1.5s 지터, urllib3 Retry(429/5xx), Connection: keep-alive                                |
| 적재        | psycopg ConnectionPool로 워커 수명 동안 재사용, `ON CONFLICT (url) DO UPDATE`로 멱등                       |
| 확장        | Worker는 stateless → `docker compose up -d --scale worker=N` 만으로 수평 확장                              |

## 주의

학습/내부 운영용 템플릿입니다. 실제 외부 사이트를 크롤링할 때는
대상의 `robots.txt`, 이용약관, 저작권 정책을 반드시 확인하세요.
