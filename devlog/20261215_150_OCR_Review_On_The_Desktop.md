# 150 — 데스크톱 OCR 검토 (P03 순서 5)

[P03](./20261215_P03_OCR_Review_Design.md)의 데스크톱 몫을 구현했다. 판정 규칙은 없다. wrapper의 `/tasks/review`를 부르고, 돌려받은 JSON을 서버와 같은 `papermeister/review_client.py`로 검사하고, 쓴다.

**이름은 "OCR review"로 적는다**(사용자 12-15: 그냥 review라고 하지 말 것). 이번에 새로 만든 것은 모두 그렇게 불렀다:

- 모듈 `papermeister/ocr_review.py`, 스크립트 `scripts/ocr_review.py`
- pref `ocr_review`·`ocr_review_wait_minutes`
- 백업 `.pre-ocr-review-<ts>`·`.pre-ocr-review-revert-<ts>`
- JSON 최상위 키 `ocr_review_figures`·`ocr_review_reverted`
- 로그 `ocr_review*.{log,tsv,txt}`

이미 배포된 서버 쪽 이름(`review_client`, `review_stage`, `review_backfill`, StageRun `review`)은 그대로 두었다. 고치려면 서버 배포가 따른다.

## 새 OCR 결과 — 처리 전에 검토

- **프로세스 창**(`ui/process_window.py` wrapper 파이프라인):
  - OCR 잡이 끝나면 원본 OCR을 먼저 캐시에 쓰고, `priority=high`·`profile=paleo`로 검토를 제출한다.
  - 검토가 끝날 때까지 파일은 `processed`가 아니다. 그래서 도판 단계(`figure_file_filter`는 processed만 고른다)와 Info가 읽지 않는다.
  - 검토 목록은 OCR 대기열과 따로 폴링한다. 검토를 기다리느라 OCR 큐가 서지 않는다.
  - 결과가 오면 검사를 통과한 JSON을 쓰고(바뀐 곳이 있으면 원본을 `.pre-ocr-review-<ts>`로 둔다) 평소처럼 처리한다.
  - 실패했거나 `ocr_review_wait_minutes`(기본 30분)를 넘기면 OCR 그대로 처리하고, 백필로 넘긴다.
  - 취소하면 검토 중이던 파일은 OCR 그대로 처리한다. pending으로 남겨 두지 않는다.
  - 앱이 꺼져도 OCR은 캐시에 있다. 다음 실행이 그것으로 처리하고, 검토는 백필이 한다.
- **CLI·`process_paper_file`**: 같은 일을 동기로 한다(`_review_new_ocr`).
- Preferences → OCR → Wrapper API 아래에 체크박스를 두었다(기본 켬). wrapper가 아닌 백엔드에서는 꺼진다.

## 옛 OCR 결과 — `scripts/ocr_review.py`

- 대상: processed PDF 중 캐시가 있는 것. 캐시 크기가 작은 것부터 한 편씩 `priority=backfill`로 보낸다(서버 `review_backfill.sh`와 같은 방식).
- 받으면 `correct_existing`이 다음을 한다:
  - 백업 → passage 재생성 → 도판 옮기기(아래) → JSON 쓰기. JSON은 DB 트랜잭션 안에서 마지막에 쓴다 — 쓰기가 실패하면 passage·도판도 되돌아간다.
  - 그 뒤 도판 내보내기를 새 digest로 다시 쓰고, Zotero 사이블링 JSON을 올린다.
  - 바뀐 곳이 없으면 기록(`review`)만 쓴다.
- 건너뛰는 것:
  - 이미 검토했거나 되돌린 것(`--again`으로 다시 보낼 수 있다)
  - 다른 processed PDF가 있는 논문(passage가 논문 단위라서; 데스크톱 28편)
  - 도판 잡이 wrapper에 나가 있는 파일(옛 본문 키로 답이 온다) — 다음 실행에 다시 본다
  - PDF가 없는 것
- 쓰는 동안 `figure_queue.lock`을 잡는다. 틱이 같은 캐시 JSON에 도판을 쓰며 교정을 덮지 못하게 하기 위해서다.
- wrapper가 없으면 2분마다 다시 시도한다. 멈추려면 `<data>/ocr_review.stop`을 만든다(하던 편은 마친다). Ctrl-C로 멈추면 잡은 wrapper에서 끝나고, 다음 실행이 캐시에서 바로 받는다.
- 옵션:
  - `--preview`: `apply=false`로 묻고 목록만 낸다.
  - `--revert`: 되돌린다.
  - `--limit`, `--max-pages`, `--wait-hours`(기본 2), `--priority`.
- 기록:
  - 모든 항목은 `<data>/logs/ocr_review_<ts>.tsv`에, 실행 로그는 `ocr_review.log`에 남는다.
  - 본문이 바뀐 논문 목록은 `ocr_review_changed_<ts>.txt`에 남는다.
- **References는 자동으로 다시 뽑지 않는다.** 데스크톱의 재추출은 Qwen을 쓰는 사람의 일이고, 일부만 나오면 목록을 갈아 끼운다. 목록 파일로 `extract_references.py --paper-ids … --reextract --execute`를 안내만 한다.

## 도판: 서버와 다르게 키를 옮긴다

- 서버는 도판 단계를 교정 전 백업 본문에 붙든다(148). 데스크톱에서는 그렇게 할 수 없다. 캐시 JSON은 Zotero 사이블링으로 다른 기계에 가지만 백업은 가지 않는다. 그리고 `figure_share` 가져오기는 JSON의 `figures.ocr_digest`가 본문과 다르면 받지 않는다.
- 그래서 행을 새 본문으로 **옮긴다**:
  - 옛 본문 digest를 가리키던 `link_key`·`detect_key`를 새 digest로 바꾼다. 다른 본문을 가리키던 키는 그대로 둔다(원래 due였다).
  - 도판 내보내기도 새 digest로 다시 쓴다.
  - 상자·캡션·패널은 교정된 단어만 다른 본문에서 만든 것이므로 그대로다. P03의 "도판은 그대로, 캡션만 교정"이다.
  - `panel_key`에는 본문 digest가 없다.
  - 다시 조립해도 같은 상자가 나오고, refresh는 힌트만 바꾼다(`figure_store._update`).
- **캡션 교정은 그 캡션이 베낀 자리의 교정만** 받는다. 교정된 자리 양쪽의 같은 블록 글자 20자씩(태그·엔티티·공백을 뺀 것)이 캡션에 정확히 한 번 있어야 하고, 옛 단어도 캡션에 한 번만 있어야 한다. 엔트리도 같은 교정을 받고, 패널의 엔트리 digest는 맞물려 있었으면 같이 옮긴다. 사람이 잠갔거나 확인한 캡션은 건드리지 않는다.
  - 처음에는 서버(`review_stage.correct_captions`)처럼 "캡션에 한 번 나오는 단어"로 바꿨다. 라이브 확인에서 위험이 보였다. 한 쪽에 `Lichakephalinae`가 둘 있는데(본문 "Clade 5 (Lichakephalinae)", 그림 9 캡션) 캡션 쪽만 교정됐다. 이번에는 맞았지만, 반대로 본문 쪽만 교정됐어도 캡션이 바뀐다.
  - "쪽에 옛 단어가 남아 있으면 건드리지 않는다"는 규칙도 시험했다. 이 논문에서 맞는 캡션 교정 3건을 모두 놓쳐서 버렸다(`Acanthargos`, `Platyllichinae`, `Tetrulichinae` — 모두 캡션 쪽만 교정됐다).
  - 캡션에 `< 50% … > 0`이 있으면 태그 정규식 `<[^>]*>`가 그 사이를 통째로 지운다. 태그는 글자나 `/`로 시작하는 것만 친다.
- **되돌리기는 기록으로 한다.** 교정이 바꾼 캡션·엔트리를 `ocr_review_figures`(도판 정체 = 쪽·상자·조립)에 [전, 후]로 남긴다. 되돌릴 때는 지금 값이 "후"인 것만 "전"으로 돌린다. 단어 규칙으로 되돌리면 원래 쪽에 바른 철자가 따로 있던 경우 캡션을 잘못 바꾼다.

## 라이브 확인 (12-15, 데스크톱 라이브러리는 건드리지 않음)

- 데스크톱 DB에서 읽기 전용으로 논문 하나(paper 6980 / file 9184, Pollitt, Fortey & Wills 2005, Lichidae)를 스크래치 라이브러리에 복사했다(DB 행·캐시·PDF). 진짜 wrapper에 테스트 client id `papermeister-ocr-review-test`로 `scripts/ocr_review.py --execute`를 돌렸다.
- 결과:
  - 7분(backfill 간격).
  - 판정 101개 중 54개는 캐시에서 왔다. 서버가 `j1/f1`로 판정한 것이고, 본문 digest가 같았다. 새 `taxon_dict` 후보 47개를 Opus가 판정했다(`cost_usd` $0.45, 연구실 `claude -p`). 서버가 이 논문을 f2로 다시 검토할 때는 이것도 캐시에서 나온다.
  - 고침 46 + 퍼뜨린 자리 34 = 80자리. `Platyllichas`→`Platylichas`, `Acanthophege`→`Acanthopyge`, `Hemiargus`→`Hemiarges` 등 Lichidae 속명이다.
  - 검사 통과. passage 17개.
  - 도판 9개 모두 새 digest로 옮겼고, 캡션 단계 due는 전후 모두 0이다. 도판 내보내기 digest도 새 본문이다.
  - 캡션 2개 교정: 그림 7 `Acanthargos`→`Akantharges`, 그림 9 `Platyllichinae`·`Tetrulichinae`·`Lichakephalinae` → `Platylichinae`·`Tetralichinae`·`Lichakephalidae`. 엔트리와 패널 digest도 같이 옮겨졌다.
- `--revert --execute` 결과:
  - 쪽 본문이 데스크톱 원본 캐시와 같다.
  - passage, 캡션·엔트리·패널 digest, `link_key`가 원래와 같다.
  - 남은 것은 `ocr_review_reverted` 키 하나다.
- 테스트: `tests/test_ocr_review.py` 16개다. 교정·기록만·본문 바뀜·두 번째 PDF·검사 불통과·되돌리기·키 옮기기·캡션 자리 규칙·꺾쇠, 새 결과 검토·실패·지연·keep_new, 그리고 프로세스 창 파이프라인을 실제로 돌려 본 셋(검토 후 처리, 늦으면 진행, 취소)이다. 전체 826 통과, ruff 통과.

## 서버에 알릴 것 (pm - paleoserver)

- `review_stage.correct_captions`는 "캡션에 한 번 나오는 단어" 규칙이라 위 `Lichakephalinae` 경우처럼 다른 자리의 교정을 캡션에 옮길 수 있다. `ocr_review._context` 비교를 쓰면 좁혀진다.
- `review_stage.revert`의 캡션 되돌리기는 단어를 뒤집어 다시 적용한다. 원래 쪽에 바른 철자가 따로 있던 캡션을 잘못 바꿀 수 있다. 데스크톱은 바꾼 것을 기록해 되돌린다.

## 남은 일

- 사용자: 앱을 새 코드로 다시 켜면 새 OCR부터 검토한다.
- 사용자: 백필은 `python scripts/ocr_review.py`(dry run) → `--limit 20 --execute`로 확인 → `--execute`. 오래 돈다. 서버 백필과 같은 간격을 나눠 쓴다. 서버가 이미 판정한 후보는 캐시에서 나온다.
- 다음 릴리스의 CHANGELOG(+ko)에 넣는다.
