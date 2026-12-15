# P03 — 서버 REVIEW 단계 설계

[P02](./20261215_P02_OCR_Review_Stage.md)의 두 파일럿을 바탕으로 한 서버 단계 설계다. 아직 구현 전.

## 정한 것 (사용자, 12-15)

- 판정 구성: **규칙(어형 거르개) → Haiku 거르기 → Opus 최종 판정 → Opus가 미심쩍으면 쪽 전체로 다시 읽기.**
- **학명으로 보이는 단어와 대문자 단어는 Haiku가 "OCR 맞음"이라 해도 Opus로 보낸다.**
  - 2차 파일럿에 대 보면: Haiku가 "OCR 맞음"이라 한 125건 중 23건이 더 Opus로 간다. Opus가 보는 몫은 38% → **~49%**. Haiku가 놓친 실제 오류 5건 중 3건(`Cyrtiniinae`, `ILLAENICAIE`, `CRICKMAX`)을 되찾아 **재현율 ~92% → ~97%**. 남는 놓침은 보통 단어(`archaeabacteria`, `lamellosse`)다.

## 파이프라인 안 자리

```
OCR ──▶ REVIEW ──▶ Info / References / Figures
```

- 지금은 `ocr_stage.save_passages`가 OCR이 끝나면 Info·References·Figures를 바로 대기열에 넣는다. 이걸 **REVIEW만 넣도록** 바꾸고, REVIEW가 끝나면(고칠 것이 없어도) 세 단계를 넣는다. 그래야 참고문헌 추출·캡션이 고친 본문을 읽는다.
- **REVIEW가 꺼져 있으면**(Claude 로그인 없음, `PMSERVER_REVIEW=off`) 바로 통과시켜 지금과 같게 동작한다 — 파이프라인이 멈추지 않는다.
- REVIEW가 고친 뒤 passage를 다시 만들 때는 **하류 단계를 다시 넣지 않는다**. passage 재생성을 "OCR 결과 저장"과 분리한 함수(`rebuild_passages(doc, raw)`)로 빼서 147의 `fix_ocr_textlayer`도 같이 쓴다.
- **이미 끝난 12,576편(백필)**: `manage.py review_backfill`이 IMPORT 우선순위로 REVIEW를 넣고 `data.downstream=False`로 표시해 하류를 다시 돌리지 않는다. 참고문헌을 고친 본문으로 다시 뽑을지는 나중에 따로 정한다.

## 단계 안의 흐름

`StageRun(stage='review')` 하나가 문서 하나를 끝까지 끌고 간다. 진행은 `StageRun.data`(커서)에 둔다 — 재시작한 worker가 이어 간다.

1. **후보 찾기** (worker, 즉시)
   - 코어 순수 모듈 `papermeister/ocr_review.py`(Django·peewee 없음 — 데스크톱도 쓰게):
     - `candidates(raw)` — 문서 안 일관성 신호(P02): 7자 이상, 한 번만 나오는 단어 ↔ 3번 이상 나오는 닮은 단어(첫 글자 같음, 길이 차 ≤2, 유사도 ≥0.85).
     - `is_inflection(a, b)` — 어형·철자 변형 거르개(접미사, -ise/-ize, -our/-or, ae/e, 대소문자만 다름).
     - `needs_opus(old, new, italic)` — 대문자 단어(3자 이상 전부 대문자), 학명 같음(**OCR HTML에서 `<i>` 안** — Chandra2는 기울임을 `<i>`로 남긴다, 표본 3편에서 182·534·6,940개; 또는 대문자로 시작하고 학명 어미 `-idae -inae -oidea -acea -ida -ina -ella -ites -aspis -ops -urus …`).
     - `locate(raw, page, offset)` → 블록 bbox, 블록 안 글자 위치 비율.
   - 후보는 `OcrReviewItem` 행으로 저장(아래). 후보가 없으면 바로 6단계.
2. **자르기** (worker) — 블록 crop(≤1,100px면 블록 전체, 아니면 ±450px 띠), 긴 변 1,568px. `<data>/review/ab/cd/<sha>/c<item>.png`. 쪽 전체 그림은 다시 읽기 때만 만든다.
3. **Haiku 거르기** — 20건씩 한 작업. 판정 A/B/NEITHER/NOT_VISIBLE + 받아 적기.
4. **Opus 최종** — 다음을 20건씩: Haiku가 "OCR 맞음"이 아닌 것 전부 + `needs_opus`인 것 전부. 판정 A/B/NEITHER/REREAD.
5. **Opus 다시 읽기** — REREAD만, 쪽 전체 그림으로 5건씩. 판정 A/B/NEITHER/NOT_VISIBLE.
6. **적용** (worker) — 아래 규칙. 끝나면 `review_state=done`, 하류 단계 넣기(백필이 아니면).

3–5의 LLM 작업은 worker가 직접 돌리지 않는다(다음 절).

## Claude를 누가 부르나 — assistant 컨테이너가 작업을 집는다

- Claude 로그인(`CLAUDE_CODE_OAUTH_TOKEN`)은 **assistant 컨테이너에만** 있다(`.env.assistant`). worker에 같은 토큰을 주는 대신, OCR이 wrapper에 하듯 **제출/수거**로 나눈다:
  - worker가 `ReviewJob` 행을 만든다(종류, 모델, 항목 id 목록, 프롬프트 판). `StageRun.external_id` = 작업 id, `next_check_at`으로 확인.
  - assistant 컨테이너의 루프(`assistant_worker`)가 **대기 중인 채팅 턴이 없을 때만** `ReviewJob`을 하나 집어 `claude -p --model … --allowedTools Read --output-format json`으로 돌리고 결과(JSON 판정, `total_cost_usd`, `modelUsage`의 실제 모델 id)를 행에 적는다. 위키·조수 채팅이 항상 먼저다.
  - worker가 다음 패스에 결과를 읽어 다음 단계로 간다.
- 이유: 자격 증명을 한 컨테이너에 두고, 채팅 우선순위를 지키고, 사용량 한도를 한 곳에서 센다. (대안 — worker에 토큰을 주고 직접 호출 — 은 코드가 짧지만 이 셋을 잃는다.)
- **한도**: `PMSERVER_REVIEW_DAILY_USD`(claude -p가 보고하는 비용 합, 기본 낮게 — 예 $30/일). 넘으면 그날은 집지 않는다. 동시 작업 1–2. 속도 제한·로그인 오류는 시도로 세지 않고 기다린다(OCR wrapper가 내려간 것과 같은 취급). 판정 JSON이 깨지면 시도 1회, 3회면 그 작업 항목은 `unjudged`로 남기고 넘어간다(문서는 진행).

## 데이터 모델 (마이그레이션 1개)

- `StageRun.REVIEW = 'review'`, `Document.review_state`(목록용 요약, 다른 단계와 같은 `Stage` 선택지).
- `OcrReviewItem` — 후보 하나 = 행 하나. **판정 기록이자 되돌리기 근거.**
  - `document`, `page`(1부터), `offset`(찾을 때의 OCR HTML 위치), `bbox`, `old`, `cand`, `signal`(`consistency`, 나중 `lexicon`…), `italic`, `needs_opus`
  - `screen`(Haiku 판정), `screen_read`, `final`(Opus 판정), `final_read`, `reread`(bool), `models`(실제 모델 id)
  - `new`(적용한 글자, 없으면 빈 값), `status`: `pending` / `kept`(OCR 유지) / `applied` / `unreadable` / `stale`(그 사이 OCR이 바뀜) / `unjudged` / `reverted`
  - `prompt_version`, `created_at`, `applied_at`
- `ReviewJob` — `kind`(screen/final/reread), `model`, `items`(id 목록), `state`(queued/running/done/failed), `result`(JSON), `cost_usd`, `error`, `attempts`, 시각.

## 적용 규칙

- **Opus 판정만 적용한다.** Haiku 판정은 거르기용이다(2차 파일럿: Haiku는 원문 오식 `plerual`까지 고치려 했다).
  - `cand`가 맞음 → `old`를 `cand`로.
  - `NEITHER` → `final_read`로. 단, 받아 적기가 `old`나 `cand`와 유사도 ≥0.6일 때만(아니면 다른 곳을 읽은 것 → `unreadable`). 빈 값·태그 문자(`<`, `&`)가 든 값은 거부.
  - OCR이 맞음 → `kept`. 안 보임 → `unreadable`.
- 대소문자만 다른 교정도 적용한다(검색엔 영향 없지만 본문이 맞아진다).
- 그 자리(`page`, `offset`)에 `old`가 그대로 있을 때만 바꾼다 — 147의 `apply_page`와 같은 검사. 없으면 `stale`.
- 쓰기: JSON 백업 `<json>.pre-review-<ts>`(147과 같은 방식), `write_json`, `rebuild_passages` 한 트랜잭션(FTS는 트리거). 파일은 app 사용자로(147의 500 사고).
- 되돌리기: `manage.py review_revert --docs …`(백업 JSON으로) 또는 항목 단위(`new`→`old`).

## 운영 명령

- `manage.py review_ocr --docs N,… [--execute]` — 한 문서를 동기로 끝까지(테스트·수동). 기본은 판정까지만 하고 적용 미리보기 TSV(`<data>/review_<doc>_<ts>.tsv`)를 쓴다.
- `manage.py review_backfill --limit N [--execute]` — 끝난 문서에 REVIEW를 넣는다(하류 재실행 없음).
- `manage.py review_status` — 대기·진행 문서 수, 오늘 비용/한도, 적용·유지·안 보임 수.
- 웹(나중): 문서 Metadata 탭에 "OCR 교정 N" — 항목 목록(전/후, 판정, crop)과 항목 되돌리기.

## 데스크톱

- 코어 `papermeister/ocr_review.py`는 데스크톱도 쓸 수 있게 순수 함수로 둔다.
- 데스크톱 ↔ 서버 결과는 지금 단방향(데스크톱 → 서버)이다. 서버 교정을 데스크톱 OCR 캐시·Zotero 사이블링 JSON에 받으려면 받는 길이 필요하다: `GET /api/documents/<sha>/ocr-review`(적용된 항목) + 데스크톱 `scripts/pull_ocr_review.py`(147의 데스크톱 스크립트처럼 캐시·passage·사이블링 JSON). 2차 범위.

## 규모와 비용 (2차 파일럿 수치 기준, 확인 전)

- 편당 후보 ~25 → 백필 12,576편 ~31만 건.
- Haiku 전체: ~1.6만 작업(20건씩) ≈ $200.
- Opus ~49% ≈ 15만 건 ≈ $3,000(+다시 읽기 ~10%). 20건 묶음으로 호출마다 붙는 Claude Code 고정 프롬프트 몫이 줄어 실제는 더 낮을 것 — 첫 배포 뒤 재 본다.
- 실제 교정 ~8/편 → ~10만 곳.
- 편당 비용 ~$0.3(Haiku ~$0.02 + Opus ~12건). 지금 OCR 속도(밀린 6,364편을 ~18편/시간, 하루 ~430편)를 다 따라가려면 하루 ~$120이다.
- 그래서 **한도가 하류를 막지 않게** 한다: 문서가 REVIEW 대기에서 `PMSERVER_REVIEW_HOLD_HOURS`(기본 6시간)를 넘기면 하류 단계를 먼저 넣고, REVIEW는 백필처럼(`downstream=False`) 뒤에 처리한다. 사람이 올린 문서(UPLOAD 우선순위)는 먼저 검토한다.
- 하루 $30이면 ~100편/일 — OCR 대기열이 비면(약 15일 뒤) 새 문서는 한도 안에 든다. 백필 12,576편은 그 속도로 ~4개월. 한도는 연구실 계정 사용량을 보고 정한다.

## 순서

1. 코어 `ocr_review.py` + 테스트(파일럿 사례로: 어형 거르개, `needs_opus`, 위치 찾기, 적용 규칙).
2. 모델·마이그레이션, `rebuild_passages` 분리, REVIEW 통과(꺼짐) 동작 — 배포해도 지금과 같음.
3. `ReviewJob` + assistant 루프의 작업 집기(채팅 우선, 한도).
4. `review_ocr`로 20편 미리보기 → 사람이 TSV 확인 → 적용.
5. 새 문서에 켜기.
6. 백필(한도 안에서).

## 열린 것

- 하루 한도 금액.
- 백필로 고친 문서의 References를 다시 뽑을지.
- 후보 신호 넓히기(학명 사전 — trilobase/SCODA + 라이브러리에서 확인된 이름; 쪽 이상 징후 → 재-OCR 대기열). 이번 설계는 신호 하나로 시작하고 `signal` 필드로 넓힌다.
