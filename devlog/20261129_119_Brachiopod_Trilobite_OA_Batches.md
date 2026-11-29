# 119 — 완족류·삼엽충 OA 배치 반입, 도판 2차 보완, link_figures 키 버그 (2026-11-24 ~ 29)

대부분 라이브 데이터 작업이다. 코드 변경은 하나다: `scripts/link_figures.py`가 읽기 범위(reading set)로 연결한 도판의
`link_key`에 전문(whole text)이 아닌 요청 digest를 적던 버그를 고쳤다(§7, `26ff278`).
작업용 스크립트는 저장소 밖 `D:\ocr-jobs\<작업>\`에 있다(각 docstring에 목적과 규칙).

## 1. 11-24 ~ 26 — 들어온 PDF 처리

- **`Том+2.pdf`**(키릴 문자, 첨부 SGPU9DTY, `1. Trilobite Literature`에 부모 없이): 부모 항목 **T4G5I94I**를 만들었다 —
  book, Rozova·Varlamov·Makarova, "Опорный разрез верхнего кембрия на р. Чопко… Том II", ВНИГНИ, 2022(연도는 사용자 "2022년 monograph 야"),
  영문 제목·로마자 이름은 Extra에
- **동기화**(11-26, pv 세션 경유 요청): 새 논문 68(부모 있음 39·독립 29), 영구 삭제 파일 9 정리, 대기 74
- **OCR 74/74**(12:55–18:48, 실패 0): passage 3,134, 독립 PDF 30편은 `auto_promote_standalone`이 부모를 만들었고 OCR JSON 74개를 사이블링으로 올렸다.
  `cli.py process`는 자동 모드 분류기가 한 번 막았고 사용자가 "진행해줘."로 승인했다
- **병합**("병합해줘."): Lautenschlager 2016의 같은 해시 중복 — 64TZZZHP(paper 2413)를 남기고 P4E2PJI3(9928)를 휴지통으로.
  **Web API로 부모를 휴지통에 넣어도 자식은 안 따라간다** — 첨부 THC9A9CD·U3696Z4S를 따로 `deleted: 1`로 PATCH했다
- **Info 추출 73편**(qwen, 실패 0): 자동 반영 31·이미 같음 11·검토 대기 31(override_conflict 24, visual_review_flag 7).
  **자동 반영 31편 중 19편이 틀렸다** — OCR 오타, 깨진 CNKI DOI, CJK·전부 대문자 이름, LaTeX 머리말이 학술지명으로. 모두 Zotero에서 고쳤다(9992는 book으로).
  신뢰도 high라도 새로 들어온 소량 배치는 사람이 한 번 보는 게 맞다

## 2. 완족류 OA 789편 (i2m 요청, 11-27 ~ 29)

i2m(image2model)이 대상을 삼엽충에서 완족류로 넓히면서 OCR을 맡겼다. 사용자 조건 "gpu. 쓸 수 있는지 먼저 확인하고" — nvo 세션에서 GPU 0이 비어 있음을 확인했다.

- **입력**: dolfinid로 789편 15,623쪽(이름 = sha256 앞 12자). A 459편 / B 330편
- **OCR**: DB 없이 도는 `ext_ocr.py`. GPU 0 chandra-a만으로 시작해 11-28 14:41에 GPU 1 chandra-b가 붙었다(wrapper 0.3.18, 2ocr, 동시 12).
  **789 ok / 0 실패**, 22:48 완료
- **방향 전환**(사용자 11-28 14:52): "완족류 논문들을 Zotero 에 모두 넣고 OCR 결과까지 같이 한꺼번에 export 한 다음에 i2m 쪽에 넘겨주는 게 좋겠어."
  — A 묶음만 먼저 보내던 `ship.py`는 취소했다
- **Zotero 반입**(`zimport.py`): `1. Brachiopod Literature`(**J8R4EK7B**)에 부모 789 + 첨부 789, 실패 0.
  메타데이터는 DOI 672개 중 671개를 doi.org CSL에서(1개 404), DOI 없는 117개는 i2m manifest에서.
  시대별 하위 컬렉션(`zsubcoll.py`, "시대별로 대충 나눠줘"): 19C or before 49 · 1900~1949 61 · 1950~1979 46 · 1980~1999 109 · 2000~2009 111 · 2010~2019 199 · 2020- 213
- **고친 것**
  - 33b80d3af2c7(Peel 2024, DOI 10.37570/bgsd-2024-73-03)의 PDF가 같은 호 첫 논문(Schnetler et al. 2024, Vilsund)이었다 → 맞는 PDF로 교체(`fix_attachment.py`, 새 첨부 D444V6RS)
  - Tazawa & Shintani(5BC7CFVF) 연도 없음 → OCR로 2021, Sci. Rep. Niigata Univ. (Geology) 36:1–20
  - 같은 호의 Schrøder & Surlyk 2024(Terebratulina chrysalis)를 추가(`add_item.py`, 4PEKI4KT)
- **PaperMeister 반입**(`pm_sync.py` → `pm_stage.py` → `pm_process.py`): OCR을 다시 돌리지 않고 결과 JSON을 캐시에 놓고 처리했다.
  3개 파일에서 `database is locked` → `--workers 1`로 재실행
- **도판**: 도판 큐 배치 570(784파일, 200쪽 넘는 5편은 상한으로 빠짐). 11-28 23:04 첫 link, 11-29 04:40 완료 —
  651 PDF, 도판 6,047, 캡션 5,440, 분할 2,610 → 패널 27,881. shadow(figsplit의 패널 그림자 실행)는 11-20부터 꺼져 있다가 OCR이 GPU를 비운 11-28 22:57에 GPU 1에서 다시 켰다
- **i2m에 첫 export**(11-29 07:22, `export_i2m.py`): 790행(789 + Schrøder), PDF + OCR JSON(`figures` 포함) + manifest + SHA256SUMS, dolfinid 경유. i2m 07:32 확인
- **figsplit**: 별도 배치로 받겠다는 제안이 있었으나 사용자가 "figsplit 쪽에는 보낼 필요 없지 않아? 어차피 PaperMeister 이용해서 split 하게 보내면 Astra 가 자르고 shadow 로 figsplit 이 자를 텐데?" — 별도 배치는 취소(PDF는 나중 평가용으로 figsplit에 보관)

**i2m의 질문 — 나뉘지 않은 도판 3,437개**(11-29 09:59): 처리 대기가 아니라 분할 규칙(캡션 + 항목 2개 이상) 밖이다.
항목 0개 2,230 · 항목 1개 602 · 캡션 없음 447 · 페이지 자리표시 161. 라벨 없는 다면 표본 세트(약 124개, 52편)를 나눌지는 설계 질문으로 남겼다.

## 3. 삼엽충 OA 315편 (11-28 ~ 29)

- **조사**(사용자 "삼엽충 논문들도 한 번 broad 하게 검색해보자"): i2m이 찾은 8,164편 중 PaperMeister에 있는 것 1,777, 없는 것 6,387.
  "A+B 다운로드 받고, 1615편 목록 페이지 만들어줘." → 찾을 목록 아티팩트(v2에서 다운로드 실패 263편 포함 1,878행)
- **다운로드**: 578편 시도, **315 ok**(7,555쪽, 1.6 GB), 263 실패(403 111 · PDF 아님 63 · 연결 55 · 429 24 · 기타 10)
- **OCR**: 11-28 22:51 ~ 11-29 09:06, 315 ok / 0 실패, 10.2시간
- **Zotero 반입**(`zimport.py`, "삼엽충 논문은 시대별 하위 컬랙션에 넣어주고"): `1. Trilobite Literature`(XQNHMNHD)의 기존 시대 컬렉션에.
  - 건너뜀 3: 2dd714c477fa(Kobayashi & Hamada 1978 — 라이브러리에 3쪽짜리 다른 PDF로 PZNUWJTG가 있다), d602e8fe549f·66adf5eb7f97(삼엽충 문헌 아님)
  - 해시 중복 6(`dedupe.py`): 새 항목을 휴지통으로 보내고 기존 항목을 시대 컬렉션에 연결 — T3ZQQHZW·ACFKJA7I·RM2W6RS7·9FZVHARJ(이틀 전 완족류 배치로 들어온 것)·UVHMVZXP·W8GFBCNA
  - 결과 **새 항목 306**
- **"2026-11" 컬렉션**(HSP9GT3X, 사용자 요청을 i2m이 전달): 306 + 완족류 배치로 이달 들어온 중복 4 = 310. 이달 전부터 있던 W8GFBCNA·UVHMVZXP·PZNUWJTG는 넣지 않았다(`month_collection.py`)
- **도판**: 배치 578(307파일) 11:48 완료

## 4. 200쪽 넘는 8편 (사용자 "그러면 삼엽충 끝나고 200쪽 넘는 PDF 들 도판 처리해줘.")

도판 큐의 상한(`--max-pages 200`)은 배치의 파일 목록을 **처음 만들 때만** 거른다. 그래서 큐를 멈추고(`figure_queue.stop`, 첫 "paused" 틱 확인 뒤)
`files_cache`에 8편을 덧붙이고 `done_batches`에서 두 배치를 뺐다(`queue_long_pdfs.py`, 백업을 남김) — 완족류 5편은 570 끝에, 삼엽충 3편은 578 끝에.
12:22에 모두 캡션까지 끝났는데 **Reed 1917**(Girvan 완족류, 24 플레이트)이 문제였다:

- OCR이 플레이트 표기를 "PLX"·"PLXIV"로 읽어 213·217쪽이 플레이트 쪽으로 안 잡혔다 → 그림 조각 37·40개로 흩어졌다. 도판 큐는 detect를 돌리지 않으므로 그대로 남았다
- 플레이트 설명(179–190쪽)이 1단계 읽기 범위(쪽 ±2 + 플레이트 묶음 앞 8쪽) 밖이었다. 큐는 link를 커서로 한 번만 내고 **실패한 행을 더 넓은 범위로 다시 묻지 않는다**

## 5. 두 배치 보완 (사용자 "두 배치 모두 보완")

i2m에 보내기 전에 두 배치 전체에 큐가 빠뜨리는 두 단계를 손으로 돌렸다. 도판 큐는 13:09부터 멈춰 두었다.

**detect**(규칙이 의심한 쪽: 표시 없는 플레이트 쪽, 그림 없는 캡션, 그림으로 본 본문, 번호 중복, link가 "도판 아님"이라 한 것 등) — 서버 작업 314건, 14:27 완료.
`detect_figures.py --execute`는 논문마다 답을 기다려(분당 1편) `--execute --no-wait` + 5분마다 `--collect --execute`로 바꿨다.

| 판정 | 개수 |
|---|---|
| 조각을 합침 | 1,001 |
| 새 도판 | 252 |
| 도판 아님(dismissed) | 174 |
| 상자 조정 | 158 |
| 그대로 | 29 |

같은 PDF의 다른 항목 267건도 함께 갱신됐다. 페이지 자리표시는 완족류 164 → 7, 삼엽충 66 → 2.

**캡션 재시도**: 1차 233건(완족류 424도판·159편, 삼엽충 192도판·81편). 2차를 내니 "due"가 거의 줄지 않았다 → §7의 버그.
고친 뒤 기존 답을 다시 수거해 183건이 바로 연결 표시를 얻었다. 남은 것은 완족류 6도판 — 전문을 읽고도 "설명 없음"이라 답했고, 같은 요청이면 서버가 캐시된 같은 답을 주므로 더 묻지 않는다.

**패널 분할**: 200도판(서버 작업 96건) → 194 기록, 두 배치 모두 due 0. Reed 1917은 24 플레이트 · 항목 946 · 패널 946.

17:23에 큐를 다시 켰다. 568배치 모두 끝, 할 일 없음.

## 6. i2m 전달 (17:28)

| 묶음 | 위치(dolfinid, 폴더 700·파일 600) | 내용 |
|---|---|---|
| 삼엽충 전체 | `~/trilo-oa-20261128/pm-export/` 1.6 GB | 312행(새 306 + 같은 PDF가 이미 있던 6 — 그 라이브러리 항목을 내보냄). 도판 2,411 · 캡션 2,369 · 분할 1,376 · 패널 12,866 |
| 완족류 업데이트 | `~/brach-oa-20261127/pm-export-update/` 107 MB | OCR JSON 790 + manifest. PDF는 그대로라 안 보냄. OCR 본문 790개 모두 첫 묶음과 같음(대조함). 도판 6,047→5,804 · 캡션 5,440→5,366 · 분할 2,610→2,771 · 패널 27,881→29,783 |

도판·캡션 수가 준 것은 조각이 합쳐지고 도판 아닌 것이 기각된 만큼이다. 삼엽충 manifest의 `collection`은 `1. Trilobite Literature/<시대>` 경로로 적었다 —
중복 6건은 완족류 쪽 같은 이름의 시대 컬렉션에도 있어 이름만으로는 어느 쪽인지 모른다. 양쪽 tar sha256과 `sha256sum -c`를 원격에서 확인했고,
i2m이 받아 검증(626줄·792줄)한 뒤 dolfinid의 원본을 지웠다(확인함).

## 7. 버그: link_figures가 읽기 범위 digest로 키를 적었다 (`26ff278`)

`link_payload`는 읽기 범위가 있으면 요청의 `ocr_digest`를 `reading_digest(pages, only)` — **보낸 쪽들의 정체** — 로 둔다.
`link_figures.py::apply_reply`는 이 값을 `apply_link`에 넘겼고, `apply_link`는 그것으로 행의 `link_key`를 만든다.
그런데 `is_linked`는 **전문의 `ocr_digest`**로 비교한다. 그래서:

1. 읽기 범위로 연결한 도판은 캡션·항목이 제대로 저장됐는데도 계속 due였다
2. 다시 내면 같은 요청이라 서버가 캐시된 같은 답을 준다 → `apply_link`는 결과 digest와 (잘못된) 키가 같으니 "unchanged"
3. 시도 수가 오르지 않으니 읽기 범위도 넓어지지 않는다 — 끝없이 같은 답

2차 재시도 139 + 87 due 중 180이 이것이었다. 도판 큐 경로(`figure_pipeline._link`·`collect_finished`)는 처음부터 전문 digest를 넘겨 영향이 없다 — 손으로 돌린 `link_figures.py`만.
고침: `apply_reply`가 `figure_link.ocr_digest(pages)`를 넘긴다. 회귀 테스트 `test_a_figure_linked_from_a_reading_set_is_settled_under_the_whole_texts_digest`
(옛 코드에서 실패, 고친 코드에서 통과 확인).

**라이브러리 전체 조사**(읽기 전용): 캡션이 있는데 같은 상자·다른 digest인 행 388개 — 11-29분 122개는 위 재수거로 고쳐졌고,
**09-18 ~ 10-17의 266개**(100여 파일)가 남았다. 캡션은 맞고 큐는 다시 보지 않으므로 해는 없다. 해당 논문을 손으로 처리하면 다시 묻게 될 뿐이다.

## 8. 그 밖에 배운 것

- **WSL에서 Windows python 출력은 `\r`로 끝난다** — `n=$(python.exe …)`를 `[ "$n" = "0" ]`로 비교하면 영원히 안 맞는다. 수거 루프가 멈추지 않았다. `| tr -d '\r'`
- **`-I`는 `PYTHONIOENCODING`을 무시한다** — cp949 콘솔에서 한 줄짜리가 `UnicodeEncodeError`로 죽는다. 스크립트 안에서 `sys.stdout.reconfigure(encoding='utf-8')`
- **도판 큐의 빈틈**: link는 커서로 파일당 한 번만 내고 재시도 순회가 없었다(시도 < 3인 행이 그대로 남는다). detect도 돌리지 않았다. 이번엔 손으로 메웠고,
  같은 날 큐에 넣었다(`e5c5b3f`): 첫 걷기에서 의심 쪽이 있는 파일은 detect부터, 걷기 뒤 **훑기**(최대 4번)가 남은 detect·캡션을 다시 묻는다.
  같은 내용의 요청은 서버가 캐시된 같은 답을 주고 그 답은 시도로 세지 않으므로, 파일마다 요청 서명(서버 dedup 요소 + 행의 시도 수)을 `asked`에 남겨
  이미 같은 답을 받은 요청은 다시 내지 않는다. 수거(`collect_finished`)도 detect 답을 받는다. 이미 끝난 배치는 건드리지 않는다
- **수거(`--collect`)는 서버 작업 목록 전체를 다시 읽는다** — 완족류 배치 한 번에 15분 남짓. 서버는 최근 1,000건만 보여 준다(`JOBS_LIMIT`)
- 동기화 버그(고치지 않음): Zotero에서 항목을 다른 컬렉션으로 옮겨도 옛 `PaperFolder` 연결이 남는다(`ingestion.py:598` 근처, HANDOFF의 "컬렉션 멤버십 제거" 항목과 같은 뿌리)

## 9. ocrserver GPU 배치 (참고)

11-27 chandra 내려가 있음(학습용) → 11-28 01:01 chandra-a(GPU 0) → 14:41 chandra-b 추가(GPU 1) → 사용자 "2."(밤에 GPU 1 비우기)로
19:03 `LLM_GPU=1` → 22:51 `mode-llm.sh`(chandra-b 끔, Qwen GPU 1, 22:57 shadow) → 11-29 07:15 `mode-ocr.sh`(삼엽충 OCR 마무리) → 09:12 `mode-llm.sh`.
**지금**: GPU 0 chandra-a(동시 6), GPU 1 Qwen + shadow. `mode-llm.sh --allow-no-ocr`는 쓰지 않는다.

## 남은 것

- Kobayashi & Hamada 1978: 라이브러리의 3쪽 PDF(PZNUWJTG)를 OA 5쪽 PDF로 바꿀지 — 사용자 결정
- 라벨 없는 다면 표본 세트(약 124개·52편) 분할 지원 여부 — 사용자 결정
- 266개 옛 키 행 — 그때의 작업은 서버 목록(최근 1,000건)에서 빠졌으므로, 고치려면 고친 `link_figures.py`로 해당 파일을 다시 제출·수거한다
- 라이브러리 미러(NAS·집): [P01](./20261129_P01_Library_Mirror_On_NAS.md) 계획대로 `mirror_library.py`·`mirror_relay.py` 구현
