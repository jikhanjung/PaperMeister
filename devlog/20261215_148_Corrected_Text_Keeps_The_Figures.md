# 148 — 본문을 고쳐도 도판은 그대로 (OCR 검토 준비)

[P03](./20261215_P03_OCR_Review_Design.md)의 이 저장소 쪽(순서 2~5) 가운데 wrapper 계약과 무관한 두 가지를 먼저 했다. 배포 전이고, 서버 데이터는 바꾸지 않았다.

## passage 재생성 분리 (`pipeline/ocr_stage.py`)

- `rebuild_passages(doc, raw)` — passage만 바꾼다. 하류 단계를 넣지 않고 상태도 건드리지 않는다. DB가 바쁘면 기다렸다 다시 한다(147 명령에 있던 것).
- `correct_text(doc, raw, backup=…)` — 고친 본문을 넣는 한 길: 빈 본문 거부 → 옛 JSON 백업(`<sha>.json.<backup>`) → 도판 붙들기(아래) → JSON 쓰기 → `rebuild_passages`.
- 새 OCR 결과는 지금처럼 `save_passages`(하류를 넣는다). `fix_ocr_textlayer`는 `correct_text`를 쓰게 바꿨다.

## 도판 재조립 막기 (`pipeline/figs_stage.py`)

- 도판 단계는 본문 digest가 바뀌면 다시 조립하고 다시 묻는다. 본문을 고친 문서가 다른 이유로 다시 열리면 이 일이 일어난다.
- **"옛 digest를 유지"만으로는 안 된다.** 도판이 끝난 12,835편 중 9,559편(데스크톱에서 가져온 것)은 `StageRun.data`에 digest가 아예 없다. 또 digest만 옛것이면 요청에 딸린 쪽 글(작업 폴더)과 어긋난다.
- 그래서 **도판 단계가 교정 전 본문을 계속 읽게** 했다. `hold_text`가 도판을 만든 본문과 digest가 같은 백업을 찾아 `data['held'] = {'file': 백업 이름, 'text': 고친 본문의 digest}`를 남기고, `text_for(run)`이 그 백업의 쪽을 돌려준다.
  - digest가 없는 가져온 문서는 가장 오래된 백업(교정 전 본문)으로 본다.
  - 여러 번 고쳐도 처음 본문에 붙어 있다.
  - 진짜 재-OCR은 digest가 달라 저절로 풀리고, 지금처럼 다시 조립한다.
  - 이미 나간 도판 작업의 답은 물어본 때의 본문으로 받는다.
  - 조립한 적 없는 문서는 붙들지 않는다(고친 본문을 읽으면 된다).
  - 백업이 없어졌으면 도판을 그대로 두고 끝낸다(`error`에 `held: …`).
- 그러므로 **`.pre-review-*`·`.pre-textlayer-*` 백업은 지우면 안 된다.**

## 확인

- 서버 테스트 281개 통과(새 7개), ruff 통과. 0.29.5 이미지에 작업 트리를 넣어 돌렸다.

## 남은 일

- 배포(사용자 승인). 그 뒤 Treatise 두 편(8766, 10809)은 이 장치가 생기기 전에 고쳤으므로 `docker exec -u app … fix_ocr_textlayer --docs 8766,10809 --execute`를 한 번 돌려 도판을 붙든다. 본문이 이미 고쳐져 있으면 본문은 쓰지 않는다. 먼저 dry run으로 바뀌는 쪽이 0인지 본다.
- `review_backfill`은 도판 작업이 진행 중인 문서를 뒤로 미룬다 — worker가 같은 `StageRun.data`를 쓰는 중이면 `held`가 덮일 수 있다.
- 캡션 글자 반영, 데스크톱의 같은 장치(`figure_pipeline`·`figure_queue`도 본문 digest로 판단한다)는 P03 순서 3·5에서.
- 나머지는 ocrserver의 `/tasks/review` 계약이 확정된 뒤.
