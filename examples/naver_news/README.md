# 예제: 네이버 뉴스 수집기

이 예제는 워커-큐 템플릿 위에 얹은 **네이버 뉴스 실시간 수집기**입니다.
RSS를 짧은 주기로 폴링하여 새 기사 URL을 큐에 발행하고, 워커들이
본문을 파싱한 뒤 PostgreSQL에 한 건씩 UPSERT합니다.

## 구성

```
examples/naver_news/
├── schema.sql        ─ news_articles 테이블 정의 (Postgres init)
├── discover.py       ─ RSS 피드들에서 새 기사 URL 수집
├── parser.py         ─ 기사 HTML → ParsedArticle 추출
├── run_producer.py   ─ NaverNewsProducer 실행 진입점
└── run_worker.py     ─ NaverNewsWorker 실행 진입점 (PG로 적재)
```

## 빠르게 띄우기

```bash
cp .env.example .env
docker compose up --build
```

워커를 늘리려면:

```bash
docker compose up -d --scale worker=4
```

## 적재 확인

```bash
docker compose exec postgres psql -U news -d news -c \
  "SELECT collected_at, section, publisher, title FROM news_articles ORDER BY collected_at DESC LIMIT 10;"
```

## 흐름 한 줄 요약

```
RSS  ─polling 35±10s─►  Producer  ─enqueue─►  Redis  ─reserve─►  Worker  ─UPSERT─►  PostgreSQL
                          │                                       │
                          └─ Dedup (SET NX EX 3d) ◄────────────────┘
```

## 셀렉터가 깨졌을 때

네이버는 DOM을 자주 바꿉니다. `parser.py` 상단의 `*_SELECTORS` 리스트에
새 셀렉터를 추가하세요. 기존 셀렉터를 지우지 말고 **앞에 추가**해서
구버전과 호환되게 두는 편이 안전합니다.

DLQ에 어떤 URL들이 빠지고 있는지 보려면:

```bash
docker compose exec redis redis-cli LRANGE naver_news:dead 0 5
```

## 주의

- 본 예제는 학습/내부 운영 템플릿입니다. 실제 수집 시 대상 사이트의
  `robots.txt`, 이용약관, 저작권 정책을 반드시 확인하세요.
- RSS 엔드포인트는 변경될 수 있습니다. `discover.py`의 `FEEDS`를 점검하세요.
