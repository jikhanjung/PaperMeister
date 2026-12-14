# 143 — 로고·인장·도장은 도판이 아니다 (조립 규칙, 데스크톱 스크립트, 서버 명령; 서버 0.28.0)

[R07](./20261214_R07_Server_Figure_Anomaly_Survey.md) 조사에서 보이는 도판 중 4,502개가 로고·인장·도장·워터마크였다.
서버에서 4,409개를 숨겼고, 사용자는 데스크톱도 같은 규칙으로 하자고 했다(12-14). 앞으로 조립이 이런 것을 만들지 않게 하고, 이미 있는 행은 접는다.

## 판정 (`papermeister/figures.py`, 데스크톱과 서버가 같이 쓴다)

- Chandra2는 그림 블록마다 `<img alt>`에 설명을 단다("JSTOR logo", "Circular seal of Kongju National University …").
  `Region.alt`로 읽고(`ocr_layout.alt_text`), `emblem_description`이 판정한다.
  - 설명의 **앞 여덟 낱말**에 logo·seal·stamp·emblem·crest·coat of arms·barcode·watermark·insignia·monogram·icon·ornament·vignette·separator·decorative 등이 있어야 한다.
  - 그 앞머리가 photograph·drawing·illustration·diagram·skull·view·engraving·portrait 등 "무엇을 그린 그림"이면 아니다.
- **앞머리만 보는 이유**: 처음 숨길 때 쓴 조사 판정식은 설명 어디에서든 낱말을 찾았다. 그래서 진짜 도판 62개가 같이 숨겨졌다.
  공룡 머리뼈의 crest, 웨델바다표범(seal) 사진, 습곡 도해의 crest, 바코드를 단 개미, 초상 판화의 decorative 테두리 같은 것이다.
  이 62개는 사용자에게 알리고 바로 되살렸다(`~/pm-figure-survey/logo_restored_20261214.txt`).
  R07 데이터로 검증했다. 새 규칙은 숨긴 것과 4,260개가 일치한다.
  - 새로 잡는 75개는 모두 로고·내비게이션 아이콘이다.
  - 놓치는 87개는 장식 삽화(펜촉, 산 그림 띠 등)로 경계에 있는 것들이다.
- `is_emblem`: 위 판정에 더해 상자가 쪽의 15%(`EMBLEM_MAX_AREA`) 이하여야 한다. 더 크면 도장이 찍힌 쪽 전체일 수 있다.
- **조립**(`_build`): 판 쪽에서는 합치기 전에 빼고, 보통 쪽에서는 머리·꼬리 띠 검사 다음에 뺀다. 빠진 것은 `dropped['emblem']`으로 센다.
  자기 번호 캡션("Fig. 3")이 붙은 그림은 빼지 않는다.
  재조립이 돌면 예전에 만든 로고 행은 "더는 만들지 않는 행"이 되어 접힌다(`reassembly`).
- **저장된 행**: `emblem_figure(page_text, bbox)`가 판정한다. 상자 안(80% 이상)의 그림 블록이 모두 엠블럼이고, 상자가 기준 이하이고, 자기 번호 캡션이 없어야 한다.

## 이미 있는 행 접기

- **데스크톱** `scripts/dismiss_emblem_figures.py`
  - 기본은 dry run이고 `--execute`로 접는다. 대상은 숨기지 않은 이름 없는 행이며, 사람 손 탄 행(`protection().assembly`)은 뺀다.
  - `dismissed_by='logo'`로 접는다. 재조립은 자기가 접은 것만 되살리므로 그대로 접힌 채 남는다.
  - 접은 id는 데이터 폴더의 `logo_folded_<시각>.txt`에 둔다. `--undo <파일> --execute`로 되돌린다.
  - 데스크톱 DB는 그 기계에 있으므로 사용자가 돌린다.
- **서버** `manage.py dismiss_emblems [--execute]`: 같은 규칙과 같은 기록 방식이다. 0.28.0 배포 뒤 돌려서 앞의 75개 같은 나머지를 접는다.

## 확인

- 루트 테스트(`tests/test_figures.py`): 설명 13가지(로고·인장·도장·아이콘은 맞음, 바다표범 사진·crest 머리뼈·판화 테두리는 아님), 조립에서 빠짐, 큰 상자는 남음, 저장된 행 판정.
  `tests/test_dismiss_emblem_figures.py`로 스크립트가 사람 행·이름 있는 행을 남기고 id 파일을 쓰는지 본다.
  peewee 컨테이너에서 도판 관련 루트 테스트 224개가 통과했다(Qt 쓰는 것 제외).
- 서버 테스트 272 passed(`tests/test_dismiss_emblems.py` 추가). ruff 통과.

## 운영 (12-14)

- 0.28.0 배포가 사전 백업에서 13분 걸렸다(평소 1.5분). 원인은 `recon_place` 셸 스크립트(142)였다. 이 스크립트가 DB에 계속 써서 SQLite 온라인 백업이 거듭 처음부터 다시 시작했다.
  시간마다 도는 백업도 같은 이유로 20분 걸렸다. 스크립트를 멈추자 백업이 끝났다. 남은 ~900개는 워커가 패스마다 몇 개씩 놓는다.
  **긴 쓰기 작업은 배포·백업과 겹치지 않게 한다.**
- `dismiss_emblems` dry run은 50편 77개였다. 대부분 doc 866의 쪽마다 있는 내비게이션 아이콘이다. `--execute`로 접었다. id 파일은 `/data/pmserver/data/logo_folded_20261214_141310.txt`다.
  `logo`로 접힌 것은 모두 4,424개다.
- **데스크톱**(12-14 14:15, 사용자가 그 기계에서): dry run 뒤 `--execute`로 2,245편에서 3,481개를 접었다. id 파일은 데이터 폴더의 `logo_folded_20261214_141514.txt`다.
  144의 사람 판정과 seal impression 보정이 들어가기 전 판으로 돌렸다. 새 판과 맞춰 본 결과는 144에 있다.
  서버(4,424)보다 적은 이유는 둘이다. 데스크톱은 앞머리 규칙만 썼고(서버의 처음 4,347개는 넓은 판정식으로 숨겼다), 두 라이브러리의 문서도 다르다.
