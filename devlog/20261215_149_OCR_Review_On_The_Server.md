# 149 — 서버 OCR 검토 단계와 라이브 미리보기 20편

[P03](./20261215_P03_OCR_Review_Design.md) 순서 2·3. 코드는 `62ca40a`, 배포 전이고 기본은 꺼짐(`PMSERVER_REVIEW`).

## 구현

- `papermeister/review_client.py` — 부르기·검사·되돌리기. 서버와 데스크톱이 같이 쓴다(Django·peewee·Qt 없음). 판정 규칙은 없다.
  - 검사: 보낸 본문에 `applied` 항목을 직접 적용해 돌려받은 본문과 글자까지 같은지 본다.
- `pipeline/review_stage.py` — 검토 단계. 새 문서(붙들어 두었다가 고친 본문으로 진행)와 백필을 한 길로 다룬다. 흐름은 P03 서버 절.
- `library.OcrReviewItem`(마이그레이션 0015), 명령 `review_backfill`·`review_ocr`·`review_revert`.
- 캡션: 고친 쪽에 있거나 그 쪽에서 캡션을 가져온 도판의 `caption`과 항목 `description`만. 사람이 손댄 캡션은 그대로. 항목 글자가 바뀌어도 패널을 다시 맞추지 않게 `panel_entries_digest`를 같이 옮긴다.
- References 재추출: 다시 뽑은 것이 비었거나 일부뿐이면 있던 목록을 지우지 않는다.
- `Document`에 열을 더하지 않았다: SQLite에서 Django가 표를 다시 만들며 제목·저자 검색 트리거를 잃는다(`test_search`가 잡음). **`Document`·`Passage`·`Figure`·`FigureEntry`에 NOT NULL 열을 더할 때는 트리거를 확인할 것.**
- 서버 테스트 301개, 클라이언트 테스트 13개 통과.

## 라이브 미리보기 (20편, 서버에는 쓰지 않음)

- 10편은 2차 파일럿 문서(후보 많은 쪽에서 고름), 10편은 어느 파일럿에도 없던 문서(80쪽 이하 무작위).
- 20편 모두 `done`, 검사 20/20 통과, 되돌리기 20/20 원문과 같음. 전체 약 12분.

| | 후보 | 고침 | 유지 | Opus 비용/편 | Opus 호출/편(계산) |
|---|---|---|---|---|---|
| 파일럿 10편 | 395 | 120 | 275 | $0.27 | 1.8 |
| 새 10편 | 91 | 18 | 73 | $0.06 | 0.9 |

- 2차 파일럿에서 판정한 34건과 비교하면 33건이 같다. 다른 1건은 `insectes`: 인쇄는 `insects`인데(프랑스어 제목의 오식) OCR이 바르게 고쳐 읽었고 1차 거르기도 놓쳤다(P03에 적은 그 놓침).
- 눈으로 확인: 위험한 교정(후보와 다르거나 많이 바뀐 것) 24 + 무작위 12 + 2 = 38건. **32건 맞음, 틀린 것 0, 6건은 잘라낸 그림에 단어가 없어 확인 못 함.** 32건 중 몇 건(4659)은 인쇄가 흐려 글자만으로는 a/o, t/s를 가르기 어렵고 학명으로 맞다.
- **남는 오독이 많다.** 확인한 그림 가까이에서 후보로 잡히지 않은 오독이 여럿 보였다: `Beaughterops`(인쇄 Bearriverops), `kentren`(kentregen), `Apatolithicas`(Apatolichas), `latissus`(latus). 글자가 많이 달라 유사도 0.85에 못 미치거나, 같은 문서에 바른 꼴이 3번 이상 없는 것들로 보인다. 이번 신호는 오독의 일부만 잡는다 — 후보 신호 넓히기(P03 열린 것)가 다음 과제다.

## 산출물

paleoserver `~/pm-ocr-fix/review_preview/`: `preview.py`, `result.json`, `corrections.tsv`(교정 138건), `crops.py`, 확인 시트 `s0–s6.png`. 본문 발췌가 있어 저장소에 넣지 않는다.

## 남은 일

- 배포하고 새 문서에 켜기(사용자 승인). 켜면 OCR 대기분도 `normal`로 나가며 백필 간격을 받지 않는다.
- 배포 뒤 148의 Treatise 두 편 도판 붙들기.
- 백필(P03 순서 4), 데스크톱(순서 5).

## 배포와 켜기 (12-15 12:38, 0.29.6)

- 사용자 승인으로 0.29.6을 배포했다. 마이그레이션 뒤 검색 트리거 12개 그대로, `/healthz` ok.
- Treatise 두 편(8766, 10809): dry run에서 바뀌는 쪽 0을 확인하고 `--execute` → 두 편 모두 도판이 교정 전 본문(`.pre-textlayer-20261215_003209`)에 묶였다.
- `/srv/pmserver/.env.django`에 `PMSERVER_REVIEW=on`(앞의 것 `.env.django.bak-20261215-review`). **끄려면** 그 줄을 `off`로 바꾸고 `docker compose up -d` — 기다리던 문서는 OCR 그대로 바로 진행한다.
- 첫 새 문서 12829(23쪽)·12830(11쪽)이 OCR → 검토(약 1분, 약 40초) → Info·References·도판으로 넘어갔다.
- 백필은 시작하지 않았다.
- 볼 것: Opus 사용량(ocrserver 계정, 하루 상한 없음), 6시간을 넘겨 풀리는 문서 수, `review` 단계의 `failed`(검사 불통과).

## wrapper 0.3.25 (`taxon_dict`) 응답 확인 (12-15)

- ocrserver가 0.3.25를 배포했다(학명 사전 신호, 계약 사본은 `de635d4`). 서버 코드는 고치지 않아도 된다 — 자리마다 붙는 항목을 검사·되돌리기가 그대로 적용한다. 그 모양을 `tests/test_review_client.py`에 테스트로 넣었다(14개 통과).
- 라이브 문서 12857–12860(버전 `j1/f2/…/scoda-20261215`) 4편이 검사를 통과하고, 되돌리기 계산도 오류 없이 된다(저장하지 않고 계산만). 12860(23쪽): 판정 41, 고침 8, **퍼뜨린 교정 4**(`Glorotalia`→`Globorotalia`, `Guembeltitra`→`Guembelitria`), `same_as`가 모두 판정한 항목을 가리킨다. 검토 시간 213초(12859는 20쪽 91초).
- `same_as`는 `OcrReviewItem`에 담지 않는다(원본은 OCR JSON의 `review`). 그래서 이 표의 행 수와 로그의 candidates는 판정한 후보 + 퍼뜨린 자리다. 판정 수는 `review.counts`로 센다.
- 열린 것(사용자 결정): 0.3.24(`f1`)로 끝난 28편을 백필에 넣을지. 넣으면 `taxon_dict` 후보만 새로 판정한다. wrapper 0.3.26은 바뀌지 않은 쪽·후보의 답을 다시 쓰므로 비용은 새 후보 몫뿐이다(ocrserver가 세는 49편에는 이 서버에 저장하지 않은 잡, 곧 미리보기 20편 등이 들어 있는 것으로 보인다).

## 백필 시작 (12-15 14:20, 사용자 승인)

- **0.3.24로 끝난 28편도 다시 검토한다**(사용자). 배포된 코드는 검토가 있는 문서를 다시 보내지 않으므로 `review_revert` → `review_ocr --priority normal --execute`로 한 편씩 한다. 판정은 캐시에서 온다(첫 편 12831: 42개 중 35개 캐시, 고침 6, 도판은 붙든 본문 그대로).
- **한 편씩 보낸다**(사용자 제안): 워커가 4편씩 미리 보내는 대신 호스트 스크립트 `server/deploy/host/review_backfill.sh`(설치 `/srv/pmserver/bin/`)가 한 편을 보내고 반영된 뒤 다음 편을 보낸다. 새 PDF의 검토는 전처럼 워커가 따로 보내고, wrapper는 새 문서를 먼저 처리한다. 1차 거르기 자리는 하나라서 새 PDF는 거르기 중인 한 편만 기다린다.
  - 시작 `setsid nohup /srv/pmserver/bin/review_backfill.sh >> /data/pmserver/logs/review_backfill.log 2>&1 &`, **멈춤 `touch /srv/pmserver/review_backfill.stop`**(하던 편까지 마침), 재부팅하면 다시 시작해야 한다. 진행 위치는 DB(`review` StageRun)라 언제든 멈췄다 이어도 된다. 배포 중(`maintenance-deploy.flag`)에는 쉰다.
  - 짧은 문서부터: 12,856편 427,001쪽 중 30쪽 이하 10,578편이 124,112쪽(29%), 100쪽 초과 722편이 220,235쪽(52%)이다. `MAX_PAGES`로 긴 문서를 뺄 수 있다.
  - 세 번 실패한 문서는 `/srv/pmserver/review_backfill.skip`에 적고 넘어간다. wrapper가 꺼진 것은 실패로 세지 않는다.
- 시작 전 DB 사본: 정시 백업 13:51, 배포 전 백업 12:36.
