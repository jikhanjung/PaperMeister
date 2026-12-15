# Wrapper API 명세

PDF 파일을 받아 페이지별 OCR을 수행하고 결과를 반환하는 비동기 Job API.  
내부적으로 vLLM(`datalab-to/chandra-ocr-2`)에 페이지 단위로 요청을 분산하며, 클라이언트는 서버 내부 구조를 알 필요 없다.

**Base URL**: `http://<host>:8080`

---

## 엔드포인트 목록

| Method | Path | 설명 |
|---|---|---|
| `POST` | `/ocr` | PDF 제출, job_id 즉시 반환 |
| `GET` | `/ocr/{job_id}` | Job 상태 및 결과 조회 |
| `GET` | `/ocr` | 전체 Job 목록 조회 (pages 제외) |
| `GET` | `/api/stats` | Job 카운트 통계 |
| `GET` | `/api/services` | 백엔드 헬스 + OCR backend 가용성/권장 동시성 |

---

## POST /ocr

PDF 파일을 제출하고 job_id를 즉시 반환한다. 처리는 백그라운드에서 비동기로 진행된다.

### Request

```
Content-Type: multipart/form-data
```

| 필드 | 타입 | 필수 | 설명 |
|---|---|---|---|
| `file` | binary | ✓ | PDF 파일 (최대 200MB) |
| `client_id` | string | – | 호출자 식별자. 미지정 시 dedup 키는 NULL. 헤더 대신 사용 가능 |

`client_id`는 form 필드 대신 **`X-Client-ID` HTTP 헤더**로도 전달할 수 있다. 둘 다 보낼 경우 form 필드가 우선한다.

### Response `200 OK`

```json
{
  "job_id": "b41c324a-941c-41f6-bae3-efba4f9c44a4",
  "cached": false
}
```

| 필드 | 설명 |
|---|---|
| `job_id` | Job 식별자 (UUID v4) |
| `cached` | `true`면 동일 PDF의 기존 완료 결과를 그대로 반환(신규 OCR 미수행). 아래 **중복 제거** 참조 |

### 중복 제거 (dedup)

같은 `(file_hash, client_id)` 조합으로 이전에 완료(`status='done'`)된 job이 있으면 그 `job_id`를 그대로 돌려준다(GPU 시간 절약). `client_id`가 다르면 같은 PDF여도 **별개 job으로 새로 처리**된다. `client_id` 미지정(NULL)끼리도 서로 dedup된다.

### 예시

```bash
# 익명 (client_id 없이)
curl -X POST http://localhost:8080/ocr \
  -F "file=@paper.pdf"

# form 필드로 client_id 지정
curl -X POST http://localhost:8080/ocr \
  -F "file=@paper.pdf" \
  -F "client_id=papermeister"

# 헤더로 client_id 지정
curl -X POST http://localhost:8080/ocr \
  -H "X-Client-ID: papermeister" \
  -F "file=@paper.pdf"
```

---

## GET /ocr/{job_id}

Job 상태와 전체 결과(pages 포함)를 반환한다.

### Response `200 OK`

```json
{
  "job_id": "b41c324a-941c-41f6-bae3-efba4f9c44a4",
  "filename": "paper.pdf",
  "client_id": "papermeister",
  "status": "done",
  "submitted_at": 1778650895.506,
  "total_pages": 15,
  "done_pages": 15,
  "failed_pages": 0,
  "pages": [
    {
      "page": 0,
      "markdown": "<div data-bbox=\"...\">...</div>",
      "duration_ms": 28413,
      "status": "ok"
    },
    ...
  ]
}
```

### Response `404 Not Found`

```json
{ "detail": "job not found" }
```

### status 값

| 값 | 의미 |
|---|---|
| `queued` | 접수됨, 아직 처리 시작 전 |
| `processing` | 페이지 처리 중 |
| `done` | 전 페이지 성공 완료 |
| `done_with_errors` | 완료했으나 일부 페이지 실패 |
| `failed` | PDF 파싱 실패 등 job 전체 오류 |

### pages 배열

- 인덱스는 0-based 페이지 번호
- 처리 전 페이지는 `null`
- 성공 페이지:

```json
{
  "page": 0,
  "markdown": "...",
  "duration_ms": 28413,
  "status": "ok"
}
```

- 실패 페이지:

```json
{
  "page": 3,
  "error": "HTTP 500 ...",
  "duration_ms": 1200,
  "status": "failed"
}
```

### 예시

```bash
# 상태 확인
curl http://localhost:8080/ocr/b41c324a-941c-41f6-bae3-efba4f9c44a4

# 완료 여부만 확인
curl -s http://localhost:8080/ocr/<job_id> \
  | python3 -c "import sys,json; print(json.load(sys.stdin)['status'])"
```

---

## GET /ocr

전체 Job 목록을 반환한다. `pages` 배열은 포함되지 않는다.

### Query parameters

| 이름 | 타입 | 설명 |
|---|---|---|
| `client_id` | string | 지정 시 해당 client의 job만 반환. 미지정 시 전체 반환(NULL 포함) |

### Response `200 OK`

```json
[
  {
    "job_id": "b41c324a-...",
    "filename": "paper.pdf",
    "client_id": "papermeister",
    "status": "done",
    "submitted_at": 1778650895.506,
    "total_pages": 15,
    "done_pages": 15,
    "failed_pages": 0
  }
]
```

### 예시

```bash
# 전체
curl http://localhost:8080/ocr

# 특정 client
curl 'http://localhost:8080/ocr?client_id=papermeister'
```

---

## GET /api/stats

Job 카운트 + OCR 백엔드 capacity. 클라이언트가 자주 폴링해도 부담 없도록 백엔드 헬스 프로브 결과를 5초간 캐시한다.

### Response `200 OK`

```json
{
  "counts": {
    "total": 143,
    "queued": 0,
    "processing": 2,
    "done": 136,
    "done_with_errors": 2,
    "failed": 3
  },
  "ocr_backends_alive": 1,
  "ocr_backends_total": 2,
  "recommended_concurrency": 6,
  "mode": "llm+ocr",
  "uptime_s": 14,
  "concurrency": 6,
  "vllm_url": "http://nginx:80"
}
```

| 필드 | 설명 |
|---|---|
| `counts` | status별 job 개수 |
| `ocr_backends_alive` | health 200 응답한 OCR 백엔드 수 |
| `ocr_backends_total` | 등록된 OCR 백엔드 수 (`OCR_BACKENDS` env) |
| `recommended_concurrency` | 클라이언트가 채워둘 in-flight 페이지 권장값 = `alive × OCR_PER_BACKEND_CONCURRENCY` (기본 6) |
| `mode` | 운영 모드 라벨 (아래 표) |
| `concurrency` | wrapper 자신의 in-flight semaphore (백엔드 수와 무관, 별도 env로 설정) |

#### `mode` 값

GPU 2장 환경 기준 실제 등장하는 값은 다음과 같다.

| 값 | 의미 | 비고 |
|---|---|---|
| `2ocr` | OCR 백엔드 2개 alive (LLM 없음) | `mode-ocr.sh` |
| `llm+ocr` | OCR 1개 + LLM | `mode-llm.sh` (기본) |
| `1ocr` | OCR 1개만 alive, LLM 없음 | OCR 모드에서 한쪽 다운 등 |
| `llm` | OCR 없음, LLM만 alive | OCR 일시 다운 |
| `down` | OCR 백엔드 없음 (LLM도 없음) | |

### 클라이언트 사용 예 (큐 깊이 자동 조정)

```python
stats = requests.get("http://localhost:8080/api/stats").json()
target_inflight = stats["recommended_concurrency"]   # 모드 따라 6 또는 12
# 큐에 target_inflight 미만 남으면 추가 PDF 제출
```

---

## GET /api/services

`/api/stats`보다 상세한 백엔드별 헬스. 같은 캐시(5초 TTL) 공유.

### Response `200 OK`

```json
{
  "chandra": {"status": "ok", "http_status": 200},
  "llm":     {"status": "ok", "http_status": 200},
  "ocr_backends": {
    "alive": 1,
    "total": 2,
    "per_backend_concurrency": 6,
    "recommended_concurrency": 6,
    "per_backend": {
      "chandra-a": {"status": "ok", "http_status": 200},
      "chandra-b": {"status": "down", "error": "..."}
    }
  },
  "_meta": {
    "chandra_url": "http://nginx:80/health",
    "llm_url":     "http://nginx:80/llm/health",
    "concurrency": 6,
    "mode": "llm+ocr",
    "probe_age_s": 0.3,
    "uptime_s": 32
  }
}
```

`probe_age_s`로 캐시 freshness 확인 가능 (0~5).

---

## 폴링 패턴

```python
import time, requests

# 1. 제출 (client_id 선택)
res = requests.post(
    "http://localhost:8080/ocr",
    files={"file": open("paper.pdf", "rb")},
    data={"client_id": "papermeister"},   # 또는 headers={"X-Client-ID": "..."}
)
job_id = res.json()["job_id"]

# 2. 완료 대기
while True:
    job = requests.get(f"http://localhost:8080/ocr/{job_id}").json()
    print(f"{job['done_pages']}/{job['total_pages']} pages done")
    if job["status"] in ("done", "done_with_errors", "failed"):
        break
    time.sleep(10)

# 3. 결과 사용
for page in job["pages"]:
    if page and page["status"] == "ok":
        print(page["markdown"])
```

---

## OCR 검토 API (wrapper 0.3.24+, PaperMeister P03)

> **사본 주의**: 이 절은 ocrserver 저장소 `docs/WRAPPER_API.md`의 같은 절을 옮긴 것이다(ocrserver `144e9dc`, wrapper 0.3.26 — 12-15 배포). 원본이 기준이며, ocrserver에서 바뀌면 다시 맞춘다. 이 저장소의 다른 절(0.2.x 시절 사본)은 낡았을 수 있다.

OCR 결과에서 **같은 문서 안 다른 곳과 어긋나는 단어**(오인식 후보)를 찾아, PDF 이미지를 보고 판정해 고친다.
판정 규칙은 전부 wrapper(`wrapper/review_rules.py`)에 있고, 호출자는 PDF 와 OCR JSON 을 보내고 결과 JSON 을 받는다.
설계: PaperMeister `devlog/20261215_P03_OCR_Review_Design.md`, ocrserver `devlog/20261215_069_*`.

판정 구성: 후보 찾기(규칙, 비용 없음) → **1차 거르기 Qwen4**(`/llm` 비전, 온도 0, 항목당 ~1.2 s, 동시 1건)
→ **Opus 최종**(호스트 워커의 `claude -p`, 20건씩) → Opus 가 `REREAD` 라 한 것만 쪽 전체로 다시 읽기(5건씩).
1차 거르기가 "OCR 맞음"이라 한 후보는 Opus 로 가지 않는다 — 단 `needs_opus` 는 항상 간다.

### POST /tasks/review

`multipart/form-data`

| 필드 | 필수 | 설명 |
|---|---|---|
| `file` | ✓ | PDF. 서버 PDF 저장소(`/pdfs` 와 같은 곳, sha256 이름)에 보관된다 |
| `ocr_json` | ✓ | 그 PDF 의 OCR JSON — 파일 파트 또는 텍스트 필드. `/ocr` 결과와 같은 모양: `pages[].page`(**0부터**), `pages[].markdown`(Chandra HTML). 다른 키는 그대로 보존된다 |
| `client_id` | – | 호출자 (헤더 `X-Client-ID` 도 됨) |
| `apply` | – | `true`(기본) 고친 OCR JSON 까지 / `false` 판정만 |
| `priority` | – | `high` / `normal`(기본) / `backfill`. 이 순서로 처리한다 |
| `profile` | – | 규칙 묶음. `default`(기본, 일반 문서) / `paleo`(+ 학명 어미 → `needs_opus`). 모르는 값은 400 |

응답 `200`:

```json
{"job_id": "…", "status": "queued", "review_version": "j1/f2/default@1+paleo@1/scoda-20261215"}
```

- `status: "deferred"` + `retry_after`(초): Claude 엔진이 멈춰 있을 때(사용량 한도·로그인). 잡은 **받아서 큐에 둔다** —
  기다릴지 검토 없이 갈지는 호출자가 정한다. 백필 간격은 deferred 사유가 아니다(백필은 원래 천천히 간다).
- 같은 PDF·같은 페이지 텍스트·같은 `review_version` 으로 끝난 잡이 있으면(그리고 그 파일이 남아 있으면) 그 잡을
  `{"job_id", "status": "done", "reused": true}` 로 돌려준다 (편의일 뿐, 비용은 아래 판정 캐시가 줄인다).
- 400: `file` 이 PDF 아님 / `ocr_json` 없음·JSON 아님·`pages` 비었음·`page` 가 0 이상 정수 아님·중복 / 모르는 `priority`·`profile`.
- 업로드 상한: nginx 500 MB, 필드당 `REVIEW_MAX_UPLOAD_MB`(512).

**`review_version`** = `<judge_version>/<filter_version>/<profile id>[/<taxa snapshot>]`
(0.3.25: `j1/f2/default@1` 또는 `j1/f2/default@1+paleo@1/scoda-20261215`; 0.3.24 는 `j1/f1/…`).
- `judge_version`(`j1`): 1차 거르기·Opus 의 모델·온도·프롬프트·받아 적기 정리 규칙. 바뀌면 캐시를 새로 쌓는다.
- `filter_version`(`f1`): 후보 찾기·어형 거르개. 이것만 바뀌면 기존 판정을 그대로 재사용한다.
- profile id: profile 과 그 기반 profile 의 버전 (`paleo` 는 `default` 위에 얹힌다). 나중에 profile 을 세분해도 같은 모양.
  판정 쪽 규칙(`needs_opus`)이 바뀔 때만 올린다 — 캐시 키에 들어간다.
- taxa snapshot (0.3.25, `paleo`): `taxon_dict` 후보가 대조하는 학명 목록의 이름(SCODA 스냅샷). 후보 쪽이라 캐시 키에는
  넣지 않는다 — 스냅샷이 바뀌어도 같은 후보의 판정은 재사용된다.

**판정 캐시(후보 단위)**: 키 = (`pdf_sha256`, `page`, `old`, `cand`, `n`, `judge_version`, profile id) — `n` 은 그 쪽에서
`old` 가 몇 번째로 나오는지(1부터). 판정은 "그 PDF 그 쪽에 인쇄된 단어"에 대한 답이라 OCR JSON 이 달라도(키 순서·공백·
다른 쪽 텍스트) 같은 후보는 다시 판정하지 않는다. `offset` 은 키에 넣지 않는다. 판정 실패(`unjudged`)는 캐시하지 않는다.

### GET /tasks/review/{job_id}

```json
{
  "job_id": "…", "status": "queued|processing|deferred|done|failed|cancelled|expired",
  "error": "", "review_version": "j1/f2/default@1+paleo@1/scoda-20261215",
  "submitted_at": 1797…, "completed_at": 1797…,
  "progress": {"done": 2},
  "review": {
    "review_version": "j1/f2/default@1+paleo@1/scoda-20261215", "profile": "paleo",
    "models": {"screen": "Qwen4-35B-A3B-Q4_K_M", "final": "claude-opus-5-5"},
    "cost_usd": 0.0572,
    "counts": {"candidates": 4, "cached": 0, "applied": 2, "kept": 2, "unreadable": 0, "unjudged": 0, "stale": 0,
               "propagated": 0},
    "items": [
      {"page": 5, "offset": 2021, "n": 1, "bbox": [102, 330, 488, 612],
       "old": "EEFFELLITHUS", "cand": "Eiffellithus", "signal": "consistency",
       "italic": false, "needs_opus": true, "A": "Eiffellithus", "B": "EEFFELLITHUS",
       "screen": "B", "screen_read": "Eiffellithus",
       "final": "B", "final_read": "Eiffellithus", "reread": false,
       "label": "cand", "new": "Eiffellithus", "new_offset": 2021,
       "status": "applied", "cached": false, "same_as": null}
    ],
    "job_id": "…", "completed_at": 1797…
  },
  "ocr": { "…": "apply=true 일 때만: 받은 OCR JSON 그대로에 markdown 만 고치고 최상위 review 키를 더한 것" }
}
```

- `review`·`ocr` 는 `status: "done"` 일 때만 있다. 진행 중에는 `progress`(항목 상태별 수: 검토 한 편 = screen 1 + final
  20건당 1 + reread 5건당 1)만.
- `deferred`: Claude 엔진 정지 중이고 이 잡이 그 때문에 기다리는 중. `retry_after`·`paused_reason` 이 붙는다.
  정지 중에도 Qwen 1차 거르기는 돈다.
- `expired`: 끝났지만 작업 파일이 지워졌다(`REVIEW_TTL_DAYS`, 기본 7일). 다시 제출하면 판정 캐시로 빨리 끝난다.
- `failed`: 1차 거르기가 3번 실패 등 — `error` 에 이유. 일부 Opus 묶음만 실패한 경우는 `done` 이고 그 항목들이 `unjudged`.
- `cost_usd`: Opus(`claude -p` 의 `total_cost_usd`) 몫만, 캐시에서 온 판정은 0. Qwen4 는 로컬이라 0.
- `counts`: 판정한 후보(= `same_as` 가 `null` 인 항목) 기준. `cached` 는 그중 판정 캐시에서 온 수,
  `propagated` 는 아래 `taxon_dict` 퍼뜨리기로 더 고친 자리 수 (0.3.25).

**후보 신호 (`signal`)**

- `consistency` (모든 profile): 문서 안에 한 번만 나오는 7자 이상 단어 ↔ 같은 문서에 3번 이상 나오는 닮은 단어
  (첫 글자 같음, 길이 차 ≤ 2, 유사도 ≥ 0.85), 어형 변화끼리는 제외.
- `taxon_dict` (0.3.25, profile 에 taxa 스냅샷이 있을 때 — 지금 `paleo`): Qwen4 가 쪽마다(텍스트만, 200자 이상인 쪽)
  학명으로 쓰인 단어를 뽑는다. 그중 스냅샷에 없는데 스냅샷 이름과 닮은(유사도 ≥ 0.75, 길이 차 ≤ 3) 속·상위 분류군 이름이
  후보가 되고, `cand` 는 그 스냅샷 이름이다. 빼는 것: 소문자로 시작, `-id`/`-ids`/`-ans` 같은 비공식 꼴, 바로 뒤에
  연도(저자명), 스냅샷 이름의 어형 변화, 이미 `consistency` 후보인 단어. 표(`Table`)·그림 블록 안은 보지 않는다.
  - **문서당 한 번 판정**: 같은 단어는 처음 나온 자리 하나만 후보로 판정한다. `applied` 면 문서의 다른 자리(같은 단어,
    텍스트 블록 안)에도 같은 교정을 넣고, 자리마다 항목을 하나씩 더한다 — `same_as` = 판정한 항목의 `items` 안 위치,
    `bbox` 는 `null`, 판정 필드는 판정한 항목과 같다. 되돌리기는 항목마다 `new_offset` 으로.
  - `needs_opus` 는 이 신호에서는 "스냅샷 이름이 같은 문서에 나옴 또는 유사도 ≥ 0.92" 이다 (학명은 거의 다 이탤릭이라
    `<i>`·학명 어미 규칙은 쓰지 않는다).

**항목 필드**

| 필드 | 뜻 |
|---|---|
| `page` | 0부터 |
| `offset` | `pages[page].markdown` (HTML 포함 원문) 안의 **유니코드 코드포인트** 위치 (Python `str` 인덱스, JS 라면 code point 기준으로 셀 것) |
| `n` | 그 쪽에서 `old` 가 몇 번째로 나오는지 (1부터, 단어 경계 기준) |
| `bbox` | 그 단어가 든 OCR 블록 `data-bbox` (쪽 0–1000 좌표), 없으면 `null` |
| `old` / `cand` | OCR 의 단어 / 같은 문서에 3번 이상 나오는 닮은 단어 |
| `italic` | 원본 HTML 에서 `<i>` 안 |
| `needs_opus` | 1차 거르기 결과와 상관없이 Opus 로 보냄 (3자 이상 전부 대문자, `<i>` 안, `paleo`: 대문자 시작 + 학명 어미) |
| `A` / `B` | 모델에게 보인 보기 순서 (후보마다 고정된 무작위) — 재현용 |
| `screen` / `screen_read` | Qwen4 답 (`A`/`B`/`NEITHER`/`NOT_VISIBLE`) 과 받아 적은 말 |
| `final` / `final_read` | Opus 답 (`A`/`B`/`NEITHER`/`REREAD`; 다시 읽기를 했으면 그 답 `A`/`B`/`NEITHER`/`NOT_VISIBLE`). 1차 거르기에서 끝났으면 `null` |
| `reread` | 쪽 전체 다시 읽기를 했는가 |
| `label` | 최종 판정: `ocr`(OCR 맞음) / `cand`(후보 맞음) / `NEITHER` / `NOT_VISIBLE` / `null`(판정 없음) |
| `new` | 바꿔 넣은(또는 넣을) 말. `applied` 일 때만 |
| `new_offset` | 고친 `markdown` 안의 위치 (`apply=true` 이고 `applied` 일 때) — 되돌리기용 |
| `status` | `applied` / `kept` / `unreadable` / `unjudged` / `stale` |

**판정 → status**

- 받아 적기 정리: 받아 적은 말에서 줄 끝 하이픈+줄바꿈, 모든 공백, 앞뒤 `. , ; : ( ) [ ] " '` 를 지운다. 발음 부호·대소문자·æ œ 는 그대로.
  정리한 말이 `old` 나 `cand` 와 정확히 같으면 A/B 답보다 받아 적은 쪽을 따른다(1차 거르기·Opus·다시 읽기 모두).
- `cand` → `applied`(`new` = `cand`, 대소문자만 다른 교정도 적용). `ocr` → `kept`.
- `NEITHER` → 정리한 받아 적기가 비지 않고 `<`·`&` 가 없고 `old`/`cand` 와 유사도 ≥ 0.6 이면 `applied`(`new` = 그 말),
  아니면 `unreadable`. 받아 적기가 둘 다와 유사도 < 0.6 이면 `NOT_VISIBLE` 로 본다.
- `NOT_VISIBLE` → `unreadable`. Opus 답이 없거나 깨졌으면(묶음 재시도 1회 뒤) → `unjudged`.
- 적용은 `pages[page].markdown` 의 `offset` 자리에 `old` 가 그대로 있을 때만. 아니면 `stale`(바꾸지 않음).
- 1차 거르기만으로 `kept` 가 된 것은 `final: null`. 1차 거르기의 "후보 맞음"은 적용하지 않는다 — 적용은 Opus 판정만.

### 속도·정지

- 처리 순서 `high` → `normal` → `backfill` (도판 kind 는 `normal` 취급). 같은 순위 안에서는 클라이언트 간 공평 분배.
- **백필 간격** `backfill_interval_s`: `priority=backfill` 인 Opus 호출(final·reread 항목 하나 = `claude -p` 한 번)을
  **워커 수와 관계없이 전체에서** N초에 한 번만 시작한다. claim UPDATE 안에서 원자적으로 검사. `high`·`normal` 과
  Qwen 1차 거르기는 간격을 받지 않는다. 바꾸기: `POST /tasks/worker/limit {"backfill_interval_s": N}`.
- 1차 거르기(screen)는 전체에서 한 번에 하나 — `/llm` 슬롯 2개 중 하나는 다른 클라이언트 몫.
  `priority=backfill` 이면 학명 추출·1차 거르기 요청마다 뒤에 `backfill_screen_pause_s`(기본 1초)를 쉬어 남은 슬롯도
  늘 차 있지 않게 한다(0.3.26). 백필 screen 이 도는 동안 들어온 `high`·`normal` 의 screen 은 그것이 끝날 때까지 기다린다.
- Claude 사용량 한도·로그인 오류: 그 항목은 시도로 세지 않고 큐로 돌아가며 **Claude 만** 멈춘다(`claude_paused_reason`;
  도판 작업(codex)은 계속). 해제는 호스트에서 원인을 고친 뒤 `POST /tasks/worker/resume`.
- 하루 상한: 아직 없음(P03 열린 것).
- `/llm` 요청 기록(`llm_requests.client_id`)에 1차 거르기는 `ocrserver-review` 로 남는다.

### 워커 쪽 (운영)

- 같은 호스트 워커(`scripts/figures_worker.py` 0.3.24+)가 처리한다. **`wrapper/review_rules.py` 를 워커 옆
  (`/srv/ocrserver/scripts/`)에 함께 복사**해야 한다 — 요청의 `review_version` 과 워커 규칙이 다르면 항목이 실패한다.
- `claude -p --model opus --output-format json --tools Read --allowedTools Read --strict-mcp-config
  --no-session-persistence --disable-slash-commands --setting-sources ""` — 호스트의 Claude Code 로그인을 쓴다.
  `CLAUDE_BIN`(기본 `~/.local/bin/claude`), `REVIEW_CLAUDE_TIMEOUT`(1800 s).
- 렌더는 워커에서(200 dpi; 크롭은 블록 전체 ≤1,100 px 또는 단어 줄 ±450 px 띠, 여백 12 px, 긴 변 1,568 px).
  wrapper 의 OCR 렌더 잠금과 겹치지 않는다.
- 작업 파일: wrapper `REVIEW_DIR`(`/review` = 호스트 `/mnt/disk1/ocrserver/review`, 워커는 `/srv/ocrserver/review`)
  `/<job_id>/` 에 `input.json`·`screen.json`·`final-*.json`·`reread-*.json`·`review.json`·`output.json`. 라이브 DB 에는
  잡·항목 행과 판정 캐시(`review_verdicts`)만. 크롭·프롬프트는 워커 작업 폴더 `figure_ws/<file_hash>/review/<job_id>/`.
- 학명 추출 답(0.3.26)은 워커 작업 폴더 `figure_ws/<file_hash>/review_taxa/<쪽 텍스트·프롬프트·TAXA_VERSION 해시>.json` 에
  남겨 다시 쓴다 — 같은 문서를 다시 검토하면 텍스트가 바뀐 쪽만 Qwen 에 묻는다. 지우는 TTL 은 없다(쪽당 1 KB 안팎).

### 환경변수 (0.3.24 추가)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `REVIEW_DIR` | `/review` | 잡별 작업 파일 |
| `REVIEW_TTL_DAYS` | `7` | 끝난 잡의 작업 파일 보관 (하루 한 번 정리). 판정 캐시는 지우지 않는다 |
| `REVIEW_BACKFILL_SCREEN_PAUSE` | `1.0` | 백필 1차 거르기의 `/llm` 요청 사이 쉼(초, 0.3.26). `/tasks/worker/limit` 값이 우선 |
| `REVIEW_BACKFILL_INTERVAL` | `60` | `backfill_interval_s` 의 기본값 (`/tasks/worker/limit` 로 바꾼 값이 우선, DB 에 남음) |
| `REVIEW_MAX_UPLOAD_MB` | `512` | multipart 필드 하나의 상한 |

---

## 환경변수 (wrapper 컨테이너)

| 변수 | 기본값 | 설명 |
|---|---|---|
| `VLLM_URL` | `http://nginx:80` | vLLM 엔드포인트 |
| `VLLM_MODEL` | `chandra` | 모델명 |
| `OCR_CONCURRENCY` | `12` | wrapper의 in-flight semaphore. vLLM에 동시 전송할 최대 페이지 수 |
| `OCR_DPI` | `150` | PDF 렌더링 해상도 |
| `OCR_MAX_PAGE_PX` | `2200` | 페이지 longest side 픽셀 상한. 초과 시 비례 축소 (vLLM `max_model_len` 보호) |
| `OCR_BACKENDS` | `chandra-a,chandra-b` | health 프로브 대상 backend 컨테이너명(쉼표 구분) |
| `OCR_BACKEND_PORT` | `8000` | 각 backend의 health 포트 |
| `OCR_PER_BACKEND_CONCURRENCY` | `6` | backend 1개당 권장 동시성. `recommended_concurrency = alive × 이 값` |
| `DB_PATH` | `/data/ocrserver.db` | SQLite 파일 경로 |
| `PDF_DIR` | `/data/pdfs` | 업로드 PDF 보관 디렉토리 |

## 제약 사항

- Job 메타데이터·페이지 결과는 SQLite(`DB_PATH`)에 영속 저장됨. wrapper 컨테이너 재시작 후에도 조회 가능
- 단, 재시작 시 in-flight `processing` job은 자동 재개되지 않음 (DB에는 `processing`으로 남음)
- **인증 없음** — 내부망 전용. 외부 노출 시 별도 인증 레이어 필요. `client_id`는 단순 식별자이며 검증되지 않음
- 502/503 오류 시 자동 재시도 (5s → 15s → 30s → 60s, 최대 4회)
