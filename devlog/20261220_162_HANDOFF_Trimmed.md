# 162 — HANDOFF 정리

2026-12-20. 서버 처리 상태도 이때 확인했다.

## 왜

HANDOFF.md가 49,374자로 불었다. "현재 상태와 남은 일만" 둔다는 파일에 끝난 일의 기록이 쌓였고, "현재 상태"의 날짜는 11-29였다. 14,449자로 줄였다. 전문은 `git show ab0ff22:HANDOFF.md`.

## 어떻게

- 끝난 일은 뺐다. 식별자(키, 커밋, 버전)로 devlog를 검색해 **HANDOFF에만 있던 것은 아래 부록에 그대로 옮겼다.** 경로만 고쳤다.
- 남은 일로 적혀 있던 것 중 확인해서 뺀 것: phyloserver 저장소의 nginx include(들어 있다), `seal impression` 보정의 서버 배포(`d57f622`, 그 뒤 0.29~0.32가 나갔다), i2m 모델 가져오기(4,342개, 분할 자리 계산 포함 끝), 위키 파일럿(44/44).
- 환경 상수, 운영 규칙, 앱·P16 백로그는 손대지 않았다.

## 서버 처리 상태 (12-20 21:15)

| 단계 | 완료 | 대기 | 포기 |
|---|---|---|---|
| OCR | 14,532편 456,840쪽 | 4,418편 75,180쪽 (+ 진행 중 2편 231쪽) | 1 |
| Info | 14,532 | OCR 뒤 | 0 |
| References | 14,497 | OCR 뒤 | 35 |
| 도판 | 14,532 | OCR 뒤 | 0 |

`/healthz`는 `offsite_stale`로 degraded였다. 12-19·12-20의 NAS 백업이 서버가 멈춘 동안 빠졌다(161).

---

# 부록 — HANDOFF에서 옮긴 것

적힌 때의 기록이다. 여기 나오는 "지금", "남은 일"은 지금의 것이 아니다.

## A. 현재 상태 (11-12 ~ 12-07)

- **11-24 ~ 29**([119](./20261129_119_Brachiopod_Trilobite_OA_Batches.md)): i2m 요청으로 **완족류 OA 789편**(`1. Brachiopod Literature` J8R4EK7B, 시대별 하위 7개)과
  **삼엽충 OA 315편**(새 항목 306, `1. Trilobite Literature`의 시대 컬렉션 + 이달분 `2026-11` HSP9GT3X)을 OCR → Zotero → 도판까지 처리해 i2m에 넘겼다(dolfinid 경유, 받고 지움 확인).
  200쪽 넘는 8편도 도판 처리했고, 두 배치 전체에 **detect와 캡션 재시도·패널 분할을 손으로 한 번 더** 돌렸다(큐가 안 하는 단계).
  그 사이 11-26 동기화분 74편 OCR·Info, Lautenschlager 2016 중복 병합
- **12-02 Zotero 동기화**(v119769 → v122025, 앱의 `ZoteroSyncWorker`를 화면 없이 돌림): 새 컬렉션 **`한지`**(`ZKDYL7U7`)에 13편이 들어왔다. 나머지 1,096항목은 다시 받았지만 바뀐 것이 없었다. 휴지통도 그대로다.
  - **OCR은 13편 모두 끝났다**(PaperFile 22424~22436, 실패 0).
  - **References도 12편 모두 끝났다**(12-03, Qwen, 536초): 259건, 라이브러리 논문 연결 2건, 오류 0. 11111은 번호 52개 목록에서 84건이 나왔다 — 한국어·영문 참고문헌을 둘 다 싣는 학술지라서다.
  - **도판은 12-03 17:49 틱이 서버에 냈다**(캡션 연결 10편, 11111·11114는 detect 먼저). 12-02 14:34 틱이 OCR 중일 때 이 컬렉션을 계획해 빈 목록으로 끝냈던 것이다 — 아래 도판 큐 항목과 [121](./20261203_121_Figure_Queue_Picks_Up_Late_Files.md).
    서버는 먼저 온 것부터 처리하고(시간당 ~10항목), 앞에 0.* 원고 컬렉션들이 있어 몇 시간 뒤에 들어온다
  - **Info도 12편 모두 끝났다**(12-02 20:00, Qwen. 낮에는 GPU 1의 A-guitar10 학습으로 Qwen이 내려가 있었다). 앱 순서 그대로 도는 `D:\ocr-jobs\sync-20261202\pm_info.py`로 돌렸다.
    - Zotero에 쓴 것 3(11111·11113·11114, 파일명 제목이던 부모가 모두 진짜 제목을 얻었다), 이미 같음 1(11103), **검토 대기 8**(`override_conflict`).
    - 검토 대기 8편은 Zotero 쪽이 이미 채워져 있고 다른 것은 대개 사소하다. 학술지는 Zotero가 정식 이름, 추출이 약칭 `Journal of Korea TAPPI`다(5편).
      11102 제목의 `Paper?mulberry`는 Zotero가 깨진 것이라 추출(`Paper-mulberry`)이 맞다. 11107은 Zotero 저자 4명, 추출 2명이다
    - **11111의 저자가 `현, 이 상`으로 들어갔다** — 표지의 띄어 쓴 이름 '이 상 현'을 서양식 "First Last"로 나눴다. Zotero에서 `이, 상현`으로 바로잡았다(`fix_11111_author.py`, 앱의 대조 Apply와 같은 경로)
  - **띄어 쓴 한중일 이름이 Zotero에 거꾸로 들어가던 버그를 고쳤다** — '小林 貞一'이 lastName 貞一 · firstName 小林이 됐다. 이제 띄어쓰기는 성 | 이름(성이 앞)으로 읽고,
    한 글자씩 띄운 이름('이 상 현')은 붙여서 3→1/2·4→2/2로 나눈다. 데스크톱 대조 화면의 `split_author_name`은 이제 Zotero 쓰기와 같은 함수다(`tests/test_author_split.py`).
    가타카나로만 쓴 이름은 서양식 순서를 유지한다(`4871d71`). 일본 논문은 외국인 이름을 대개 이름-성 순서로 쓰기 때문이다('ロバート ジェンキンス').
  - **12-03에 이미 거꾸로 들어간 이름 207개(136편)를 Zotero에서 바로잡았다**(사용자 결정, `D:\ocr-jobs\cjk-names-20261203\fix_names.py`, 목록은 `reversed_names.tsv`).
    - 저자 항목 중 정확히 거꾸로 된 형태인 것만 바꿨고, 다른 저자와 편집자는 그대로 두었다. 다시 세어 보니 남은 것은 0개다.
    - 추출 때 잘못 읽힌 이름은 손으로 고쳤다: 9668 `막 용 선` → 박, 용선; 9785 `최범 영` → 최, 범영과 `氣 원 서` → 기, 원서; 9308 ルグラン, ジュリアン.
    - 9785(KIGAM 2016 보고서)의 연구진 25명은 2쪽 이미지와 대조해 맞췄다.
      `홍, 발`은 실제 이름이다(사용자). 두 글자 이름을 세 글자 폭으로 벌려 쓴 것이다. 그 옆의 `황 재`와 `홍`은 한 사람(황재홍)이라 한 항목으로 합쳤다.
      OCR 오독 3개도 고쳤다: 이승려 → 이승렬, 조등통 → 조등룡, 한중규 → 한종규(`fix_9785.py`)
  - **KIGAM 과제 GP2015-005의 연차보고서 정리**(12-03, 사용자 결정, `D:\ocr-jobs\kigam-20261203\merge_and_fix.py`).
    - 7421(`7EDQ5N73`)과 9785(`FQ2UWQZ3`)는 같은 PDF였다(md5 `ad5ab863…`, 2016년 2차연도 보고서). 서지가 있는 `FQ2UWQZ3`을 남겼다.
      - `FQ2UWQZ3`: 두 컬렉션(화강암 + 지질정보시스템)에 넣고 `dc:replaces`를 달았다. 제목 오타(충서 → 층서)를 고치고, 보고서 번호 GP2015-005-2016(2) · 연차보고서 · 한국지질자원연구원 · 2016-12를 채웠다.
      - `7EDQ5N73`은 PDF·JSON과 함께 휴지통에 넣었고, 동기화로 로컬에도 반영됐다(살아 있는 논문 10,946편).
    - 7422(`PH8WESD9`)는 같은 과제의 2015년 1차연도 보고서다. 제목이 상위 사업명이었고, 연도가 없었고, 저자는 기관 하나뿐이었다.
      표지와 2쪽 이미지대로 고쳤다: 과제명을 제목으로, 사업명을 총서로, GP2015-005-2015(1), 2015-12, 저자 30명(책임자 고희재, 연구원 28명, 위탁책임자 최태진).
- **12-07 Zotero 동기화**(v122025 → v122667, `D:\ocr-jobs\esi-20261207\`): 새 항목 7개, 휴지통 변화 없음. 살아 있는 논문 10,953편.
  - 새 컬렉션 **`Earth Science Informatics`**(`CB8C8EC3`, Folder 581, `Journals and Series` 아래) 4편(paper 11115~11118, 2026~27 Springer 논문)은 끝까지 처리했다:
    OCR 4 → Info 4편 모두 Zotero에 씀(DOI 4개는 본문에 찍혀 있고 doi.org에서 해당 Springer 논문으로 열린다) → References 157건(보유 논문 연결 7) →
    도판 39개 모두 캡션, 4개 분할(패널 26). 도판은 틱이 처리했다 — 14:09 틱이 OCR 중인 컬렉션을 빈 목록으로 끝냈다가, OCR이 끝나자 다시 열었다(121 수정이 처음 실제로 일한 경우)
  - 새 컬렉션 **`AI and human`**(`RMQMWL7B`, Folder 580, `IT` 아래) 3편(paper 11119~11121)도 같은 날 끝까지 처리했다(`D:\ocr-jobs\aihuman-20261207\`):
    OCR 3 → Info는 Zotero에 쓴 것 없음(이미 같음 1, 검토 대기 2 — **두 편 모두 Zotero 쪽이 맞다**: 11119는 추출 DOI가 점 하나 빠진 `10.1162/ARTL.a475`로 doi.org에 없고,
    11121은 추출 제목에 각주 `*`가 붙고 arXiv DOI가 없다) → References 182건(보유 논문 연결 3) → 도판 20개 모두 캡션, 12개 분할(패널 30)
  - **`cli.py process`가 파일 2개를 말없이 건너뛰었다**(`7241f80`에서 고침): 파일 이름의 `ü`(Aktürk), `ç`(Tunç)를 cp949로 리다이렉트된 stdout이 못 써서 시작 줄 출력이 try 밖에서 터졌고,
    `as_completed`가 그 예외를 버려 "2 processed, 0 failed"로 끝났다. 이제 CLI는 UTF-8로 쓰고, 처리 전에 터진 파일은 실패로 세고 pending으로 남긴다(`tests/test_pending_files.py`)
- **12-03 Info, 2026-05에 들어온 옛 논문 442편**([120](./20261203_120_Info_For_Older_Papers_And_DOI_Guard.md)) — Info가 한 번도 안 돈 1,538편 중에서다. OA 두 배치 1,096편은 doi.org·i2m에서 서지를 받아 왔으므로 돌리지 않는다(사용자 결정).
  - 결과는 검토 대기 334, 이미 같음 58, Zotero에 씀 49, 오류 0이다(149분, Qwen).
  - **Zotero에 쓴 DOI 36개 중 17개가 틀렸다**: 없는 DOI가 14개, 다른 논문의 DOI가 3개다. 20항목을 Zotero에서 바로잡았다(`fix_applied.py`): DOI 15개를 비우고 3개를 고쳤으며, 7476 학술지와 7779 제목·저자도 고쳤다.
  - **이제 자동 반영은 논문 OCR 본문에 찍혀 있는 DOI만 쓰고, 맨 DOI로 쓴다**(`_doi_is_printed`, `tests/test_doi_fill.py`). 이번 것에 대 보면 틀린 17개 중 15개를 막고, 맞는 19개 중 1개를 놓친다
  - 그다음 동기화(15:19)에서, Zotero에서 영구 삭제된 휴지통 논문 147편이 로컬에서도 지워졌다(Zotero 휴지통 557 → 20). 10-26 병합 때 휴지통에 넣은 항목들로 보인다.
    살아 있는 논문은 10,947편, PDF는 11,061개로 셈이 맞는다(10,935 + 13 − 중복 1).
  - 부모 없던 PDF 4편에는 파일명을 제목으로 한 Zotero 부모가 생겼다(paper 11111~11114 → `U6PV9W37` `BE8CCI96` `IF287V4I` `BA78U3RS`). 제목은 Info가 고쳤다(위).
    - 11111과 11112는 **바이트까지 같은 PDF가 두 번 들어온 것**이다(sha256 `5c1e27c7ff28…`, 163쪽). 이상현 2015, 충북대 농학박사학위논문 「한지 제조용 새로운 고점도 닥나무 인피펄프의 제조 및 특성」이다.
      사용자 결정으로 뒤쪽 `BE8CCI96`을 PDF·JSON째 Zotero 휴지통에 넣었고, 남긴 `U6PV9W37`에 `dc:replaces`를 달았다(118과 같은 방식).
    - 11113은 임강혁·최태호 2008, 펄프·종이기술 40(2) 「닥나무 인피섬유의 절단장이 펄프화 및 한지의 물성에 미치는 영향(제1보)」이다.
    - 11114는 이병섭 2021, 충북대 이학석사학위논문 「닥나무 인피섬유 채취부위가 제조된 한지의 특성에 미치는 영향」이다.
  - **처음 돌린 `cli.py process`가 휴지통에 든 pending 파일 6개까지 집었다.** 멈추기 전에 3개(Rácz 1965, Binnekamp 1965, DEBRENNE 2020)를 처리했고, 그 OCR JSON이 휴지통에 든 Zotero 항목 밑에 올라갔다. 휴지통을 비우면 같이 사라지므로 그대로 둔다.
    - CLI와 앱의 Process가 모두 `models.live_file()`로 휴지통을 거르도록 고쳤다(`2bb1317`).
  그날 06:43 `systemd-binfmt`가 다시 돌면서 WSL의 `WSLInterop` 등록이 사라져 Windows 실행 파일이 안 돌았다. 사용자가 다시 등록했다
- **라이브러리**(11-29, 휴지통 제외): 논문 10,935, PDF 11,049(processed 10,939 · skipped 110), 도판 106,582 · 캡션 95,994 · 분할 39,092 · 패널 343,025
- **도판 큐**: **새 배치부터 detect를 먼저 내고, 걷기 뒤 훑기로 남은 캡션을 더 넓게 다시 묻는다**(`e5c5b3f`, 119 §8) —
  같은 답을 받을 요청은 `figure_queue.json`의 `asked` 서명으로 거른다.
  - **12-03부터 늦게 온 PDF도 잡는다**([121](./20261203_121_Figure_Queue_Picks_Up_Late_Files.md)). 매 패스 DB와 목록을 대조해, 목록을 잡은 뒤 OCR이 끝났거나 새로 들어온 PDF(**어느 목록에도 없는 파일**)를
    그 컬렉션과 상위 컬렉션 목록에 붙이고 끝난 배치를 다시 연다. 걷기·훑기는 새 파일만 돈다. 200쪽 넘는 파일은 쪽수를 `long_files`에 남겨 다시 읽지 않는다.
  - 첫 틱(17:49)이 **22배치를 다시 열어 103개 파일**(그중 84개는 도판 행이 하나도 없었다; 대부분 11월에 들어온 원고 컬렉션 논문)을 붙이고 80파일·112항목을 냈다. 오류 0
- **`link_figures.py` 키 버그 수정**(`26ff278`): 읽기 범위로 연결한 도판이 계속 due로 남던 것. 큐 경로는 원래 맞았다. 옛 행 266개(09-18 ~ 10-17)는 그대로 — 캡션은 맞다
- **라이브러리 미러**([P01](./20261129_P01_Library_Mirror_On_NAS.md)): 11-29에 첫 실행을 마쳤다. 사본은 **18:40 스냅샷, DB sha256 `a3c2545eb120…`**이다.
  - 연구소 사본: NAS `public/PaperMeister/library/`. kopridesktop에서는 `Z:\PaperMeister\library`, ocrserver에서는 `/nfs/temp-share/PaperMeister/library`다.
  - 집 사본: `/nas/JikhanJung/1. Large Data/PaperMeister/library/`. pdf_cache는 10-22 사본에서 하드링크로 엮었고, 10-22 사본은 그대로다.
  - 두 사본 모두 `--check --full`이 22,208항목 0/0/0/0이다. 집 MANIFEST는 연구소 것과 경로·크기·sha256이 모두 같다.
  - 다시 돌리는 순서는 P01 "다음에 돌릴 때"에 있다: `mirror_library.py` → `mirror_relay.py send`(Windows python) → m710q `receive`.
  - **사본의 DB는 직접 열지 않는다.** 로컬로 복사한 뒤 `mode=ro&immutable=1`로 연다.
- **ocrserver GPU**: GPU 0 chandra-a, GPU 1 Qwen + panels shadow(`mode-llm.sh`, `LLM_GPU=1`). `--allow-no-ocr`는 쓰지 않는다

### 이전 상태 (2026-11-12)

- **최신 릴리스 v0.2.4**(2026-11-12 08:29 KST 발행, 3플랫폼, build 499, 릴리스 커밋 `c24be87`) — v0.2.3 이후 버그 수정·의존성 갱신만 있어 patch로 올렸다.
  release.yml의 Ubuntu 테스트가 apt DNS 장애(Ubuntu 미러 주소를 못 찾음, 코드와 무관)로 두 번 실패해, 사용자 결정으로 30분 뒤 실패한 잡만 재실행했고 세 번째에 통과했다.
  산출물 4개 + SHA256SUMS, 체크섬은 GitHub asset digest와 일치. 코어(Phase 1~3 + D), references(P11~P14), 4월 배치 재OCR([114](./20261022_114_April_Batch_ReOCR_And_Fragment_Guard.md)), **P16 도판 1차 완주**까지 끝났다
- **라이브러리**(10-27, 휴지통 제외): 논문 9,766, PDF 9,770, 도판 97,435. **대기 0** — 대기하던 27개(10-22 동기화분 12 + 6~10월에 들어와 Process를 안 돌린 15,
  실패 이력 없음, paper 9899~9925 / PaperFile 20022~20048)를 10-23에 OCR → Info → References → 도판까지 끝냈다
  (Info는 Zotero에 쓴 것 1·쓸 것 없음 1·검토 대기 16·이미 같음 9, references 1,881·보유 논문 연결 195, 도판 218·캡션 190·분할 75). 부모 없던 PDF 3개는 `auto_promote_standalone`이 Zotero 부모 항목을 만들었다.
  그중 이미 있던 논문의 중복 항목 5개는 10-26에 옛 항목으로 병합했다(새 항목은 휴지통). 논문이 아닌 문서(검토 노트 등)는 **그대로 둔다**(사용자 결정 10-26 — 이것 말고도 꽤 있다).
  같은 날 **라이브러리 전체의 같은 DOI·제목 중복 142항목(135묶음)도 같은 방식으로 병합**했다 — PDF 내용을 대조해 같은 문서인 것만. 10-27에는 한 항목에 같은 논문 PDF가 두 벌 이상 붙은 49편에서 사본 53개를 지웠다(출판본·본문 텍스트를 만든 파일을 남김). [118](./20261026_118_Library_Wide_Duplicate_Merge.md)
  PDF 다운로드는 이제 `%PDF` 검사 + 재시도를 거친다(KOPRI 차단 페이지). 전부 [117](./20261023_117_Pending_OCR_And_PDF_Download_Guard.md)
- **P16 도판** — 1차 완주(10-21 05:05, [115](./20261022_115_P16_Unattended_Run_First_Pass.md)): ≤200쪽 파일 9,554/9,554, 도판 99,041, 캡션 88,762(89.6%), 분할 35,181.
  작업 스케줄러 `PaperMeister Figure Queue`(5분 틱)가 계속 돈다. 끝난 컬렉션에 새로 넣은 PDF도 12-03부터 다음 틱이 잡는다(121)
- **논문 라이선스 데이터는 figsplit이 관리한다**(사용자 결정 10-22) — 첫 조사 [R04](./20261021_R04_Paper_License_Survey.md), 표·조사 도구는 jikhanserver figsplit
  (`/mnt/disk1/figsplit-data/licenses/`, figsplit 저장소 `data/licenses/`·`data/scripts/licenses/`). figsplit 학습·공개 범위 결정도 그쪽에서
- **백업**: DB는 매일 04:00 jikhanserver `/mnt/disk1/backups/papermeister/`(24개 보존). 데이터 디렉터리 전체는 **한 번만** 떠 두었다 —
  `/mnt/disk1/backups/papermeister-full/20261022-1628/`(10-22 Zotero 정리 **전** 상태, 63.9 GB). figsplit용 라이브러리 사본(DB+PDF+OCR JSON, 정리 뒤)은
  `/mnt/disk1/figsplit-data/papermeister/`(주인 figsplit) — [116](./20261022_116_Library_Copy_Backup_And_Zotero_Cleanup.md)
- **Dependabot lock refresh 복구**(12-08, [123](./20261208_123_Dependabot_Lock_Refresh_Off_Pull_Request_Target.md)): 12-07부터 `startup_failure`였던 원인은 **GitHub가 공개 저장소의 `pull_request_target`을 기본으로 막은 것**이다(실행 페이지 annotation에만 나온다).
  트리거를 `pull_request` + `contents: write`로 바꿨다(`9afed89`). #50(PyQt6 6.12.1, `bb6e3a3`)과 #52(pyzotero 1.18, `e35d31f`)를 병합했고, main CI는 green이며 열린 PR은 0개다.
  리베이스 댓글에 반응하지 않던 #52는 `@dependabot recreate`로 풀었다. 이 체크아웃의 원격은 이제 `github-jikhanjung`이고, 커밋 작성자는 Jikhan Jung이다(저장소 로컬 설정)
- **의존성**(11-06, PR #43 `e01289b`): 열려 있던 Dependabot PR 7개(#33 #34 #36 #38 #39 #41 #42)를 한 PR로 합쳐 lock을 한 번에 재생성·병합하고 원래 PR은 닫았다.
  PyQt6 6.12.0(qt6 6.12.0, sip 13.13.0)·peewee 4.5.3·pyzotero 1.16.0·truststore 0.10.5·platformdirs 4.14.5로 올라갔고, Pillow 13.0.0·pypdfium2 5.14.0은 이미 lock에 있었다(하한만 상향).
  CI 전부 green(Linux·Windows 테스트, lock-check, pip-audit, CodeQL).
  11-10: Dependabot PR #44(platformdirs 하한 4.14.5, lock 변경 없음, `b5ad7b0`)와 #45(pypdfium2 5.15.2, `c4a9638`)를 병합해 열린 Dependabot PR은 0개다.
  #45는 lock 커밋의 CI가 `action_required`로 멈춰 있어 사용자가 Approve and run 한 뒤 Linux·Windows 테스트(둘 다 5.15.2 설치 확인), lock-check, pip-audit, CodeQL 전부 green을 보고 병합했다.
  5.15부터 릴리스 wheel이 pdfium-binaries가 아닌 소스 빌드다 — 11-12에 v0.2.4 설치본으로 제자리 업그레이드해 프로즌 빌드의 PDF 탭이 그려지는 것을 사용자가 확인했다
  11-12: **Windows Anaconda env를 lock에 맞췄다** — 사용자가 `pip install --require-hashes -r requirements.lock`(15개 갱신: PyQt6/Qt 6.11.0→6.12.0, pypdfium2 5.13.0→5.15.2,
  peewee 4.3.0→4.5.3, Pillow 12.3.0→13.0.0, pyzotero 1.13.7→1.16.0 등). `pip check` 깨끗, PDFium 159.0.8149.0 소스 빌드 로드, 앱 PDF·Figures 탭 정상,
  도판 틱(pythonw)도 새 env로 오류 없이 돈다(큐가 비어 렌더는 안 거침). PowerShell에서 따옴표 경로를 실행하려면 `& "…\python.exe"`(또는 env 활성화 후 `python`)
- **Zotero에서 첨부 하나만 휴지통에 넣으면 앱에서 사라진다**(11-12, PR #47, 118 §8.4) — 도판(Figures·Text 탭), 대표 PDF, 목록 행, Stages 도판 수가 `figure_store.shown_file()` 한 규칙을 따른다.
  논문째 휴지통에 간 것은 파일을 모두 보여준다(Trash 보기). 파이프라인 레인은 이 함수들을 안 써서 그대로다

## B. 조수·서버 0.12 ~ 0.22 (12-09 ~ 12-11)

- **조수(P01)** 1단계(12-09, [134](./20261209_134_Assistant_Stage1_Tools_MCP.md), 0.12.0): `/PaperMeister/mcp` 도구 8개 + `server/askpapers`(`claude -p`/API 러너, 평가 31문항). 첫 3문항 답 양호. 32문항 claude 전부 통과(인용 479건 모두 도구 결과에 있음), qwen 백엔드(ocrserver 2×128K·이미지) 비교 — 사실 확인엔 쓸 만, 종합은 Claude. 다음: 2단계 웹 채팅 — 테스트 기간엔 연구실 계정 `claude -p`(컨테이너에 `CLAUDE_CODE_OAUTH_TOKEN`), P01 끝의 결정 참고
  - **조수 2단계**(12-09, [135](./20261209_135_Assistant_Stage2_Web_Chat.md), 0.13.0): `/ask` 웹 채팅, 모델은 Claude(`claude -p`)·Codex(`codex exec`) 중 선택. `assistant` 컨테이너가 질문 큐를 돌리고 페이지는 폴링, 질문당 도구 120번 한도(MCP에서). **배포 완료**(12-09 18:35): 토큰은 `/srv/pmserver/.env.assistant`, Codex 로그인은 `/data/pmserver/data/assistant/codex/auth.json`, 호스트 compose에 `assistant` 서비스 추가(백업 `docker-compose.yml.bak-20261209`). 배포 확인 질문 Claude 28초·5번·$0.30, Codex 39초·10번 — 둘 다 정상. Codex 반말은 0.13.1 프롬프트로 고침. 0.13.1: 도판 crop을 같은 사이트 iframe에 허용(출처 패널 "연결 거부" 해결). **0.14.0: 웹 한국어·영어**(원문 영어, `locale/ko` 손으로, `python -m pmserver.i18n check|compile`, 헤더 언어 메뉴·쿠키 `pm_language`) + 답의 출처 링크가 `#pm-page-N`으로 그 쪽까지 이동. 0.14.x: 저자·연도 인용 칩, 본문 저자·연도 링크, 도판 단독 보기(패널·캡션), 패널 툴팁. **0.15–0.16: `/users` 사용자·그룹 관리, 관리자 페이지 비밀번호(`pmserver/admin_gate.py`), 관리자는 jikhanjung만, API엔 관리자 범위 없음, "전체" = 나 + 같은 그룹(그룹 없으면 자기 것만), 컬렉션 비공개(하위 포함, 비공개가 이김)** — 배포됨. 0.16.2: 하위 경로에서 관리자 비밀번호 뒤 원래 페이지로 돌아가지 않던 것 수정. **0.17.x(12-10 배포): 상단 "다운로드" — PaperMeister Sync.** Windows 설치 프로그램(PyInstaller onedir: `PaperMeisterSync.exe` 창 + `pmsync.exe` 명령줄, Inno Setup 사용자 단위)은 GitHub `pmsync.yml`이 `pmsync-vX.Y.Z` 태그로 빌드·Release(latest 아님), 서버엔 `server/deploy/fetch_pmsync.sh X.Y.Z`로 `/data/pmserver/data/downloads/`에 올린다. 다른 OS는 서버가 만드는 Python zip. **pmsync-v0.1.0 릴리스·서버 반영 완료.** Zotero 재시도 헬퍼를 `zotero_writeback`→`zotero_client`로 옮김(다운로드가 peewee를 끌어오던 버그). 0.17.2: OCR 크기 상한 200→500 MB(`PMSERVER_OCR_MAX_MB`; `docs/WRAPPER_API.md`의 200MB는 낡은 사본, 실제 wrapper는 410 MB도 받음) — 큰 책 7권 재처리 중. 0.17.3: 비공개 문서가 참고문헌·피인용·MCP에 흔적을 남기지 않음. 0.17.4–0.17.7: 트리 "내 라이브러리" 아래 소스, 빈 공유 소스 숨김(문서 있으면 보임), 공유 소스 클릭 목록, 접힘 상태 localStorage(`pm.tree`). **0.18.0: 동기화한 폴더 자체가 컬렉션**(키 `/`, `snapshot.with_folder_root`, 마이그레이션 0009) — 트리에서 폴더 줄 = 그 컬렉션, 통째로 비공개 가능. **pmsync 0.2.0**: 창 한국어/English(`pmsync/i18n.py`, 원문은 한국어), 서버 주소 기본값 `http://172.16.116.98/PaperMeister` — Release·서버 반영 완료. **0.18.1: 폴더·업로드 PDF(자체 서지 없음, `pages.BARE_ITEM_TYPES`)는 "내 라이브러리"에서도 문서 표시 서지(Info)로 보이고 정렬된다.** **0.19.0: 그런 항목은 Metadata 탭 "서지 수정"으로 주인이 서지를 고친다**(`library/items.py`, `POST /items/<pk>/bibliography`, Zotero 항목은 거부). 고친 값은 `Item.edited_at`(마이그레이션 0010)과 함께 남고 스냅샷이 덮지 않으며 표시 서지에도 반영, "수정 취소"로 Info 서지로 되돌린다 — 둘 다 12-10 배포. **0.20.0: 서버 컬렉션**([P01](./20261210_P01_Server_Collections_Plan.md), 12-10 배포) — 사용자당 `Source.SERVER` 하나, 컬렉션은 웹에서만 만들기·이름·옮기기·지우기, 문서 단위로 넣고 뺌(`CollectionDocument`, 마이그레이션 0011, `library/server_collections.py`). 목록 체크박스 + "넣기" 막대, Metadata 탭 카드, 아무 컬렉션 "서버 컬렉션으로 복사"(하위 포함). 동기화 컬렉션은 읽기 전용, 넣어도 더 보이지 않음(보이는 문서와 교집합). AI 정리(2단계)는 **계획만**(사용자 12-10, 착수분은 로컬 브랜치 `wip/ai-organize`). **0.21.0: 라이브러리 위키**([P02](./20261210_P02_Library_Wiki_Plan.md), 12-10 배포) — LLM Wiki 방법론, `<data>/wiki` git 저장소(`PMSERVER_WIKI_DIR`), `wiki/ingest.py`(Qwen, 논문당 커밋 하나, 그룹 공유 논문만), `/wiki` 웹, 조수 `wiki_search`/`wiki_read`. 아직 파이프라인 단계 아님: `docker exec -u 1000 pmserver-worker-1 python manage.py wiki_ingest --docs …|--collection N|--adopt` (**root로 돌리면 git이 거부**). 파일럿: 한국 캄브리아기 삼엽충 46편, worker 컨테이너에서 실행 중(로그 `/data/pmserver/data/wiki-pilot.log`). 결정: 그룹 공유 논문만, Qwen, 영어, 위키 대화는 바로 반영+턴 diff·되돌리기. 다음: 파일럿 검토 → 위키 대화 → 자동 ingest·backfill → lint. **0.22.0–0.22.1: 위키 대화**(위키와 이야기하며 고치고 턴 단위로 되돌림) + 파일럿 검토([R05](./20261210_R05_Library_Wiki_Pilot_Review.md))의 ingest 규칙. [R06](./20261211_R06_Wiki_Taxa_vs_Jell_Adrain.md): 위키 삼엽충 속을 Jell & Adrain 2002·Adrain 2011과 대조. 0.22.2: 배포 전 백업 동안 worker를 멈춤(`deploy.sh`). **0.22.3–0.22.4(12-11 배포): 조수에 SCODA**(`assistant/scoda.py`) — 웹 채팅은 `scoda_genus`(SCODA `search_taxa`로 이름을 찾아 속 정보), CLI는 SCODA 자체 MCP. Treatise 패키지 synonymy는 trilobase v0.3.8에서 고쳐져 경고 메모를 뺐다. **0.22.5(12-11 배포)**: `scoda_genus`가 패키지의 `list_available_queries`를 읽어(10분 캐시) 없는 쿼리는 보내지 않는다 — `genus_synonyms`는 trilobita에만 있어 SCODA 로그에 "Named query not found"가 쌓였다. trilobase v0.3.10에서 porifera가 우리가 다시 만든 Treatise TSF(1955·1972·2003–2015, `trilobase/data/sources/_regen/`)로 재빌드됐다. 남은 일: 자동 ingest·backfill → lint. 다음: 실제 Windows PC에서 설치·Zotero 동기화 확인. MCP는 `claude mcp add --scope user --transport http papermeister http://localhost/PaperMeister/mcp --header "X-PM-User: <ID>"`(paleoserver에서). 모델 비교 artifact: https://claude.ai/artifact/Jme222aaFRuoXBpozQUtQt
  - **References**(12-09): 대기 0. 데스크톱에서 넘어온 gave_up 45편 중 일반 논문 17편을 다시 돌려 691→1,370건(백업 `/srv/pmserver/data/refs-retry-backup-20261209.json`). 모델 이름은 응답의 `model`에서 기록(0.11.1, `qwen4-35b-a3b-q4_k_m`; 서버 결과는 소급 수정). **후보**: 참고문헌 구간 판정이 표·도판 캡션까지 LLM에 보내는 경우가 있다 — ocrserver 스키마 루프(bad JSON)의 입력이 이것이었다

## C. 로고 정리 (12-14 ~ 12-15)

- **도판 이상 조사와 로고 정리**([R07](./20261214_R07_Server_Figure_Anomaly_Survey.md)·[143](./20261214_143_Emblems_Are_Not_Figures.md)): 글만인 도판은 드물다(수백). 로고·인장은 서버에서 `logo`로 4,481개를 숨겼다(처음 4,347 + 0.28.0 `dismiss_emblems` 77 + 큰 상자 검토 62 − 검토에서 실제 도판 5 = 4,481, 잘못 숨긴 62개는 앞서 되살림). 사람 판정 98건은 `scripts/figure_decisions/`에 있어 데스크톱 스크립트가 같이 적용한다(144). 로고 라이브러리 artifact(https://claude.ai/artifact/HRydEN7nSUMEw4fRYbiw7i)는 1차 정리 끝(909묶음, 이름 합치기 포함, 사용자 "이 정도면 됐다" 12-14). 표시는 db `groups2`/`excl2`. 데이터·스크립트 `~/pm-figure-survey/logo_library/`(library는 컨테이너 `/tmp/lib3/library.json` → `site3/`). **거르기 구현됨(145)**: `papermeister/logos.py` + `logo_library.json`, 조립 직후 서버 `figs_stage.fold_logos`·데스크톱 `figure_lane.fold_logos`. 서버 백필은 0.29.0에서 494개를 접었다(12-14, `/app/data/logo_library_folded_20261214_182459.tsv`, 서버 logo 접힘 합계 4,975). 데스크톱은 `dismiss_emblem_figures.py --library`. 라이브러리에는 Bodleian 등 소장 도장 묶음이 있어 seal impression 예외로 통과한 도장도 그림으로 잡힌다. ⚠️ seal impression 보정은 다음 서버 릴리스에서 들어간다 — 그 전에 서버 `dismiss_emblems --execute`를 다시 돌리지 말 것. 단, 이 예외는 쪽에 찍힌 붉은 소장 도장도 통과시킨다(데스크톱에서 걸린 3개가 모두 그랬다, 144). 릴리스 전에 예외를 좁힐지 정할 것. 조립 규칙 `figures.is_emblem`(설명 앞머리 + 15% 이하), 데스크톱 `scripts/dismiss_emblem_figures.py`(사용자가 그 기계에서 실행 — 12-14 14:15에 144 이전 판으로 3,481개를 접었다. 16:15에 새 판으로 다시 돌려 사람 판정으로 33개를 더 접었다. 되살린 것은 0이다. 12-15 09:58 `--library`로 337편에서 451개를 더 접었다(145, 눈으로 본 결과 오검출 없음). 데스크톱 `logo`는 모두 3,965개, 보이는 도판은 102,544개다), 서버 `manage.py dismiss_emblems`(0.28.0 배포 뒤). 큰 상자 93개는 검토 끝(31 도판 유지, 62 숨김). **4,424개 전체 검토 artifact**(https://claude.ai/artifact/8D3XgCVnqWbdC1RUdfWM5h, db 컬렉션 `logo`에 실제 도판 표시)를 사용자가 고르는 중 — 끝나면 표시된 것을 되돌린다. 소스 `~/pm-figure-survey/review_site/`
