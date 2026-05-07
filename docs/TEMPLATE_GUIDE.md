# 템플릿 사용 가이드 — 새 도메인 추가하기

이 레포는 “수집 대상이 무엇이든 워커-큐 모델로 PostgreSQL에 적재”
하는 골격을 제공합니다. `template/`은 건드리지 말고, `examples/<your_domain>/`
폴더만 추가하면 됩니다.

아래는 새 도메인을 추가하는 5단계 체크리스트입니다.

---

## STEP 1. 폴더와 PG 스키마

```
examples/
└── your_domain/
    ├── __init__.py
    ├── schema.sql
    ├── discover.py
    ├── parser.py
    ├── run_producer.py
    └── run_worker.py
```

`schema.sql`은 docker-compose의 postgres `docker-entrypoint-initdb.d`로 마운트해서
컨테이너 첫 기동에만 자동 실행됩니다. 이미 운영 중인 DB라면 직접 `psql`로 실행하세요.

```sql
-- examples/your_domain/schema.sql
CREATE TABLE IF NOT EXISTS your_domain_items (
    id           BIGSERIAL PRIMARY KEY,
    external_id  TEXT NOT NULL UNIQUE,    -- dedup 키와 동일하게 두는 게 안전
    ...
    collected_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
```

---

## STEP 2. Producer — “어디서 새 작업을 발견하나”

`BaseProducer`를 상속하고 `discover()`만 구현합니다.

```python
# examples/your_domain/run_producer.py
from typing import Iterable
from template.producer import BaseProducer
from template.http_client import HttpSession


class YourProducer(BaseProducer):
    name = "your_domain_producer"
    dedup_field = "external_id"   # payload에서 dedup 기준 필드명

    def __init__(self, settings):
        super().__init__(settings)
        self.http = HttpSession(
            min_delay=settings.request_min_delay,
            max_delay=settings.request_max_delay,
        )

    def discover(self) -> Iterable[dict]:
        resp = self.http.get("https://example.com/listing.json")
        for item in resp.json()["items"]:
            yield {"external_id": item["id"], "url": item["link"]}


if __name__ == "__main__":
    YourProducer.from_env().run()
```

`BaseProducer`가 자동으로 해주는 것:
- 35±10초마다 `discover()` 호출
- 반환된 각 payload에 대해 `Deduper.mark(payload[dedup_field])` 호출
- 처음 보는 것만 `RedisQueue.enqueue` (이미 본 것은 조용히 스킵)
- SIGTERM에 graceful shutdown

---

## STEP 3. Worker — “한 건을 어떻게 처리하나”

`BaseWorker`를 상속하고 `process(payload)`만 구현합니다.
실제 PG 적재가 일어나는 곳입니다.

```python
# examples/your_domain/run_worker.py
import requests
from template.worker import BaseWorker, TransientError, PermanentError
from template.pg import PgWriter

UPSERT_SQL = """
INSERT INTO your_domain_items (external_id, ..., collected_at)
VALUES (%s, ..., NOW())
ON CONFLICT (external_id) DO UPDATE SET
    ...,
    collected_at = NOW();
"""


class YourWorker(BaseWorker):
    name = "your_domain_worker"

    def on_start(self):
        self.pg = PgWriter()

    def on_stop(self):
        self.pg.close()

    def process(self, payload: dict) -> None:
        try:
            resp = self.http.get(payload["url"])
        except requests.HTTPError as e:
            if e.response is not None and e.response.status_code in (404, 410):
                raise PermanentError("gone") from e
            raise TransientError(f"http {e.response.status_code}") from e

        parsed = parse(resp.text)
        if not parsed.is_valid():
            raise PermanentError("parse failed")

        self.pg.execute(UPSERT_SQL, (payload["external_id"], ...))


if __name__ == "__main__":
    YourWorker.from_env().run()
```

예외 정책:
- `TransientError`: 큐가 backoff 후 재시도
- `PermanentError`: 즉시 DLQ로 이동, 재시도 안 함
- 그 밖의 예외: TransientError처럼 동작

---

## STEP 4. docker-compose 등록

```yaml
  your_producer:
    build: .
    restart: unless-stopped
    command: ["python", "-m", "examples.your_domain.run_producer"]
    env_file: .env
    depends_on: [redis, postgres]

  your_worker:
    build: .
    restart: unless-stopped
    command: ["python", "-m", "examples.your_domain.run_worker"]
    env_file: .env
    deploy:
      replicas: 2
    depends_on: [redis, postgres]
```

`.env`는 도메인마다 큐 이름을 분리하는 게 안전합니다:

```env
QUEUE_NAME=your_domain
DEDUP_KEY=your_domain:seen
```

여러 도메인을 동시에 운영할 거라면 각 도메인별 .env 파일을 만들고
compose에서 `env_file: .env.your_domain` 식으로 매핑하세요.

---

## STEP 5. 검증 체크리스트

- [ ] `docker compose up --build`로 producer/worker 모두 healthy?
- [ ] Producer 로그에 `tick: N candidates, M new` 가 찍히는가?
- [ ] `redis-cli LLEN <queue>`가 0으로 빠르게 수렴하는가? (큐가 쌓이기만 하면 워커 부족)
- [ ] PG에 새 행이 1분 안에 등장하는가?
- [ ] DLQ가 비정상적으로 쌓이지 않는가? `redis-cli LLEN <queue>:dead`
- [ ] Worker 1대를 강제로 죽였다가 살렸을 때 in-flight 복구 로그가 찍히는가?

---

## Tip — 흔히 빠지는 함정

1. **Producer에서 매 tick마다 `requests.get`을 새로 만들지 말 것.**
   `HttpSession`은 한 번만 만들고 인스턴스 변수로 보관하세요. Connection Pool과 keep-alive 효과가 사라집니다.
2. **dedup 키와 PG의 UNIQUE 키를 일치시키세요.**
   둘이 다르면 “Producer는 새 것이라 발행했는데 PG는 충돌”하는 어색한 케이스가 생깁니다.
3. **payload에 큰 페이로드(전체 HTML 등)를 넣지 마세요.**
   큐는 식별자(URL/ID)만 들고, 실제 데이터는 워커가 가져오는 게 원칙입니다.
4. **TTL 짧게 두지 말 것.**
   dedup TTL이 폴링 주기보다 길어야 합니다. 권장: 1~3일.
5. **`process()` 내부에서 trycatch로 모든 걸 삼키지 말 것.**
   throw해야 큐의 retry/DLQ 메커니즘이 동작합니다.
