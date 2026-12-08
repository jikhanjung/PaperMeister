# 133 — 서버 S8: 도판 (2026-12-08)

[P01](./20261207_P01_Server_Version_Plan.md)의 S8이다. 서버 0.9.0.

## 코어 분리 (`de0ea2d`, `e1f7263` — 데스크톱 동작은 그대로)

- 판정 모듈(`figure_store`·`figure_link`·`figure_panels`·`figure_detect`·`figure_review`)이 ORM을 import하지 않는다.
  - 행은 필드 이름으로 읽고 `row.save()`로 쓴다. 이것은 peewee와 Django에 다 있다.
  - 달랐던 것은 `FigureStore` 하나로 모았다. 트랜잭션, 주인의 행, 새 행, 항목·패널 갈아 끼우기다. 기본은 `PeeweeStore`라 데스크톱 호출부는 그대로다.
  - 행은 `ordered_entries()`·`ordered_panels()`를 준다.
- `figure_link.pages_from_ocr(data)`: 도판 단계가 읽는 쪽 목록을 뽑는다. 빈 쪽은 채우지 않고 건너뛴다.
  - 서버 `page_texts`는 빈 쪽을 채우므로 그대로 쓰면 digest와 키가 데스크톱과 어긋난다.
- 데스크톱 테스트 708개가 통과했고, `test_core_imports`에 도판 모듈 7개를 더했다.

## 서버

- **모델**: `Figure`·`FigureEntry`·`FigurePanel`을 Document에 단다. 필드와 값의 꼴은 데스크톱 것이다.
  - 키가 `bbox_page_1000`을 저장된 문자열로 비교하므로 JSON 필드도 텍스트로 둔다.
  - `Document.hash`는 sha256이다. 코어는 PaperFile 자리에 Document를 받는다.
  - 서버는 PDF 하나에 Document 하나라, 데스크톱의 사이블링 복사(`propagate_link`)가 필요 없다.
- **단계**(`pipeline/figs_stage.py`): OCR 저장 때 큐에 들어간다(재OCR이면 다시 연다).
  1. 텍스트 digest가 새것이면 규칙으로 조립한다.
  2. detect → link → panels 중 할 일이 있는 첫 단계를 작업 하나로 낸다. PDF와 작업 폴더를 먼저 올린다.
  3. 작업이 끝나면 데스크톱의 검사로 반영하고 다음으로 간다. 할 일이 없으면 done이다.
- **멈추는 장치**:
  - 이미 답을 받은 요청은 다시 내지 않는다(`StageRun.data['asked']`, 데스크톱 큐의 `asked`).
  - 답이 하나도 없는 작업은 시도로 센다. 세 번이면 gave_up이다.
  - 서버가 꺼져 있으면 10분 기다린다.
  - 작업을 낸 문서는 `PMSERVER_FIGS_MAX_JOBS`(2)개까지다. 200쪽을 넘으면 조립만 한다.
- **가져오기** `--only figs`: 데스크톱 행을 필드 그대로 들여온다. continuation은 다시 잇는다.
  - 같은 PDF의 행이 여러 벌이면 캡션이 가장 많은 쪽을 쓴다.
  - 들어온 문서는 done이고, 나머지 OCR된 문서는 큐에 넣는다.
- **화면·API**:
  - Figures 탭(40개씩): PDF에서 잘라 낸 도판 위에 패널 상자와 라벨을 그리고, 옆에 캡션과 항목·표본번호를 둔다.
    상자와 항목은 hover로 서로 강조된다. 상자는 옅은 한 색이고, 강조는 hover한 것만 노랑이다(가이드 §8).
  - 목록에 Figs 배지를 달았고, API는 `/documents/{sha}/figures`다.

## 운영

- 가져오기(3분 56초): 문서 9,542개, 도판 104,421, 항목 349,102, 패널 331,256을 들였다. 97개 해시는 서버에 문서가 없다(낡은 해시). 1,214개 문서가 큐에 들어갔다.
  - 큐에 들어간 문서는 대부분 조립 0개로 곧 done이다. 200쪽 넘는 것은 조립만 했다.
- **끝 조건**: doc 6407(Fortey & Chatterton, "A Devonian Trilobite with an Eyeshade")의 가져온 행을 지우고 서버에서 처음부터 돌렸다.
  - 조립 → 캡션(19:32 냄, 19:34 반영) → 패널(19:36 반영)까지 5분이 걸렸다.
  - 데스크톱 결과와 비교하면: 상자는 같다. 캡션은 글자까지 같다. 항목 A–E가 같다. 패널 5개는 상자가 ±1‰ 안에서 같고 항목 연결이 같다.
  - 데스크톱 결과는 `/data/pmserver/data/import/figs-6407-desktop.json`에 남겼다.
- 데스크톱에 도판이 없던 서버 문서 10734도 조립 6 → 캡션 6 → 패널로 갔다.

## 남은 것

- 사람의 검수·수정(잠금, 접기)은 서버 화면에 없다. 원본은 여전히 데스크톱이다.
- 서버가 처리한 도판을 데스크톱으로 돌려보내는 길은 없다(P01 "그 뒤").
