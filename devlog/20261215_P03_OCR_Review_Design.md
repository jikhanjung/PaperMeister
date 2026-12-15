# P03 — OCR 검토(review) 설계: wrapper의 `/review` + 서버·데스크톱 연결

[P02](./20261215_P02_OCR_Review_Stage.md)의 두 파일럿을 바탕으로 한 설계다. 아직 구현 전.

처음 판(커밋 `2fc9197`)은 서버에 별도 REVIEW 단계를 두고 assistant 컨테이너가 Claude를 부르는 구성이었다. 사용자 제안(12-15, "리뷰를 OCR 쪽에 넣는 게 나을 수도")으로 **검토를 OCR 쪽(ocrserver의 wrapper)에 두는 구성**으로 고쳐 썼다. 이어 공용 모듈을 두지 않기로 했다(사용자: "서로 다른 프로젝트고 항상 같이 있다고 볼 수도 없어") — **두 프로젝트가 나누는 것은 API 계약 하나**다.

## 정한 것 (사용자, 12-15)

- 판정 구성: **규칙(어형 거르개) → Haiku 거르기 → Opus 최종 판정 → Opus가 미심쩍으면 쪽 전체로 다시 읽기.**
- **학명으로 보이는 단어와 대문자 단어는 Haiku가 "OCR 맞음"이라 해도 Opus로 보낸다.**
  - 2차 파일럿에 대 보면: Opus가 보는 몫 38% → **~49%**, Haiku가 놓친 실제 오류 5건 중 3건(`Cyrtiniinae`, `ILLAENICAIE`, `CRICKMAX`)을 되찾아 **재현율 ~92% → ~97%**. 남는 놓침은 보통 단어(`archaeabacteria`, `lamellosse`)다.
- **검토는 OCR 쪽에 둔다** — wrapper가 `POST /review`를 제공하고, 서버와 데스크톱이 그것을 부른다.
- **판정 규칙은 wrapper가 전부 가진다.** 이 저장소(서버·데스크톱)는 API를 부르고, 돌려받은 JSON을 검사해 저장하고, 되돌릴 수 있게 백업만 한다. 공유하는 것은 `docs/WRAPPER_API.md`의 `/review` 절(계약)과 `review_version`뿐이다.

## 왜 OCR 쪽인가

- **한 벌의 구현을 서버와 데스크톱이 같이 쓴다.** 둘 다 wrapper로 OCR을 받는다(`papermeister/ocr.py`의 `wrapper` 백엔드). 서버 교정을 데스크톱으로 받는 길(서버→데스크톱은 지금 없음)이 필요 없다.
- 하류(Info·References·Figures)가 처음부터 검토된 본문을 받는다. 서버에 새 단계·하류 순서 변경을 거의 안 해도 된다.
- 검토는 **OCR과 별개의 작업**이다(OCR JSON + PDF → 고친 JSON). 그래서:
  - Claude가 느리거나 멈춰도 OCR은 막히지 않는다.
  - 이미 OCR이 끝난 문서(서버 12,576편, 데스크톱 라이브러리)도 같은 엔드포인트로 백필한다.
  - OCR을 어디서 했든(RunPod serverless로 만든 옛 JSON 포함) 검토할 수 있다.

## wrapper `/review` API (ocrserver 쪽 구현)

기존 `/ocr`와 같은 비동기 Job 방식이다([`docs/WRAPPER_API.md`](../docs/WRAPPER_API.md)).

### `POST /review`

`multipart/form-data`

| 필드 | 필수 | 설명 |
|---|---|---|
| `file` | ✓ | PDF |
| `ocr_json` | ✓ | 그 PDF의 OCR JSON(`/ocr` 결과와 같은 모양: `pages[].page`(0부터), `pages[].markdown`) |
| `client_id` | – | 호출자(헤더 `X-Client-ID`도 됨). 한도·우선순위 계산에 쓴다 |
| `apply` | – | `true`(기본) 고친 JSON까지 돌려줌 / `false` 판정만(미리보기) |
| `priority` | – | `high`(사람이 올린 문서) / `normal` / `backfill` |

- 응답 `200`: `{"job_id": "…", "status": "queued"}`.
- **판정 캐시(후보 단위)** — 사용자와 ocrserver가 정함(12-15):
  - 키 = (`pdf_sha256`, `page`(0부터), `old`, `cand`, `n`, `judge_version`). `n`은 그 쪽에서 `old`가 몇 번째로 나오는지다. `offset`은 앞쪽 공백·HTML에 따라 바뀌므로 키에 넣지 않는다.
  - 판정이 답하는 것은 "그 PDF 그 쪽에 인쇄된 단어"라 OCR JSON과 무관하다. JSON이 달라도(키 순서·공백만 달라도 sha256은 바뀐다) 후보 찾기(로컬, 비용 없음)만 다시 돌고 판정은 캐시에서 나온다. 재-OCR로 `old`가 달라지면 새로 판정한다 — 맞는 동작이다.
  - **버전을 둘로 나눈다**: `judge_version`(프롬프트·모델)과 후보 거르개 버전. 거르개만 바꿀 때는 기존 판정을 재사용한다. 응답의 `review_version`은 둘을 함께 적는다.
  - 문서 단위 멱등(같은 PDF·같은 OCR JSON이면 끝난 결과를 바로 돌려줌)은 편의로만 남긴다.
- 한도 초과 시에도 받되 `status: "deferred"`, `retry_after`(초)를 준다 — 호출자가 기다릴지 검토 없이 갈지 정한다.

### `GET /review/{job_id}`

```json
{
  "job_id": "…", "status": "queued|processing|done|deferred|failed",
  "error": "",
  "review": {
    "review_version": "2026-12-15.1",
    "models": {"screen": "claude-haiku-…", "final": "claude-opus-…"},
    "cost_usd": 0.27,
    "counts": {"candidates": 25, "applied": 8, "kept": 15, "unreadable": 1, "unjudged": 1},
    "items": [
      {"page": 12, "offset": 4810, "bbox": [102, 330, 488, 612],
       "old": "Liostrocus", "cand": "Liostracus", "signal": "consistency",
       "italic": true, "needs_opus": true,
       "screen": "B", "screen_read": "Liostracus",
       "final": "B", "final_read": "Liostracus", "reread": false,
       "new": "Liostracus", "new_offset": 4810, "status": "applied"}
    ]
  },
  "ocr": { "...": "apply=true일 때: 고친 OCR JSON 전체(같은 모양, 최상위에 review 키 포함)" }
}
```

- `status`(항목): `applied` / `kept`(OCR 유지) / `unreadable` / `unjudged`(판정 실패) / `stale`(적용 시 그 자리에 `old`가 없음).
- **`offset`·`new_offset`의 기준**: `pages[].markdown`(HTML div 포함) 안의 유니코드 코드포인트 위치.

### wrapper 안의 흐름

1. 후보 찾기 — 아래 "판정 규칙"의 신호와 거르개.
2. 자르기 — 블록 bbox로 crop(≤1,100px면 블록 전체, 아니면 ±450px 띠, 긴 변 1,568px). 다시 읽기는 쪽 전체. 200 dpi.
3. Haiku 거르기(20건씩) → Opus 최종(Haiku가 "OCR 맞음"이 아닌 것 + `needs_opus`, 20건씩) → REREAD만 Opus 쪽 전체(5건씩). `claude -p --model … --allowedTools Read --output-format json`.
4. `apply=true`면 아래 적용 규칙으로 고친 JSON을 만든다. 항목마다 고친 뒤 위치 `new_offset`도 준다(되돌리기용).
- **Claude 로그인**: ocrserver에 Claude Code CLI + `CLAUDE_CODE_OAUTH_TOKEN`(연구실 계정에서 `claude setup-token`). 서버 위키·조수 채팅과 같은 계정 사용량을 나눠 쓴다.
- **한도**: 하루 비용 합(`claude -p`의 `total_cost_usd`) 상한. `priority=high` → `normal` → `backfill` 순. 속도 제한·로그인 오류는 실패로 치지 않고 기다린다. 판정 JSON이 깨지면 그 묶음 재시도 1회, 그래도 안 되면 항목을 `unjudged`로 두고 작업은 끝낸다.

## 판정 규칙 (wrapper가 구현 — P02 파일럿에서 정한 것)

wrapper 저장소가 가진다. 아래는 이 저장소의 파일럿(`~/pm-ocr-fix/review_pilot/`의 `cand2.py`, `judge2.py`)에서 검증한 규칙을 옮긴 명세다. 코드를 나누지 않으므로 바꾸면 wrapper 쪽에서 `review_version`을 올리고 이 절도 고친다.

- **후보(문서 안 일관성)**: 7자 이상 알파벳 단어 중 한 번만 나오는 것 ↔ 같은 문서에서 3번 이상 나오는 닮은 단어(첫 글자 같음, 길이 차 ≤2, 유사도 ≥0.85).
- **어형 거르개**: 접미사(`s es ed d ly al e n en er ing ion ions ic ical ae a um i us ally ness ment ments ity ies y ers ings ated ate ation`), -ise/-ize, -isation/-ization, -our/-or, ae/æ/e, 대소문자만 다른 것은 후보에서 뺀다(2차: 47% 제거, 실제 오류 손실 ~1%).
- **Opus로 반드시 보낼 것**(`needs_opus`): 3자 이상 전부 대문자, OCR HTML에서 `<i>` 안(Chandra2는 기울임을 `<i>`로 남긴다), 또는 대문자로 시작하고 학명 어미(`-idae -inae -oidea -acea -ida -ina -ella -ites -aspis -ops -urus …`).
- **프롬프트**: 문맥에서 단어를 `⟦ ⟧`로 표시, 보기 A/B 순서 무작위, 글자 그대로(대소문자·발음 부호·æ œ). Haiku: A/B/NEITHER/NOT_VISIBLE + 받아 적기. Opus: A/B/NEITHER/REREAD("틀린 교정이 없는 것보다 나쁘다"). 다시 읽기: 쪽 전체, A/B/NEITHER/NOT_VISIBLE.
- **적용(Opus 판정만)**: 후보 맞음 → `cand`; NEITHER → `final_read`(단 `old`/`cand`와 유사도 ≥0.6, 빈 값·`<`·`&` 거부, 아니면 `unreadable`); OCR 맞음 → `kept`. 대소문자만 다른 교정도 적용. 그 자리에 `old`가 있을 때만 바꾸고 아니면 `stale`.
- **받아 적기 정리**(모든 판정 — 1차 거르기·Opus·다시 읽기, 12-15 사용자): 받아 적은 말에서 줄 끝 하이픈과 줄바꿈(`-\n`), 안의 공백, 앞뒤 문장부호(`. , ; : ( ) [ ] " '`)를 없앤 뒤 비교한다. 정리한 말이 `old`나 `cand`와 정확히 같으면 A/B 답보다 **받아 적은 쪽을 따른다**(답과 받아 적기가 어긋날 때). 발음 부호·대소문자·æ œ는 건드리지 않는다.
  - 근거(Qwen4 온도 0, 2차 파일럿 200건): Qwen4는 `encruster.`, `животные,`, `molé cules`, `isor-\nthids`처럼 형식까지 받아 적고, `verschiedener`는 받아 적기와 반대 보기를 골랐다. 정리하면 거르기만의 헛걸음이 24 → 19건으로 줄고, Opus로 넘기는 몫은 `<i>` 규칙까지 넣어 53.5% → **50.5%**다(재측정, 아래 표). 재현율은 97%(62/64, `needs_opus` 포함)로 Haiku(97%, 몫 50%)와 같다. 줄어든 1건(`archaeabacteria,`)은 Qwen4가 실제로 잘못 읽은 것이 쉼표 덕에 우연히 넘어가던 것이다.
- **받아 적기 검사**: 받아 적은 말이 `old`·`cand` 어느 쪽과도 유사도 <0.6이면 다른 곳을 읽은 것으로 보고 안 보임 처리.

## 이 저장소가 하는 일 (규칙 없음)

서버와 데스크톱은 판정 규칙을 모른다. 하는 일은 넷이다.

1. **부르기**: `/review` 제출·확인(OCR과 같은 제출/수거).
2. **검사**: 돌려받은 `ocr`가 보낸 것과 쪽 수·`page` 번호가 같고, 바뀐 곳이 `review.items`의 `applied` 수와 맞는지(쪽마다 원문과 비교해 바뀐 단어 수 ≤ 그 쪽 `applied` 수 + 여유) 본다. 어긋나면 받지 않고 검토 없이 진행한다 — 계약이 어긋나도 본문이 망가지지 않게.
3. **저장**: 옛 JSON을 `.pre-review-<ts>`로 백업하고 고친 JSON을 쓴다. 판정 기록은 JSON 최상위 `review`가 원본이다.
4. **되돌리기**: 백업 JSON으로 되돌린다(1순위). 백업이 없으면 `review.items`의 `new_offset`·`new`·`old`로 바꿔 쓴다.
- 계약 쪽은 **모르는 필드를 무시**하고, 필요한 필드(`ocr.pages`, `review.review_version`, `review.items[].{page,old,new,status}`)가 없으면 검토 없이 진행한다.

## 서버

### OCR 단계에 이어 붙이기

- `ocr_stage.check()`가 OCR 결과를 받으면:
  1. OCR JSON을 쓴다(잃지 않게). passage는 아직 만들지 않는다.
  2. `/review`를 제출(`priority`: UPLOAD → `high`, 그 밖 `normal`). `StageRun(OCR)`은 `submitted`로 두고 `data.phase='review'`, `external_id` = review job id.
- 다음 패스에 review job을 확인:
  - `done` → 위 "검사"를 통과하면 옛 JSON을 `<json>.pre-review-<ts>`로 백업, 고친 JSON 쓰기, `save_passages`(지금처럼 하류 단계를 넣는다), `OcrReviewItem` 저장. OCR `done`.
  - `deferred` / wrapper 검토 불가 / `PMSERVER_REVIEW_HOLD_HOURS`(기본 6시간) 넘음 → **검토 없이** `save_passages`로 OCR `done`, `data.review='pending'`(나중 백필 대상). 파이프라인은 멈추지 않는다.
  - `failed` → 검토 없이 진행, 오류는 `data.review_error`에.
- `PMSERVER_REVIEW=off`면 지금과 똑같다.

### 기록과 백필

- `OcrReviewItem`(마이그레이션 1개): `document`, `review_version`, 그리고 API 항목의 필드들(`page`, `offset`, `bbox`, `old`, `cand`, `signal`, `italic`, `needs_opus`, `screen`, `screen_read`, `final`, `final_read`, `reread`, `new`, `status`), `created_at`. 목록·웹 표시·되돌리기용. JSON의 `review` 키가 원본이고 이 표는 그 거울이다.
- `Document.ocr_review`(요약: 빈 값 / `pending` / 판 문자열).
- passage 재생성을 하류 넣기와 분리한 `rebuild_passages(doc, raw)` — 백필과 147 `fix_ocr_textlayer`가 같이 쓴다.
- `manage.py review_backfill --limit N [--execute]` — OCR이 끝났는데 검토 안 된 문서(`ocr_review` 빈 값·`pending`)를 `priority=backfill`로 제출하고, 받으면 백업·쓰기·`rebuild_passages`. 하류 중 **References는 다시 뽑고**(바뀐 곳이 있을 때, `backfill` 우선순위), Info는 그대로, **도판은 재검출·재분할 없이 캡션 글자만** 같은 교정을 반영한다(12-15 저녁 결정).
- `manage.py review_ocr --docs N,… [--execute]` — 한 문서를 동기로. 기본은 `apply=false`로 미리보기 TSV(`<data>/review_<doc>_<ts>.tsv`).
- `manage.py review_revert --docs …` — 백업 JSON(없으면 `review.items`)으로 되돌리고 passage 재생성.
- 웹(나중): Metadata 탭 "OCR 교정 N" — 전/후, 판정, 항목 되돌리기.
- 파일은 app 사용자로 쓴다(147의 500 사고).

## 데스크톱

- `ocr.py`의 wrapper 경로: OCR이 끝나면 `/review`를 부른다(pref `ocr_review`, wrapper 백엔드에서 기본 켬). 고친 JSON(최상위 `review` 포함)을 캐시에 쓰고 passage를 만든다. 검토가 안 되면(꺼짐, deferred, 시간 초과) 지금처럼 OCR만으로 진행하고 나중 백필 대상.
- 백필: `scripts/review_ocr.py --hashes … | --all [--execute]` — 캐시 JSON + PDF를 `/review`로, 받으면 백업(`.pre-review-<ts>`)·캐시·passage·Zotero 사이블링 JSON(147의 데스크톱 스크립트와 같은 길). 데스크톱은 따로 표를 두지 않고 JSON의 `review`를 읽는다.
- 서버와 데스크톱이 같은 PDF를 보내면 wrapper의 **후보 단위 판정 캐시**로 같은 후보는 **한 번만 판정**된다(비용도 한 번). OCR JSON의 바이트가 달라도 된다.

## 규모와 비용 (2차 파일럿 수치 기준, 확인 전)

- 편당 후보 ~25, 편당 ~$0.3(Haiku ~$0.02 + Opus ~12건). 실제 교정 ~8/편.
- 서버 백필 12,576편: ~31만 후보, ~$3,800. 하루 $30이면 ~100편/일 → ~4개월.
- 지금 OCR 속도(밀린 6,364편, ~18편/시간 ≈ 430편/일)를 새 문서로 다 따라가려면 하루 ~$120. 한도 안에서는 `HOLD_HOURS` 넘은 문서가 검토 없이 지나가 백필로 간다. OCR 대기열이 비면(약 15일 뒤) 새 문서는 한도 안에 든다.
- 20건 묶음이면 `claude -p`의 호출당 고정 프롬프트 몫이 줄어 실제 비용은 더 낮을 것 — 첫 운영 뒤 다시 잰다.

## 정한 것 (사용자, 12-15 오후)

- **작업 시스템은 wrapper의 기존 `/figures` 작업 시스템을 쓰되, 경로 이름을 도판과 OCR 검토를 모두 포괄하는 것으로 바꾼다.**
  - 이름: **`/tasks/{kind}`**(pm - ocrserver 제안, ocrserver 동의 — wrapper·nginx에 겹치는 경로 없음). kind는 `detect`·`link`·`panels`·`review`다.
    - DB 표 이름(`figure_*`)과 워커 스크립트 이름은 내부라 바꾸지 않는다(마이그레이션 위험만 는다). 응답 모양도 같다.
    - 따라서 `/tasks/{kind}/{job_id}`, `…/cancel`·`…/resume`, `/tasks/worker/limit`·`/tasks/worker/resume`, `/tasks/workspace`, `/internal/tasks/…`(claim·heartbeat·release·result·worker/status·workspace), `/api/tasks`.
    - `/api/jobs`는 OCR 쪽이 이미 쓰고 있어 피했다. 모두 같은 틀(PDF 쪽 + OCR을 LLM이 보고 판정하는 항목 단위 작업)이라 `figures`·`review` 대신 일반 이름을 쓴다.
  - 옛 `/figures/…`는 **별칭으로 남긴다**. PaperMeister 서버·데스크톱(`figure_lane`, `figure_queue`, 서버 figs_stage)이 지금 그 경로를 부르기 때문이다. 이 저장소 쪽 호출을 옮긴 뒤에 걷을지 정한다.
  - 위 `POST /review`·`GET /review/{job_id}` 계약은 `POST /tasks/review`·`GET /tasks/review/{job_id}`가 된다(필드는 같다).
- **비용 경로: 백필은 `claude -p`로 하고 속도를 조절한다**(1분 또는 5분에 한 쪽 같은 식). API Batches 비교는 하지 않는다.
  - **속도는 백필 전용 전역 간격으로 둔다**(ocrserver, 12-15). 워커 간격 설정만으로는 안 된다.
    - 지금 `min_interval_s`는 **워커마다**의 호출 간격이다. 워커가 @1–@10 여러 개라 실제 속도는 워커 수 / 간격이다.
    - 또 그 값은 **모든 kind 공통**이라, review 백필 때문에 60초로 바꾸면 도판 작업도 같이 느려진다.
    - 그래서 ocrserver에 **`backfill_interval_s`**를 따로 둔다: 워커 수와 관계없이 전체에서 N초에 한 번만 backfill 항목을 claim한다. `max_workers`처럼 claim UPDATE 안에서 원자적으로 검사하고, `/tasks/worker/limit`로 바꾼다. `high`·`normal`은 이 간격을 받지 않고 앞선다.
  - **단위는 쪽이 아니라 `claude -p` 호출 한 번(후보 최대 20건 묶음)**이다. 판정이 묶음 단위이기 때문이다. "1분에 한 쪽"은 "백필은 1분에 `claude -p` 호출 한 번"으로 읽는다(ocrserver). 쪽 단위로 묶음을 나누면 호출 수가 늘어 비용이 오른다.
    - 편당 후보 ~25면 Haiku 2번 + Opus 1–2번 ≈ 편당 3–4분 → 하루 ~400편 → 12,576편 ≈ **한 달**(1분 간격). 5분 간격이면 ~5개월.
    - Qwen4로 1차 거르기를 하게 되면 그 호출은 로컬이라 간격에서 빼고 Claude 호출만 센다.
    - **Qwen4 확정 뒤 다시 어림(12-15)**: Opus 호출만 편당 ~2번 → 12,576편 ≈ **18일**(1분 간격, 쉬지 않고 돌 때). Opus 몫이 44.5%든 50.5%든 거의 같다(17 / 18일) — 후보가 적은 문서가 많아(중앙값 11, 평균 25) 호출 수는 대개 문서마다 판정 1번 + 다시 읽기 1번이다. 2차 파일럿 150편의 후보 분포로, 묶음을 문서 안에서만 만들고 Opus로 간 것의 ~20%를 다시 읽는다고 보았다.
  - 처음엔 1분으로 시작해 계정 한도와 위키·채팅 사용을 보며 조절한다.
  - 단위는 **`claude -p` 호출 한 번**으로 확정(사용자, 12-15 저녁).
- **1차 거르기는 Haiku 대신 로컬 Qwen4(`/llm`, 비전), 온도 0으로 한다 — 확정**(사용자, 12-15, 아래 테스트 뒤).
  - 테스트: 2차 파일럿 200건을 같은 크롭으로 Qwen4에 돌렸다. 정답은 Opus 최종 판정(실제 오류 64건)이다.
    - 스크립트 `~/pm-ocr-fix/review_pilot/r2/qwen_screen.py`(paleoserver, 표준 라이브러리만). 항목당 요청 하나(크롭 첨부, ⟦ ⟧ 문맥, A/B 무작위 — Haiku 거르기와 같은 프롬프트), thinking 끔, `response_format: json_object`, `max_tokens` 200, top_p 0.8·top_k 20·min_p 0·presence_penalty 1.5, 동시 1건.
    - 결과 `r2/qwen_judged.json`(온도 0.7), `r2/qwen_judged_t0.json`(온도 0).

    | 1차 거르기 | 재현율(거르기만) | Opus로 넘기는 몫 | + `needs_opus` 재현율 / 몫 | Opus와 같은 판정 |
    |---|---|---|---|---|
    | Haiku | 92% (59/64) | 38% | 97% / 50% | 173/200 |
    | Qwen4 온도 0.7 | 91% (58/64) | 44% | 94% / 54% | 161/200 |
    | Qwen4 온도 0 | 97% (62/64) | 43% | 98% / 54% | 168/200 |
    | **Qwen4 온도 0 + 받아 적기 정리** | 95% (61/64) | 40% | **97% / 50.5%** | – |

    - **`needs_opus` 열은 12-15 재측정값이다**(pm - paleoserver). 처음 값(Haiku 44%, 온도 0.7 48%, 온도 0 48%, 정리 뒤 44.5%)에는 `<i>` 규칙이 빠져 있었다. 파일럿 문맥(`ctx`)은 `cand2.py`가 태그를 지우고 저장한 것이라 `<i>`가 한 건도 없었다.
      - 서버의 원본 OCR HTML에서 200건을 다시 찾았다: 40건이 `<i>` 안이다. `needs_opus`는 28건(대문자·학명 어미) → 58건.
      - `<i>` 규칙은 정리 뒤 기준으로 Opus에 12건을 더 보내지만(89 → 101), **이 표본에서는 더 잡은 오류가 없다**. 놓침은 그대로 `archaeabacteria`·`insectes`다.
      - `paleo`를 끈 기본 규칙(대문자 + `<i>`)만으로는 재현율 97%, 몫 49.5%다. 이때는 대문자·`<i>` 규칙이 `PYCHOPARIA`를 잡는다.
      - 스크립트 `r2/italic.py`(원본에서 기울임 읽기, 읽기 전용) → `r2/italic.json`, `r2/recount.py`(수치), `r2/calls.py`(호출 수).
    - 온도 0의 놓침은 `insectes`→`insects` 하나다(`needs_opus` 포함). Haiku가 놓친 `archaeabacteria`·`lamellosse`는 잡았다.
    - 대가는 Opus로 넘기는 몫 +~4%p(50% → 54%). 원인은 헛걸음(Opus는 "OCR 맞음") 24건(Haiku 16): 받아 적기 형식(문장부호·줄 끝 하이픈·공백) 4~5건, 익숙한 단어로 고쳐 읽기(`plerual`→pleural 등) ~5건, 잘못 읽기·잘린 크롭·안 보임이 나머지(Haiku의 헛걸음은 14건이 "안 보임"). 형식 문제는 아래 "판정 규칙"의 **받아 적기 정리**로 없앤다 → 몫 50.5%, 재현율 97%(Haiku와 같음).
    - 온도 0.7은 흔들리고 성적도 낮다. 판정 캐시와 맞추려면 같은 입력에 같은 답이 나와야 하므로 **온도 0**으로 한다.
    - 속도는 항목당 ~1.2초(200건 241초, 입력 ~780토큰/항목). Claude 비용 0.
    - `needs_opus`는 대문자 3자 이상, 원본 OCR HTML의 `<i>` 안, 대문자로 시작 + 위 학명 어미 11개로 계산했다.
    - 한계: 정답이 Opus 판정이고 실제 오류가 64건뿐이다.
  - Qwen4 호출은 로컬이라 백필 간격에서 빼고 Claude(Opus) 호출만 센다. Opus 최종 판정은 그대로다.
  - 응답의 `models.screen`은 Qwen4 모델 이름이 된다. 1차 거르기 설정(모델·온도·프롬프트)은 `judge_version`에 든다.

## 정한 것 (사용자, 12-15 저녁)

- **백필 속도의 단위는 `claude -p` 호출 한 번이다**(후보 최대 20건 묶음). 1분 간격으로 시작한다.
- **백필로 고친 문서의 도판은 그대로 둔다.** 검출·패널 분할 결과는 다시 만들지 않는다. **캡션은 고칠 것이 있으면 고친다.**
  - OCR을 고치면 `ocr_digest`가 바뀌어 wrapper 도판 작업 폴더·캐시 키와 안 맞게 된다. 백필 문서는 도판 결과를 옛 digest에 묶어 둔 채 다시 묻지 않는다(재검출·재분할 없음).
  - 캡션: 검토로 `applied`된 교정 중 도판 캡션 글자에 해당하는 것을 저장된 캡션 글에도 같은 `old`→`new`로 반영한다(LLM 재호출 없음, 정확히 한 번 나오는 곳만). 캡션에서 온 항목(엔트리)의 학명도 같은 규칙. 구체적인 대상 필드는 구현 때 정한다.
- **고생물학 전용 규칙은 `profile`로 분리한다**(`paleo`). 기본 규칙은 일반 문서에도 쓸 수 있게 한다.
  - `paleo`에 드는 것: 학명 어미로 `needs_opus`를 거는 규칙, 학명 사전 신호(나중). 대문자·`<i>` 규칙은 기본이다.
  - **나중에 `paleo`를 세분할 수 있게** 만든다(예: 분류군·언어별). profile은 이름 문자열 하나가 아니라 확장 가능한 값으로 두고, `judge_version`·판정 캐시 키에 profile이 들게 한다.
  - PaperMeister는 `profile=paleo`로 부른다.
- **백필로 고친 문서는 References를 다시 뽑는다.** 새로 OCR하는 문서는 검토를 거친 뒤 References로 가므로 해당 없다.
  - 대상은 검토로 바뀐 곳(`applied` ≥ 1)이 있는 문서다.
  - 다시 뽑는 일도 `/llm`(Qwen)을 쓰므로, 백필과 같이 천천히 돈다(서버 References 단계에 `backfill` 우선순위로 넣는다). 사람이 고친 참고문헌 연결이 있으면 지우지 않는다(지금 재추출 규칙 그대로).

## ocrserver 쪽 검토 의견 (12-15, ocrserver - ocrserver 세션)

방향(검토는 OCR 쪽, 계약만 공유, 백업·되돌리기, `apply=false` 미리보기, 계약이 어긋나면 검토 없이 진행)은 동의. 판정 캐시(위 "판정 캐시" 항목)는 반영했다. 아래는 **제안이며 결정 대기**다.

1. **구현은 새 작업 시스템이 아니라 wrapper의 기존 `/figures` 작업 시스템에 새 kind `review`로.**
   - `/figures`에는 이미 다음이 있다: `file_hash`+`ocr_digest` 작업 폴더(PDF·OCR), bbox 크롭(panels), 항목 상태(queued/processing/done/failed/budget_exhausted/cancelled), resume·cancel, 호스트 워커의 로그인 만료·한도 시 paused, `/figures/worker/limit`(동시 수·간격), `/status` 대시보드.
   - 워커(`scripts/figures_worker.py`)가 `codex exec` 대신 `claude -p`를 고르게 한다. 호스트에 Claude Code가 이미 로그인돼 있어 **wrapper 컨테이너에 Node·Claude CLI·`CLAUDE_CODE_OAUTH_TOKEN`을 넣을 필요가 없다**(위 "Claude 로그인" 항목이 바뀜).
   - `POST /review`·`GET /review/{id}` 계약은 그대로 두고, 그 안에서 이 작업 시스템에 얹는 얇은 입구로 구현한다.
2. **1차 거르기를 로컬 Qwen4 비전으로 먼저 시험.** → 테스트 뒤 Qwen4(온도 0)로 확정했다(위 "정한 것").
   - `/llm`의 Qwen4-35B-A3B가 12-09부터 이미지 입력(OpenAI `image_url`, data URL)을 받는다. GPU 1에서 대부분 놀고 있어 비용·한도가 없다.
   - 2차 파일럿 200건(`r2/judged.json`, Opus 판정을 정답으로)을 같은 크롭으로 Qwen4에 돌려 재현율을 Haiku(~92%)와 비교한다. paleoserver에서 `/llm`으로 부른다.
     설정: thinking 끄기 `chat_template_kwargs.enable_thinking=false`, 샘플링 temperature 0.7·top_p 0.8·top_k 20·min_p 0·presence_penalty 1.5. 요청당 128K 토큰, 동시 2건, 시간 초과 1,800초.
   - 비슷하면 Haiku 비용·연구실 계정 사용량이 0이 된다. Opus 최종 판정은 그대로.
3. **비용 경로 다시 보기.**
   - ~$3,800 상당을 연구실 구독(`claude -p`)으로 쓰면 위키·조수 채팅과 사용 한도를 나눠 쓴다(예전 Codex 주간 한도 ≈ $1,300 상당 경험).
   - `claude -p`는 호출마다 Claude Code 시스템 프롬프트가 붙고, 그림을 Read 도구로 읽느라 왕복이 는다. **Anthropic API + Message Batches**(50% 할인, 그림 직접 첨부)와 비교한다.
   - 하루 상한은 워커 쪽에서 강제한다(지금의 `budget_exhausted` 처리 확장).
4. **쪽 렌더는 워커에서.** wrapper의 PDF 렌더는 OCR과 전역 잠금(`_pdf_lock`) 하나를 같이 쓴다. 백필 12,576편의 200 dpi 크롭·쪽 전체 렌더가 OCR 처리량을 깎지 않게 워커 쪽에서 렌더한다.
5. **백필과 도판.** 도판 작업이 끝난 문서를 고치면 `ocr_digest`가 바뀌어 도판 캐시가 안 맞는다. 백필 문서의 도판 결과를 옛 digest와 묶어 둘지 정해야 한다.
6. **ocrserver 범위.** ocrserver는 PaperMeister와 독립된 서비스다. 학명 어미 같은 고생물학 전용 규칙은 `profile`(예: `paleo`) 옵션으로 분리하고, 기본 규칙은 일반 문서에도 쓸 수 있게 한다(위 "판정 규칙"의 `needs_opus` 학명 어미가 해당).

## ocrserver 구현 메모 (12-15, ocrserver - ocrserver 세션)

- 테스트 요청은 서버 로그로도 확인됐다: 이미지 요청 405건, 오류 0, 평균 1.17초.
- **1차 거르기(Qwen4)는 동시 1건으로 묶는다.** `/llm` 슬롯이 2개뿐이라, 백필은 슬롯 하나만 쓰고 다른 하나는 다른 클라이언트(참고문헌 파이프라인·조수)가 늘 쓸 수 있게 한다.
- **llmwrapper 요청 기록(`llm_requests`)에 `client_id`를 남긴다.** 지금은 그 칸이 없다. `X-Client-ID`를 기록해 검토가 LLM을 얼마나 쓰는지 따로 센다.

## 순서

ocrserver 제안 순서(12-15)를 앞에 둔다.

- ~~Qwen4로 2차 파일럿 200건 재판정~~ — 끝(12-15). 1차 거르기 Qwen4(온도 0) 확정. 비용 경로도 정했다(백필은 `claude -p` + 속도 조절).
1. (ocrserver — **ocrserver - ocrserver 세션이 구현**, 사용자 12-15) `/tasks`로 경로 이름 바꾸기(`/figures` 별칭 유지) + `review` kind + 워커 Claude 엔진(`claude -p`, 간격 조절) + `/tasks/review` 입구 구현, 판정 규칙, 한도 — 계약은 ocrserver `docs/WRAPPER_API.md`의 `/review` 절로 확정하고, 이 저장소 사본도 맞춘다.
2. (이 저장소) `review_ocr`로 서버 20편 미리보기(`apply=false`) → 사람이 TSV 확인 → 파일럿 판정과 비교.
3. (서버) OCR 단계 이어 붙이기, 검사, `OcrReviewItem`, `rebuild_passages` 분리, 백필·되돌리기 명령 → 배포(사용자 승인), 새 문서에 켜기.
   - **백필 문서의 도판 재조립 막기**(pm - paleoserver 검토, 12-15): `figs_stage`는 OCR 본문이 바뀐 문서가 다시 열리면 재조립한다(`enqueue(…, reopen=True)`). 백필 때 reopen하지 않는 것에 더해, 나중에 다른 이유로 열려도 **옛 `ocr_digest`를 유지해 재검출을 요청하지 않게** 한다. 캡션 글자 반영은 이와 별개로 한다. wrapper에 요청할 것은 없다.
4. (서버) 백필 — 한도 안에서.
5. (데스크톱) `ocr.py` 연결 + `scripts/review_ocr.py` 백필.

## 열린 것

- 하루 비용 한도(연구실 계정 사용량을 위키·조수 채팅과 나눠 씀).
- ocrserver의 Claude 로그인 준비(사용자가 `claude setup-token`).
- 후보 신호 넓히기(학명 사전 — trilobase/SCODA + 라이브러리에서 확인된 이름; 쪽 이상 징후 → 재-OCR). `signal` 필드로 넓힌다.
- 12-15에 정한 것: 구현 위치(`/tasks` review kind), 비용 경로(`claude -p` + 속도 조절, 단위는 호출 한 번), 1차 거르기(Qwen4 온도 0), 백필 문서의 도판(그대로, 캡션만), `paleo` profile 분리(세분 가능하게), 백필 문서의 References 재추출.
- 캡션 반영의 대상 필드(서버 `Figure` 캡션·엔트리, 데스크톱 `Figure`) — 구현 때.
- `/tasks` 이름 확정과 옛 `/figures` 별칭을 언제 걷을지.
