# 139 — 데스크톱 동기화가 PC에서 만든 결과도 싣는다 (서버 0.24.0)

137의 3단계다. 12-13에 사용자가 결정했다(137 "이어서", 138 "남은 일").

## 배경

- 서버는 12-08 일회성 가져오기(`importer.py`, 11-29 DB 사본)로 데스크톱의 OCR·Info·References·도판을 받았다.
- 그 뒤로 데스크톱에서 먼저 처리한 문서는 서버가 처음부터 다시 처리한다. RunPod OCR 값을 두 번 내고, 하루에 몇 건밖에 못 하는 도판 서버에 같은 것을 두 번 묻는다.
- 서버가 Zotero에서 직접 가져오는 방식은 이 결과를 실어 나를 수 없다. 그래서 데스크톱 동기화가 싣는다(137 논의).

### 지금 차이

데스크톱이 11-29 이후에 결과를 만든 PDF 1,459개를 서버의 문서 API로 하나씩 확인했다(읽기만).

| 단계 | 데스크톱이 11-29 이후에 만든 것 | 서버 상태 |
|---|---|---|
| OCR | 1,020 | done 1,001, pending 19 |
| Info | 460 | done 441, pending 19 |
| References | 19 | pending 19 |
| 도판 | 965 | done 946, pending 19 |

- 빈 곳은 19개 문서뿐이다. 오늘(12-13) 동기화로 올라간 PDF이고, 서버는 네 단계 모두 pending이다.
- 데스크톱에는 19개 모두 OCR·Info·끝난 References·도판이 있다. gzip으로 합쳐 713 KB다.
- 나머지는 서버가 이미 가지고 있다(가져오기, 또는 서버가 직접 처리).
- 그러니 지금 당장 아끼는 것은 19건이다. 앞으로 데스크톱에서 먼저 처리하는 논문마다 같은 일이 생기므로 길이 필요하다.

## 규칙: 서버에 없는 것만

서버는 단계마다 자기 결과가 없고 만드는 중도 아닐 때만 데스크톱 결과를 받는다(`library/results.py`).

- **열린 단계**: StageRun이 없거나 `pending`·`failed`·`gave_up`인 단계.
  - `done`은 서버 것이 있다.
  - `submitted`는 OCR이나 도판 작업이 나가 있어 답이 오는 중이다.
- **References**: 데스크톱의 파싱이 PARTIAL(`references_checked` 없음)이면, 서버에 이미 행이 있을 때 바꾸지 않는다. 끝난 파싱은 바꾼다.
  - 상태는 가져오기와 같게 읽는다. 끝났으면 `done`이다. PARTIAL은 시도 횟수를 이어받아 `pending`이고, 3번이면 `gave_up`이다.
- **도판은 서버의 OCR이 데스크톱 것일 때만 받는다.** 도판 행의 블록과 상자는 OCR 레이아웃을 가리키기 때문이다.
  - 데스크톱 OCR은 같은 요청으로 오는 것이거나, 가져오기나 앞선 동기화로 온 것(`source` `import`·`desktop`)이다.
  - 서버에 도판 행이 하나라도 있으면 받지 않는다(가져오기와 같다).
- 받은 것은 가져오기와 같이 저장한다. 행의 `origin`은 `import`(데스크톱에서 만듦)이고, 단계의 `source`는 `desktop`(동기화로 옴)이다.
  - 도판 단계는 가져오기처럼 `done`으로 둔다. 데스크톱에서 캡션 연결이 덜 된 도판은 서버에서도 덜 된 채로 남는다.
- 내 문서만 받는다. 내 소스 중 하나에 파일이 있는 문서다(`visible_documents(user, MINE)`).

## 서버 0.24.0

- `POST /api/v1/results/wanted`: `{"sha256": [...]}`(5,000개까지)를 받아 `{"wanted": {sha256: [단계…]}}`로 답한다.
- `PUT /api/v1/documents/{sha256}/results`: 문서 하나의 결과를 받는다(JSON, gzip 가능). 모양은 `{"ocr", "info", "refs", "figs"}`이고, 일부만 보내도 된다.
  - 받을 때 단계마다 다시 확인한다. 순서는 OCR → Info → References → 도판이고, 뒤 단계가 앞 단계를 읽기 때문이다.
  - 답은 단계마다 `saved`, `kept`(서버 것이 있거나 만드는 중), `rejected: …` 중 하나다.
  - OCR은 쓰기 전에 본문이 있는지 먼저 본다. 거절된 JSON이 이미 있는 JSON을 덮어쓰면 안 되기 때문이다.
  - JSON은 passage보다 먼저 쓴다. passage를 저장하면 Info·References·도판 단계가 큐에 들어가고, 그 단계들이 JSON을 읽는다.
- References는 `refs.save`로 저장한다. 서버의 References 단계가 쓰는 길이고, 저장하면서 서버 전체 문서에 대해 해결(resolve)한다.
- `info_stage.save_extraction`에 `run_source`를 더했다. 단계의 source를 `desktop`으로 남기기 위해서다.
- **코어 `papermeister/desktop_rows.py`(신규)**: 데스크톱 DB에서 결과 행을 읽는 코드다.
  - 열 목록과 문서 하나씩 읽는 함수(`info_rows`·`refs_of`·`figures_of`·`result_hashes`)가 있다. `importer.py`의 열 목록과 `_figure_files`가 여기로 왔다.
  - 가져오기와 동기화가 같은 모양의 행을 주고받는다. 순수 sqlite3라 서버 이미지에서도 import된다(`test_core_imports`에 추가).
  - 도판 행 변환(`figure_fields`·`child_fields`)은 `importer.py`에서 함수로 나눠 두 곳이 같이 쓴다.

## 데스크톱

`desktop/services/server_results.py`(신규)를 만들었다. `server_sync.sync()`가 라이브러리 동기화 뒤에 부른다.

1. 결과가 있는 PDF의 해시를 모은다. OCR이 끝났고 휴지통에 없는 PDF와, Info가 있는 PDF다. 실제 라이브러리에서 10,795개다.
2. 서버에 `results/wanted`로 묻는다.
3. 원하는 문서마다 가진 것을 실어 하나씩 보낸다. 문서 하나가 실패해도 나머지는 계속 보낸다.

- **OCR JSON 찾기**: 파일 이름이 `{PDF 이름}.{hash[:8]}.json`이라 앞 8자로만 찾는다.
  - 앞 8자가 같은 다른 PDF가 이 라이브러리에 있으면, 이 PDF 이름으로 된 파일만 받는다. 그런 파일이 없으면 OCR을 보내지 않는다. 다른 바이트의 OCR이 올라가면 안 되기 때문이다.
  - 지금 라이브러리에 앞 8자가 겹치는 PDF는 없다. 11,000개 규모면 생길 확률이 1%쯤이다.
- **결과 단계는 라이브러리 동기화를 실패로 만들지 않는다.** 오류가 나면 보고서에 적힌다.
  - 0.24 전 서버는 `results/wanted`가 404다. 이때는 "이 서버는 결과를 받지 않는다"라고만 적는다.
- 대화상자 로그에 한 줄이 더 나온다. 예: `Results: the server wanted 19 documents, we had results for 19; it took OCR 19, Info 19, References 19, Figures 19`. 거절과 실패는 그 아래에 10개까지 나온다.
- pmsync `Server`에 `results_wanted`(5,000개씩)·`put_results`(gzip)를 더했다. `Report`에 `results` 칸이 생겼다(pmsync 자체는 채우지 않는다). pmsync는 아직 태그하지 않은 0.3.0 그대로다.

## 테스트

- 서버 `tests/test_results.py` 7개를 더했다.
  - 원하는 단계: 내 문서의 열린 단계만 나온다. 서버가 직접 OCR한 문서에는 도판을 묻지 않는다. OCR 작업이 나가 있으면 OCR을 묻지 않는다. 남의 문서는 빠진다.
  - 네 단계가 모두 들어와 닫힌다.
    - passage·JSON·Info(origin import)·References(해결 포함)·도판(이어짐·항목·패널)이 저장된다.
    - 다시 묻지 않고, 다시 보내면 모두 `kept`다.
  - 서버가 만든 것이나 만드는 중인 것은 그대로 둔다.
  - PARTIAL은 서버 행을 바꾸지 않는다. 끝난 파싱은 바꾼다.
  - 행이 없을 때의 PARTIAL은 `pending`으로 시도 횟수를 이어받는다.
  - 빈 OCR은 거절하고 아무것도 쓰지 않는다. 잘못된 본문은 400, 남의 문서는 404다.
  - 실제 서버를 띄워 pmsync 클라이언트로 묻고 보낸다(나눠 묻기, gzip).
- 데스크톱 `tests/test_server_results.py` 5개를 더했다. 실제 데스크톱 스키마를 쓴다.
  - 가져오기 모양으로 올라간다.
  - 원하는 단계만 가고, 보낼 것이 없으면 보내지 않는다.
  - 앞 8자가 겹칠 때의 OCR 파일 고르기.
  - 한 문서의 실패가 나머지를 막지 않는다.
  - 옛 서버.
- `test_server_sync_dialog.py`에 결과 줄 로그 테스트를 더했다.
- 서버 249 passed, 데스크톱 739 passed(1 skipped), ruff 깨끗.

## 배포 뒤: 0.24.1 `refs:finished`

사용자가 0.24.0을 배포했다. 실제 서버에 `results/wanted`만 물어봤다(읽기만, 아무것도 보내지 않음).

- 결과가 있는 데스크톱 PDF 10,795개를 물었고, 서버가 원한 문서는 49개였다.
- 19개는 위의 그 문서다. 네 단계를 모두 원했고, 데스크톱에 모두 있다.
- 30개는 References만 원했다.
  - 모두 데스크톱 파싱이 PARTIAL로 세 번 만에 포기된 문서다.
  - 서버 쪽도 포기했고(`gave_up`) 행이 있다.
  - 서버는 PARTIAL로 자기 행을 바꾸지 않으므로 `kept`라고 답할 것이다. 그런데도 동기화할 때마다 30개를 보내게 된다.
- **고침(서버 0.24.1)**: 서버에 References 행이 있으면 `wanted`가 그 단계를 `refs:finished`로 알린다. 데스크톱은 끝난 파싱일 때만 보낸다.
  - 0.24.0 데스크톱 코드는 `refs:finished`를 모르므로 그 문서에는 References를 보내지 않는다. 그 경우에도 해가 없다.
- 테스트
  - 서버: 원하는 단계 테스트에 "서버 행이 있는 gave_up" 문서를 더했다.
  - 데스크톱: `test_where_the_server_has_references_only_a_finished_parse_goes`를 더했다. 끝난 파싱은 가고, PARTIAL은 보내지 않는다.

## 0.24.1 배포 뒤 첫 동기화, 그리고 0.24.2

사용자가 0.24.1을 배포했다. 데스크톱 서비스(`server_sync.sync`, 앱의 Sync 버튼과 같은 길)로 동기화했다.

- 라이브러리는 10,947개 모두 그대로였다. 15초 걸렸다.
- 결과 단계는 11초 걸렸다.
  - 서버가 원한 문서는 49개였고, 데스크톱이 보낼 것이 있던 문서는 19개였다. 나머지 30개는 `refs:finished`인데 데스크톱 파싱이 PARTIAL이라 보내지 않았다.
  - 서버가 받은 것: OCR 19, Info 19, References 19, 도판 18. 거절 0, 실패 0.
  - 19개 모두 표시 서지의 최신 Info가 데스크톱 것이다(`origin` import).
  - 서버 도판 API의 개수가 데스크톱보다 적은 문서가 있다. API가 dismissed 행을 빼고 보여 주기 때문이다. 행은 모두 넘어갔다.
- **도판 1개(ef13dc140e, Evaluation of Low-Temperature Cooking…)는 서버가 먼저 가져갔다.**
  - 한 요청 안에서 OCR을 저장하면 서버의 도판 단계가 `pending`으로 열린다.
  - References 해결(서버 전체 색인)에 몇 초가 걸리는 사이, 도판 워커가 그 문서를 집어 조립하고 도판 서버에 작업을 냈다.
  - 그래서 데스크톱 도판은 `kept`가 됐다. 그 문서는 서버가 직접 처리한다(도판 서버 1건).
- **고침(서버 0.24.2)**
  - `results.apply`가 문서 하나를 한 트랜잭션으로 저장한다. 워커는 OCR만 끝난 중간 상태를 볼 수 없다.
  - 잠금은 문서 하나를 저장하는 동안이다. 몇 초 정도이고, busy timeout 20초 안이다.
  - Info 단계도 Qwen 답을 받은 뒤 실행 상태를 다시 본다. 그사이 데스크톱 Info가 와서 끝났으면 버린다(`stale`).
    그러지 않으면 더 새 행인 서버 것이 표시 서지에서 데스크톱 것을 덮는다. References 단계는 이미 이렇게 했다.
- 테스트
  - `test_one_documents_results_go_in_together_or_not_at_all`: References 저장이 실패하면 OCR·Info도 들어가지 않는다.
  - `test_an_answer_for_a_run_a_desktop_finished_meanwhile_is_dropped`: Qwen이 읽는 사이 데스크톱 Info가 오면 서버 답을 버린다.
  - 둘 다 옛 코드에서 실패한다. 서버 251 passed.

## 남은 일

- **paleoserver에 0.24.2를 배포한다**(사용자, 다른 계정).
