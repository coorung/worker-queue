# 온보딩 가이드 (신입 개발자용)

이 문서는 워커-큐 모델을 처음 보는 사람도 30분 안에 코드를 띄우고
구조를 이해할 수 있도록 만들어졌습니다. 모르는 용어는 그냥 넘어가지
말고 검색하거나 사수에게 질문하세요.

---

## 1. 큰 그림 — 5분 요약

뉴스 사이트에서 새로 올라온 기사를 **1분 이내**로 DB에 적재해야 합니다.
한 프로세스가 “목록 모니터링 → 본문 크롤링 → DB 저장”을 전부 하면 다음
문제가 생깁니다.

- 목록은 30초마다 봐야 하는데, 본문 크롤링이 느려서 모니터링이 밀림
- 한 기사 파싱이 실패하면 다른 기사들도 같이 멈춤
- 트래픽이 몰리면 컨테이너를 늘려야 하는데, 한 덩어리라 못 늘림

그래서 역할을 둘로 나눕니다.

```
 ┌──────────────┐   URL 발행    ┌─────────┐   URL 소비    ┌──────────────┐
 │  Producer    │ ────────────▶ │  Redis  │ ────────────▶ │   Worker(s)  │
 │ (목록 모니터) │               │  Queue  │               │ (본문 크롤링) │ ──▶ PostgreSQL
 └──────────────┘               └─────────┘               └──────────────┘
```

- **Producer**: 30~45초마다 RSS/목록을 보고, 새 URL만 큐에 던집니다.
- **Redis**: 작업 대기열입니다. 동시에 “이미 본 URL”도 여기서 체크합니다.
- **Worker**: 큐에서 URL 한 개를 꺼내 본문을 크롤링하고 PostgreSQL에 저장합니다.
- **PostgreSQL**: 매 수집마다 한 건씩 INSERT/UPSERT 됩니다.

핵심 효과:
- Worker만 컨테이너 수를 늘리면 처리량이 늘어납니다 (`docker compose up -d --scale worker=8`).
- 한 기사 실패가 다른 기사에 영향을 주지 않고, Redis 큐가 자동 재시도해줍니다.

---

## 2. 일단 띄워보기

### 2-1. 사전 준비
- Docker, Docker Compose
- 코드 클론 후 레포 루트로 이동

### 2-2. 환경변수 복사
```bash
cp .env.example .env
```
값은 일단 그대로 두면 됩니다.

### 2-3. 전체 기동
```bash
docker compose up --build
```

처음에 일어나는 일:
1. `redis` 컨테이너가 뜸
2. `postgres` 컨테이너가 뜨면서 `examples/naver_news/schema.sql`을 실행해 `news_articles` 테이블을 만듭니다
3. `producer` 컨테이너가 RSS를 폴링해서 URL을 큐에 넣기 시작합니다
4. `worker` 컨테이너 2개가 큐에서 작업을 빼서 본문을 가져와 DB에 저장합니다

### 2-4. 잘 되는지 확인
```bash
# 큐에 쌓이는 중인지
docker compose exec redis redis-cli LLEN naver_news

# DB에 쌓이고 있는지
docker compose exec postgres psql -U news -d news \
  -c "SELECT count(*), max(collected_at) FROM news_articles;"

# 가장 최근 5건
docker compose exec postgres psql -U news -d news \
  -c "SELECT collected_at, section, title FROM news_articles ORDER BY collected_at DESC LIMIT 5;"
```

### 2-5. Worker 늘려보기
```bash
docker compose up -d --scale worker=4
```
`docker compose logs -f worker` 로 4개 컨테이너가 같은 큐에서 작업을 나눠 가는 걸 볼 수 있습니다.

---

## 3. 폴더 구조

```
worker-queue/
├── template/                   # 다른 도메인에서도 재사용하는 코어
│   ├── config.py               # 환경변수 → Settings 객체
│   ├── queue_client.py         # Redis 큐 (LPUSH / BRPOPLPUSH / 재시도 / DLQ)
│   ├── dedup.py                # "이미 본 URL인지" 체크 (SET NX EX)
│   ├── http_client.py          # Keep-Alive + UA rotation + jitter
│   ├── pg.py                   # psycopg ConnectionPool 래퍼
│   ├── producer.py             # BaseProducer (목록 폴링 루프)
│   └── worker.py               # BaseWorker (큐 소비 루프 + 재시도)
├── examples/
│   └── naver_news/             # 실제 도메인 구현
│       ├── discover.py         # 어디서 새 URL을 찾는가
│       ├── parser.py           # HTML → ParsedArticle
│       ├── run_producer.py     # NaverNewsProducer 실행 진입점
│       ├── run_worker.py       # NaverNewsWorker 실행 진입점
│       └── schema.sql          # PG 테이블 정의
├── docker-compose.yml
├── Dockerfile
├── requirements.txt
└── .env.example
```

> 새 도메인(예: 다른 뉴스사, 트위터, 쇼핑몰 가격)을 추가할 때는 `template/`은 건드리지 말고 `examples/your_domain/`만 만드세요.

---

## 4. 코드 읽는 순서 (가장 효율적)

1. `template/queue_client.py`
   - 큐가 어떻게 “안전하게” 작업을 꺼내고, 실패하면 재시도하는지
2. `template/producer.py`의 `_tick()`
   - 폴링 → 후보 수집 → dedup → enqueue 흐름
3. `template/worker.py`의 `_handle()`
   - 예약 → process → ack 또는 fail 흐름
4. `examples/naver_news/run_worker.py`
   - 실제 작업이 뭘 하는지 (HTTP fetch → parse → UPSERT)
5. `examples/naver_news/parser.py`
   - HTML 파싱은 늘 셀렉터가 깨지므로, 여기를 가장 자주 고치게 됩니다

---

## 5. 자주 쓰는 디버깅 명령

```bash
# 큐 상태
docker compose exec redis redis-cli LLEN naver_news               # 대기
docker compose exec redis redis-cli ZCARD naver_news:delayed     # 재시도 대기
docker compose exec redis redis-cli LLEN naver_news:dead         # 실패 누적 (DLQ)

# DLQ 한 건 확인
docker compose exec redis redis-cli LINDEX naver_news:dead 0

# 큐 통째로 비우기 (개발용. 운영에서 쓰지 말 것)
docker compose exec redis redis-cli DEL naver_news naver_news:delayed naver_news:dead

# Worker 로그만 따라가기
docker compose logs -f worker
```

---

## 6. “왜 이렇게 만들었나” 자주 받는 질문

**Q. 그냥 cron으로 하면 안 되나요?**
A. cron은 동시성 제어가 약합니다. 30초 안에 끝나야 하는데 작업이 1분 걸리면 다음 cron이 또 돌면서 중복 실행/중복 저장이 일어납니다. 큐 모델은 “한 작업은 정확히 한 워커가 처리”를 보장합니다.

**Q. Celery / RQ는 왜 안 썼나요?**
A. 학습용/내부 운영 템플릿이라 의존성을 최소화했습니다. 트래픽이 더 커지면 `template/queue_client.py`만 RQ로 바꿔 끼우면 됩니다 (인터페이스가 동일).

**Q. 왜 매번 DB에 INSERT가 아니라 UPSERT인가요?**
A. 같은 기사가 시간차로 본문이 갱신되거나(오타 수정 등), Producer가 중복 발행하는 코너 케이스에 안전합니다. `url`을 UNIQUE로 잡고 ON CONFLICT 처리합니다.

**Q. 1분 이내 적재는 정말 되나요?**
A. Producer 폴링 35~45초 + 큐 대기 즉시 + Worker 처리 1~3초 ≈ 평균 35~50초. Worker가 부족할 때만 1분을 넘깁니다. 그래서 Worker 스케일아웃이 가장 중요합니다.

---

## 7. 다음에 읽으면 좋은 문서

- [`ARCHITECTURE.md`](./ARCHITECTURE.md): 컴포넌트 간 책임/실패 시나리오
- [`TEMPLATE_GUIDE.md`](./TEMPLATE_GUIDE.md): 새 도메인을 추가하는 단계별 가이드
