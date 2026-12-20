# HANDOFF.md

세션 간 인계용. 새 세션은 이 파일을 먼저 읽는다. **현재 상태와 남은 일만** 둔다 — 지난 일은 `devlog/`(아래 "기록 찾기")에 있고,
2026-10-22 정리 전의 전문(세션 요약·운영 일지 포함)은 `git show da5689b:HANDOFF.md`.

---

## 현재 상태 (2026-11-29)

- **11-24 ~ 29**([119](./devlog/20261129_119_Brachiopod_Trilobite_OA_Batches.md)): i2m 요청으로 **완족류 OA 789편**(`1. Brachiopod Literature` J8R4EK7B, 시대별 하위 7개)과
  **삼엽충 OA 315편**(새 항목 306, `1. Trilobite Literature`의 시대 컬렉션 + 이달분 `2026-11` HSP9GT3X)을 OCR → Zotero → 도판까지 처리해 i2m에 넘겼다(dolfinid 경유, 받고 지움 확인).
  200쪽 넘는 8편도 도판 처리했고, 두 배치 전체에 **detect와 캡션 재시도·패널 분할을 손으로 한 번 더** 돌렸다(큐가 안 하는 단계).
  그 사이 11-26 동기화분 74편 OCR·Info, Lautenschlager 2016 중복 병합
- **12-02 Zotero 동기화**(v119769 → v122025, 앱의 `ZoteroSyncWorker`를 화면 없이 돌림): 새 컬렉션 **`한지`**(`ZKDYL7U7`)에 13편이 들어왔다. 나머지 1,096항목은 다시 받았지만 바뀐 것이 없었다. 휴지통도 그대로다.
  - **OCR은 13편 모두 끝났다**(PaperFile 22424~22436, 실패 0).
  - **References도 12편 모두 끝났다**(12-03, Qwen, 536초): 259건, 라이브러리 논문 연결 2건, 오류 0. 11111은 번호 52개 목록에서 84건이 나왔다 — 한국어·영문 참고문헌을 둘 다 싣는 학술지라서다.
  - **도판은 12-03 17:49 틱이 서버에 냈다**(캡션 연결 10편, 11111·11114는 detect 먼저). 12-02 14:34 틱이 OCR 중일 때 이 컬렉션을 계획해 빈 목록으로 끝냈던 것이다 — 아래 도판 큐 항목과 [121](./devlog/20261203_121_Figure_Queue_Picks_Up_Late_Files.md).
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
- **12-03 Info, 2026-05에 들어온 옛 논문 442편**([120](./devlog/20261203_120_Info_For_Older_Papers_And_DOI_Guard.md)) — Info가 한 번도 안 돈 1,538편 중에서다. OA 두 배치 1,096편은 doi.org·i2m에서 서지를 받아 왔으므로 돌리지 않는다(사용자 결정).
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
  - **12-03부터 늦게 온 PDF도 잡는다**([121](./devlog/20261203_121_Figure_Queue_Picks_Up_Late_Files.md)). 매 패스 DB와 목록을 대조해, 목록을 잡은 뒤 OCR이 끝났거나 새로 들어온 PDF(**어느 목록에도 없는 파일**)를
    그 컬렉션과 상위 컬렉션 목록에 붙이고 끝난 배치를 다시 연다. 걷기·훑기는 새 파일만 돈다. 200쪽 넘는 파일은 쪽수를 `long_files`에 남겨 다시 읽지 않는다.
  - 첫 틱(17:49)이 **22배치를 다시 열어 103개 파일**(그중 84개는 도판 행이 하나도 없었다; 대부분 11월에 들어온 원고 컬렉션 논문)을 붙이고 80파일·112항목을 냈다. 오류 0
- **`link_figures.py` 키 버그 수정**(`26ff278`): 읽기 범위로 연결한 도판이 계속 due로 남던 것. 큐 경로는 원래 맞았다. 옛 행 266개(09-18 ~ 10-17)는 그대로 — 캡션은 맞다
- **라이브러리 미러**([P01](./devlog/20261129_P01_Library_Mirror_On_NAS.md)): 11-29에 첫 실행을 마쳤다. 사본은 **18:40 스냅샷, DB sha256 `a3c2545eb120…`**이다.
  - 연구소 사본: NAS `public/PaperMeister/library/`. kopridesktop에서는 `Z:\PaperMeister\library`, ocrserver에서는 `/nfs/temp-share/PaperMeister/library`다.
  - 집 사본: `/nas/JikhanJung/1. Large Data/PaperMeister/library/`. pdf_cache는 10-22 사본에서 하드링크로 엮었고, 10-22 사본은 그대로다.
  - 두 사본 모두 `--check --full`이 22,208항목 0/0/0/0이다. 집 MANIFEST는 연구소 것과 경로·크기·sha256이 모두 같다.
  - 다시 돌리는 순서는 P01 "다음에 돌릴 때"에 있다: `mirror_library.py` → `mirror_relay.py send`(Windows python) → m710q `receive`.
  - **사본의 DB는 직접 열지 않는다.** 로컬로 복사한 뒤 `mode=ro&immutable=1`로 연다.
- **ocrserver GPU**: GPU 0 chandra-a, GPU 1 Qwen + panels shadow(`mode-llm.sh`, `LLM_GPU=1`). `--allow-no-ocr`는 쓰지 않는다

### 이전 상태 (2026-11-12)

- **최신 릴리스 v0.2.4**(2026-11-12 08:29 KST 발행, 3플랫폼, build 499, 릴리스 커밋 `c24be87`) — v0.2.3 이후 버그 수정·의존성 갱신만 있어 patch로 올렸다.
  release.yml의 Ubuntu 테스트가 apt DNS 장애(Ubuntu 미러 주소를 못 찾음, 코드와 무관)로 두 번 실패해, 사용자 결정으로 30분 뒤 실패한 잡만 재실행했고 세 번째에 통과했다.
  산출물 4개 + SHA256SUMS, 체크섬은 GitHub asset digest와 일치. 코어(Phase 1~3 + D), references(P11~P14), 4월 배치 재OCR([114](./devlog/20261022_114_April_Batch_ReOCR_And_Fragment_Guard.md)), **P16 도판 1차 완주**까지 끝났다
- **라이브러리**(10-27, 휴지통 제외): 논문 9,766, PDF 9,770, 도판 97,435. **대기 0** — 대기하던 27개(10-22 동기화분 12 + 6~10월에 들어와 Process를 안 돌린 15,
  실패 이력 없음, paper 9899~9925 / PaperFile 20022~20048)를 10-23에 OCR → Info → References → 도판까지 끝냈다
  (Info는 Zotero에 쓴 것 1·쓸 것 없음 1·검토 대기 16·이미 같음 9, references 1,881·보유 논문 연결 195, 도판 218·캡션 190·분할 75). 부모 없던 PDF 3개는 `auto_promote_standalone`이 Zotero 부모 항목을 만들었다.
  그중 이미 있던 논문의 중복 항목 5개는 10-26에 옛 항목으로 병합했다(새 항목은 휴지통). 논문이 아닌 문서(검토 노트 등)는 **그대로 둔다**(사용자 결정 10-26 — 이것 말고도 꽤 있다).
  같은 날 **라이브러리 전체의 같은 DOI·제목 중복 142항목(135묶음)도 같은 방식으로 병합**했다 — PDF 내용을 대조해 같은 문서인 것만. 10-27에는 한 항목에 같은 논문 PDF가 두 벌 이상 붙은 49편에서 사본 53개를 지웠다(출판본·본문 텍스트를 만든 파일을 남김). [118](./devlog/20261026_118_Library_Wide_Duplicate_Merge.md)
  PDF 다운로드는 이제 `%PDF` 검사 + 재시도를 거친다(KOPRI 차단 페이지). 전부 [117](./devlog/20261023_117_Pending_OCR_And_PDF_Download_Guard.md)
- **P16 도판** — 1차 완주(10-21 05:05, [115](./devlog/20261022_115_P16_Unattended_Run_First_Pass.md)): ≤200쪽 파일 9,554/9,554, 도판 99,041, 캡션 88,762(89.6%), 분할 35,181.
  작업 스케줄러 `PaperMeister Figure Queue`(5분 틱)가 계속 돈다. 끝난 컬렉션에 새로 넣은 PDF도 12-03부터 다음 틱이 잡는다(121)
- **논문 라이선스 데이터는 figsplit이 관리한다**(사용자 결정 10-22) — 첫 조사 [R04](./devlog/20261021_R04_Paper_License_Survey.md), 표·조사 도구는 jikhanserver figsplit
  (`/mnt/disk1/figsplit-data/licenses/`, figsplit 저장소 `data/licenses/`·`data/scripts/licenses/`). figsplit 학습·공개 범위 결정도 그쪽에서
- **백업**: DB는 매일 04:00 jikhanserver `/mnt/disk1/backups/papermeister/`(24개 보존). 데이터 디렉터리 전체는 **한 번만** 떠 두었다 —
  `/mnt/disk1/backups/papermeister-full/20261022-1628/`(10-22 Zotero 정리 **전** 상태, 63.9 GB). figsplit용 라이브러리 사본(DB+PDF+OCR JSON, 정리 뒤)은
  `/mnt/disk1/figsplit-data/papermeister/`(주인 figsplit) — [116](./devlog/20261022_116_Library_Copy_Backup_And_Zotero_Cleanup.md)
- **Dependabot lock refresh 복구**(12-08, [123](./devlog/20261208_123_Dependabot_Lock_Refresh_Off_Pull_Request_Target.md)): 12-07부터 `startup_failure`였던 원인은 **GitHub가 공개 저장소의 `pull_request_target`을 기본으로 막은 것**이다(실행 페이지 annotation에만 나온다).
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

## 결정 대기

- **`LOCK_REFRESH_TOKEN` 시크릿을 넣을지** — **이제 Dependabot 시크릿에 넣는다**(트리거가 `pull_request`라서, [123](./devlog/20261208_123_Dependabot_Lock_Refresh_Off_Pull_Request_Target.md)). 없으면 lock 커밋에서 CI가 다시 돌지 않아(GITHUB_TOKEN 루프 방지) Actions에서 워크플로마다 Approve and run 해야 한다.
  넣으면(fine-grained PAT, `contents: write`) PR별로 green을 확인하고 바로 병합할 수 있다. 안 넣으면 #43처럼 모아서 한 PR로 하거나, #45처럼 Actions에서 `action_required`로 멈춘 실행을 Approve and run 한다

- **P16 범위 밖 200쪽 초과 ~379파일**(초록집·합본, 도판 ~6만 추정) — 돌릴지. 11-29에 OA 배치의 8편만 돌렸다(119 §4: 큐를 멈추고 `files_cache`에 덧붙이는 방법)
- **Kobayashi & Hamada 1978**(PZNUWJTG, 3쪽 PDF) — 삼엽충 OA 배치의 5쪽 OA PDF(2dd714c477fa)로 바꿀지
- **라벨 없는 다면 표본 세트 분할**(약 124도판·52편, 119 §2) — 지금은 인쇄된 번호·글자로만 항목을 만들어 분할 대상이 아니다. 지원할지
- **references 잔여 130편**(give-up 48 — Treatise·化石 합본·단행본 / 직전 PARTIAL 53 / 처리된 PDF 없음 67) — "Retry Failed References…"로 한 번 볼지 영구 제외할지
- **DOI 필드의 JSTOR SICI 링크 148 + 인코딩된 SICI 3** — 10-22에 그대로 두기로 함(사용자). 진짜 DOI는 대개 JSTOR `10.2307/…`라 Crossref 제목 검색으로 찾을 수 있다(1편 1요청, 천천히)
- **6355 Manuel 2009(Early evolution of symmetry…)의 Zotero 첨부 `732NKRFK`는 PDF가 아니라 ScienceDirect 페이지 HTML이다**(md5 일치, 117) — 본문 8 passage와 JSON 사이블링 `472HNXXQ`가 그 내용.
  진짜 PDF를 Zotero에 넣으면: `pdf_cache/732NKRFK/` 삭제 → PaperFile 8388 hash 비우고 `pending` + passage 삭제 → JSON 사이블링 휴지통 → 재OCR
  → **12-13 사용자가 넣었다.** 새 첨부는 `6YL2H25K`다. 옛 `732NKRFK`·`472HNXXQ`는 Zotero 휴지통에 있다. 서버에는 새 PDF가 올라갔다(138).
  데스크톱 DB는 아직 옛 상태다(8388·14885 processed). 앱의 Zotero 동기화 뒤 새 파일 OCR이 남았다
- **6988 Barraclough & Nee 2001은 PDF가 없다** — 붙어 있던 건 다른 논문(Zimkus 2010)이라 10-22에 뺐다. 진짜 PDF는 라이브러리에 없다
- **OCR 검토 단계 계획**(12-15, [P02](./devlog/20261215_P02_OCR_Review_Stage.md)) — 글자층에 기대지 않고 후보를 찾고(문서 안 일관성, 학명 사전, 쪽 이상 징후) 쪽 그림을 잘라 Claude vision이 판정한다.
  - 판정 파일럿 200건(사용자 승인, `claude -p`): Haiku·Sonnet 197/200 일치, 눈으로 본 57건 중 판정 오류 1(잘라낸 그림에 단어 없음). 실제 OCR 오류 ~16%. Haiku로 충분($0.11/200).
  - 2차(새 150편, 사용자 제안 구성 **규칙 → Haiku 거르기 → Opus 최종 + 쪽 전체 다시 읽기**): 거르개 뒤 후보의 32%가 실제 오류, Haiku·Opus가 갈린 7건 모두 Opus가 맞음(Haiku는 원문 오식 `plerual`까지 고치려 함), Haiku 거르기 재현율 ~92%, Opus 다시 읽기로 안 보임 0.
  - 결정(12-15): 학명·대문자 단어는 Haiku가 "OCR 맞음"이라 해도 Opus로(재현율 ~97%, Opus 몫 ~49%). **검토는 OCR 쪽에 둔다**(사용자). 설계 [P03](./devlog/20261215_P03_OCR_Review_Design.md): wrapper `POST /review`(PDF + OCR JSON → 고친 JSON + 판정 항목, 비동기·멱등·한도·deferred), 판정 규칙은 **wrapper가 전부 가진다**(공용 모듈 없음 — 사용자 12-15, 두 프로젝트가 나누는 것은 API 계약과 `review_version`뿐; 이 저장소는 부르기·돌려받은 JSON 검사·백업·되돌리기만), 서버는 OCR 결과 뒤 `/review`를 이어 불러 끝나면 OCR done(6시간 넘거나 deferred면 검토 없이 진행 → 백필), 기록 `OcrReviewItem` + JSON 최상위 `review`, 데스크톱은 wrapper 경로에서 같이 부름.
  - **12-15 추가 결정**(P03 "정한 것" 두 절):
    - 판정 캐시는 **후보 단위** — 키 (pdf_sha256, page, old, cand, n, judge_version). OCR JSON 바이트와 무관하게 같은 후보는 한 번만 판정. 판정 버전과 거르개 버전을 나눔(ocrserver와 사용자).
    - 작업 시스템은 wrapper의 기존 `/figures` 작업 시스템에 `review` kind로 얹되, 경로 이름을 둘 다 포괄하는 **`/tasks/{kind}`**로(사용자 요청, 이름은 pm - ocrserver 제안·ocrserver 동의). 옛 `/figures/…`는 별칭으로 유지. 계약은 `POST /tasks/review`. 판정은 호스트 워커의 `claude -p`(컨테이너에 Claude 로그인 불필요).
    - 백필은 `claude -p` + **속도 조절**(사용자: 1분 또는 5분에 한 쪽). ocrserver가 백필 전용 전역 간격 `backfill_interval_s`를 둔다(워커별 `min_interval_s`는 kind 공통이라 못 씀). 단위는 호출 한 번(후보 ≤20)으로 확정 — 1분 간격이면 Opus 호출만 세어 ~18일(어림).
    - **1차 거르기는 Qwen4(`/llm` 비전), 온도 0 — 확정**(사용자, 테스트 뒤). 2차 파일럿 200건(정답 = Opus): 재현율 97%(Haiku 92%), `needs_opus` 포함 98%(Haiku 97%), Opus로 넘기는 몫 54%(Haiku 50%). 놓침은 `insectes` 하나. 온도 0.7은 91%/94%로 낮아 버림. 판정 규칙에 **받아 적기 정리**(줄 끝 하이픈·공백·앞뒤 문장부호 제거, 보기와 같으면 받아 적은 쪽을 따름)를 넣어 Opus 몫 50.5%·재현율 97%로 Haiku와 비슷하게(사용자 12-15). Opus 몫은 `<i>` 규칙을 원본 OCR에서 다시 재어 고친 값이다(처음엔 44.5%로 적었다). 항목당 ~1.2초, Claude 비용 0. 결과 `r2/qwen_judged_t0.json`.
    - **12-15 저녁 결정**: 백필 속도 단위 = `claude -p` 호출 한 번(1분 간격으로 시작). 백필 문서의 도판은 그대로(재검출·재분할 없음, 캡션 글자만 같은 교정 반영). 고생물학 규칙은 `profile=paleo`로 분리(나중에 세분 가능하게, profile이 `judge_version`·캐시 키에 듦). 백필로 바뀐 문서는 References 재추출(`backfill` 우선순위).
  - **이 저장소 쪽 준비(12-15, [148](./devlog/20261215_148_Corrected_Text_Keeps_The_Figures.md)) — 0.29.6 배포**: `ocr_stage.rebuild_passages`·`correct_text`(백업 → 도판 붙들기 → 쓰기 → passage, 하류 없음), `figs_stage.hold_text`(고친 문서의 도판 단계는 교정 전 백업 본문을 계속 읽음 — **`.pre-*` 백업을 지우지 말 것**). Treatise 두 편의 도판도 붙들었다.
  - **서버 검토 단계 구현 + 라이브 미리보기 20편(12-15, [149](./devlog/20261215_149_OCR_Review_On_The_Server.md))** — **0.29.6 배포, 새 문서에 켬**(12-15 12:38, `/srv/pmserver/.env.django`의 `PMSERVER_REVIEW=on`; 끄려면 `off` + `docker compose up -d`). 20편에서 138건 교정, 검사 20/20, 확인한 38건 중 틀린 것 0(6건 확인 못 함). 다만 후보로 안 잡히는 오독이 많이 남는다. Treatise 두 편 도판 묶음(148)도 끝. 다음: 하루쯤 Opus 사용량 보기 → 백필(승인, `review_backfill --limit N`) → 데스크톱(P03 순서 5) → 후보 신호 넓히기.
  - **wrapper 0.3.26**(12-15, 계약 사본 `7a6d481`): 학명 사전 신호 `taxon_dict`와 퍼뜨린 교정(0.3.25)을 라이브 문서 12860에서 검사 통과 확인(149 끝 절) — 서버 코드·배포 변경 없음. 백필을 켜면 큰 백필 문서의 screen 동안 새 문서 검토가 수 분 밀릴 수 있으니 **새 문서의 검토 대기 시간을 볼 것**. **백필 시작(12-15 14:20, 사용자 승인)**: `/srv/pmserver/bin/review_backfill.sh`가 옛 문서를 짧은 것부터 한 편씩 보낸다(새 PDF는 워커가 따로). 로그 `/data/pmserver/logs/review_backfill.log`, 멈춤 `touch /srv/pmserver/review_backfill.stop`, 재부팅 뒤에는 다시 시작할 것. 0.3.24로 끝난 28편도 되돌린 뒤 다시 검토한다(149).
  - **데스크톱 OCR review 구현(12-15, [150](./devlog/20261215_150_OCR_Review_On_The_Desktop.md), P03 순서 5)** — 이름을 "OCR review"로 명시(사용자 12-15):
    - 새 OCR은 처리 전에 검토한다(프로세스 창은 큐를 막지 않고 따로 폴링, CLI는 동기). pref `ocr_review`(기본 켬, Preferences → OCR → Wrapper API)·`ocr_review_wait_minutes`(30)이고, 넘기면 OCR 그대로 진행한다.
    - 옛 것은 `scripts/ocr_review.py`가 작은 것부터 한 편씩 backfill로 보낸다. `figure_queue.lock`을 잡고, 멈춤은 `<data>/ocr_review.stop`, `--preview`·`--revert`가 있다.
    - 도판은 서버와 달리 **키를 새 본문으로 옮긴다**. 캡션은 교정된 자리의 앞뒤 글자가 캡션에 있을 때만 바꾸고, 바꾼 것을 `ocr_review_figures`에 기록해 되돌린다.
    - 라이브 확인: 스크래치에 복사한 paper 6980에서 80자리 교정, 도판 9개 옮김, due 0 유지, 캡션 2개, 되돌리기 완전. Opus $0.45.
    - **사용자가 할 일**: 앱 재시작(새 OCR부터 적용) → `python scripts/ocr_review.py` dry run → `--limit 20 --execute`로 확인 → `--execute`.
    - **서버에 알릴 것**: `correct_captions`의 "캡션에 한 번 나오는 단어" 규칙과 단어를 뒤집는 되돌리기는 다른 자리의 교정을 캡션에 옮길 수 있다(150 끝 절).
  - **12-16 고침, 0.29.7 배포**([151](./devlog/20261216_151_Stopped_Claude_And_A_Worker_That_Stays_Up.md)): Claude가 멈추면 새 문서를 바로 놓아주고(밤새 로그인이 풀려 6시간씩 묶였음), 워커는 DB 잠금·ocrserver 재시작 페이지에 죽지 않는다. 열린 것: 문서 12921(ocrserver 자르기 좌표 오류), 서버 DB를 PostgreSQL로(계획 [P01](./devlog/20261216_P01_Server_PostgreSQL_Plan.md) — 1단계 검색 비교를 시작할지 사용자 결정). 배포할 때는 먼저 백필 스크립트를 멈출 것(151).
  - **서버 검색어 다듬기**(12-16, [152](./devlog/20261216_152_Queries_FTS5_Cannot_Read.md)) — FTS5 문법 오류면 `repair_query`로 고쳐 다시 찾는다. 0.29.8 배포. 데스크톱 검색은 아직.
  - (wrapper는 12-15 배포 끝, 0.3.24) 맡은 곳: ocrserver 구현(**ocrserver - ocrserver 세션이 맡음**, 사용자 12-15)(`/tasks` 이름 바꾸기 + review kind + 워커 Claude 엔진 + `/tasks/review`) → 이 저장소 쪽(서버·데스크톱, P03 순서 2~5)은 **pm - paleoserver 세션이 구현**(사용자 12-15). 구현 기준은 P03 본문(12-15에 현재 결정대로 다시 씀, `3994d2c`). 산출물 `~/pm-ocr-fix/review_pilot/`(2차 `r2/`)
- **Treatise 1997 Part O OCR을 PDF 글자층으로 바로잡기**(12-14 PalaeoAngelo 요청 → 12-15 서버 반영, [147](./devlog/20261215_147_OCR_Words_From_The_Text_Layer.md)).
  - **지금 상태**
    - 서버 doc 8766(`6da83e8d…`, 2004판)과 doc 10809(`75bf277f…`, 1998판)는 같은 권의 다른 PDF다. 각자 자기 글자층과 대조했다.
    - 0.29.4의 `manage.py fix_ocr_textlayer --from-original --execute`로 반영했다(12-15 00:55). 원본 OCR 기준 8766 3,408단어, 10809 3,953단어다.
    - 0.29.2의 첫 실행에는 결함이 있었다(U+FFFE로 조각 교체, 쪽 단위 정렬로 누락). 다시 반영하면서 그 결과는 대체했다.
    - 백업은 셋이다.
      - DB: `before-0-29-2`, `before-0-29-4`.
      - JSON: `.pre-textlayer-20261215_003209`(원본 OCR), `.pre-textlayer-20261215_005538`(첫 실행 결과).
    - 목록은 `~/pm-ocr-fix/treatise_O/textlayer_*_005538.tsv`(paleoserver)에 있다.
    - 명령은 **반드시 `docker exec -u app`으로 돌린다.** root로 돌리면 0.29.3부터 거부한다. 0.29.2 직후에 root 소유 JSON 때문에 MCP 500이 났다.
  - **남은 일**
    1. ~~PalaeoAngelo 재확인~~ — **완료**(12-15). 최종본(0.29.4 + 손 수정 4곳)으로 8766의 20쪽(428, 442, 453~502)을 다시 읽어 인용 8건을 고쳤고, check-quotes 299건 불일치 0(PalaeoAngelo `16aa3a3`). 보고된 9곳 모두 풀림.
       - 글자층과 남은 차이 4건은 OCR 오독이 아니다(고치지 않음): 대시 앞뒤 간격 2건(p.454 "Cambrian–lower", p.495 "Cambrian—Middle"), p.490 글자층 쪽 단 경계 섞임 2건("Terriwith").
    2. **손으로 고친 4곳 — 서버 반영 완료**(12-15 01:02, 8766만 해당).
       - p.470 `[Yinittedae Hupé, 1953a` → `[Yinitidae HUPÉ, 1953a`, p.475 `librigenae with genal spine` → `librigena …`, p.490 `Family REDLICINIDAE` → `REDLICHINIDAE`, `[RedlichinidaeZHANG` → `[Redlichinidae ZHANG`.
       - 목록은 `papermeister/textlayer_manual.json`(0.29.5, `apply_manual`)이다. 서버에는 0.29.5 배포 전이라 같은 편집을 앱 사용자로 일회성 적용했다(JSON 백업 `.pre-edit-20261215_010232`, passage 551개 재생성).
       - 확인: 지금 서버 본문에 manual 목록을 대면 4개 모두 "already made"이고, 원본 OCR부터 `fix_raw` + `apply_manual`을 돌린 결과가 지금 본문과 **쪽 단위로 같다**. 그래서 0.29.5 배포 뒤 `fix_ocr_textlayer --execute`를 다시 돌릴 필요는 없다(돌려도 바뀌는 쪽 0).
       - p.470은 글자층대로 저자명도 `HUPÉ`로 바꿨다. manual 목록 항목도 그에 맞췄다.
    3. ~~kopridesktop~~ — **완료**(12-15 10:10, 사용자 실행).
       - 데스크톱에는 `6da83e8d`(2004판, paper 115)만 있다. `75bf277f`(1998판)는 데스크톱 라이브러리에 없다.
       - dry run과 `--execute` 모두 **3,412단어 = 서버 3,408 + 손 수정 4**로, 서버와 같다. 원본 OCR 기준 481쪽이 바뀌었다.
       - 쓴 것: OCR 캐시(옛것 `.pre-textlayer-20261215_101044`), passage 551개, Zotero 사이블링 JSON("updated"). 목록은 `<data>/logs/textlayer_6da83e8d_20261215_101044.tsv`.
       - 확인(읽기 전용): passage에 `REDLICHIINA` 52, `Yinitidae HUPÉ`·`Redlichinidae ZHANG` 각 1, `Yinittedae`·`RedlichinidaeZHANG` 0, FTS `cranidium` 108 passage. 조각 교체는 없다.
    4. (나중, 선택) **다른 출판사 PDF로 넓힐지.**
       - 판별 기준을 정해야 한다: creator/producer, 쪽별 글자층 유무, 표본 대조로 본 글자층 품질.
       - 이 권에서 본 함정을 다른 PDF에서도 확인해야 한다: Mac Roman에 없는 악센트, U+FFFE가 하이픈 겸용인 것, 단 순서.
       - 계획(P) 문서부터 쓴다.
- **RunPod Reserved Pod 이미지 재빌드·push**(10-22 요청, 멈춤) — `deploy/chandra2-vllm-pod`의 PyMuPDF → pypdfium2 반영분. 이미지 이름·레지스트리가 저장소에 없고(README는 자리표시자) Docker Desktop이 꺼져 있었다

## 결정된 것 (2026-11-12, 사용자)

다시 묻지 말 것. 바꾸려면 사용자가 먼저 말한다.

- **재OCR 뒤 references 재추출: 하지 않는다** — 511k행은 그대로 둔다
- **같은 DOI·제목인데 다른 문서인 5묶음(118 §2): 그대로 둔다** — 병합도, 메타데이터 수정도, 부록 이동도 하지 않는다.
  본문/부록 2쌍(`10.1098/rsbl.2004.0194` 1745 본문·1746 부록, `10.1038/s41559-020-01291-1` 2314 본문·2315 부록)과
  메타데이터가 틀린 3묶음(diva 1615 Stein 2008·190 Kesidis 2020 학위논문, molbev 925 Tel Aviv 석사논문·915 MBE 논문, Fossils and Strata 4 챕터 2440·538·2159)
  모두 사용자가 "그대로 둠"을 골랐다. 참고: 부록을 Zotero에서 다른 항목 밑으로 옮겨도 동기화는 로컬 PaperFile을 새 부모로 옮기지 않는다(`ingestion.py`는 키로 찾은 기존 행을 그대로 둔다)
- **휴지통으로 간 첨부를 앱에서 숨긴다** — 고쳤다(위 현재 상태, PR #47)
- **passages가 본문이 아닌 파일에서 나온 논문(4482 Geyer 2020 등, PDF가 둘 이상인 32편): 무시한다** — 점검하지 않는다
- **needs_review 일괄 검토(5,066편): 미룬다** — 사용량에 여유가 있을 때 진행한다. 그때 Library "Needs Review" → Metadata 탭 Info 대조, 끝나면 non-dry `reflect_biblio.py` 확인 패스 한 번

## 사용자 액션 대기

- [ ] **백업 신선도 감시를 서버에** — 백업은 이 PC가 깨어 있을 때만 돈다. 실패 모드가 "조용히 안 돎"이라 서버 쪽에서:
  `find /mnt/disk1/backups/papermeister -name 'papermeister-*.db.gz' -mtime -2 | grep -q . || echo stale`
- [ ] **서버의 옛 `~/backups` 정리** — retention은 새 디렉터리만 청소한다(10-22 기준 9월 파일 3개, 3.3 GB): `ssh jikhanserver "ls -t ~/backups/papermeister-*.db.gz"` 확인 후 삭제

## 남은 일

### 서버 버전 (P01 계획 12-07 · S0 12-08)
- [계획](./devlog/20261207_P01_Server_Version_Plan.md). **12-08 사용자 결정**: 운영도 이미지 빌드도 paleoserver(체크아웃 + `build.sh`), 접근은 연구소 내부망만, 인증은 사용자 ID만
- **S0 코드는 끝났다**([122](./devlog/20261208_122_Server_S0_Skeleton.md)): Django 5.2 골격, `/healthz`, `pipeline_worker`, Dockerfile·entrypoint(마운트 없으면 거부, 마운트 주인 uid로), `server/deploy/build.sh`, `server.yml` CI, 서버 lock(Makefile·pip-audit·Dependabot 연결). 테스트 11/11
- **S0 이미지를 빌드했다**(12-08): `honestjung/papermeister-server:0.1.0`(+`:latest`, `314e136`, 이미지 `2a55aa9ce2d8`, 211 MB). 빌드 단계 테스트 11/11, image smoke(`/healthz` ok·워커 running·마운트 가드) 통과. Docker Hub push는 안 했다.
  **이 체크아웃이 있는 기계가 paleoserver다**(hostname `paleo-server`, Docker 있음, paleoadmin은 docker 그룹) — 개발과 빌드를 한 곳에서 한다
- **띄웠다**(12-08, [124](./devlog/20261208_124_Server_Deployed_At_PaperMeister_Subpath.md)): **`http://paleolab/PaperMeister/`**(80 포트 서브경로, nginx `snippets/PaperMeister-subpath.conf` → `127.0.0.1:8010`). 운영 디렉터리는 `/srv/pmserver/`, 이미지는 `0.1.2`(서브경로 지원 + 상태 첫 화면).
  paleolab 첫 화면에 Literature → PaperMeister 카드를 달았다. 업데이트 순서: `bump_version.sh` → push → `build.sh` → `/srv/pmserver/.env`의 `IMAGE_TAG` → `docker compose up -d`
  - phyloserver 저장소의 nginx 사본(`deploy/nginx/phyloserver.conf`)에 include 한 줄 반영이 남았다. 관리자 계정은 아직 없다
- S3 전에 확인: paleoserver → ocrserver(wrapper·Qwen·도판 서버) 연결, paleoserver에서 NAS 라이브러리 사본이 보이는지, 디스크
- **S1을 만들었다**(12-08, [125](./devlog/20261208_125_Server_S1_Documents_Uploads_ID_Auth.md)): `library` 앱 — Document/Source/Collection/Item/ItemFile/ItemCollection, `X-PM-User`·`/sign-in` ID 인증, blob 저장(스트리밍·해시 확인·rename), API `me`·`blobs/lookup`·`PUT blobs/{sha256}`·`uploads`·`documents`(all/mine), `manage.py adduser`. 테스트 39/39.
  서버 venv는 `~/venv/pmserver`(`server/requirements-dev.lock`). 운영에 등록된 사용자 ID는 아직 없다
- **S2 진행 중**(12-08, [126](./devlog/20261208_126_Server_S2_Snapshots_And_pmsync.md)): 서버 snapshot API(한 트랜잭션·대량 삭제 409·missing 목록)와 **PaperMeister Sync CLI**(`server/syncclient/pmsync`, 폴더·Zotero 소스, 해시 캐시, `--collection`)는 끝났다. 서버 0.3.0 운영 중. 테스트 74/74.
  - **PyQt6 창도 만들었다**([127](./devlog/20261208_127_pmsync_Window.md)): `python -m pmsync gui`. 데스크톱 venv `~/venv/papermeister`(이 기계)
  - 남은 것: 실제 Zotero로 몇 개 컬렉션을 끝까지(연구실 PC에서, 사용자 확인 뒤) — 그러면 S2가 닫힌다
  - **저장 위치를 `/data/pmserver/{db,data}`로 옮겼다**(12-08, `.env`의 `PMSERVER_STORAGE`). 루트 디스크가 89%(26 GB 남음)인데 첫 폴더 동기화로 2.6 GB가 찼기 때문. 옛 `/srv/pmserver/{db,data}.moved-20261208`은 확인 뒤 지워도 된다
- **NAS 라이브러리를 jikhanjung 것으로 가져왔고 S3도 끝났다**(12-08, [128](./devlog/20261208_128_Server_Library_Import_And_S3.md), 서버 0.4.1):
  - 가져온 것: 문서 10,757(PDF 60 GB), Zotero 소스(컬렉션 567·항목 11,089), OCR JSON과 Passage 381k
  - 검색 `GET /api/v1/search`: 표본 10개 질의의 1위와 상위 10이 데스크톱과 같다
  - OCR 단계: wrapper `172.16.112.150:8080`, client `pmserver-paleoserver`, 최대 2개. 새 PDF는 수십 초 뒤 검색된다
  - 데스크톱 DB 사본은 `/data/pmserver/data/import/papermeister-20261129.db`에 있다. Info·References·도판 가져오기(S6–S8)의 원천이다
- **S4 웹 화면 끝**(12-08, [129](./devlog/20261208_129_Server_S4_Web_Screens.md), 서버 0.5.x):
  - 화면: 내 라이브러리(트리)·전체·검색·문서(Metadata/PDF/Text)·올리기·처리 현황(관리자). `http://paleolab/PaperMeister/library`
  - OCR HTML은 nh3 허용 목록으로 거른다. Text는 100쪽씩, 그림은 PDF에서 잘라 `data/crops/`에 캐시한다
- **S5 백업·배포 끝**(12-08, [130](./devlog/20261208_130_Server_S5_Backups_And_Deploy.md), 서버 0.6.x):
  - 배포는 이제 `/srv/pmserver/bin/deploy.sh X.Y.Z`(배포 전 사본 → IMAGE_TAG → smoke). 호스트 스크립트는 `server/deploy/host/` → `/srv/pmserver/bin/`에 설치
  - 백업: 매시 :50 검증 사본(`/data/pmserver/db/backup/`), 매일 01:20 NAS(`/nfs/temp-share/PaperMeister/server-backup/`, 세션 지움). `/healthz`가 나이·실패·`INTEGRITY_FAIL` 깃발을 본다
  - 되살리기 연습 통과. 가이드 cron 시간표에 두 줄을 더했다(12-09, kopri-devdocs). **점검 503**(12-09): 페이지·`deploy.sh` 깃발·nginx 조각 모두 반영, 두 깃발 다 503 페이지가 뜨는 것 확인(점검 중엔 `/healthz`도 503). limit_req는 미뤘다(내부망 몇 명, pmsync 대량 업로드와 부딪힘)
  - **조수(P01)** 1단계(12-09, [134](./devlog/20261209_134_Assistant_Stage1_Tools_MCP.md), 0.12.0): `/PaperMeister/mcp` 도구 8개 + `server/askpapers`(`claude -p`/API 러너, 평가 31문항). 첫 3문항 답 양호. 32문항 claude 전부 통과(인용 479건 모두 도구 결과에 있음), qwen 백엔드(ocrserver 2×128K·이미지) 비교 — 사실 확인엔 쓸 만, 종합은 Claude. 다음: 2단계 웹 채팅 — 테스트 기간엔 연구실 계정 `claude -p`(컨테이너에 `CLAUDE_CODE_OAUTH_TOKEN`), P01 끝의 결정 참고
  - **조수 2단계**(12-09, [135](./devlog/20261209_135_Assistant_Stage2_Web_Chat.md), 0.13.0): `/ask` 웹 채팅, 모델은 Claude(`claude -p`)·Codex(`codex exec`) 중 선택. `assistant` 컨테이너가 질문 큐를 돌리고 페이지는 폴링, 질문당 도구 120번 한도(MCP에서). **배포 완료**(12-09 18:35): 토큰은 `/srv/pmserver/.env.assistant`, Codex 로그인은 `/data/pmserver/data/assistant/codex/auth.json`, 호스트 compose에 `assistant` 서비스 추가(백업 `docker-compose.yml.bak-20261209`). 배포 확인 질문 Claude 28초·5번·$0.30, Codex 39초·10번 — 둘 다 정상. Codex 반말은 0.13.1 프롬프트로 고침. 0.13.1: 도판 crop을 같은 사이트 iframe에 허용(출처 패널 "연결 거부" 해결). **0.14.0: 웹 한국어·영어**(원문 영어, `locale/ko` 손으로, `python -m pmserver.i18n check|compile`, 헤더 언어 메뉴·쿠키 `pm_language`) + 답의 출처 링크가 `#pm-page-N`으로 그 쪽까지 이동. 0.14.x: 저자·연도 인용 칩, 본문 저자·연도 링크, 도판 단독 보기(패널·캡션), 패널 툴팁. **0.15–0.16: `/users` 사용자·그룹 관리, 관리자 페이지 비밀번호(`pmserver/admin_gate.py`), 관리자는 jikhanjung만, API엔 관리자 범위 없음, "전체" = 나 + 같은 그룹(그룹 없으면 자기 것만), 컬렉션 비공개(하위 포함, 비공개가 이김)** — 배포됨. 0.16.2: 하위 경로에서 관리자 비밀번호 뒤 원래 페이지로 돌아가지 않던 것 수정. **0.17.x(12-10 배포): 상단 "다운로드" — PaperMeister Sync.** Windows 설치 프로그램(PyInstaller onedir: `PaperMeisterSync.exe` 창 + `pmsync.exe` 명령줄, Inno Setup 사용자 단위)은 GitHub `pmsync.yml`이 `pmsync-vX.Y.Z` 태그로 빌드·Release(latest 아님), 서버엔 `server/deploy/fetch_pmsync.sh X.Y.Z`로 `/data/pmserver/data/downloads/`에 올린다. 다른 OS는 서버가 만드는 Python zip. **pmsync-v0.1.0 릴리스·서버 반영 완료.** Zotero 재시도 헬퍼를 `zotero_writeback`→`zotero_client`로 옮김(다운로드가 peewee를 끌어오던 버그). 0.17.2: OCR 크기 상한 200→500 MB(`PMSERVER_OCR_MAX_MB`; `docs/WRAPPER_API.md`의 200MB는 낡은 사본, 실제 wrapper는 410 MB도 받음) — 큰 책 7권 재처리 중. 0.17.3: 비공개 문서가 참고문헌·피인용·MCP에 흔적을 남기지 않음. 0.17.4–0.17.7: 트리 "내 라이브러리" 아래 소스, 빈 공유 소스 숨김(문서 있으면 보임), 공유 소스 클릭 목록, 접힘 상태 localStorage(`pm.tree`). **0.18.0: 동기화한 폴더 자체가 컬렉션**(키 `/`, `snapshot.with_folder_root`, 마이그레이션 0009) — 트리에서 폴더 줄 = 그 컬렉션, 통째로 비공개 가능. **pmsync 0.2.0**: 창 한국어/English(`pmsync/i18n.py`, 원문은 한국어), 서버 주소 기본값 `http://172.16.116.98/PaperMeister` — Release·서버 반영 완료. **0.18.1: 폴더·업로드 PDF(자체 서지 없음, `pages.BARE_ITEM_TYPES`)는 "내 라이브러리"에서도 문서 표시 서지(Info)로 보이고 정렬된다.** **0.19.0: 그런 항목은 Metadata 탭 "서지 수정"으로 주인이 서지를 고친다**(`library/items.py`, `POST /items/<pk>/bibliography`, Zotero 항목은 거부). 고친 값은 `Item.edited_at`(마이그레이션 0010)과 함께 남고 스냅샷이 덮지 않으며 표시 서지에도 반영, "수정 취소"로 Info 서지로 되돌린다 — 둘 다 12-10 배포. **0.20.0: 서버 컬렉션**([P01](./devlog/20261210_P01_Server_Collections_Plan.md), 12-10 배포) — 사용자당 `Source.SERVER` 하나, 컬렉션은 웹에서만 만들기·이름·옮기기·지우기, 문서 단위로 넣고 뺌(`CollectionDocument`, 마이그레이션 0011, `library/server_collections.py`). 목록 체크박스 + "넣기" 막대, Metadata 탭 카드, 아무 컬렉션 "서버 컬렉션으로 복사"(하위 포함). 동기화 컬렉션은 읽기 전용, 넣어도 더 보이지 않음(보이는 문서와 교집합). AI 정리(2단계)는 **계획만**(사용자 12-10, 착수분은 로컬 브랜치 `wip/ai-organize`). **0.21.0: 라이브러리 위키**([P02](./devlog/20261210_P02_Library_Wiki_Plan.md), 12-10 배포) — LLM Wiki 방법론, `<data>/wiki` git 저장소(`PMSERVER_WIKI_DIR`), `wiki/ingest.py`(Qwen, 논문당 커밋 하나, 그룹 공유 논문만), `/wiki` 웹, 조수 `wiki_search`/`wiki_read`. 아직 파이프라인 단계 아님: `docker exec -u 1000 pmserver-worker-1 python manage.py wiki_ingest --docs …|--collection N|--adopt` (**root로 돌리면 git이 거부**). 파일럿: 한국 캄브리아기 삼엽충 46편, worker 컨테이너에서 실행 중(로그 `/data/pmserver/data/wiki-pilot.log`). 결정: 그룹 공유 논문만, Qwen, 영어, 위키 대화는 바로 반영+턴 diff·되돌리기. 다음: 파일럿 검토 → 위키 대화 → 자동 ingest·backfill → lint. **0.22.0–0.22.1: 위키 대화**(위키와 이야기하며 고치고 턴 단위로 되돌림) + 파일럿 검토([R05](./devlog/20261210_R05_Library_Wiki_Pilot_Review.md))의 ingest 규칙. [R06](./devlog/20261211_R06_Wiki_Taxa_vs_Jell_Adrain.md): 위키 삼엽충 속을 Jell & Adrain 2002·Adrain 2011과 대조. 0.22.2: 배포 전 백업 동안 worker를 멈춤(`deploy.sh`). **0.22.3–0.22.4(12-11 배포): 조수에 SCODA**(`assistant/scoda.py`) — 웹 채팅은 `scoda_genus`(SCODA `search_taxa`로 이름을 찾아 속 정보), CLI는 SCODA 자체 MCP. Treatise 패키지 synonymy는 trilobase v0.3.8에서 고쳐져 경고 메모를 뺐다. **0.22.5(12-11 배포)**: `scoda_genus`가 패키지의 `list_available_queries`를 읽어(10분 캐시) 없는 쿼리는 보내지 않는다 — `genus_synonyms`는 trilobita에만 있어 SCODA 로그에 "Named query not found"가 쌓였다. trilobase v0.3.10에서 porifera가 우리가 다시 만든 Treatise TSF(1955·1972·2003–2015, `trilobase/data/sources/_regen/`)로 재빌드됐다. 남은 일: 자동 ingest·backfill → lint. 다음: 실제 Windows PC에서 설치·Zotero 동기화 확인. MCP는 `claude mcp add --scope user --transport http papermeister http://localhost/PaperMeister/mcp --header "X-PM-User: <ID>"`(paleoserver에서). 모델 비교 artifact: https://claude.ai/artifact/Jme222aaFRuoXBpozQUtQt
  - **References**(12-09): 대기 0. 데스크톱에서 넘어온 gave_up 45편 중 일반 논문 17편을 다시 돌려 691→1,370건(백업 `/srv/pmserver/data/refs-retry-backup-20261209.json`). 모델 이름은 응답의 `model`에서 기록(0.11.1, `qwen4-35b-a3b-q4_k_m`; 서버 결과는 소급 수정). **후보**: 참고문헌 구간 판정이 표·도판 캡션까지 LLM에 보내는 경우가 있다 — ocrserver 스키마 루프(bad JSON)의 입력이 이것이었다
  - 다음: MVP 마지막 조건 — 다른 PC에서 pmsync로 동기화(가져온 Zotero 소스 위, 올릴 것 0)
    - 12-13 Zotero 서지 10항목을 고쳤다(편집본 엮은이·장 저자, [136](./devlog/20261213_136_Zotero_Edited_Volumes_And_Biblio_Fixes.md)). 서버 검색에 나오려면 이 동기화가 필요하다
    - **12-13 데스크톱 Rail에 "Sync to PaperMeister Server"를 넣었다**([137](./devlog/20261213_137_Desktop_Server_Sync.md)). 서버의 Zotero 소스(id 3)를 갱신하고, 없는 PDF는 pdf_cache에서 올린다.
      dry run 결과: 항목 10,947, 올릴 PDF 31개. 첫 동기화는 아래 0.23.0 배포 뒤에 했다
      - Windows CI 크래시: 12-13에 작업자를 늦게 놓게 고쳤다(`a478bfe`). 12-14에 두 번째 원인을 고쳤다.
        테스트가 순환 참조에 남긴 Qt 객체를 다음 테스트의 작업자 스레드가 해제할 수 있었다. 이제 Qt 테스트마다 끝에서 메인 스레드로 정리한다(`tests/conftest.py`, 137 "두 번째").
        확인 중에 PaperMeister Sync 창의 진짜 버그도 찾았다. 언어를 바꾸면 신호를 보내던 언어 상자를 그 신호 안에서 지웠다(해제 후 사용). 이제 `deleteLater`로 지운다. pmsync 0.3.0(미릴리스)에 들어간다.
    - **12-17 서버 0.32.1 — 쪽마다 `truncated`·`temperature`를 OCR JSON에 남긴다**([160](./devlog/20261217_160_How_Each_Page_Was_Read.md)): ocrserver wrapper 0.3.30이 주는 값(출력 한도 약 15,900, 끊긴 쪽은 0.3 → 1.0으로 자동 재시도). 필드가 없는 쪽은 그 전에 받은 것. chandra 재시작 동안 worker를 `pipeline.stop`으로 멈췄다(01:32~02:06, 풀었다). 
    - **12-17 이 서버 GPU의 Chandra worker**([161](./devlog/20261217_161_Chandra_Worker.md), [`server/deploy/chandra-worker`](./server/deploy/chandra-worker/README.md)): ocrserver wrapper 0.3.31이 쪽을 나눠 보낼 상대. 12-17 사용자 승인으로 떠 있음, 포트 8190은 ocrserver(172.16.112.150)에만 열림(`/srv/chandra-ocr-worker`, 모델은 `/data/chandra-ocr-worker/models`). ocrserver의 시험은 통과(쪽당 30초, 하루 약 2,800쪽, 정확도 같은 수준). **12-17 04:52부터 운영 중**(wrapper 0.3.31): 첫 섞인 문서까지 저장을 확인했다. worker는 알리지 않고 내려도 된다. **12-20 재부팅으로 GPU는 돌아왔고 worker는 사용자 지시로 내려 둠**(재부팅하면 전력 한도가 200 W로 돌아간다 — 띄우기 전 `sudo nvidia-smi -pl 150`). GPU가 떨어진 채 `reboot`하면 종료가 멈춘다(161). ⚠️ **06:44에 GPU가 버스에서 떨어져(Xid 79) worker가 멈췄다 — 서버 재부팅이 필요하다**(사용자가 편한 때). 컨테이너는 내려 두었고 재부팅해도 안 뜬다; 다시 띄우는 순서는 161. worker의 소스는 **ocrserver 저장소 `worker/`로 옮겨졌다**(12-18, 그쪽이 관리). Docker Hub 공개 이미지 `koprifossillab/chandra-ocr-worker:0.1.0`이 됐다(모델 없음, 처음 시작할 때 GPU 메모리를 보고 F16·Q8_0을 받음; GPU로 고르는 부분은 아직 못 돌려 봄). OCR은 ocrserver 혼자 계속한다. 쪽마다 오는 `backend`·`model`은 서버 0.32.2(배포됨)부터 OCR JSON에 남는다.
    - **12-16 이 서버 GPU로 OCR 30쪽 시험**([159](./devlog/20261216_159_Local_OCR_Trial_30_Pages.md)): 8비트 Chandra 2, 쪽당 24초(지금 OCR 서버의 약 1/3 속도), 대조한 5쪽에서 저장된 OCR보다 정확했다. OCR 서버는 temperature 1.0으로 읽고 있었고, 같은 기계에서 0으로 하면 틀린 낱말이 절반쯤이다. 저장된 OCR 1,286쪽은 중간에서 끊겼다. **OCR 서버는 12-16 19:22 KST부터 temperature 0**(그 전 결과는 모두 1.0). **기존 문서 검토 백필은 12-16 22:30에 멈췄다**(다시 읽을 문서라 검토가 버려진다; `/srv/pmserver/review_backfill.stop`). 둘 다 0이면 로컬 8비트와 OCR 서버의 글자 정확도는 같은 수준(40쪽 중 29쪽이 낱말까지 같음), 넘친 표는 출력 13,270 토큰까지 필요했다. **다시 읽는 순서는 사용자 결정**([P02](./devlog/20261216_P02_Reread_Old_OCR.md)): 새 PDF → 끊긴 쪽 → 1.0으로 읽은 문서. 2단계 전에 OCR 서버가 끊긴 쪽(바꾼 뒤에도 918쪽 중 51쪽)을 다시 읽는 방법이 필요하다. 그다음 둘째 OCR로 붙일지 사용자 결정. 운영 변경 없음.
    - **12-16 서버 0.30.1 — 검색 속도**([154](./devlog/20261216_154_Search_Ranks_Before_It_Reads.md)): 순위 먼저, 발췌문은 보여 줄 쪽만, 색인 `passage_id_doc_page_idx`(검색이 지명해서 쓰므로 지우면 안 됨). `trilobite` 8.5초 → 0.5초. PostgreSQL 검색 비교(P01 1단계)는 끝났다 — 한자·한글은 한 글자씩 색인. **2단계(코드가 두 DB에서 돌기)도 끝나 0.31.0으로 배포했다(운영 DB는 SQLite)**([155](./devlog/20261216_155_Server_Runs_On_Either_Database.md)): 확장 없이 기본 이미지로, 검색은 `library/fulltext`, 잠금은 `library/locks.py`. **3단계(백업·되살리기)도 끝났다, 배포·설치 전**([156](./devlog/20261216_156_PostgreSQL_Backups_And_The_Way_Back.md)): 사본 20초·0.67 GB, 되살리기 4분. **4단계 예행도 끝났다**([157](./devlog/20261216_157_Moving_To_PostgreSQL_Rehearsed.md)): `manage.py import_sqlite` 5분 41초, 221만 행이 모두 같음. **운영은 12-16 16:14부터 PostgreSQL이다(0.32.0)**([158](./devlog/20261216_158_Production_Runs_On_PostgreSQL.md)): 자료 `/data2/pmserver/pg`, 백업은 `.dump`, 되살리기 연습은 일요일 02:50. 옛 SQLite는 읽기 전용으로 남겨 둠. 남은 것은 2주 뒤 SQLite 코드 걷어내기(6단계)와 옛 `.sqlite3` 백업 지우기. 시험 자료는 `/data/pmserver/pg-trial`·`/data2/pm-trial`.
    - **12-16 pmsync 0.4.0 — 새 PDF 지켜보기**([153](./devlog/20261216_153_pmsync_Watches_For_New_PDFs.md)): 켜 두면 새 PDF만 저절로 올린다(더하기만; 지운 것·바뀐 것은 [지금 동기화]). 트레이·Windows 자동 시작·`pmsync watch`. 서버 변경 없음. 0.4.0은 릴리스·서버 다운로드 반영 완료, 실제 윈도우 확인 남음. **0.5.0(12-16 릴리스·서버 반영, 서버 0.30.0)**: 없어짐·옮김·내용 바뀜 파일 목록 + 자동 업데이트(서버 다운로드 폴더의 새 버전, [업데이트]를 눌러 설치). 새 버전 내기: 태그 `pmsync-vX.Y.Z` → `fetch_pmsync.sh X.Y.Z`. 남은 것: 실제 윈도우 PC에서 트레이·자동 시작 확인.
    - **12-13 서버 0.23.0 / pmsync 0.3.0**([138](./devlog/20261213_138_Snapshot_In_Pieces.md)):
      - 서버는 바뀌지 않은 항목을 건드리지 않는다. 11,000 항목이 그대로일 때 29.5초가 0.7초가 됐다.
      - 큰 소스는 500개씩 조각 스냅숏(프로토콜 2)으로 보낸 뒤 전체를 보낸다.
      - **0.23.0을 paleoserver에 배포한 뒤에 데스크톱 첫 동기화를 할 것.** 옛 서버에는 한 번에 보내고, 그 요청은 시간 제한에 걸릴 수 있다.
        → **12-13 18:06 배포 완료**(8a24d59, 배포 전 사본 `pmserver_20261213_090526_before-0-23-0.sqlite3`, `/healthz` ok). 이제 데스크톱 첫 동기화를 해도 된다 — 하면 136의 Zotero 서지 수정이 서버 검색에 들어간다
      - **12-13 데스크톱 첫 동기화를 마쳤다**(138 "배포 후 첫 동기화"). Zotero의 현재 서지를 보냈으니 136의 서지 수정도 여기에 실렸다.
        - 1회차: 22조각 + 전체, 58초. 갱신 10,915, 추가 32, 제거 20, 올림 19.
        - 제거 20 중 18개는 가져오기가 만든 비PDF 독립 첨부(.doc·.djvu 등)다. 나머지 2개는 휴지통으로 간 항목으로 보인다.
        - 2회차: 10,947개 모두 그대로, 14초. 1회차에 TLS로 실패한 11개를 올렸다(스크립트가 `install_system_trust()`를 빠뜨렸던 탓이고, 앱은 부른다).
        - Manuel 2009(HTML이 PDF 이름을 단 파일, 415)은 사용자가 Zotero에서 진짜 PDF로 바꿨다.
          옛 첨부가 휴지통에 있는데도 pmsync가 보내던 것을 고쳤다(휴지통의 자식 첨부는 뺀다).
          4회차는 모두 그대로였고, 없는 파일 0개, 실패 0개다.
    - **12-13 서버 0.24.0: 데스크톱 동기화가 PC에서 만든 결과도 싣는다**([139](./devlog/20261213_139_Desktop_Results_To_Server.md)).
      - 라이브러리 동기화 뒤에 서버에 묻는다(`results/wanted`). 서버가 아직 하지 않았고 하고 있지도 않은 단계에만 OCR·Info·References·도판을 문서마다 보낸다(`documents/{sha256}/results`).
      - 도판은 서버의 OCR이 데스크톱 것일 때만 받는다. 행 모양은 코어 `papermeister/desktop_rows.py`(가져오기와 같음)다.
      - 지금 빈 곳은 오늘 올라간 19개 문서다. 데스크톱에 네 단계가 모두 있다.
      - **0.24.0을 배포한 뒤 동기화하면 올라간다.** 옛 서버에는 결과를 보내지 않고 로그에 한 줄만 남긴다.
        → **12-13 21:30 배포 완료**(67f700d, 배포 전 사본 `pmserver_20261213_122925_before-0-24-0.sqlite3`, `/healthz` ok)
        → **0.24.1 12-13 21:40 배포 완료**(8893af2, References 행이 있으면 refs:finished로, 배포 전 사본 `pmserver_20261213_123901_before-0-24-1.sqlite3`)
        → **0.24.2 12-13 22:20 배포 완료**(2fcd85c, 문서 하나의 결과를 한 트랜잭션으로, 배포 전 사본 `pmserver_20261213_132016_before-0-24-2.sqlite3`)
      - 0.24.0 배포 뒤 `wanted`만 물어봤다. 49개였다. 19개는 위의 것이고, 30개는 양쪽 다 PARTIAL로 포기한 References라 보내 봐야 `kept`다.
        그래서 **0.24.1**에서 서버 행이 있으면 `refs:finished`로 알리고, 데스크톱은 끝난 파싱만 보낸다.
      - **12-13 0.24.1 배포 뒤 첫 결과 동기화**: 19개 문서의 OCR 19·Info 19·References 19·도판 18이 들어갔다. 거절·실패는 0이다.
        도판 1개(ef13dc140e)는 References 해결 사이에 서버 도판 워커가 먼저 집었다.
        **0.24.2**: 문서 하나를 한 트랜잭션으로 받는다. Info 단계는 그사이 끝난 실행의 답을 버린다. **배포가 필요하다.**
- **S6 Info 끝**(12-08, [131](./devlog/20261208_131_Server_S6_Info.md), 서버 0.7.0):
  - 코어: `biblio.extract_biblio_from_pages`, `papermeister/doi_guard.py`. 서버: `InfoExtraction`, `pipeline/info_stage.py`(Qwen, 패스당 40초 예산)
  - 데스크톱 Info 9,359행을 가져왔다(문서 9,150). 서버가 직접 뽑을 1,606개는 12-08 18:30부터 약 3시간
  - 다음: S7 References
- **S7 References 끝**(12-08, [132](./devlog/20261208_132_Server_S7_References.md), 서버 0.8.1):
  - 코어: `papermeister/ref_match.py`, `biblio.extract_references_from_pages`. 서버: `Reference`, `pipeline/refs_stage.py`(데몬 스레드 파싱), `library/refs.py`(서버 전체 해결 + sweep)
  - 데스크톱 참고문헌 487,850개를 가져와 73,662개를 서버 문서로 해결했다. 1,266개 문서를 서버가 파싱 중(Qwen을 Info와 나눠 씀)
  - 다음: S8 도판
- **S8 도판 끝**(12-08, [133](./devlog/20261208_133_Server_S8_Figures.md), 서버 0.9.0):
  - 코어: 도판 판정 모듈이 ORM 없이 `FigureStore`로 쓴다(데스크톱은 `PeeweeStore`). 서버: `Figure`·Entry·Panel, `pipeline/figs_stage.py`, `library/figure_rows.py`, Figures 탭
  - References는 12-09부터 3개씩 동시 파싱(`PMSERVER_REFS_MAX_JOBS`, 하나씩일 때 시간당 ~70편)
  - 데스크톱 도판 104,421개를 가져왔다. 새 문서는 서버가 assemble → detect/link/panels를 돈다(작업 낸 문서 2개까지)
  - 끝 조건: doc 6407을 서버에서 다시 돌려 데스크톱 결과와 같음을 확인(캡션 동일, 패널 ±1‰)
- **웹 3단 화면**(12-08, 서버 0.10.x, 사용자 요청): 라이브러리와 검색이 데스크톱처럼 트리 · 목록 · 문서 패널(`panes.html`, 문서는 `?embed=1` iframe). 제목의 Zotero 서식(`<i>` 등)은 `rich` 필터로 서식 표시
  - paleoserver 자신에서는 `paleolab`이 안 풀린다 — 서버에서 시험할 땐 `http://172.16.116.98/PaperMeister`
- **i2m 3D 모델·segmentation 캐시 — 계획**(12-14, [P01](./devlog/20261214_P01_I2M_3D_Models_Cache.md), 사용자 결정):
  - i2m 결과는 ocrserver에 그대로 두고, PM 서버가 자기 키 (sha256, page, figure bbox, 패널 label)로 조회해 paleolab에 캐시한다. ID는 서버·데스크톱·i2m이 서로 달라 쓰지 않는다.
  - 새 cranidium dorsal 패널은 서버가 잘라 i2m `POST /i2m/recon/make`(동기, 하나씩, 2–5초)로 만들게 하고 캐시한다. 패널 판정(항목 설명·캡션 방향)은 PM 쪽 몫이다.
  - 12-14 맞춰 본 결과: i2m 4,220개 중 4,109개가 서버 figure에 붙는다. 111개(PDF 6개가 10-22 뒤에 바뀜)는 새 PDF로 다시 만든다.
  - **구현은 paleolab에서 pull해 이어서 한다**(사용자). 캐시는 3D 모델(이진 gzip) + 분할 그림 둘(WebP)로 약 2 GB다(사용자, 원본 그대로면 7 GB). 열린 것: dismissed 도판, 같은 표본 ±30% 검사, 캐시 백업.
  - **12-14 구현, 서버 0.25.0**([140](./devlog/20261214_140_I2M_3D_Models_On_The_Server.md)): `ReconModel` + 캐시(`library/recon.py`), `manage.py import_recon`, 3D 모델 단계(`pipeline/recon_stage.py`, Figures done 뒤 자동, `recon_queue`로 옛 문서), 도판 패널 "3D" 링크·보기 페이지(`d/<sha>/recon/<key>`, 캐시에서)·MCP `model_3d`.
    열린 것은 이렇게 정했다: dismissed도 가져옴, ±30% 검사 안 함, 캐시는 offsite 백업 밖.
  - **0.25.1(12-14 12:30 배포)**: MCP `find_figures`의 `panels_with_3d_model`·`with_3d_models`, `get_figure`의 `model_3d`(보기·PLY·JSON·분할 그림 주소), 새 도구 `get_model_3d`. 배포 뒤 MCP로 직접 확인함.
  - 12-14 운영: `import_recon --execute`로 4,109개 가져오는 중(dry run대로 exact 4,088 + IoU 21, 분당 ~30개, 모델당 ~0.38 MB, 로그 `/data/pmserver/data/import_recon.log`, 끊겨도 다시 돌리면 이어감).
    `recon_queue --server-figures --docs 9830,469,7647 --execute`로 1,770편을 3D 단계에 넣었다.
    PDF가 바뀐 6편의 111개 중 106개는 같은 논문의 다른 사본(이미 받는 문서)에 같은 모델이 있다. 빠진 5개가 있는 9830·469·7647만 넣었다
  - 0.25.2·0.25.3(배포 안 함): 서버가 만든 모델의 표본·설명을 항목에서 채우고(마이그레이션 `library 0013`), 'side' 등 방향 낱말을 더했다. side 뷰를 잘못 만든 모델 `pm167858_31`은 12-14 사용자 확인 뒤 지웠다(행 + 캐시).
- **위키 대화 옆 패널**(0.26.0, [141](./devlog/20261214_141_Wiki_Chat_Side_Panel.md)): 위키 왼쪽 "💬 위키 대화"가 오른쪽 패널(iframe `/wiki/chat?embed=1`)을 열고 닫는다. 너비·대화는 localStorage에 둔다. 12-14 배포. 브라우저 확인은 아직
- **분할·3D 겹쳐 보기**(0.27.0, [142](./devlog/20261214_142_Segmentation_And_3D_Overlays.md)): i2m 분할 그림은 표본 둘레만 잘라 위치를 알려 주지 않는다. 그래서 `recon.locate_seg`가 패널 위에서 자리를 찾아 `seg_box`에 둔다. 도판 탭에 분할 [끄기|윤곽|부위] 겹치기와 3D 보기 대화 상자, 조수·위키 대화 답의 `[fig N]` 옆과 썸네일에 "3D" 표시. 배포 뒤 `recon_place --execute`(사용자 확인)
- **Figures 탭 3D 칩**([146](./devlog/20261214_146_Figures_Tab_3D_Chips.md)): 탭 머리·도판 창 링크("3D N")·도판 제목에 모델/분할 있음 표시. 0.29.1로 배포(12-14)
- **도판 이상 조사와 로고 정리**([R07](./devlog/20261214_R07_Server_Figure_Anomaly_Survey.md)·[143](./devlog/20261214_143_Emblems_Are_Not_Figures.md)): 글만인 도판은 드물다(수백). 로고·인장은 서버에서 `logo`로 4,481개를 숨겼다(처음 4,347 + 0.28.0 `dismiss_emblems` 77 + 큰 상자 검토 62 − 검토에서 실제 도판 5 = 4,481, 잘못 숨긴 62개는 앞서 되살림). 사람 판정 98건은 `scripts/figure_decisions/`에 있어 데스크톱 스크립트가 같이 적용한다(144). 로고 라이브러리 artifact(https://claude.ai/artifact/HRydEN7nSUMEw4fRYbiw7i)는 1차 정리 끝(909묶음, 이름 합치기 포함, 사용자 "이 정도면 됐다" 12-14). 표시는 db `groups2`/`excl2`. 데이터·스크립트 `~/pm-figure-survey/logo_library/`(library는 컨테이너 `/tmp/lib3/library.json` → `site3/`). **거르기 구현됨(145)**: `papermeister/logos.py` + `logo_library.json`, 조립 직후 서버 `figs_stage.fold_logos`·데스크톱 `figure_lane.fold_logos`. 서버 백필은 0.29.0에서 494개를 접었다(12-14, `/app/data/logo_library_folded_20261214_182459.tsv`, 서버 logo 접힘 합계 4,975). 데스크톱은 `dismiss_emblem_figures.py --library`. 라이브러리에는 Bodleian 등 소장 도장 묶음이 있어 seal impression 예외로 통과한 도장도 그림으로 잡힌다. ⚠️ seal impression 보정은 다음 서버 릴리스에서 들어간다 — 그 전에 서버 `dismiss_emblems --execute`를 다시 돌리지 말 것. 단, 이 예외는 쪽에 찍힌 붉은 소장 도장도 통과시킨다(데스크톱에서 걸린 3개가 모두 그랬다, 144). 릴리스 전에 예외를 좁힐지 정할 것. 조립 규칙 `figures.is_emblem`(설명 앞머리 + 15% 이하), 데스크톱 `scripts/dismiss_emblem_figures.py`(사용자가 그 기계에서 실행 — 12-14 14:15에 144 이전 판으로 3,481개를 접었다. 16:15에 새 판으로 다시 돌려 사람 판정으로 33개를 더 접었다. 되살린 것은 0이다. 12-15 09:58 `--library`로 337편에서 451개를 더 접었다(145, 눈으로 본 결과 오검출 없음). 데스크톱 `logo`는 모두 3,965개, 보이는 도판은 102,544개다), 서버 `manage.py dismiss_emblems`(0.28.0 배포 뒤). 큰 상자 93개는 검토 끝(31 도판 유지, 62 숨김). **4,424개 전체 검토 artifact**(https://claude.ai/artifact/8D3XgCVnqWbdC1RUdfWM5h, db 컬렉션 `logo`에 실제 도판 표시)를 사용자가 고르는 중 — 끝나면 표시된 것을 되돌린다. 소스 `~/pm-figure-survey/review_site/`

### 라이브러리 미러 (P01)
- i2m과 figsplit에 연구소 사본 경로를 알리고 `exchange/`(`Z:\PaperMeister\exchange` = `/nfs/temp-share/PaperMeister/exchange`)를 쓰기 시작한다. dolfinid 경유를 대신한다
- 몇 번 손으로 돌려 본 뒤 주기를 정한다(04:00 백업 뒤에 붙이거나 주 1회). **집 사본의 하드링크된 파일에는 제자리 쓰기를 하지 않는다**

### P16 후속
- 옛 키 행 266개(09-18 ~ 10-17) 다시 제출·수거 — 급하지 않다(119 §7)
- **쌍둥이(같은 PDF가 여러 Zotero 부모에) 처리** — panels 레인이 해시로 합치지 않아 양쪽이 따로 받는다(link는 `propagate_link`로 복사). 그 결과 쌍둥이끼리 DB 도판 결과가 갈린다
  (10-22에 본 39개 중 31개). 캐시 JSON은 하나라 마지막에 쓴 쌍둥이 것이 들어간다
- reading set 확장 방아쇠에 "얇은 답"(`plate_no_entries`·`caption_shared`·`entries_shrank`) 추가 여부 / 항목 설명에 산지·층준 포함(권고: 포함) / 무게 상한 상향
- 러너: 논문 단위 `--status` 표, 서버 `paused_reason` 백오프
- 앱: 상자 수정·라벨 교정 UI 미연결(`figure_curation`), 도판 목록에서 Figures 탭 해당 블록으로 점프(`FiguresTab.show_figure`는 있음)
- `push_sibling_json`은 같은 이름 사이블링 중 `.first()`에만 올린다(10-22에 중복 0으로 정리했지만 구조는 그대로)

### 앱·동기화 백로그
- `extracted` 잔존분 재시도(7/29 실측 10편 — 해당 폴더 Process 한 번) / Process 시작 시 모드 라벨 상시 표시 여부
- 프레임리스 메인 창: Windows 실물에서 최대화 시 작업표시줄 가림·스냅 동작 미확인, `"native_title_bar": true`의 UI 토글 없음
- 앱 Process 창이 `/api/stats` 몫을 **배치 시작 때 한 번만** 읽는다 — 다른 클라이언트가 붙고 떨어지면 12↔6으로 움직이므로 주기 재조회(`reocr_legacy_ocr.py::follow_the_share`가 60초마다 따라가는 형태로 먼저 구현돼 있다)
- Apply Biblio write-back 추가 검증(Zotero version 증가 + `papermeister_meta` in-place, 다른 머신에서 `BiblioAlreadyApplied`로 스킵되는지) / source·folder 단위 batch Reflect + 결과 다이얼로그
- Zotero 동기화: **컬렉션 멤버십 제거가 반영 안 됨**(`PaperFolder.get_or_create`만 — mirror냐 add-only냐 정책. 11-28에 완족류 시대 분류 뒤 옛 연결이 남는 것으로 다시 봄, `ingestion.py:598` 근처) / 앱에서 휴지통 복원 / PaperFile md5 추적(Zotero에서 PDF를 바꿔도 옛 hash 캐시를 씀) /
  `content_type` 컬럼 / itemType 캐시 / OCR JSON 사이블링 attachment title 정규화(지금은 의도적으로 파일명 그대로) / systematic pull sync(지금은 on-demand) / 컬렉션 수준 메타데이터
- **`ocr_json/`(2.0 GB)에 정기 백업이 없다** — 일일 백업은 DB만. OCR 비용 전체가 여기 있다
- **데이터 경로 설정 가능화** — 착수 전제: 프로덕션 20여 곳의 `from .paths import DB_PATH`(import 시점 바인딩)를 접근자로. 규약 원본은 `.guides/desktop/file-locations.md`(§5·§7), 예시는 `../CTHarvester/utils/paths.py`.
  경로 부재 가드(`check_configured_data_dir()`)는 이미 있다
- 저순위: 병렬 OCR 실측, 암호화·파손 PDF 처리, DB 삭제 후 복구 실증, 커버리지(floor 18%)

---

## 환경·운영 상수 (CLAUDE.md에 없는 것)

- **라이브 DB를 WSL에서 읽기**: `/mnt/c/Users/Jikhan Jung/PaleoBytes/PaperMeister/papermeister.db`를 `?mode=ro`(앱·러너가 쓰는 중이면 `&immutable=1`).
  러너가 DB를 여닫는 순간에 걸리면 `disk I/O error`/`unable to open database file` — 잠시 뒤 다시
- **데이터를 바꾸는 스크립트는 Windows Anaconda env에서** — WSL에서 `"/mnt/c/Users/Jikhan Jung/anaconda3/envs/PaperMeister/python.exe" scripts/…`로 직접 부를 수 있다(Windows 설정·client_id·DB writer 그대로). `--execute` 전엔 앱이 닫혀 있는지(`figure_queue.py`는 예외)
- **ocrserver(jikhanserver, 172.16.112.150)는 이 PC 혼자 쓰지 않는다** — OCR 몫은 `?client_id=`로 물어야 내 몫이 온다(서버 전체 12 vs 내 몫 6), 페이지 단위로 하한을 채워 둔다([114](./devlog/20261022_114_April_Batch_ReOCR_And_Fragment_Guard.md)).
  502/503/504는 컨테이너 재기동이라 분 단위 — healthz 폴링으로 기다렸다 이어서([083](./devlog/20260728_083_Container_Restart_Recovery_Wait.md)·[088](./devlog/20260729_088_Refs_Server_Outage_Visible_In_UI.md)).
  도판 워커 수·호출 간격은 **서버가 Codex 사용량에 맞춰 조절**한다 — 러너는 손댈 것 없다
- **jikhanserver SSH**: 별칭과 known_hosts가 Windows 쪽에만 있다 — 한 줄짜리는 `/mnt/c/Windows/System32/OpenSSH/ssh.exe jikhanserver "…"`,
  큰 전송은 WSL `rsync -e "ssh -o UserKnownHostsFile=<CR 뺀 한 줄> -p 2022 -i ~/.ssh/id_ed25519_kopri_desktop"`(Windows known_hosts가 CRLF라 그대로는 실패)
- **기관망(KOPRI)**: TLS 가로채기(CLAUDE.md, `nettls`)에 더해 **웹 필터가 Zotero 파일 다운로드를 가끔 413바이트 차단 페이지로 바꾼다** — "성공"해도 내용이 HTML일 수 있다(116)
- **도판 러너**: 상태 `<data>/figure_queue.json`, 로그 `<data>/logs/figure_queue.log`, **일시정지 = `<data>/figure_queue.stop`**(지우면 재개), 해제 `install-figure-tick.ps1 -Remove`. 재부팅해도 로그온하면 이어진다. 앱은 켜 둬도 된다
- **Zotero 사이블링 푸시 실패**는 로그에서 찾아 다시 올린다: `grep -oh 'not pushed to the Zotero sibling for [0-9a-f]*' logs/figure_queue*` → `paperfile.hash LIKE '<접두>%'` → `figure_share.py --export --paper-ids … --execute`(115).
  쌍둥이가 있으면 단계가 가장 새로운 쌍둥이에서 내보낼 것(116)
- **Zotero 항목을 휴지통으로**: pyzotero `update_item`이 `deleted`를 거부한다 → Web API `PATCH /items/{key}` `{"deleted": 1}` + `If-Unmodified-Since-Version`. 앱 동기화가 trash를 로컬에 미러한다
- **Dependabot PR은 모아서 한 PR로** — lock-refresh 커밋은 CI를 다시 안 돌리고(`LOCK_REFRESH_TOKEN` 없음), 하나씩 병합하면 매번 lockfile이 충돌한다.
  몇 개뿐이면 하나씩 해도 된다(12-08 #50·#52): lock 커밋의 `action_required` 실행을 **워크플로마다** Approve and run → green → squash. 리베이스 댓글이 안 먹히면 `@dependabot recreate`
  브랜치에서 `requirements.txt`를 다 반영 → `make lock` → 테스트 → PR → green이면 병합 후 원 PR은 닫기(PR #43)
- **CI는 push에서만 돈다** — 오래 쉰 뒤 첫 push는 결과를 반드시 확인([090](./devlog/20260813_090_Dependency_Sweep_And_CI_Red_Fortnight.md)). lock 설치는 `python -m pip`(Windows `pip.exe`는 자신을 못 바꾼다)
- **새 런타임 의존성**: `papermeister/about.py` 표에 넣어야 테스트가 통과하고(copyleft 차단), Windows Anaconda env에도 설치해야 라이브가 안 죽는다

## 운영 규칙

- **biblio 추출 뒤 non-dry reflect 한 번** — `reflect_biblio.py --dry-run`은 `status`를 저장하지 않는다. "Needs Review"가 비어 보이면 이 단계가 빠진 것
- **Zotero 출처 Paper를 로컬에서 직접 쓰지 않는다**(P08 §3.5) — 타겟 refresh는 `client._zot.item(key)` → `_parse_item_metadata`
- **`resync_zotero.py`는 위험** — `Paper` drop이 `PaperBiblio`를 cascade 삭제한다. 쓰려면 먼저 PaperBiblio 백업
- **preferences.json을 세션에 노출하지 않는다** — 평문 키. 필요한 값은 `get_pref('key')`로 그 값만
- **세션 마무리**: 이 파일의 "현재 상태"·"남은 일" 갱신 → devlog(결정 과정과 근거) → commit(논리 단위) + push → CI 확인(red면 그 위에 쌓지 않는다)

## 기록 찾기

| 기간 | 무엇 | 어디 |
|---|---|---|
| 03-30 ~ 06-26 | MVP, Zotero, LLM 서지, desktop 앱, 패키징, references 설계, FTS | devlog 001~068 · P01~P13 |
| 06-27 ~ 08-15 | 인용 네트워크, CI·코드 품질, 설정 위치, 백업, 라이선스 감사(v0.1.6·0.1.7), refs 병렬·큐 위생 | 069~092 · P14·P15 · R01~R03 |
| 08-28 ~ 09-09 | TLS, Text 탭 레이아웃, 4월 배치 재OCR·조각 가드 | 093·094 · **114** |
| 09-14 ~ 09-22 | P16 설계·구현(조립·연결·분할·검수·Figures 탭·머신 간 동기화) | P16·P17 · 095~113 · `docs/figure_pipeline_guide.md` · `docs/figure_server_spec_v2.md` |
| 09-23 ~ 10-21 | P16 무인 운영 1차 완주 | **115** · `docs/figure_runner_processing_log.md` |
| 10-21 ~ 10-22 | 논문 라이선스 조사, PDFium 잠금, 백업·사본, Zotero 정리 | R04 · **116** |
| 10-23 | 대기 PDF 27개 OCR~도판, PDF 다운로드 검사·재시도, "et al." 저자 자동 반영 차단 | **117** |
| 10-26 ~ 10-27 | 라이브러리 전체 같은 DOI·제목 중복 142항목 병합(PDF 내용 대조, 다른 문서 5묶음 제외), 한 항목의 같은 논문 PDF 사본 53개 정리 | **118** |
| 11-06 | Dependabot 7개 일괄 반영(PyQt6 6.12 외) | PR #43 |
| 11-24 ~ 11-29 | 완족류·삼엽충 OA 배치(i2m), 200쪽 초과 8편 도판, 두 배치 detect·재시도 보완, link_figures 키 버그, 라이브러리 미러(연구소 NAS 사본 + dolfinid 경유 집 사본, 첫 실행) | **119** · P01(11-29) |

릴리스별 변경은 `CHANGELOG.md`, 결정된 설계·규약은 CLAUDE.md와 각 P 문서.
