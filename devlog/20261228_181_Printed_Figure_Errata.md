# 181 — 원문 인쇄 오류를 인쇄된 캡션과 따로 보관 (0.33.3)

2026-12-28. 서버 0.33.3.

## 계기

DiaRUGA는 Shiomi et al. (2013)(doc 9544)의 図19·20을 PaperMeister 캡션 오류로 기록해 두었다.
사용자가 원문 PDF를 확인해 보니 논문 자체가 두 캡션을 뒤바꿔 인쇄한 것이었다
(p.20 사진 7장 + 9항목 캡션, p.21은 그 반대). 본문 기준으로는 DiaRUGA가 고친 대응이 맞다.
PM의 figure 26622·26623은 인쇄된 대로 정확히 들어 있었고, 패널 분할 모델도 "캡션과 그림이 맞지 않는다"는
메모를 남기고 패널·항목을 짝짓지 않았다. 원인을 몰랐을 뿐 OCR 오류는 아니었다.
사용자 결정: OCR 오인식으로 고치지 말고, **원문 오류와 교정 내용을 구분해서 보존**한다.

## 구현

- `FigureErratum` (migration 0019, `library/models.py`): figure, kind(`swapped_caption` / `caption_error`),
  status(`confirmed` 사람이 PDF로 확인 / `suspected`), summary, counterpart, corrected_caption,
  corrected_entries_json, evidence, recorded_by. 캡션·항목·패널은 인쇄된 그대로 둔다.
- `library/errata.py`: `record_swap(a, b)`는 양쪽에 상대의 인쇄 캡션·항목을 교정으로 적는다(다시 기록하면 교체).
  `record_error`. 기록하면 `caption_locked`를 걸어 캡션 단계가 손대지 않는다.
- 노출: `get_figure`는 `printed_caption_errors`(교정 캡션·항목·근거 포함), `find_figures`는 표시와 상대 도판 id만,
  `figure_rows.view`(API·웹)는 `printed_errors`. 웹 Figures 탭은 캡션 위에 주황 띠를 보인다(ko 번역 3줄).
- `manage.py figure_errata`: 목록(인자 없음), `--swap A B`, `--error A --summary`, `--remove A`, `--confirmed`, `--execute`.
- 테스트 `test_a_caption_the_paper_printed_under_the_wrong_figure`. 서버 383 passed / 62 skipped, ruff 통과.

## 비슷한 사례 검토

패널 메모에 mismatch/inconsistent with/contradict가 있는 도판은 77개(72편)였다. 9544의 두 개를 빼고
75개를 하위 에이전트 셋이 나눠, 그림을 보고 캡션·쪽 본문을 읽어 분류했다. 결과는 76건이다(뒤바뀜 상대 1개 포함).

| 분류 | 건수 |
|---|---|
| 인쇄 오류 (printed_error) | 56 |
| 캡션 뒤바뀜 (printed_swap) | 8 |
| 우리 캡션 연결·파싱 (pipeline_link) | 9 |
| 우리 도판 상자 (pipeline_crop) | 2 |
| 판단 불가 | 1 |
| 패널 모델이 틀림 | 0 |

### 기록한 것: 61건, 61개 도판

- **확인됨(confirmed) 2건**: 9544 図19 ↔ 図20 (26622 ↔ 26623). 사용자 PDF 확인, DiaRUGA.
- **뒤바뀜(suspected)**: doc 2988 FIGURE 12 ↔ 13 (4781 ↔ 4782), doc 8393 Fig. 3 ↔ 4 (65473 ↔ 65474),
  doc 4692 Fig. 16 ↔ 17 (22171 ↔ 22172), doc 4934 FIGURE 10.15 ↔ 10.16 (24727 ↔ 24728).
  doc 4692 Fig. 2·3·4는 캡션이 돌아가며 밀렸다. Fig. 2 그림 ← Fig. 4 캡션, Fig. 4 그림 ← Fig. 3 캡션, Fig. 3 그림 ← Fig. 2 캡션이며,
  세 도판 모두 `swapped_caption` + counterpart로 적었다.
- **인쇄 오류(suspected) 48건**: printed_error 중 신뢰도 high·medium이다. OCR 오독일 수 있다고 한 것
  (40053, 89506, 8678, 43734, 55233)과 같은 그림 중복으로 PDF를 먼저 봐야 하는 것(265328), 판본 차이로 보이는 것(73132)은 뺐다.

### 기록하지 않은 것

| figure | doc | p | conf | 무엇 |
|---|---|---|---|---|
| 8678 | 5 | 37 | medium | Plate explanation (p.33) gives Calliops pygidia as "8-10 - экз. № 43,44/1035": a range of three labels for two specimens, which overlaps 9, already listed as a head shield in "5-7,9". |
| 43734 | 796 | 76 | medium | The caption heading "Фиг. 1, 1а — i" implies 1a-1i, but no 1d entry is given (the plate shows 1d, a single specimen) and there is no 1i. "Фиг. 7, 7а: 7 — кранидий, 7а — пигидий", but on the plate 7 and 7a are both cranid |
| 73132 | 3148 | 83 | medium | The caption describes panels A-Y, but the full-page figure has only A-U. Several descriptions do not fit the images (e.g. B "magnification of shell structure" is a whole valve; D "magnification of broken anterior edge of |
| 55233 | 3462 | 8 | medium | The "male" cranidia list (15, 19, 20, 21, 23 = five specimens) has six entries, including a duplicate "21, x7, UCGM. 43267t". 43267t is also given for female cranidium 22. |
| 89506 | 4860 | 6 | medium | The J-L part of the caption is garbled. The (J) text joins the start of the K sentence to the end of the I sentence. The printed (K) text ('PPL of a transverse section ... broken paired laminae') describes image J. The p |
| 40053 | 5284 | 18 | medium | The holotype SUI 99908 is listed as figs 9.1, 9.5, 9.9, 9.14, but 9.9 is also listed for SUI 99911 (9.4, 9.9, 9.13) and 9.10 is never listed. Panel 9 is the large lateral view that matches 4 and 13. Panel 10 is the anter |
| 57520 | 5832 | 4 | low | The only complaint is the moulds list '6a-h is 外面雄型'. The plate has only 6a and 6b. Everything else (1a-i, 2a-f, 3a-g, 4a-f, 5a-f, 7a-g) agrees. 'h' for 'b' is a typical OCR confusion, so this may be an OCR error, not a  |
| 184389 | 11653 | 11 | low | Under Actiniscus pentasterias (Figs 2, 3, 6-11, 14) the caption has a second "5:" item ("Section of the apical part showing the central button ... and the five surrounding alveoli"), but 5 is already F. pannosus, basal v |
| 265328 | 17495 | 21 | medium | The image printed on the Plate 2 page (p.21) is identical to Plate 1 (p.20, figure 265327): thin sections with m/q/i labels, the same field in cross-nicols and plane light, a foram cluster, and an altered glauconite grai |

### 우리 쪽 오류 (별도 수정 대상)

| figure | doc | p | conf | 무엇 |
|---|---|---|---|---|
| crop 64147 | 29 | 84 | high | The figure box covers only a fragment of Tafel 1 (one view labelled 4 plus one 5-series view); the plate has panels 1a-14 and its explanation (p.83) covers Figs 1-14. The attached caption was cut down to the Fig. 5 block |
| link 126 | 965 | 7 | high | Entry 18 carries the preceding taxon name ("Dalmaniturus parvus ... Encrinurus punctatus (Wahlenberg)"). The printed caption assigns Fig. 18 to Encrinurus punctatus only. Image and caption otherwise agree. |
| link 90918 | 1968 | 67 | medium | The printed shorthand "E1-H1, lateral" was expanded into an entry F1 that does not exist. F has one view, lettered F without a subscript, and the caption separately lists F as subapical. The printed caption is loose but  |
| link 69592 | 3259 | 2 | high | Doc 3259 is a ResearchGate copy whose OCR is garbage. The attached caption is a reconstruction that adds a spurious "(D) SEM image of the same articulated specimen, in lateral (C) and apertural (D) view..." taken from an |
| link 80169 | 3591 | 16 | high | Printed caption and plate agree. Our entries 19 and 24 wrongly start with 'Dellea saratogensis (Resser),', carried over from the previous taxon block. The printed caption gives 19 as Cheilocephalus buttsi and 24 as Ptero |
| link 83681 | 4152 | 21 | high | Printed caption and plate agree. Our entry 21 carries the extra prefix 'Pseudostygina lepida ... Bed 12.' from the previous block, but Fig. 21 is Stenopareia aff. bowmanni only. |
| link 28783 | 4469 | 7 | high | Printed caption and plate agree. Our entries 26 and 27 wrongly start with 'Struveaspis cf. fugitiva (BARRANDE, 1872).', carried over from the Figs 24-25 block. |
| link 52935 | 9735 | 15 | high | The printed caption is fine. Our entry 37 carries the previous heading taxon ("cf. Syntrophina nana") in front of its own heading, "37- Apheorthis cf. A. emmonsi". |
| link 39514 | 10086 | 18 | low | The image has only A-C, and the descriptions A (dorsal), B (ventral doublure), C (oblique free cheek) match them. The caption text reads "A-D, dorsal view", and from it our parser made spurious D, B and C entries (B and  |
| crop 65409 | 10443 | 1 | high | Our figure box covers only the two Velociraptor views (A, B). Panels C-F (Cathartes) are missing, and the box takes in body text on the right. The caption is fine. The 5 mm bar visible on B does not match the caption sca |
| link 253725 | 16333 | 16 | high | This record is named "Figure 13" and carries the Figure 13 caption (limestone layers within basalt, Sample 27-261-34-1), but the box on p.16 is Figure 9 (radiolarian claystone: A = SEM of manganese-carbonate rhombs, B =  |

- **link 5건**(126, 52935, 80169, 83681, 28783)은 같은 모양이다. 플레이트 설명에서 **앞 분류군 이름이 다음 항목 앞에 붙어 들어갔다**.
  아래 "앞 분류군이 붙던 항목"에서 고쳤다(0.33.4).
- **crop 2건**(65409, 64147)은 상자가 도판 일부만 덮는다.

## 앞 분류군이 붙던 항목 (0.33.4)

원인은 모델이 아니라 `papermeister/figure_segs.py`의 조립이었다. 캡션 연결은 segs 형식으로 답을 받는다.
항목 설명은 열린 `h1` + `h2` + 항목 글로 만든다. 그런데 프롬프트는 "번호 줄이 분류군을 함께 실으면 그 줄 전체가 `e`"라고 시킨다.
그래서 그 `e` 앞에 이전 분류군의 `h1`이 그대로 붙었다("Fig. 21. Stenopareia …" → "Pseudostygina … Stenopareia …").

- `link.segs.md`: 자기 분류군을 실은 `e` 앞에서 열린 제목이 남아 있으면 빈 `h1 ::`로 먼저 닫게 했다.
  빈 `h1`은 원래 코드에서도 제목을 비운다. 캡션에 빈 줄도 생기지 않는다(테스트 추가).
- 프롬프트가 바뀌면 판이 `link-v1-03d093d264e1`이 된다. 직전 segs 판 `link-v1-8d37240149cd`도 `ACCEPTED_VERSIONS`에 넣었다.
  그래서 전체 도판이 다시 나가지 않고, 지목한 것만 다시 묻는다.
- 정규식으로 기존 항목을 고치는 길은 버렸다. 전체 항목에 시험하니 정상 항목이 약 3,000건 걸렸다.
  "분류군 이름처럼 보이는 문장"과 "그룹 제목"을 글자만으로는 가를 수 없었다.
- 서버 `manage.py relink_figures IDS [--execute]`: 데스크톱 `link_figures.py --relink`와 같다. 키·캡션·항목·시도를 지우고
  문서를 UPLOAD 우선순위로 다시 큐에 넣는다. 사람이 잠근 캡션은 거부한다.
- 12-28 17:39 0.33.4 배포 뒤 5개를 다시 보냈다. 5개 모두 새 판으로 연결됐고, 앞 분류군이 붙지 않았다.
  예: 83681 #21 "Stenopareia aff. bowmanni …", 52935 #37 "Apheorthis cf. A. emmonsi …", 28783 #26 "Otarion sp. …".
  126에는 `entries_changed_unmapped` 표시가 붙었다. 항목이 바뀌어 패널 짝을 다시 지어야 한다는 뜻이고, 검토 대상으로 남는다.

## 사람 확인

suspected 59건은 확인용 artifact(비공개)로 만들었다. 도판마다 판정 근거, 교정안, 원문 PDF 쪽 링크, 판정 버튼이 있다.
결과가 오면 confirmed로 올리거나 지운다.

## 남은 일

- suspected 59건을 사람이 PDF로 확인한다. 확인되면 `--confirmed`로 다시 기록하거나 status를 올린다.
- crop 2건(65409, 64147).
- 패널 메모에서 원문 오류 후보를 새로 찾는 작업을 정기적으로 할지는 정하지 않았다.

검토 원자료: 스크래치패드 `errata_review{1,2,3}.json`, `errata_plan.json` (세션 임시).
