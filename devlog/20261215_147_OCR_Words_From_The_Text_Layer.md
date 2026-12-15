# 147 — OCR 단어를 PDF 글자층으로 바로잡기 (Treatise Part O)

2026-12-15. PalaeoAngelo가 Treatise 1997 Part O에서 OCR 오류를 보고했고(12-14 HANDOFF 대기 항목),
그 선택지 ①(쪽마다 OCR 단어를 글자층과 맞춰 다른 단어만 교체)을 만들어 **서버에 반영했다**(12-15 00:32, 0.29.2). 데스크톱·Zotero는 남았다.

## 확인한 것

- 서버 doc 8766(`6da83e8d…`)과 doc 10809(`75bf277f…`)는 **바이트 중복이 아니다.** 같은 권의 다른 PDF다.

  | doc | 만든 프로그램 | 연도 | 글자층 없는 쪽 |
  |---|---|---|---|
  | 8766 | PageMaker 6.5 → Distiller 5.0.5 | 2004 | 12 |
  | 10809 | PageMaker 6.5 → Distiller 3.01 | 1998 | 14 |

  둘 다 554쪽이고 쪽 번호가 같다. OCR이 틀린 곳은 서로 다르다. 예를 들어 p.453이 8766은 `REDLICHINA`, 10809는 `REDLIIHIA`다.
  그래서 문서마다 자기 글자층과 대조한다.
- 오류는 보고된 25가지보다 훨씬 많고 체계적이다.
  - cranidium→`cranium`·`crania`, doublure→`doubleure`·`doubling`·`double`
  - FORTEY→`FORTÉY`·`FORTY`·`FORTHEY`, RASETTI→`RASSETTI`, Centropleura→`Centroleura`
  - 보고된 REDLICHIINA·CENTROPLEURIDAE·intergenal 예도 모두 잡힌다.
- **글자층도 완벽하지 않다.**
  - Mac Roman에 없는 발음 구별 기호(체코어 háček 등)는 따로 떨어진 글리프로 그려진다. 그래서 글자층에는 `SNAJDR`, `Vestník`, `Ústredního`처럼 맨 글자만 남는다. 이런 곳은 OCR(`ŠNAJDR`, `Věstník`)이 맞다.
  - 단 순서가 OCR과 다른 쪽이 있다(p.490). 그래서 글자층을 본문으로 통째로 쓰는 선택지 ③은 버렸다.

## 만든 것

- **`papermeister/textlayer_fix.py`**(순수 함수, 코어): 쪽마다 OCR 텍스트 블록의 단어 열과 글자층 단어 열을 `difflib`로 맞춘다. 단어를 바꾸는 조건은 모두 이렇다.
  - 1:1 쌍이고 앞뒤가 일치하는 구간 사이에 있다.
  - OCR 단어가 그 쪽 글자층 어디에도 없다.
  - 두 단어가 3자 이상이고 닮았다(ratio ≥ 0.6).
  - 대소문자만 다른 것이 아니다.

  다음은 건드리지 않는다.
  - Image·Figure·Diagram·Table 블록, 태그, 속성, bbox.
  - 글자층이 Mac Roman에 없는 악센트를 잃은 글자. 이런 글자는 OCR 글자를 유지한다.
  - 줄 끝 하이픈은 붙여서 비교하고, `'`와 `’` 차이는 무시한다.

  고칠 때는 원본 OCR JSON(`markdown`)의 위치를 확인한 뒤 바꾼다(`apply_page`). 계획 뒤에 글자가 바뀌었으면 거부한다.
- **서버** `manage.py fix_ocr_textlayer --docs 8766,10809 [--execute]`
  - 실행하면 옛 JSON을 `<sha>.json.pre-textlayer-<ts>`로 남기고 고친 JSON을 쓴다.
  - 같은 분할 규칙으로 passage를 다시 만든다. 검색 색인은 트리거가 따라간다.
  - 단계는 다시 돌리지 않는다. 도판·Info·References는 그대로다.
  - 목록은 `<data>/textlayer_<doc>_<ts>.tsv`에 쓴다.
- **데스크톱** `scripts/fix_ocr_textlayer.py --hashes 6da83e8d,75bf277f [--execute]`
  - OCR 캐시 JSON(옛것은 `.pre-textlayer-<ts>`)과 그 논문의 passage를 고친다.
  - `push_sibling_json`으로 Zotero 사이블링 JSON을 키를 유지한 채 교체한다. `zotero_upload_ocr_json` 설정이 켜져 있어야 한다.
  - 논문에 처리된 PDF가 둘 이상이면 건너뛴다. passage가 논문 단위라 다른 PDF 것을 지우게 되기 때문이다.
- 테스트 `tests/test_textlayer_fix.py` 8개.

## dry run 결과 (서버, 12-15 00:26)

| doc | 바꿀 단어 | 쪽 | 철자 | 악센트 | 거부(닮지 않음/대소문자/짧음) |
|---|---|---|---|---|---|
| 8766 | 2,651 | 433 | 2,394 | 257 | 91 / 68 / 56 |
| 10809 | 3,072 | 449 | 2,831 | 241 | 112 / 85 / 74 |

- 무작위 표본 35개를 문맥과 함께 보니 대부분 맞았다.
- 의심스러운 것은 몇 개다.
  - `gonidium→genicranium`(ratio 0.63)은 정렬이 어긋난 것으로 보인다.
  - 10809 p.492 `Redlichina→Redlichia`는 확인이 필요하다.
- `figs→fig`(16)는 맞다. Treatise는 실제로 `fig. 8–9`로 찍혀 있다.
- 목록은 `~/pm-ocr-fix/treatise_O/textlayer_{8766,10809}_20261215_002641.tsv`(paleoserver)에 있다.

## 서버 반영 (12-15 00:32)

- 0.29.2로 배포했다. 배포 전 백업은 `pmserver_20261214_153112_before-0-29-2.sqlite3`이다.
- `fix_ocr_textlayer --docs 8766,10809 --execute`를 실행했다. 결과는 dry run과 같다.
  - 8766: 2,651단어, 433쪽, passage 551개.
  - 10809: 3,072단어, 449쪽, passage 554개.
- 옛 JSON은 `<sha>.json.pre-textlayer-20261215_003209`로 남겼다. 목록은 `<data>/textlayer_{8766,10809}_20261215_003209.tsv`이고, `~/pm-ocr-fix/treatise_O/`에 사본이 있다.
- 확인한 것은 이렇다.
  - p.453은 두 문서 모두 `REDLICHIINA`다.
  - `doublure`가 든 passage는 100개(8766)와 96개(10809)다. `doubleure`는 8개와 9개 남았다. 그 쪽 글자층에 다른 형태로 있거나 기준에서 거부된 곳이다.
  - FTS `cranidium` 검색은 두 문서에서 202개 passage가 맞는다.

### 사고: 반영 직후 MCP 500 (00:37:27~00:37:50, 21건)

- 원인은 명령을 `docker exec`의 기본값인 root로 돌린 것이다.
  - 새 JSON은 `mkstemp`이 만든 0600 파일을 root가 썼다.
  - 백업은 `shutil.copy2`로 만들어져 root 소유가 됐다.
  - 앱(uid 1000)은 이 두 문서의 OCR JSON을 읽지 못했고, 그 문서를 읽는 `/mcp` 요청이 `PermissionError`로 500을 냈다. 다른 경로와 worker에는 오류가 없었다.
- 00:38에 JSON 4개와 TSV 2개를 `chown 1000:1000` 했다. 0600은 worker가 쓰는 OCR JSON과 같은 모드라 그대로 두었다.
- 고친 뒤 MCP `read_pages`로 두 문서 p.453이 고친 글자(`REDLICHIINA`)로 나오는 것을 확인했다.
- 재발 방지로 명령이 `--execute`를 root로 돌리면 거부하게 했다. 0.29.3(12-15 00:41 배포)부터 적용됐다. 배포 뒤 app 사용자로 돌린 dry run은 8766에서 0단어였다(이미 반영됨, 다시 돌려도 바뀌는 것 없음). 실행은 `docker exec -u app pmserver-web-1 python manage.py fix_ocr_textlayer …`로 한다.

### PalaeoAngelo가 인용한 범위(pdf 453~502)에서 바뀐 것

쪽(바뀐 단어 수). 단어별 내용은 위 TSV(page·ocr·text_layer·context 열)에 있다.

- **8766**: 242단어, 40쪽 — 453(13), 454(7), 455(1), 456(5), 458(8), 459(8), 461(14), 462(4), 463(8), 464(3), 465(5), 466(3), 467(4), 468(4), 470(11), 471(4), 472(2), 473(1), 475(5), 476(4), 478(7), 479(2), 480(13), 481(1), 482(2), 483(13), 485(5), 486(2), 487(1), 490(10), 491(19), 493(3), 494(3), 495(3), 496(9), 497(1), 498(1), 499(4), 500(14), 502(15)
- **10809**: 273단어, 42쪽 — 453(15), 454(10), 455(4), 456(5), 458(5), 459(9), 461(19), 462(4), 463(8), 464(2), 465(8), 466(6), 467(3), 468(6), 469(2), 470(6), 471(3), 472(2), 473(5), 475(5), 476(3), 477(1), 478(3), 479(2), 480(12), 481(1), 482(3), 483(6), 485(6), 486(8), 488(1), 490(6), 491(24), 492(4), 493(2), 494(16), 495(3), 496(8), 498(3), 499(2), 500(15), 502(17)

### 되돌리기

서버 JSON 디렉터리에서 `<sha>.json.pre-textlayer-20261215_003209`를 `<sha>.json`으로 되돌린다.
그다음 그 JSON으로 passage를 다시 만든다(`ocr_text.pages_from_raw` + `split_into_passages`, 이 명령의 쓰기 부분과 같다).
DB 전체가 필요하면 배포 전 백업이 있다.

## 남은 것

1. kopridesktop에서 `git pull` 뒤 데스크톱 스크립트를 돌린다. dry run 먼저, 그다음 `--execute`(Zotero 사이블링 JSON 포함)다. 데스크톱 OCR은 서버 것과 다를 수 있으니 목록을 따로 확인한다.
2. 바뀐 문서·쪽을 "PalaeoAngelo - ocrserver" 세션에 알린다. **사용자가 직접 하기로 했다**(12-15). 알릴 내용은 위 "인용한 범위" 절과 TSV다.

## 첫 실행의 결함과 고친 계획기 (12-15 00:50)

다른 세션이 PalaeoAngelo 재인용 뒤 8766에 남은 9곳을 HANDOFF에 적었다(`232f9a5`). 그 원인을 보다가 첫 실행의 결함 셋을 찾았다.

1. **U+FFFE.** 이 Distiller 파일들은 단어 안의 하이픈 자리를 U+FFFE로 적는다(`incom\ufffeplete`, `Olenop\ufffesidae`, 권마다 6,435개). 계획기는 `\xad`·`\x02`만 지웠다.
   - 그래서 그런 단어가 둘로 쪼개졌고, 주변 정렬이 어긋나 고칠 곳을 놓쳤다.
   - **조각을 넣은 잘못된 교체도 생겼다.** `fragment→ment`, `lamina→lami`, `tively→spectively`, `odontopleurid→odonto`, `cranium→crani`, `Tokyo→kyo` 등이다. 8766에 55개 안팎, 10809에 73개 안팎이고, 아포스트로피·háček 때문에 잘못 걸린 것도 섞인 수다.
2. **쪽 전체를 한 번에 정렬했다.** 글자층이 단 순서를 OCR과 다르게 적는 쪽에서는 한쪽 단 전체가 "일치 없음"으로 빠졌다. 그 안의 오류는 운에 따라 잡히거나 빠졌다.
3. **띄어쓰기만 다른 것(`ab axial`, `RedlichinidaeZHANG`)은 1:1이 아니라 건너뛰었다.**

고친 것은 이렇다.

- U+FFFE를 지운다.
- **블록마다 정렬한다.** 3단어 이상 일치하는 구간으로 블록이 글자층의 어디인지 찾고, 그 창에서 맞춘다. 블록 끝 단어는 창의 여유분이 아니라 바로 옆 글자층 단어와 짝짓는다. 닻이 없는 짧은 블록은 쪽 전체 정렬로 맞춘다.
- **띄어쓰기를 고친다**(`spacing`, 3단어 이하, 사이에 태그가 없을 때). 단, 글자층 단어가 줄 끝 하이픈이나 U+FFFE를 붙여서만 생기는 경우는 안 고친다. U+FFFE는 진짜 하이픈 자리이기도 하다(`lower\ufffeank`, `assemblage\ufffezones`).
- **OCR이 하이픈을 가진 단어를 글자층이 붙여 쓴 경우는 OCR을 유지한다**(`Dolicho-harpes`, `deutero-lobe`). 줄 끝 하이픈인지 복합어인지 구별할 수 없어서다.
- 고친 결과에 다시 계획을 세운다(최대 3회, `fix_raw`).
- `--from-original`: 가장 오래된 `.pre-textlayer-*`(첫 실행 전 OCR)에서 시작한다. 그래서 첫 실행 결과 위에 덧대지 않고 통째로 바꾼다. 데스크톱 스크립트에도 같은 옵션을 넣었다.
- 테스트는 16개다.

dry run(서버 라이브 데이터, app 사용자, 쓰기 없음) 결과는 이렇다.

| doc | 바꿀 단어(원본 OCR 기준) | 지금 본문과 달라지는 쪽 | 목록 |
|---|---|---|---|
| 8766 | 3,408 | 308 | `textlayer_8766_20261215_004945.tsv` |
| 10809 | 3,953 | 335 | `textlayer_10809_20261215_004945.tsv` |

- 첫 실행이 고쳤는데 이번에는 안 고치는 것은 8766 43개, 10809 39개다. 대부분 하이픈 규칙(`EDGE-COMBE`, `deutero-lobate`)이고, 일부는 정렬이 안 잡힌 쪽(p.392)이다.
- **남은 9곳 중 5곳이 풀린다**: Xystriduridae, abaxial, Olenopsidae, Redlichiidae, cranidial.
- 남는 4곳은 이렇다.
  - p.475 `librigenae`: 그 쪽 글자층에 같은 단어가 있어 규칙상 건너뛴다.
  - p.470 `[Yinittedae Hupé…]`, p.490 `Family REDLICINIDAE`, `[RedlichinidaeZHANG`: 짧은 블록이라 닻이 없다.
  - 4곳 모두 손으로 고칠 대상이다.

반영 절차는 다음과 같다.

1. 이 코드로 서버를 배포한다.
2. `docker exec -u app pmserver-web-1 python manage.py fix_ocr_textlayer --docs 8766,10809 --from-original --execute`를 실행한다.
3. 반영하면 바뀐 쪽 목록을 PalaeoAngelo 쪽에 다시 넘겨야 한다(인용 16건이 다시 어긋날 수 있다).
4. 데스크톱은 아직 안 돌렸으므로 새 코드로 처음부터 돌리면 된다.

## 고친 계획기로 다시 반영 (12-15 00:55, 0.29.4)

- 0.29.4로 배포했다. 배포 전 백업은 `pmserver_20261214_155426_before-0-29-4.sqlite3`이다.
- `docker exec -u app pmserver-web-1 python manage.py fix_ocr_textlayer --docs 8766,10809 --from-original --execute`를 실행했다. 결과는 dry run과 같다.

  | doc | 바꾼 단어(원본 OCR 기준) | 첫 실행 뒤 본문과 달라진 쪽 | passage |
  |---|---|---|---|
  | 8766 | 3,408 | 308 | 551 |
  | 10809 | 3,953 | 335 | 554 |

- 목록은 `<data>/textlayer_{8766,10809}_20261215_005538.tsv`이고, `~/pm-ocr-fix/treatise_O/`에 사본이 있다.
- JSON 백업은 둘이다.
  - `.pre-textlayer-20261215_003209`: 원본 OCR.
  - `.pre-textlayer-20261215_005538`: 첫 실행 결과.
  - 모두 app(1000) 소유다.
- 확인한 것은 이렇다.
  - 조각 교체(` ment `, ` lami `, `odonto `)가 0이 됐다.
  - `Xystriduridae`와 `abaxial to fulcrum`이 들어갔다.
  - MCP `read_pages`가 정상이고, 반영 뒤 500은 0이다.
- **PalaeoAngelo 인용 범위(pdf 453~502)에서 첫 실행 뒤 본문과 달라진 쪽**:
  - 8766: 453, 454, 455, 456, 457, 458, 459, 461, 463, 465, 467, 468, 469, 471, 475, 478, 479, 480, 482, 484, 486, 488, 490, 491, 492, 494, 500
  - 10809: 453, 454, 455, 456, 458, 459, 461, 463, 465, 468, 469, 470, 471, 473, 478, 480, 482, 484, 485, 486, 487, 488, 490, 491, 494, 496, 498, 502
  - PalaeoAngelo는 첫 실행 본문에 맞춰 인용 16건(8766)을 다시 맞췄으므로, 이 쪽들의 인용은 다시 확인해야 한다. **알리는 일은 사용자가 한다.**
- 손으로 고칠 4곳(8766)이 남았다: p.470 `Yinittedae`→Yinitidae, p.475 `librigenae`→librigena, p.490 `Family REDLICINIDAE`→REDLICHINIDAE, `RedlichinidaeZHANG`→`Redlichinidae ZHANG`.
- 데스크톱(kopridesktop)은 아직 안 돌렸다. 처음 돌리는 것이라 `--from-original`은 필요 없다.

## 남은 일 (12-15 정리)

HANDOFF의 Treatise 항목에 순서대로 적었다.

1. PalaeoAngelo 재확인(사용자가 알린다).
2. ~~8766의 손으로 고칠 4곳~~ — 서버 반영(아래 절), 데스크톱은 3과 함께.
3. kopridesktop 실행(dry run 뒤 `--execute`, Zotero 반영 포함).
4. (선택) 다른 출판사 PDF로 넓힐지.

## 손으로 고친 4곳 반영 (12-15 01:02)

- pm - paleoserver가 `textlayer_manual.json` + `apply_manual`을 만들었다(b476d8c, 0.29.5). 거의 같은 때 pm - ocrserver도 별도 도구를 만들었으나, manual 목록이 `fix_ocr_textlayer` 안에 붙어 `--from-original` 재실행에도 남는 쪽이 나아서 그쪽을 버렸다.
- 서버는 0.29.4 그대로였으므로, 같은 4개 편집을 `docker exec -u app pmserver-web-1 python -`로 일회성 적용했다(정확히 한 번 나오는지 확인 → JSON 백업 `.pre-edit-20261215_010232` → JSON 쓰기 → 8766 passage 551개 재생성). 쪽 470·475·490.
- p.470은 글자층대로 `[Yinitidae HUPÉ, 1953a`(저자명 소문자 → 작은 대문자)다. manual 목록 항목도 `Yinittedae Hupé, 1953a` → `Yinitidae HUPÉ, 1953a`로 넓혔다.
- 확인(읽기 전용, 서버 데이터): 지금 본문에 manual 목록을 대면 4개 모두 `already made`. 원본 OCR(`.pre-textlayer-20261215_003209`)에서 `fix_raw`(3,408) + `apply_manual`(4)을 돌린 결과가 지금 본문과 다른 쪽이 0이다. MCP `read_pages`로 470·475·490을 봤다. p.475의 `librigenae wide`는 글자층에도 그렇게 찍혀 있어 그대로다.
- 0.29.5를 배포한 뒤 `fix_ocr_textlayer`를 다시 돌릴 필요는 없다. 데스크톱은 새 코드로 한 번 돌리면 manual까지 들어간다.
- (pm - paleoserver 덧붙임)
  - 0.29.5는 12-15 01:03에 배포됐다(배포 전 백업 `before-0-29-5`).
  - 배포 직후 `fix_ocr_textlayer --docs 8766 --execute`를 app 사용자로 돌렸다. 4개 모두 `manual: already made`, 바뀌는 쪽 0이라 아무것도 쓰지 않았다.
  - 0.29.5 이미지의 manual 목록은 p.470 항목이 좁은 옛것(`Yinittedae` → `Yinitidae`)이다. 지금 서버 본문에는 영향이 없다.
  - 다만 그 이미지로 `--from-original`을 다시 돌리면 저자명이 `Hupé`로 남는다. 넓힌 항목은 다음 서버 배포 때 들어간다.

## 데스크톱 반영 (12-15 10:10)

- 사용자가 kopridesktop에서 `scripts/fix_ocr_textlayer.py --hashes 6da83e8d,75bf277f`로 dry run을 돌린 뒤 `--execute`를 실행했다.
- 데스크톱 라이브러리에는 2004판(`6da83e8d`, paper 115)만 있다. 1998판 `75bf277f`는 "no processed PDF with this hash"로 끝났다.
- 결과는 **3,412단어**(철자 3,055, 악센트 295, 띄어쓰기 28, 손 수정 4 등)다. 서버 8766의 3,408 + 4와 같다. 원본 OCR 기준 481쪽이 바뀌었다. 데스크톱 OCR이 서버가 가져간 것과 같은 원본이기 때문이다.
- 쓴 것은 셋이다.
  - OCR 캐시. 옛것은 `.pre-textlayer-20261215_101044`다.
  - passage 551개.
  - Zotero 사이블링 JSON("updated").
  - 목록은 `<data>/logs/textlayer_6da83e8d_20261215_101044.tsv`다.
- paper 115에는 processed 파일이 하나 더 있다(16963). 사이블링 JSON이고 스크립트가 `.pdf`만 세므로 건너뛰지 않았다.
- 읽기 전용으로 확인한 것:
  - 554쪽 중 481쪽이 옛 JSON과 다르고, 키 구조는 같다.
  - passage에 `REDLICHIINA` 52, `Yinitidae HUPÉ` 1, `Redlichinidae ZHANG` 1이 있다. `Yinittedae`·`RedlichinidaeZHANG`은 0이다.
  - FTS `cranidium` 108 passage, `doubleure` 3(글자층 기준에서 거부된 곳).
  - 목록에 조각 교체(`ment`, `lami`, `crani` 등)는 없다.
