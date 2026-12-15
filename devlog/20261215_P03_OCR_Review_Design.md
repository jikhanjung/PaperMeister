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
- **멱등**: 키 = (PDF sha256, OCR JSON sha256, `review_version`). 같은 키면 끝난 결과를 그대로 돌려준다.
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
- `manage.py review_backfill --limit N [--execute]` — OCR이 끝났는데 검토 안 된 문서(`ocr_review` 빈 값·`pending`)를 `priority=backfill`로 제출하고, 받으면 백업·쓰기·`rebuild_passages`(하류 재실행 없음).
- `manage.py review_ocr --docs N,… [--execute]` — 한 문서를 동기로. 기본은 `apply=false`로 미리보기 TSV(`<data>/review_<doc>_<ts>.tsv`).
- `manage.py review_revert --docs …` — 백업 JSON(없으면 `review.items`)으로 되돌리고 passage 재생성.
- 웹(나중): Metadata 탭 "OCR 교정 N" — 전/후, 판정, 항목 되돌리기.
- 파일은 app 사용자로 쓴다(147의 500 사고).

## 데스크톱

- `ocr.py`의 wrapper 경로: OCR이 끝나면 `/review`를 부른다(pref `ocr_review`, wrapper 백엔드에서 기본 켬). 고친 JSON(최상위 `review` 포함)을 캐시에 쓰고 passage를 만든다. 검토가 안 되면(꺼짐, deferred, 시간 초과) 지금처럼 OCR만으로 진행하고 나중 백필 대상.
- 백필: `scripts/review_ocr.py --hashes … | --all [--execute]` — 캐시 JSON + PDF를 `/review`로, 받으면 백업(`.pre-review-<ts>`)·캐시·passage·Zotero 사이블링 JSON(147의 데스크톱 스크립트와 같은 길). 데스크톱은 따로 표를 두지 않고 JSON의 `review`를 읽는다.
- 서버와 데스크톱이 같은 PDF·같은 OCR JSON을 보내면 wrapper의 멱등 키로 **한 번만 판정**된다(비용도 한 번).

## 규모와 비용 (2차 파일럿 수치 기준, 확인 전)

- 편당 후보 ~25, 편당 ~$0.3(Haiku ~$0.02 + Opus ~12건). 실제 교정 ~8/편.
- 서버 백필 12,576편: ~31만 후보, ~$3,800. 하루 $30이면 ~100편/일 → ~4개월.
- 지금 OCR 속도(밀린 6,364편, ~18편/시간 ≈ 430편/일)를 새 문서로 다 따라가려면 하루 ~$120. 한도 안에서는 `HOLD_HOURS` 넘은 문서가 검토 없이 지나가 백필로 간다. OCR 대기열이 비면(약 15일 뒤) 새 문서는 한도 안에 든다.
- 20건 묶음이면 `claude -p`의 호출당 고정 프롬프트 몫이 줄어 실제 비용은 더 낮을 것 — 첫 운영 뒤 다시 잰다.

## 순서

1. (ocrserver) wrapper `/review` 구현, 판정 규칙, Claude 로그인·한도 — pm - ocrserver 세션. 계약은 wrapper 쪽이 `docs/WRAPPER_API.md`의 `/review` 절로 확정하고, 이 저장소 사본도 맞춘다.
2. (이 저장소) `review_ocr`로 서버 20편 미리보기(`apply=false`) → 사람이 TSV 확인 → 파일럿 판정과 비교.
3. (서버) OCR 단계 이어 붙이기, 검사, `OcrReviewItem`, `rebuild_passages` 분리, 백필·되돌리기 명령 → 배포(사용자 승인), 새 문서에 켜기.
4. (서버) 백필 — 한도 안에서.
5. (데스크톱) `ocr.py` 연결 + `scripts/review_ocr.py` 백필.

## 열린 것

- 하루 비용 한도(연구실 계정 사용량을 위키·조수 채팅과 나눠 씀).
- 백필로 고친 문서의 References를 다시 뽑을지.
- ocrserver의 Claude 로그인 준비(사용자가 `claude setup-token`).
- 후보 신호 넓히기(학명 사전 — trilobase/SCODA + 라이브러리에서 확인된 이름; 쪽 이상 징후 → 재-OCR). `signal` 필드로 넓힌다.
