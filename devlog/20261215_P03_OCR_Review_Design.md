# P03 — OCR 검토(review) 설계: wrapper의 `/tasks/review` + 서버·데스크톱 연결

[P02](./20261215_P02_OCR_Review_Stage.md)의 두 파일럿을 바탕으로 한 설계다. 아직 구현 전.

**읽는 법**: 아래 본문("현재 설계"부터 "규모"까지)이 12-15 결정을 모두 반영한 **구현 기준**이다. 결정이 어떻게 나왔는지는 아래 "결정 기록"에 있다. 둘이 어긋나 보이면 본문이 최신이다.

처음 판(커밋 `2fc9197`)은 서버에 별도 REVIEW 단계를 두고 assistant 컨테이너가 Claude를 부르는 구성이었다. 사용자 제안(12-15, "리뷰를 OCR 쪽에 넣는 게 나을 수도")으로 **검토를 OCR 쪽(ocrserver의 wrapper)에 두는 구성**으로 고쳐 썼다. 이어 공용 모듈을 두지 않기로 했다(사용자: "서로 다른 프로젝트고 항상 같이 있다고 볼 수도 없어") — **두 프로젝트가 나누는 것은 API 계약 하나**다.

## 현재 설계 요약 (12-15 결정 반영)

- **판정 구성**: 규칙(어형 거르개) → **1차 거르기 Qwen4**(ocrserver `/llm` 비전, 온도 0) → **Opus 최종 판정**(`claude -p`) → Opus가 미심쩍으면 쪽 전체로 다시 읽기.
- **`needs_opus`**: 대문자 단어, OCR HTML의 `<i>` 안 단어(기본 규칙), 학명 어미 단어(`profile=paleo`)는 1차 거르기가 "OCR 맞음"이라 해도 Opus로 보낸다.
- **검토는 OCR 쪽에 둔다.** wrapper의 기존 도판 작업 시스템에 `review` kind로 얹고, 경로는 도판·검토를 모두 포괄하는 **`/tasks/{kind}`**로 바꾼다(옛 `/figures/…`는 별칭). 검토 입구는 `POST /tasks/review`·`GET /tasks/review/{job_id}`.
- **판정 규칙은 wrapper가 전부 가진다.** 이 저장소(서버·데스크톱)는 부르고, 돌려받은 JSON을 검사해 저장하고, 되돌릴 수 있게 백업만 한다. 공유하는 것은 계약(ocrserver `docs/WRAPPER_API.md`의 `/tasks/review` 절)과 버전 값뿐이다.
- **판정 캐시는 후보 단위**라 서버·데스크톱이 같은 PDF를 보내면 같은 후보는 한 번만 판정한다.
- **고생물학 전용 규칙은 `profile=paleo`**로 분리한다(나중에 세분 가능하게). PaperMeister는 `profile=paleo`로 부른다.
- **백필은 `claude -p` + 속도 조절**: 전역 `backfill_interval_s`, 단위는 `claude -p` 호출 한 번, 1분 간격으로 시작(약 18일). 새 문서는 간격을 받지 않고 앞선다.
- **백필로 고친 문서**: 도판은 그대로(재검출·재분할 없음, 캡션 글자만 같은 교정 반영), References는 다시 뽑는다(바뀐 곳이 있을 때).
- **구현 담당**: wrapper 쪽은 ocrserver - ocrserver 세션, 이 저장소 쪽(서버·데스크톱)은 pm - paleoserver 세션(사용자 12-15).

## ocrserver 계약 (12-15, wrapper 0.3.24 — ocrserver `95deff3`, 배포됨)

- **12-15 배포**: wrapper·llmwrapper 0.3.24, `/tasks/*` 경로가 열렸다. 호스트 워커 10개도 0.3.24로 교체했고 **라이브에서 동작한다**(라이브 스모크: 9쪽 논문 `paleo`·`high`, 후보 4 → applied 2·kept 2, Opus $0.056, 1차 거르기부터 done까지 ~15초). 이 저장소 쪽 연결(순서 2~)을 시작할 수 있다. 이 저장소 사본(`docs/WRAPPER_API.md`)은 `95deff3`과 같다.

ocrserver가 구현·시험을 마쳤다(임시 wrapper + 수동 워커, 9쪽 논문 `paleo`·`high`: 후보 4 → Qwen 5초 → Opus 한 묶음 7초 $0.057 → applied 2·kept 2, 공백만 바꾼 JSON 재제출은 4개 모두 캐시·$0). **계약은 이 저장소 `docs/WRAPPER_API.md`의 "OCR 검토 API" 절**(원본은 ocrserver 같은 파일)이고, 아래 본문과 다르면 계약이 이긴다. 본문과 달라지거나 늘어난 것:

- POST 응답: `{job_id, status: queued|deferred, review_version}`. 같은 PDF·같은 쪽 텍스트·같은 `review_version`으로 끝난 잡이 있으면 `{status: done, reused: true}`.
- `deferred`는 **Claude 엔진 정지(한도·로그인) 때만**이다. 잡은 큐에 받아 둔다. 백필 간격은 deferred 사유가 아니다.
- `review_version` 모양: `j1/f1/default@1` 또는 `j1/f1/default@1+paleo@1`(판정 버전/거르개 버전/profile id). 모르는 `profile`은 400.
- GET status에 `cancelled`, `expired`(작업 파일 TTL 7일 지남 — 다시 제출하면 캐시로 빨리 끝남)가 더 있다. 진행 중엔 `progress`만, `review`·`ocr`는 `done`일 때만.
- 항목에 `n`(1부터), `A`/`B`(보인 순서), `label`(`ocr|cand|NEITHER|NOT_VISIBLE|null`), `cached`가 더 있다. `counts`에 `cached`·`stale`.
- 1차 거르기에서 끝난 항목은 `final: null`, `status: kept`. 적용은 Opus 판정만.
- `offset`은 `pages[].markdown` 안의 코드포인트 위치(Python `str` 인덱스).
- **이 저장소 쪽에 미치는 것**: 서버 OCR 단계 이어 붙이기에서 `expired`·`cancelled`도 `failed`처럼 "검토 없이 진행"으로 다룬다(아래 서버 절). `deferred`는 `HOLD_HOURS` 규칙 그대로.

## ocrserver 0.3.26: 백필 쉼, 학명 추출 재사용 (12-15, ocrserver `144e9dc`, devlog 071 — 배포됨)

계약 모양과 `review_version`은 그대로다. 사본은 `docs/WRAPPER_API.md`(`144e9dc`과 같음).

- **백필 1차 거르기의 쉼**: `priority=backfill` 문서는 학명 추출·1차 거르기의 Qwen 요청마다 뒤에 1초를 쉰다(`backfill_screen_pause_s`) — `/llm` 슬롯을 계속 붙잡지 않게. 백필 문서의 screen이 길어진다(8쪽 ~55초). screen은 전체에서 한 번에 1건이라 **큰 백필 문서를 screen하는 동안 들어온 새 문서(high)는 수 분 기다릴 수 있다** — 새 문서를 6시간 붙드는 한도 안이지만 백필을 돌릴 때 볼 것.
- **학명 추출 답 재사용**: 쪽 텍스트 해시로 저장한다. 같은 문서를 다시 검토하면 텍스트가 바뀐 쪽만 Qwen에 묻고, 판정 캐시와 함께 바뀌지 않은 후보는 Opus도 부르지 않는다(8쪽 중 한 쪽만 바꿔 재제출: screen 1.7초, Opus 0회). 0.3.24로 끝난 49편을 다시 보낼 때도 이 덕을 본다.

## ocrserver 0.3.25: `taxon_dict` 신호 (12-15, ocrserver `ff97afa`, devlog 070 — 배포됨)

후보 신호 넓히기(열린 것)의 첫 단계. 사본은 `docs/WRAPPER_API.md`(`ff97afa`과 같음).

- **신호**: `paleo`에서 Qwen4가 쪽마다 학명으로 쓰인 단어를 뽑아 SCODA 스냅샷(11개 패키지, 29,431개 이름)과 대조한다. 스냅샷에 없는데 닮은(유사도 ≥0.75, 길이 차 ≤3) 이름이 있으면 후보(`cand` = 스냅샷 이름). `needs_opus`는 "스냅샷 이름이 같은 문서에 나옴 또는 유사도 ≥0.92".
- **파일럿**(서버 검토 20편, 후보 348개를 모두 Opus로): 고침 132 / 유지 214 / 못 읽음 2, API 환산 $4.26. 고침 중 ~57개는 SCODA 이름이 아니라 Opus가 받아 적은 철자(`Mosaursus`→Mosasaurus, `Cladopora`→Cladocera) — SCODA에 없는 이름도 바로잡힌다. Qwen4가 "OCR 맞음"이라 한 195개 중 Opus가 고친 것 7개(2개는 강제 규칙으로 Opus에 감). 라우팅 뒤 Opus 몫 179개, API 환산 편당 ~$0.09.
- **계약 변경**: `review_version` = `j1/f2/default@1+paleo@1/scoda-20261215`(판정 캐시 키는 그대로라 이미 판정한 후보는 다시 판정하지 않음). 항목 `signal`에 `taxon_dict`. **같은 단어의 다른 자리에 교정을 퍼뜨린다** — 자리마다 항목이 붙고(`same_as` = 판정한 항목의 `items` 위치, `bbox` null, 판정 필드·`status: applied`는 원 항목과 같음, 자리마다 `offset`·`new_offset`). `counts`는 판정한 후보 기준이고 `counts.propagated`가 새로 생긴다.
- **이 저장소와 맞는지**: `review_client`의 검사·되돌리기는 `applied` 항목을 자리마다 `offset`/`new_offset`으로 적용하므로 퍼뜨린 항목도 그대로 통과한다(모르는 `same_as`는 무시). `OcrReviewItem.review_version`(64자)에 새 값(38자)이 들어간다. `same_as`를 표에 담을지는 서버 쪽에서 정한다.
- **운영**: `paleo`는 1차 거르기 단계가 길어진다(쪽마다 학명 추출, 17쪽 논문 ~190초). 0.3.24로 끝난 문서(서버 49편)는 버전이 달라 다시 보내면 새 잡이 되고, `consistency` 후보는 캐시에서, `taxon_dict` 후보만 새로 판정한다.
- **남는 것**: SCODA에 없는 이름(`Beaughterops`→Bearriverops)과 학명으로 안 뽑히는 단어(`kentren`, `latissus`)는 아직 못 잡는다 — 라이브러리에서 확인된 이름 목록이 다음 후보.

## 왜 OCR 쪽인가

- **한 벌의 구현을 서버와 데스크톱이 같이 쓴다.** 둘 다 wrapper로 OCR을 받는다(`papermeister/ocr.py`의 `wrapper` 백엔드). 서버 교정을 데스크톱으로 받는 길(서버→데스크톱은 지금 없음)이 필요 없다.
- 하류(Info·References·Figures)가 처음부터 검토된 본문을 받는다. 서버에 새 단계·하류 순서 변경을 거의 안 해도 된다.
- 검토는 **OCR과 별개의 작업**이다(OCR JSON + PDF → 고친 JSON). 그래서:
  - Claude가 느리거나 멈춰도 OCR은 막히지 않는다.
  - 이미 OCR이 끝난 문서(서버 12,576편, 데스크톱 라이브러리)도 같은 엔드포인트로 백필한다.
  - OCR을 어디서 했든(RunPod serverless로 만든 옛 JSON 포함) 검토할 수 있다.

## wrapper `/tasks/review` API (ocrserver 쪽 구현)

기존 `/ocr`와 같은 비동기 Job 방식이고, wrapper의 작업 시스템(`/tasks/{kind}`, 옛 `/figures/{kind}`) 위에 얹는 얇은 입구다([`docs/WRAPPER_API.md`](../docs/WRAPPER_API.md)). 계약은 ocrserver가 `docs/WRAPPER_API.md`에 확정하고, 이 저장소 사본도 맞춘다.

### `POST /tasks/review`

`multipart/form-data`

| 필드 | 필수 | 설명 |
|---|---|---|
| `file` | ✓ | PDF |
| `ocr_json` | ✓ | 그 PDF의 OCR JSON(`/ocr` 결과와 같은 모양: `pages[].page`(0부터), `pages[].markdown`) |
| `client_id` | – | 호출자(헤더 `X-Client-ID`도 됨). 우선순위·사용량 계산에 쓴다 |
| `apply` | – | `true`(기본) 고친 JSON까지 돌려줌 / `false` 판정만(미리보기) |
| `priority` | – | `high`(사람이 올린 문서) / `normal` / `backfill` |
| `profile` | – | 규칙 묶음. 없으면 기본 규칙(일반 문서). PaperMeister는 `paleo`. 나중에 세분할 수 있는 값으로 둔다 |

- 응답 `200`: `{"job_id": "…", "status": "queued"}`.
- **판정 캐시(후보 단위)**:
  - 키 = (`pdf_sha256`, `page`(0부터), `old`, `cand`, `n`, `judge_version`). `n`은 그 쪽에서 `old`가 몇 번째로 나오는지다. `offset`은 앞쪽 공백·HTML에 따라 바뀌므로 키에 넣지 않는다.
  - 판정이 답하는 것은 "그 PDF 그 쪽에 인쇄된 단어"라 OCR JSON과 무관하다. JSON이 달라도(키 순서·공백만 달라도 sha256은 바뀐다) 후보 찾기(로컬, 비용 없음)만 다시 돌고 판정은 캐시에서 나온다. 재-OCR로 `old`가 달라지면 새로 판정한다 — 맞는 동작이다.
  - **버전을 나눈다**: `judge_version`(1차 거르기·Opus의 모델·온도·프롬프트, profile 포함)과 후보 거르개 버전. 거르개만 바꿀 때는 기존 판정을 재사용한다. 응답의 `review_version`은 둘과 profile을 함께 적는다.
  - 문서 단위 멱등(같은 PDF·같은 OCR JSON이면 끝난 결과를 바로 돌려줌)은 편의로만 남긴다.
- 백필 간격·하루 한도에 걸려도 받되 `status: "deferred"`, `retry_after`(초)를 준다 — 호출자가 기다릴지 검토 없이 갈지 정한다.

### `GET /tasks/review/{job_id}`

```json
{
  "job_id": "…", "status": "queued|processing|done|deferred|failed",
  "error": "",
  "review": {
    "review_version": "2026-12-15.1",
    "profile": "paleo",
    "models": {"screen": "Qwen4-35B-A3B-Q4_K_M", "final": "claude-opus-…"},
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

- `cost_usd`는 Opus(`claude -p`의 `total_cost_usd`) 몫만이다. Qwen4는 로컬이라 0.
- `status`(항목): `applied` / `kept`(OCR 유지) / `unreadable` / `unjudged`(판정 실패) / `stale`(적용 시 그 자리에 `old`가 없음).
- **`offset`·`new_offset`의 기준**: `pages[].markdown`(HTML div 포함) 안의 유니코드 코드포인트 위치.

### wrapper 안의 흐름

1. 후보 찾기 — 아래 "판정 규칙"의 신호와 거르개(profile에 따라).
2. 자르기 — 블록 bbox로 crop(≤1,100px면 블록 전체, 아니면 ±450px 띠, 긴 변 1,568px). 다시 읽기는 쪽 전체. 200 dpi. **렌더는 워커에서 한다** — wrapper의 PDF 렌더 전역 잠금(`_pdf_lock`)을 OCR과 나눠 쓰지 않게.
3. **1차 거르기 Qwen4**: 항목당 요청 하나(크롭 첨부), `/llm`, 온도 0, thinking 끔(`chat_template_kwargs.enable_thinking=false`), `response_format: json_object`, top_p 0.8·top_k 20·min_p 0·presence_penalty 1.5, **동시 1건**(`/llm` 슬롯 2개 중 하나는 다른 클라이언트 몫). 항목당 ~1.2초.
4. **Opus 최종**(1차 거르기가 "OCR 맞음"이 아닌 것 + `needs_opus`, 20건씩) → REREAD만 Opus 쪽 전체(5건씩). 호스트 워커의 `claude -p --model … --allowedTools Read --output-format json`(호스트에 Claude Code가 로그인돼 있어 컨테이너에 Claude CLI·토큰을 넣지 않는다).
5. `apply=true`면 아래 적용 규칙으로 고친 JSON을 만든다. 항목마다 고친 뒤 위치 `new_offset`도 준다(되돌리기용).
- **속도와 한도**:
  - `priority=high` → `normal` → `backfill` 순.
  - **백필 전용 전역 간격 `backfill_interval_s`**: 워커 수와 관계없이 전체에서 N초에 한 번만 backfill 항목을 claim한다(claim UPDATE 안에서 원자적으로 검사, `/tasks/worker/limit`로 변경). 단위는 **`claude -p` 호출 한 번**, 1분으로 시작. `high`·`normal`은 간격을 받지 않는다. Qwen4 호출은 간격에서 뺀다. (워커별 `min_interval_s`는 모든 kind 공통이라 이 용도로 쓰지 않는다.)
  - 하루 상한은 워커 쪽에서 강제한다(`budget_exhausted` 처리 확장). 값은 열린 것.
  - 속도 제한·로그인 오류는 실패로 치지 않고 기다린다(워커 paused). 판정 JSON이 깨지면 그 묶음 재시도 1회, 그래도 안 되면 항목을 `unjudged`로 두고 작업은 끝낸다.
- llmwrapper 요청 기록(`llm_requests`)에 `client_id`를 남겨 검토의 LLM 사용량을 따로 센다.

## 판정 규칙 (wrapper가 구현 — 파일럿에서 정한 것)

wrapper 저장소가 가진다. 아래는 파일럿(paleoserver `~/pm-ocr-fix/review_pilot/`의 `cand2.py`, `judge2.py`, `r2/qwen_screen.py`)에서 검증한 규칙을 옮긴 명세다. 코드를 나누지 않으므로 바꾸면 wrapper 쪽에서 버전을 올리고 이 절도 고친다.

- **후보(문서 안 일관성)**: 7자 이상 알파벳 단어 중 한 번만 나오는 것 ↔ 같은 문서에서 3번 이상 나오는 닮은 단어(첫 글자 같음, 길이 차 ≤2, 유사도 ≥0.85).
- **어형 거르개**: 접미사(`s es ed d ly al e n en er ing ion ions ic ical ae a um i us ally ness ment ments ity ies y ers ings ated ate ation`), -ise/-ize, -isation/-ization, -our/-or, ae/æ/e, 대소문자만 다른 것은 후보에서 뺀다(2차: 47% 제거, 실제 오류 손실 ~1%).
- **Opus로 반드시 보낼 것**(`needs_opus`):
  - 기본 규칙: 3자 이상 전부 대문자, **원본 OCR HTML**(`pages[].markdown`)에서 `<i>` 안(Chandra2는 기울임을 `<i>`로 남긴다 — 태그를 지운 문맥으로 판정하지 말 것).
  - `profile=paleo`: 대문자로 시작하고 학명 어미(`-idae -inae -oidea -acea -ida -ina -ella -ites -aspis -ops -urus …`). 나중에 학명 사전 신호도 여기.
- **프롬프트**: 문맥에서 단어를 `⟦ ⟧`로 표시, 보기 A/B 순서 무작위, 글자 그대로(대소문자·발음 부호·æ œ). 1차 거르기(Qwen4): A/B/NEITHER/NOT_VISIBLE + 받아 적기(JSON 객체 하나). Opus: A/B/NEITHER/REREAD("틀린 교정이 없는 것보다 나쁘다"). 다시 읽기: 쪽 전체, A/B/NEITHER/NOT_VISIBLE.
- **적용(Opus 판정만)**: 후보 맞음 → `cand`; NEITHER → `final_read`(단 `old`/`cand`와 유사도 ≥0.6, 빈 값·`<`·`&` 거부, 아니면 `unreadable`); OCR 맞음 → `kept`. 대소문자만 다른 교정도 적용. 그 자리에 `old`가 있을 때만 바꾸고 아니면 `stale`.
- **받아 적기 정리**(모든 판정 — 1차 거르기·Opus·다시 읽기, 12-15 사용자): 받아 적은 말에서 줄 끝 하이픈과 줄바꿈(`-\n`), 안의 공백, 앞뒤 문장부호(`. , ; : ( ) [ ] " '`)를 없앤 뒤 비교한다. 정리한 말이 `old`나 `cand`와 정확히 같으면 A/B 답보다 **받아 적은 쪽을 따른다**(답과 받아 적기가 어긋날 때). 발음 부호·대소문자·æ œ는 건드리지 않는다.
  - 근거(Qwen4 온도 0, 2차 파일럿 200건): Qwen4는 `encruster.`, `животные,`, `molé cules`, `isor-\nthids`처럼 형식까지 받아 적고, `verschiedener`는 받아 적기와 반대 보기를 골랐다. 정리하면 거르기만의 헛걸음이 24 → 19건으로 줄고, Opus로 넘기는 몫은 `<i>` 규칙까지 넣어 53.5% → **50.5%**다. 재현율은 97%(62/64, `needs_opus` 포함)로 Haiku(97%, 몫 50%)와 같다(결정 기록의 표).
- **받아 적기 검사**: 받아 적은 말이 `old`·`cand` 어느 쪽과도 유사도 <0.6이면 다른 곳을 읽은 것으로 보고 안 보임 처리.

## 이 저장소가 하는 일 (규칙 없음)

서버와 데스크톱은 판정 규칙을 모른다. 하는 일은 넷이다.

1. **부르기**: `/tasks/review` 제출·확인(OCR과 같은 제출/수거), `profile=paleo`.
2. **검사**(`papermeister/review_client.py`, 구현함): 보낸 본문에 `applied` 항목을 이쪽에서 직접 적용해 보고, 돌려받은 `ocr`의 모든 쪽이 그것과 **글자까지 같은지** 본다. 어긋나면 받지 않고 검토 없이 진행한다 — 계약이 어긋나도 본문이 망가지지 않게.
3. **저장**: 옛 JSON을 `.pre-review-<ts>`로 백업하고 고친 JSON을 쓴다. 판정 기록은 JSON 최상위 `review`가 원본이다.
4. **되돌리기**(구현함): `review.items`의 `new_offset`·`new`·`old`로 되돌린다 — 그 뒤의 다른 교정을 잃지 않는다. 검토 뒤 본문이 바뀌어 자리가 안 맞으면 거부하며, 그때는 백업 JSON이 있다.
- 계약 쪽은 **모르는 필드를 무시**하고, 필요한 필드(`ocr.pages`, `review.review_version`, `review.items[].{page,old,new,status}`)가 없으면 검토 없이 진행한다.

## 서버 (pm - paleoserver 구현)

### OCR과 Info 사이의 검토 단계 (구현함 — `pipeline/review_stage.py`, 배포 전·기본 꺼짐)

처음엔 `StageRun(OCR)`을 `submitted`로 둔 채 그 안에서 검토를 기다리게 하려 했다. 구현하며 **검토를 `StageRun` 한 줄(`stage='review'`)로 나눴다**(사용자 동의 12-15). 판정이 ocrserver 몫인 것은 그대로고, 이 줄에는 진행 상태만 적는다. 이유:

- 검토를 기다리는 문서가 OCR 자리(`PMSERVER_OCR_MAX_JOBS` 2)를 차지하지 않는다.
- 백필 문서는 OCR이 이미 `done`이라 어차피 따로 적을 곳이 필요하다. 새 문서와 백필을 한 길로 다룬다.
- OCR 실패와 검토 실패가 나뉘어 보인다.

흐름:

- OCR 결과가 오면 JSON을 쓰고 OCR 줄은 `done`, 문서의 `ocr_state`는 `running`으로 둔다. passage와 하류 단계는 아직 없다. 검토 줄을 `data.held_since`와 함께 넣는다.
- 검토를 제출한다(UPLOAD → `high`, 그 밖 `normal`, 백필 → `backfill`; `profile=paleo`). 새 문서와 백필이 각각 `PMSERVER_REVIEW_MAX_JOBS`(4)건까지 나간다.
- `done` → "검사"를 통과하면 백업(바뀐 곳이 있을 때)·고친 JSON·`save_passages`(하류 넣기)·`OcrReviewItem`.
- `PMSERVER_REVIEW_HOLD_HOURS`(6시간)를 넘기거나 검토가 없이 끝나면 **OCR 그대로 진행**하고, 검토 줄은 백필 우선순위로 바뀌어 이어 간다. 나가 있던 job의 답도 그대로 쓴다. `failed`·`expired`는 1시간 뒤 다시(3번까지), `cancelled`·4xx·검사 불통과는 `failed`로 끝난다.
- wrapper가 없으면 기다린다(시도로 세지 않음). 보낸 뒤 본문이 바뀌었으면 답을 버리고 다시 보낸다.
- `PMSERVER_REVIEW=off`(기본)면 지금과 똑같다. 도중에 끄면 기다리던 문서는 바로 진행한다.

### 기록과 백필

- `OcrReviewItem`(마이그레이션 1개): `document`, `review_version`, 그리고 API 항목의 필드들(`page`, `offset`, `bbox`, `old`, `cand`, `signal`, `italic`, `needs_opus`, `screen`, `screen_read`, `final`, `final_read`, `reread`, `new`, `status`), `created_at`. 목록·웹 표시·되돌리기용. JSON의 `review` 키가 원본이고 이 표는 그 거울이다.
- 문서의 검토 상태는 검토 `StageRun`이 말한다: 없음 = 묻지 않음, `data.version` = 검토함, `data.reverted` = 되돌림. 처음 설계의 `Document.ocr_review` 열은 두지 않는다 — 겹치는 정보이고, SQLite에서 그 열을 더하면 Django가 표를 다시 만들어 제목·저자 검색 트리거가 사라진다(테스트가 잡음).
- passage 재생성을 하류 넣기와 분리한 `rebuild_passages(doc, raw)` — 백필과 147 `fix_ocr_textlayer`가 같이 쓴다. **구현함**(148): 백업·도판 붙들기·쓰기까지 묶은 `ocr_stage.correct_text`를 부르면 된다.
- `manage.py review_backfill --limit N [--execute]` — OCR이 끝났는데 검토 줄이 없는 문서를 `priority=backfill`로 제출하고, 받으면 백업·쓰기·`rebuild_passages`. 하류는:
  - **References는 다시 뽑는다** — 검토로 바뀐 곳(`applied` ≥ 1)이 있을 때, References 단계에 `backfill` 우선순위로(Qwen을 쓰므로 천천히). 다시 뽑은 것이 비었거나 일부뿐이면 있던 목록을 그대로 둔다.
  - Info는 그대로.
  - **도판은 재검출·재분할 없이 캡션 글자만** 같은 교정(`applied`의 `old`→`new`, 정확히 한 번 나오는 곳만, LLM 재호출 없음)을 반영한다. 캡션에서 온 항목(엔트리)의 학명도 같은 규칙. 대상 필드는 구현 때 정한다.
  - **도판 재조립 막기**: `figs_stage`는 OCR 본문이 바뀐 문서가 다시 열리면 재조립한다(`enqueue(…, reopen=True)`). 백필 때 reopen하지 않는 것에 더해, 나중에 다른 이유로 열려도 재검출을 요청하지 않게 한다. **구현함**([148](./20261215_148_Corrected_Text_Keeps_The_Figures.md)): 도판 단계가 교정 전 본문(백업 JSON)을 계속 읽는다(`figs_stage.hold_text`). 가져온 문서 9,559편은 digest 기록이 없어 digest 유지만으로는 안 됐다. 백업을 지우면 안 된다. wrapper에 요청할 것은 없다.
- `manage.py review_ocr --docs N,… [--execute]` — 한 문서를 동기로. 기본은 `apply=false`로 미리보기 TSV(`<data>/review_<doc>_<ts>.tsv`).
- `manage.py review_revert --docs … [--execute]` — `review.items`로 되돌리고 passage 재생성, 캡션도 되돌리고 References는 다시 뽑는다.
- 웹(나중): Metadata 탭 "OCR 교정 N" — 전/후, 판정, 항목 되돌리기.
- 파일은 app 사용자로 쓴다(147의 500 사고).
- wrapper가 부르는 옛 `/figures/…` 경로(`figure_lane`, `figure_queue`, `figs_stage`)는 별칭으로 계속 되므로 당장 옮길 필요는 없다. 옮기면 별칭을 걷을 수 있다.

## 데스크톱 (pm - paleoserver 구현)

**구현함(12-15, [150](./20261215_150_OCR_Review_On_The_Desktop.md), 이 세션 — 사용자 요청)** — 이름은 "OCR review"로 바꿨다(`papermeister/ocr_review.py`, `scripts/ocr_review.py`, 백업 `.pre-ocr-review-<ts>`). 아래 본문과 다른 점: 도판은 백업 본문에 붙들지 않고 **키를 새 본문으로 옮긴다**(캐시 JSON이 Zotero로 다른 기계에 가고 백업은 안 가서), 캡션은 **교정된 자리의 앞뒤 글자가 캡션에 있을 때만** 바꾸고 되돌리기는 바꾼 것을 기록(`ocr_review_figures`)해서 한다, References는 자동으로 다시 뽑지 않고 목록만 남긴다.

- `ocr.py`의 wrapper 경로: OCR이 끝나면 `/tasks/review`를 부른다(`profile=paleo`, pref `ocr_review`, wrapper 백엔드에서 기본 켬). 고친 JSON(최상위 `review` 포함)을 캐시에 쓰고 passage를 만든다. 검토가 안 되면(꺼짐, deferred, 시간 초과) 지금처럼 OCR만으로 진행하고 나중 백필 대상.
- 백필: `scripts/review_ocr.py --hashes … | --all [--execute]` — 캐시 JSON + PDF를 `/tasks/review`로, 받으면 백업(`.pre-review-<ts>`)·캐시·passage·Zotero 사이블링 JSON(147의 데스크톱 스크립트와 같은 길). 데스크톱은 따로 표를 두지 않고 JSON의 `review`를 읽는다. 도판·References 처리는 서버와 같은 원칙(도판 그대로·캡션만, References 재추출).
- 서버와 데스크톱이 같은 PDF를 보내면 wrapper의 **후보 단위 판정 캐시**로 같은 후보는 **한 번만 판정**된다(비용도 한 번). OCR JSON의 바이트가 달라도 된다.

## 규모와 비용 (2차 파일럿 수치 기준, 확인 전)

- 편당 후보 ~25(중앙값 11), 실제 교정 ~8/편. 1차 거르기는 로컬 Qwen4라 Claude 비용 0, 항목당 ~1.2초(편당 ~30초, 동시 1건이면 하루 ~2,800편 — 백필 속도는 Opus 간격이 정한다).
- Opus: 후보의 ~50%가 넘어간다(`needs_opus` 포함). 문서 안에서만 20건씩 묶으면 대개 편당 판정 1번 + 다시 읽기 ~1번 → **편당 ~2번**.
- 서버 백필 12,576편: 1분에 호출 한 번이면 **~18일**(쉬지 않고 돌 때). `claude -p`라 연구실 구독 사용량으로 나가며, 위키·조수 채팅과 한도를 나눠 쓴다. 비용 환산은 첫 운영 뒤 `total_cost_usd`로 다시 잰다(옛 어림: Haiku 포함 편당 ~$0.3, 전체 ~$3,800 상당 — Haiku 몫이 빠져 조금 낮아진다).
- 새 문서는 간격을 받지 않는다. OCR 속도(~430편/일)를 따라가려면 Opus 호출 ~860번/일. 한도에 걸리면 `HOLD_HOURS` 넘은 문서가 검토 없이 지나가 백필로 간다.

## 결정 기록

### 정한 것 (사용자, 12-15 오전 — 처음 구성)

- 판정 구성: 규칙(어형 거르개) → Haiku 거르기 → Opus 최종 판정 → Opus가 미심쩍으면 쪽 전체로 다시 읽기. (1차 거르기는 오후에 Qwen4로 바뀜.)
- 학명으로 보이는 단어와 대문자 단어는 Haiku가 "OCR 맞음"이라 해도 Opus로 보낸다.
  - 2차 파일럿에 대 보면: Opus가 보는 몫 38% → ~49%, Haiku가 놓친 실제 오류 5건 중 3건(`Cyrtiniinae`, `ILLAENICAIE`, `CRICKMAX`)을 되찾아 재현율 ~92% → ~97%. 남는 놓침은 보통 단어(`archaeabacteria`, `lamellosse`)다.
- 검토는 OCR 쪽에 둔다 — wrapper가 `POST /review`를 제공하고(오후에 `/tasks/review`로), 서버와 데스크톱이 그것을 부른다.
- 판정 규칙은 wrapper가 전부 가진다. 공유하는 것은 계약과 버전 값뿐이다.

### 정한 것 (사용자, 12-15 오후)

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

### 정한 것 (사용자, 12-15 저녁)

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

### ocrserver 쪽 검토 의견 (12-15, ocrserver - ocrserver 세션)

방향(검토는 OCR 쪽, 계약만 공유, 백업·되돌리기, `apply=false` 미리보기, 계약이 어긋나면 검토 없이 진행)은 동의. 아래 제안은 12-15에 모두 정리됐다: 1·4·6은 받아들였고(본문에 반영), 2는 Qwen4 확정, 3은 `claude -p` + 속도 조절로 정했다(API Batches 비교 안 함), 5는 "도판은 그대로, 캡션만"으로 정했다.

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

### ocrserver 구현 메모 (12-15, ocrserver - ocrserver 세션)

- 테스트 요청은 서버 로그로도 확인됐다: 이미지 요청 405건, 오류 0, 평균 1.17초.
- **1차 거르기(Qwen4)는 동시 1건으로 묶는다.** `/llm` 슬롯이 2개뿐이라, 백필은 슬롯 하나만 쓰고 다른 하나는 다른 클라이언트(참고문헌 파이프라인·조수)가 늘 쓸 수 있게 한다.
- **llmwrapper 요청 기록(`llm_requests`)에 `client_id`를 남긴다.** 지금은 그 칸이 없다. `X-Client-ID`를 기록해 검토가 LLM을 얼마나 쓰는지 따로 센다.

## 순서

- ~~Qwen4로 2차 파일럿 200건 재판정~~ — 끝(12-15). 1차 거르기 Qwen4(온도 0) 확정. 비용 경로도 정했다(백필은 `claude -p` + 속도 조절). `<i>` 규칙 재측정도 끝(Opus 몫 50.5%).
1. (ocrserver — **ocrserver - ocrserver 세션**, 사용자 12-15) `/tasks`로 경로 이름 바꾸기(`/figures` 별칭 유지) + `review` kind + 1차 거르기 Qwen4 + 워커 Opus 엔진(`claude -p`) + `backfill_interval_s` + `profile` + 워커 렌더 + `llm_requests.client_id` + `/tasks/review` 입구 + 판정 규칙 — 계약은 ocrserver `docs/WRAPPER_API.md`의 `/tasks/review` 절로 확정하고, 이 저장소 사본도 맞춘다.
2. (이 저장소 — **pm - paleoserver 세션**, 사용자 12-15) `review_ocr`로 서버 20편 미리보기(`apply=false`) → 사람이 TSV 확인 → 파일럿 판정과 비교.
3. (서버 — pm - paleoserver) OCR 단계 이어 붙이기, 검사, `OcrReviewItem`, `rebuild_passages` 분리, 백필·되돌리기 명령, 백필 문서의 도판 재조립 막기·캡션 반영·References 재추출 → 배포(사용자 승인), 새 문서에 켜기.
   - 계약과 무관해 미리 할 수 있는 것: `rebuild_passages` 분리, 도판 재조립 막기.
4. (서버 — pm - paleoserver) 백필 — 1분 간격으로 시작, 계정 사용량을 보며 조절.
5. ~~(데스크톱 — pm - paleoserver) `ocr.py` 연결 + `scripts/review_ocr.py` 백필.~~ — 구현함(12-15, [150](./20261215_150_OCR_Review_On_The_Desktop.md), 프로세스 창·`process_paper_file` + `scripts/ocr_review.py`).

## 열린 것

- 하루 상한 값(연구실 계정 사용량을 위키·조수 채팅과 나눠 씀). 워커 쪽에서 강제한다.
- 후보 신호 넓히기(학명 사전 — trilobase/SCODA + 라이브러리에서 확인된 이름; 쪽 이상 징후 → 재-OCR). `signal` 필드로 넓힌다. 학명 사전은 `profile=paleo` 몫.
- `paleo` 세분의 모양(분류군·언어별 등) — 필요해질 때.
- 캡션 반영의 대상 필드(서버 `Figure` 캡션·엔트리, 데스크톱 `Figure`) — 구현 때.
- 옛 `/figures` 별칭을 언제 걷을지 — 이 저장소 호출을 `/tasks`로 옮긴 뒤.
- (해결) ocrserver의 Claude 로그인 준비 — 호스트 워커가 이미 로그인된 `claude -p`를 써서 필요 없다.
