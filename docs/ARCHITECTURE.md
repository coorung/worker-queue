# 아키텍처

## 컴포넌트 책임

| 컴포넌트     | 역할                                                                  | 상태 |
| ------------ | --------------------------------------------------------------------- | ---- |
| Producer     | 목록/RSS를 짧은 주기로 폴링하고 새 URL만 큐에 발행                    | stateless (멈춰도 누락만 잠깐) |
| Redis (Queue)| 작업 대기열, 지연 재시도, DLQ, dedup 마커 저장                         | stateful (RDB/AOF로 영속화)    |
| Worker       | 큐에서 한 건 꺼내 본문 fetch → parse → PostgreSQL UPSERT              | stateless (수평 확장 가능)     |
| PostgreSQL   | 최종 적재. UNIQUE(url) + ON CONFLICT 로 중복 안전                     | source of truth                |

## 데이터 흐름

```
[RSS / 목록]
     │  (Producer.discover)
     ▼
[Producer]
     │  Deduper.mark(url)  ── Redis SET NX EX
     │  if not seen → RedisQueue.enqueue
     ▼
[Redis]
  jobs                LIST  (대기)
  jobs:processing:<wid> LIST  (in-flight, 워커별)
  jobs:delayed        ZSET  (재시도 예약, score=run_at)
  jobs:dead           LIST  (DLQ)
  <namespace>:<sha1>  STR   (dedup 마커, TTL 3일)
     │
     │  BRPOPLPUSH jobs → jobs:processing:<wid>
     ▼
[Worker]
     │  HttpSession.get(url)        # Keep-Alive + UA rotate + jitter
     │  parse_article(html)
     │  PgWriter.execute(UPSERT)
     │  ack: LREM jobs:processing:<wid>
     ▼
[PostgreSQL]
  news_articles (UNIQUE url)
```

## 1분 이내 적재가 어떻게 가능한가

| 단계              | 일반적인 소요 |
| ----------------- | ------------- |
| Producer 폴링 주기 | 35 ~ 45 s    |
| Redis enqueue     | < 1 ms        |
| Worker 예약 대기   | 즉시 (BRPOPLPUSH) |
| 본문 fetch        | 0.5 ~ 2 s     |
| 파싱 + UPSERT     | < 100 ms      |

→ 새 기사가 RSS에 노출된 시점부터 DB 반영까지 평균 **35 ~ 50 s**, 95p에서 1분 이내.
Worker가 큐 적체에 밀릴 때만 한도를 넘어가므로 Worker 스케일이 곧 latency 관리.

## 신뢰성 설계

### at-least-once 보장
- `BRPOPLPUSH`로 큐에서 in-flight 리스트로 **원자적으로** 옮긴 뒤 처리.
- 처리 도중 워커가 죽어도 작업은 in-flight 리스트에 남아 있음.
- 다음 기동 시 `recover_orphans()`가 자기 in-flight 리스트의 잔여물을 메인 큐로 되돌림.

### 재시도와 DLQ
- 일시적 오류(타임아웃, 5xx, 네트워크)는 `TransientError` (혹은 일반 Exception)로 처리되어 backoff 후 재시도.
- 영구적 오류(404/410, 파싱 불가)는 `PermanentError`로 즉시 DLQ로 이동.
- 재시도는 `jobs:delayed` ZSET에 `run_at` 스코어로 저장되며, Worker가 매 루프 promote.

### 멱등성
- DB 단에서 `UNIQUE(url)` + `ON CONFLICT (url) DO UPDATE`.
- Producer 1차 dedup이 실패해도, Worker 2차 처리에서도 안전하게 흡수.

### 정중함(politeness)
- `HttpSession`이 요청마다 0.5 ~ 1.5s 지터 + UA 로테이션 + Connection: keep-alive.
- urllib3 `Retry`로 429/5xx를 짧게 재시도, 그래도 실패하면 큐 단 재시도로 넘김.

## 실패 시나리오 → 복구

| 상황                                  | 결과                                        |
| ------------------------------------- | ------------------------------------------- |
| Worker 1대 OOM 죽음                   | in-flight 작업은 재기동 시 자동 복구          |
| Producer 컨테이너 다운                | 큐 적체 시작. Worker는 평소대로 소비 지속    |
| Redis 재시작 (AOF on)                 | 큐/dedup 모두 영속화되어 손실 거의 없음      |
| Postgres 일시 다운                    | Worker가 TransientError로 재시도, 큐가 흡수 |
| 네이버가 셀렉터를 바꿈                | parse_article에서 빈 결과 → PermanentError → DLQ. DLQ에서 패턴 보고 셀렉터 수정 |
| 트래픽 폭증                           | `--scale worker=N` 으로 즉시 처리량 확장     |

## 한계 / 이후 개선 후보

- **목록 누락 회피**: RSS가 늦게 올라오는 매체 대비, 카테고리별 HTML 목록도 병행 폴링.
- **본문이 매우 큰 경우**: `content`를 PG에 직접 넣지 말고 S3 등으로 빼고 PG에는 키만.
- **억(1e8)건 이상의 dedup**: SET 키 폭증 → RedisBloom 또는 PG의 `news_articles.url` 자체를 dedup으로 사용.
- **관측성**: 현재는 stdout 로그만. Prometheus exporter / OpenTelemetry trace 추가 권장.
