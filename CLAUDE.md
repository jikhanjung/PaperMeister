# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 세션 시작 시

**반드시 [`HANDOFF.md`](./HANDOFF.md)를 먼저 읽어 현재 진행 상황을 파악하세요.**
작업 종료 시에는 HANDOFF.md의 내용을 최신 상태로 업데이트하세요.

**공통 규약은 이 저장소 밖에 있다.** 파일 위치·인스톨러 신원·CI·패키징 등 형제 프로젝트가
공유하는 규약은 `.guides/desktop/README.md`가 입구다(`web/`도 있다). `.guides`는 공통 가이드
체크아웃을 가리키는 심볼릭 링크이고, **복사하지 않고 참조만 한다** — 사본은 원본과 어긋나기
때문이다(실제로 하루 만에 그런 적이 있다. devlog 087). 가이드는 비공개이고 이 저장소는
공개이므로 **여기에 커밋하지 않는다.** `.guides`가 없으면 체크아웃이 안 걸린 것이다 —
**끊어진 심볼릭 링크는 빈 디렉터리처럼 보이므로**, 가이드에 내용이 없다고 결론짓기 전에
링크부터 확인할 것.

## devlog 작성 규칙

개발 관련 문서는 `devlog/` 디렉토리에 작성한다.

| 패턴 | 용도 | 예시 |
|------|------|------|
| `YYYYMMDD_P99_title.md` | **계획 문서** (구현 전 설계/계획) | `20260330_P01_MVP_Architecture.md` |
| `YYYYMMDD_R99_title.md` | **리뷰/감사 문서** (코드품질·보안 등 횡단 검토) | `20260723_R01_Code_Quality_Guide_Adoption.md` |
| `YYYYMMDD_999_title.md` | **구현 기록** (완료된 작업 정리) | `20260330_001_MVP_Initial_Implementation.md` |

- `P` 접두사 = Plan, `R` 접두사 = Review/audit(횡단 검토·감사), 숫자 접두사 = 완료된 구현 기록
- 날짜 내 순번으로 정렬 (P01, P02... / R01, R02... / 001, 002...)

## Project Overview

PaperMeister transforms a user's academic paper (PDF) collection into a searchable knowledge base.

**Core pipeline:** Source → Ingestion → OCR → Metadata Extraction → DB → Search

**Key principle:** "Store first, understand later" — fulltext is the source of truth; all extractions are derived layers.

## Commands

**개발 venv는 `~/venv/PaperMeister` 하나**(2026-12-21 사용자 결정, 저장소 안 `.venv`는 쓰지 않는다) — uv가 받은 Python 3.12로 `uv venv --seed --python 3.12 ~/venv/PaperMeister`,
켠 뒤 `uv pip install -r requirements-dev.lock` 그리고 `uv pip install -r server/requirements-dev.lock`(데스크톱·서버 시험이 같은 venv에서 돈다. 두 lock은 작은 판 차이뿐이라 서버 쪽이 이긴다).

```bash
pip install -r requirements.txt                  # Python 3.12+
pip install --require-hashes -r requirements.lock  # CI와 동일한 재현 환경

python -m desktop   # 신규 desktop 앱 (P07~P09, 현재 개발 중)
python main.py      # 기존 PyQt6 GUI (동결, 안정)
python cli.py       # CLI — GUI 없이 import/process/search/list/show/config/zotero
```

### 개발 (P15 이후 상시)

```bash
pip install -r requirements-dev.txt
pytest                  # markers: unit / ui / integration. Qt는 conftest가 offscreen 처리
ruff check .            # 린트 (게이팅)
mypy papermeister/references.py papermeister/search.py papermeister/biblio.py
make lock / make lock-check / make lock-upgrade   # 의존성 lock
cd docs/manual && make html                       # Sphinx 매뉴얼 로컬 빌드
```

**mypy는 의존성이 설치돼 있어야 의미가 있다** — 없으면 `ignore_missing_imports`로 peewee가
`Any`가 되어 ORM 코드가 사실상 미검사된다(CI의 lint 잡이 `requirements.lock`을 설치하는 이유).
peewee가 생성하는 `id`/`<fk>_id`는 `models.py`에 `TYPE_CHECKING`으로 선언돼 있다.
**mypy가 `x_id` 대신 `x`를 제안해도 따르지 말 것** — 통과는 하지만 행마다 관계 fetch가 붙는다.

## Tech Stack

- **GUI:** PyQt6
  - 기존 `papermeister/ui/` — **동결**. 신규 개발 없음. `main.py` 엔트리. Process/Preferences 다이얼로그는 새 desktop 앱에서 재사용 중
  - 신규 `desktop/` — 4-layer (views/services/components/workers), 다크 테마 design tokens, `python -m desktop` 엔트리
- **DB:** SQLite with FTS5 — `~/PaleoBytes/PaperMeister/papermeister.db`
- **ORM:** Peewee 4.x (`peewee.DatabaseProxy` + `peewee.SqliteDatabase`)
- **PDF:** pypdfium2 — 메타데이터 추출 + 페이지 렌더링. `papermeister/pdfdoc.py`가 **유일한 진입점**
  (페이지 수·암호화 여부·메타데이터·페이지 렌더·페이지 크기 5가지). PyMuPDF는 AGPL이라 0.1.7에서 걷어냈다 ([R03](./devlog/20260813_R03_License_Audit.md)).
  **PDFium은 스레드 안전하지 않다(문서가 달라도)** — Text·Figures 탭 crop 워커, OCR, PDF 탭이 동시에 부르므로
  모든 호출이 `pdfdoc.LOCK`을 거치고, 열어 둔 문서는 잠금을 스스로 잡는 `pdfdoc.Document`다. 잠금을 빼면 동시 렌더에서
  프로세스가 segfault로 죽는다(테스트로 재현). **pypdfium2를 직접 import하지 말 것**
- **OCR:** RunPod serverless (Chandra2-vllm) — Preferences에서 API 키 설정
- **Zotero:** pyzotero — Preferences에서 user_id + api_key 설정
- **Settings:** OS 설정 위치의 `PaleoBytes/PaperMeister/preferences.json` (RunPod, Zotero 자격증명) — Windows `%LOCALAPPDATA%`, macOS `~/Library/Application Support`, Linux `~/.config`. **데이터 디렉터리와 분리**(머신 로컬 상태 + 평문 키, 그리고 데이터 위치를 설정 가능하게 만들 때의 부트스트랩 순환 방지). 규약·근거는 [R02](./devlog/20260728_R02_Config_File_Location_Convention.md)
- **데이터 경로:** `papermeister/paths.py`가 **단일 소스**. PaleoBytes 규약(`~/PaleoBytes/<AppName>/`)을 Modan2·CTHarvester와 공유. **폴백 없음** — 경로는 조건 없는 상수이고 `PAPERMEISTER_DATA_DIR`로만 override. 옛 `~/.papermeister`는 읽지 않으며, 남아 있으면 시작 시 경고만 하고 `scripts/migrate_data_dir.py`를 안내
- **LLM 서지 추출:** `claude -p` (Haiku 텍스트, Sonnet vision) — Max 플랜 사용량 차감
- **Dependencies:** Pillow, requests, pyzotero, truststore
- **TLS:** 진입점에서 `papermeister/nettls.py::install_system_trust()` 1회 — TLS를 가로채는
  기관 네트워크(KOPRI)의 루트 CA는 certifi에 없고 OS 신뢰 저장소에 있다. **`verify=False`로
  되돌리지 말 것** ([093](./devlog/20260828_093_TLS_Interception_OS_Trust_Store.md))

## Data Model

```
Source (directory|zotero) → Folder (계층구조, zotero_key) → Paper → PaperFile (hash, status, zotero_key)
                                                                 → Author (name, order)
                                                                 → Passage (page, text) → passage_fts (FTS5)
                                                                 → PaperBiblio (LLM 추출 서지정보, source 필드로 모델 구분)
                                                   PaperFile → Figure (P16: page, bbox_page_1000, assembly, caption_hint) → FigureEntry / FigurePanel
```

## Architecture Notes

- 텍스트 추출은 항상 RunPod OCR 사용 (텍스트 레이어 유무 불문, 일관성 위해). pypdfium2는 메타데이터와 페이지 렌더만.
- Import 2단계: ScanWorker(폴더 구조 + PaperFile 생성, 빠름) → ProcessWorker(OCR, 느림)
- Hash-based deduplication (SHA256) at ingestion. Zotero는 zotero_key 기반 dedup.
- `PaperFile.status`: `pending` → `processed` / `failed`. PaperFile 없으면 `no PDF`.
- FTS5 (P13 external-content): `passage_fts`는 **external-content(text-only)** — `passage` 테이블 위에 색인만 두고 원문은 안 복사(OCR 본문 중복 ~1.75GB 제거, DB ~40%↓). 검색은 `passage` JOIN으로 paper_id/page 획득, `snippet(passage_fts,0,…)`, `bm25(passage_fts)`. 제목어/저자명이 본문에 없어도 찾도록 **document 단위 `paper_fts(title, authors)`**(standalone) 추가 — 검색은 본문 ∪ 제목·저자 병합. 제목 부스트는 `search.py::_title_tier` 3단 Python 재랭킹(devlog 063). **동기화는 트리거**(`passage`→passage_fts, `paper`/`author`→paper_fts) — FTS 테이블을 직접 INSERT/DELETE 하지 말 것. 기존 DB는 `scripts/migrate_fts_external_content.py`로 1회 변환(미변환 시 `init_db`가 차단)
- `papermeister/search.py::search()`: `limit` 파라미터는 **distinct paper 수** (2026-04-12 이전엔 passage row 수였음). FTS5 `bm25()`가 aggregate 컨텍스트에서 호출 불가한 제약 때문에 SQL `GROUP BY` 대신 Python dict dedupe로 처리. `max_passages=200_000` 안전 상한
- UI는 QThread로 비동기 처리, DB는 peewee thread-local 연결
- OCR health 체크: `ensure_workers_ready()`로 세션당 한 번만 수행
- OCR 병렬 처리: `get_worker_status()`로 idle worker 수 확인 → `ThreadPoolExecutor`로 병렬 제출
- References 병렬 처리: 논문 단위. desktop은 `refs_workers` pref(기본 4, qwen 백엔드에서만), CLI는 `--workers`.
  **워커 스레드는 LLM 호출만** 하고 `save_references`·resolve·인덱스 빌드는 메인 스레드에 남긴다 —
  peewee 연결이 thread-local이고 SQLite writer는 하나이며, 공유 인덱스가 배치당 한 번만 만들어져야 하기 때문.
  전역 `_refs_batcher`는 공유해도 안전(int race가 무해함을 `05c79d6`이 4스레드로 검증)
- **PARTIAL은 `references_checked`를 안 찍는다** — 나중 실행이 교체하도록. 그래서 `Paper.references_attempts`
  give-up 카운터가 필요하다(3회면 일반 실행에서 제외, 성공하면 0으로 리셋). 없으면 파싱 불가 문서가
  매 배치 선두를 영원히 점유한다(devlog 076·091)
- `database.py`의 `_migrate()`가 기존 DB에 새 컬럼/인덱스 변경 자동 적용
- Zotero: 시작 시 컬렉션 자동 동기화, 컬렉션 클릭 시 아이템 fetch, PDF는 OCR 시점에만 임시 다운로드
- 설정: OS 설정 위치의 `PaleoBytes/PaperMeister/preferences.json` (RunPod, Zotero). `.env` 사용하지 않음.
- OCR JSON → Zotero 자동 업로드: `zotero_upload_ocr_json` pref로 opt-in (기본 OFF)
- Zotero attachment sync: 모든 타입(PDF+JSON) 수집, JSON은 status='processed'로 자동 설정
- LLM 서지 추출: `PaperBiblio` 테이블에 비파괴 보관 (source 필드로 모델/버전 구분)
  - 텍스트 추출: Haiku (`scripts/extract_biblio.py`). needs_visual_review 자가 보고
  - Vision pass: Sonnet (`scripts/extract_biblio_vision.py`). CJK/표지/TOC에 필수
  - Standalone promote: `scripts/promote_standalone.py` (confidence=high만 자동)
  - In-place update: `scripts/update_promoted_items.py` (itemType 변경 시 template 재생성)
- CJK 저자 이름 분리: 4글자→2/2(일본), 3글자→1/2(한국)
- **저자 이름 저장 형식**: Zotero에서 `firstName`/`lastName` 분리 제공 시 `"Last, First"` (쉼표 구분)로 저장. biblio apply로 들어온 이름은 `"First Last"` (공백). 양쪽 모두 `split_author_name()`이 정확히 파싱. 레거시 `"Last First"` (쉼표 없음) 데이터는 `database.py` 마이그레이션으로 일괄 변환 완료
- **P08 evaluate `already_complete`**: curated paper에서 빈 슬롯이 없고, 모든 필드가 biblio와 동일하면 `skip/already_complete` → needs_review에서 제외

## Desktop 앱 구조 (`desktop/`)

- **Entry point**: `python -m desktop` → `desktop/__main__.py` → `desktop.app.main()`
- **4-layer**:
  - `desktop/views/` — top-level screens (source_nav, paper_list, detail_panel)
  - `desktop/services/` — DB/business adapter (paper_service, library, source_service, biblio_service, **search_service**)
  - `desktop/components/` — reusable atoms (sidebar/Rail, search_bar, status_bar, status_badge)
  - `desktop/workers/` — background tasks (QThread)
  - `desktop/windows/main_window.py` — Rail + SourceNav + PaperList + DetailPanel 조립
  - `desktop/theme/` — design tokens (`tokens.py`), QSS generator (`qss.py`), SVG icons + runtime tinting loader (`icons.py`)
- **Rail** (좌측 아이콘 바): Library/Search는 **checkable 모드** → `section_changed` 시그널, Process/Settings는 **one-shot 액션** → `action_triggered` 시그널. Process/Settings는 **동결된 `papermeister/ui/process_window.ProcessWindow` / `preferences_dialog.PreferencesDialog`를 재사용**.
  **Server 동기화**(구름 아이콘, `desktop/views/server_sync_dialog.py` + `services/server_sync.py`)는 이 앱의 Zotero 라이브러리를 PaperMeister 서버로 보낸다 — PaperMeister Sync(`server/syncclient/pmsync`)의 Zotero 소스를 그대로 쓰고, 서버에 없는 PDF는 `pdf_cache`에서 올린다. 라이브러리 뒤에는 서버에 아직 없는 단계의 OCR·Info·References·도판도 보낸다(`services/server_results.py`, 행 모양은 코어 `papermeister/desktop_rows.py` — 서버 가져오기와 같은 것, [139](./devlog/20261213_139_Desktop_Results_To_Server.md)). 단방향(서버 결과는 받지 않음). 빌드에는 `PaperMeister.spec`의 pathex·hiddenimports로 들어간다 ([137](./devlog/20261213_137_Desktop_Server_Sync.md))
- **용어**: 사용자에게 보이는 곳에서 서지정보 단계는 **Info**(bibliographic information)라고 부른다 — "Biblio"는 코드 안(`PaperBiblio`, `biblio_service`)에만 남긴다(2026-09-22 사용자 결정)
- **파이프라인 상태**: `paper_service.Stages`(ocr/biblio/refs/figs 각 상태 + detail) 한 곳에서 판정 — 목록 Stages 열 배지(`StagesDelegate`), 우클릭 메뉴 분기, Metadata 탭 PROCESSING 카드가 모두 이걸 읽는다. 단계를 더하면 `STAGE_KEYS`·`_STAGE_COLOURS`·메뉴 분기·카드 순으로 (devlog 112)
- **SourceNav**: `QTabWidget` — 각 Source마다 탭 하나 (현재 Zotero 하나). 각 탭 내부는 단일 트리에 상단=Library 필터, 하단=hierarchical 컬렉션
- **DetailPanel**: `QWidget` (not QScrollArea) + 내부 `QTabWidget#DetailTabs`. 탭 5개 — **Metadata / PDF / Text / Figures / References** (Biblio 대조는 Metadata 탭에 통합, PDF·Text·Figures·References는 첫 활성화 때 lazy 빌드; `_on_tab_changed`의 인덱스가 하드코딩이라 탭을 끼우면 거기도 고칠 것). **Figures 탭**(`desktop/views/figures_tab.py` + `desktop/components/figure_canvas.py`): 도판 블록마다 도판 전체(폭 맞춤)+서브피겨 상자(한 가지 옅은 색, hover/클릭만 노랑)+Entries/Caption 탭, hover로 상자↔항목 연동·툴팁, 뷰포트 근처만 렌더(최대 10장 보유). 각 탭 독립 스크롤, 논문 전환 시 직전 탭 복원. Stub 배너는 탭바 위에 고정
- **Biblio 탭 대조 비교 UI**: Paper(Zotero) vs PaperBiblio(추출) 필드별 비교 테이블. diff가 있는 행에 라디오 버튼(Paper/Biblio 선택) + 편집 가능한 입력 필드(QPlainTextEdit: Title/Authors/Journal, QLineEdit: Year/DOI) + × 클리어 버튼. Apply 시 `apply_merged()`로 선택/편집된 값 반영. 저자는 한 줄 한 명, "Lastname, Firstname" 형식
- **Text 탭**: `papermeister.biblio.load_ocr_pages()`로 `~/PaleoBytes/PaperMeister/ocr_json/{pdf 파일명}.{hash[:8]}.json` 페치(이름은 `text_extract.ocr_json_filename` 한 곳, 찾기는 `.{hash[:8]}.json` 접미사 — 같은 PDF가 여러 Zotero 부모 밑에 있으면 OCR한 쪽 이름이다).
  **Chandra2 출력은 마크다운이 아니라 레이아웃 HTML**이다 — 블록마다 `data-label`(무엇인지)과
  `data-bbox`(어디였는지)가 붙는다. `ocr_layout.is_structured()`로 두 갈래:
  - **structured(라이브 캐시 ~72%)** → `papermeister/ocr_layout.py`가 표시 HTML을 만들고
    `desktop/components/ocr_view.py::OcrView`가 렌더. 헤딩·캡션·표 스타일 + **그림은 PDF에서 crop**
    (`<img>`에는 이미지 데이터가 없고 alt와 bbox뿐이다). **bbox는 각 축 독립 0..1000 정규화**
    — 라이브에서 실제로 잘라 눈으로 확인했다. 페이지 렌더가 ~100ms라 **워커 스레드**에서 하고
    자리는 `<img width height>`로 미리 잡는다 — 그래야 본문이 안 밀리고, Qt가 **그릴 때** 로드하므로
    477쪽 합본도 화면에 든 페이지만 렌더된다 ([094](./devlog/20260828_094_Text_Tab_Reads_The_OCR_Layout.md))
    **Text 탭은 본문+도판 인라인만** — 도판 목록·패널 상자·항목은 모두 **Figures 탭**(아래)에 있다. 여기에 도판 정보를 다시 얹지 말 것(2026-09-21에 얹었다가 사용자 요청으로 걷어냄)
  - **legacy 마크다운(~28%)** → `_sanitize_ocr_markdown()` + `setMarkdown()` (아래 sanitizer 주의)
  - **Sanitizer 필수**: Chandra2 원본을 그대로 `setMarkdown()`에 넘기면 `-qt-list-indent` 누적으로 "텍스트가 계속 오른쪽으로 밀리는" 버그. 원인은 (a) 4+ leading space → indented code block, (b) 줄 시작 `숫자.` → ordered list, (c) 레퍼런스의 바 볼륨 번호(`88.`, `158.`) → 빈 OL이 인접하면 Qt가 nested로 해석해서 indent가 누적. Sanitizer가 모든 줄 `lstrip()` + `^(\d+)\.` regex를 backslash escape로 차단
- **SVG 아이콘**: `desktop/theme/icons/*.svg`는 `stroke="currentColor"`로 작성하고 `icons.rail_icon()` 헬퍼가 런타임에 색을 치환해서 3-state QIcon(idle/checked/hover) 생성. 다크/라이트 테마 스왑도 같은 메커니즘으로 확장 가능
- **QSS**: `desktop/theme/qss.py::build_stylesheet(colors)`가 `desktop/theme/tokens.py::COLORS_DARK`를 받아 풀 스타일시트 생성. QTree branch chevron SVG 경로는 `_icon_url()`이 `Path.as_posix()`로 Windows forward-slash 경로 주입

## 도판 파이프라인 (P16)

**먼저 [`docs/figure_pipeline_guide.md`](./docs/figure_pipeline_guide.md)를 읽을 것** — 단계 구성(assemble → detect → link → panels),
작업 폴더(workspace)로 단계를 잇는 방식과 읽기 범위(reading set), 키를 커서로 쓰는 재개, 제출/수거 분리,
검증에서 거부 vs 검토의 기준, 무인 운영에서 겪은 사고까지 한 문서에 있다. 서버 계약은 [`docs/figure_server_spec_v2.md`](./docs/figure_server_spec_v2.md).

**로고 라이브러리**(`papermeister/logos.py` + `logo_library.json`, [145](./devlog/20261214_145_Logo_Library_Filter.md)): 조립 직후 작고 이름 없고 사람 손 안 탄 행을 72dpi로 잘라 라이브러리(서버 로고 검토에서 사람이 정리한 921묶음)의 해시와 비교해 맞으면 `dismissed_by='logo'`로 접는다 — 데스크톱 `figure_pipeline`·`figure_queue`, 서버 `figs_stage.fold_logos`가 같은 함수(`find_logos`)를 쓴다. 회전된 도장은 원형 마스크 10° 회전으로 찾는다. 임계값(해시 거리 30)·세부도(1.5)·바코드 줄무늬(4)는 서버 표본 평가로 정했다 — 올리면 그래프·사진이 걸리기 시작한다. 라이브러리 재생성은 `~/pm-figure-survey/logo_library/build_lib.py`(서버 컨테이너에서)

## 서버 버전 (`server/`, P01 2026-12-07~)

계획은 [`devlog/20261207_P01_Server_Version_Plan.md`](./devlog/20261207_P01_Server_Version_Plan.md), 진행은 HANDOFF.
Django 5.2 + PostgreSQL 18 서버(운영은 12-16부터, devlog 158; 코드는 SQLite에서도 돈다)(web + `pipeline_worker` 두 컨테이너, 같은 이미지)와 동기화 클라이언트다.
- **운영도 이미지 빌드도 paleoserver**에서 한다(체크아웃 + `server/deploy/build.sh`, 호스트엔 git·docker만). 개발 기계는 코드와 버전(`server/deploy/bump_version.sh X.Y.Z`)을 push한다. 연구소 내부망 전용이며, 인증은 사용자 ID만 받는다(2026-12-08 사용자 결정)
- 서버는 `papermeister/` 코어를 **복사하지 않고 import**한다. 서버 이미지에는 PyQt6도 peewee도 없다. 서버가 쓰는 코어 모듈이 둘 중 하나를 끌어오면 `server/backend/tests/test_core_imports.py`와 image smoke가 실패한다.
  peewee에 묶인 로직은 순수 함수와 어댑터로 나눈다. 데스크톱 동작은 바꾸지 않는다
- 테스트: `cd server/backend && python -m pytest`(서버 lock을 설치한 venv에서). 루트 `pytest`는 서버 테스트를 줍지 않는다. lock은 루트 `make lock`이 서버 것까지 만든다
- 운영 계약(마운트·환경 변수·역할·`/healthz`)은 `server/README.md`에 있다. 공통 규약은 `.guides/web/README.md`다

## Scripts (scripts/ 디렉토리)

**관례**: 변경을 가하는 스크립트는 모두 **`--execute`** 플래그를 쓴다 (플래그 없으면 dry-run 미리보기가 기본). 옛 `--dry-run` 관례(=실행이 기본)는 폐기·통일됨.

| 스크립트 | 용도 |
|---------|------|
| `resync_zotero.py` | Zotero DB 초기화 + 전체 재동기화 |
| `update_hashes.py` | NAS storage에서 PDF hash 계산 + OCR 캐시 매칭 |
| `upload_ocr_json.py` | OCR JSON을 Zotero sibling attachment로 일괄 업로드 |
| `build_eval_set.py` | 서지 추출 평가셋 구축 (stratified sampling) |
| `run_baseline.py` | 정규식 baseline 평가 |
| `run_haiku_eval.py` | LLM 서지 추출 평가 (--model 지정 가능) |
| `extract_biblio.py` | 본격 LLM 서지 추출 (--scope, --paper-ids) |
| `extract_biblio_vision.py` | Vision pass 서지 추출 (pypdfium2 렌더 + Claude vision) |
| `promote_standalone.py` | Standalone PDF → Zotero parent item 생성 |
| `update_promoted_items.py` | 기존 Zotero parent item in-place 수정 |
| `preview_standalone_biblio.py` | Standalone PDF 추출 결과 미리보기 (read-only) |
| `extract_references.py` | (P11) references 섹션 파싱 → `Reference` 테이블 (Qwen3, `--execute`) |
| `seed_refs_attempts.py` | (P11) 이미 실패해온 논문의 `references_attempts`를 임계값으로 채워 전체 실행에서 제외. 대상은 **unchecked인데 Reference 행이 있는 논문**(= 직전 PARTIAL)으로 DB에서 도출하고, "returned nothing" 케이스는 `--titles`/`--paper-ids`로 지목. `--reset`으로 되돌림, `--execute` |
| `reset_references.py` | (P11) `Reference` 행 삭제 + `references_checked` 해제 → 재추출 대상으로 되돌림. `--paper-ids` 또는 `--scope empty-checked`(checked인데 Reference 0건인 논문 전체 — "no references section" 판정을 재검증할 때), `--execute` |
| `reprocess_references.bat` | (P11, Windows) reset(化石 합본) → extract_references `--scope all` → normalize_works `--pass 1` 일괄 실행 래퍼 |
| `migrate_fts_external_content.py` | (P13) `passage_fts` → external-content + `paper_fts` 추가 1회 변환 (자동 백업 VACUUM INTO + rebuild + VACUUM, `--execute`) |
| `backup-papermeister.ps1` + `_db_snapshot.py` | (운영) 라이브 DB 일관성 스냅샷(online backup) → gzip → 서버 scp + 보존정리. Task Scheduler **매일 04:00**. 서버 저장 위치는 `/mnt/disk1/backups/papermeister` — 홈 디렉터리는 하루 1.1GB에 가득 찼다. `$Keep`은 **일수**이자 GB 수다(24 ≈ 26GB) |
| `resolve_references.py` | (P11) `Reference` → 보유 Paper 매칭 (DOI + 제목 스코어, `--execute`) |
| `normalize_works.py` | (P11 Phase 2) 외부 문헌 → `CitedWork` 노드 정규화. 패스1 exact dedup + 패스2 LLM 병합 + cite_count/reconcile (`--execute`, `--pass`, `--workers`) |
| `probe_qwen.py` | (P11) ocrserver LLM 응답시간 진단 (trivial/1ref/5ref 계측) |
| `refs_progress.py` | (P14) references 추출 진행률·처리율·ETA 모니터 (`--watch`) |
| `citation_stats.py` | (P14 L0) held→held 인용 그래프 통계 |
| `export_citation_graph.py` | (P14 L1) nodes/edges CSV + GEXF(Gephi), `--with-external` |
| `audit_matches.py` | (P14 A2) 참조 매칭 감사 (의심 FP / 미연결 FN 탐지) |
| `assemble_figures.py` | (P16) 대상 없으면 조사(전 캐시 도판·플레이트·조각 도판·분할 후보 수 + `--pilot-out`/`--pilot-size`, 파일럿은 층별 몫 안에서 연도·길이 구간을 고르게), `--paper-ids`/`--pilot`이면 `Figure` 저장(`--execute`). 판정은 `figures.py` 한 곳, 저장 규칙은 `figure_store.py`(안 나오면 접고 지우지 않음). **dry run은 DB를 읽기 전용으로 연다** |
| `link_figures.py` | (P16 ②) 캡션 연결 레인. `--execute/--no-wait/--collect/--recheck/--per-item`(항목 무게: 플레이트 8·본문 1). **`--relink IDS`**: 검사는 통과했지만 틀린 답(또는 나쁜 세션이 소진시킨 행)의 캡션 결과·항목·시도를 지워 다시 due로(사람 캡션은 거부) |
| `split_panels.py` | (P16 ③) 패널 분할 레인. `--execute/--no-wait/--collect/--rematch`. 검사에서 거부된 답(`duplicate_caption_index` 등)을 다시 받으려면 **`--figure-ids N --force`** — 같은 키는 서버가 캐시된(같은) 답을 돌려주므로 `force` 없이는 재제출이 무의미 |
| `figure_queue.py` | (P16 운영) **며칠짜리 무인 실행** — 끝난 답(detect·link·panels) 수거 → panels → link 순으로 서버 큐를 `--max-queue`(기본 120항목) 근처로 유지하며 **Zotero 컬렉션을 트리 순서로** 하나씩 처리(한 배치가 다 넣고 캡션 답만 기다리면 다음 배치 link를 미리 넣는다 — 안 그러면 작은 배치마다 큐가 빈다). **첫 걷기는 의심 쪽이 있는 파일에 detect부터**(캡션은 그 뒤), 걷기가 끝나면 **훑기**가 남은 detect·캡션을 더 넓은 읽기 범위로 다시 묻는다(최대 4번) — 같은 답을 받을 요청은 `asked` 서명으로 거른다(119). **평상시엔 5분 틱**(`--tick`: 한 패스 후 종료, 작업 스케줄러 `PaperMeister Figure Queue`, 등록 `install-figure-tick.ps1`, pythonw, 로그 `<data>/logs/figure_queue.log`) — 오래 도는 루프(`--execute`만)도 남아 있고 둘은 OS 파일 잠금 `<data>/figure_queue.lock`을 공유. **일시정지 = `<data>/figure_queue.stop` 생성**(틱은 지우지 않음, 지우면 재개). **목록을 잡은 뒤 OCR이 끝났거나 새로 들어온 PDF**(어느 목록에도 없는 파일)는 매 패스 찾아 그 컬렉션들의 목록에 붙이고 끝난 배치를 다시 연다(121). `--collections`, `--days`, `--max-pages`(기본 200, 초록집 제외), `--budget`(틱 240초), `--status`(서버 큐·대기 잡 수 + 완료 배치 요약·진행 중 배치·다음 3개, read-only), `--execute`. 진행 위치는 `<data>/figure_queue.json`. **앱은 켜 둬도 된다**(WAL+busy timeout, 수거는 멱등, 앱 Process Figures는 서버에 이미 있는 항목을 기다림) |
| `panel_sheet.py` | (P16 ③) 패널 결과 시각 검수 시트 — 도판 crop에 패널 상자·라벨, 옆에 매칭된 항목. `--paper-ids`, read-only |
| `mirror_library.py` | (운영) 라이브러리 사본(DB+`pdf_cache`+`ocr_json`)을 공유 폴더에 두고 **MANIFEST.tsv 대조로 바뀐 파일만** 갱신 — DB는 online backup 스냅샷(journal_mode=DELETE)째로, 파일은 `.part` + rename(제자리 쓰기 없음 → 하드링크된 옛 사본 보존), 순서는 파일 → DB → 삭제(`.trash/`) → MANIFEST·SNAPSHOT. 도는 동안 `figure_queue.lock`을 잡는다. `--check [--full]`, `--source <사본> --target <로컬>`(받기), `--adopt <폴더>`(있는 파일로 기준 목록), `--execute`. 표준 라이브러리만(리눅스에서도 돈다). 사본 위치 `Z:\PaperMeister\library` = ocrserver `/nfs/temp-share/PaperMeister/library`. **사본의 DB는 직접 열지 말고 로컬로 복사해 `mode=ro&immutable=1`** ([P01](./devlog/20261129_P01_Library_Mirror_On_NAS.md)) |
| `mirror_relay.py` | (운영) 연구소 사본 → 집 사본을 **dolfinid 중계**로 — `send`(연구소: 사본 MANIFEST와 중계의 `home/MANIFEST.tsv`를 sha256 대조, 묶음 ≤12 GB·조각 ≤2 GB tar를 ssh로 흘려 올림, **DB(gzip)와 삭제는 마지막 묶음에만**, 묶음은 한 번에 하나) / `receive`(집: 자기 ACK가 기준인 묶음만, rsync `--partial`로 받고 sha256 확인, `.incoming/`에 풀어 rename — 제자리 쓰기 없음, MANIFEST·ACK를 중계에 올리고 묶음 삭제) / `status`. 중계 `~/pm-relay/`(700) ([P01](./devlog/20261129_P01_Library_Mirror_On_NAS.md)) |
| `dismiss_emblem_figures.py` | (P16, R07) 조립 규칙 이전에 만들어진 로고·인장·도장·아이콘 도판 행을 `dismissed_by='logo'`로 접음(판정은 `figures.emblem_figure` — 서버 `manage.py dismiss_emblems`와 같은 규칙). 사람 손 탄 행·이름 있는 행·큰 상자는 그대로. 접은 id는 데이터 폴더 `logo_folded_*.txt`, `--undo <파일> --execute`로 되돌림, `--execute`. **서버에서 사람이 내린 판정**(`scripts/figure_decisions/*.json` — 파일 해시·쪽·상자 IoU≥0.8로 맞춤)도 적용: `logo`는 규칙과 무관하게 접고, `figure`는 접지 않으며 이미 접힌 것은 되살림(144). **`--library`**: 로고 라이브러리(`papermeister/logo_library.json`)와 그림이 같은 행을 접음 — 이 PC에 PDF가 있는 파일만(145) |
| `ocr_review.py` | OCR 검토 백필(P03 순서 5, [150](./devlog/20261215_150_OCR_Review_On_The_Desktop.md)) — processed PDF를 캐시와 함께 wrapper `/tasks/review`(profile `paleo`, `backfill`)에 작은 것부터 한 편씩 보내고, 받으면 `papermeister/ocr_review.py`가 검사(`review_client`)·백업 `.pre-ocr-review-<ts>`·캐시·passage·도판(키를 새 본문으로 옮김, 캡션은 교정된 자리를 베낀 것만, 바꾼 것은 `ocr_review_figures`에 기록)·Zotero 사이블링 JSON. 다른 processed PDF가 있는 논문·도판 잡이 나가 있는 파일은 건너뜀, 쓰는 동안 `figure_queue.lock`. 멈춤 `<data>/ocr_review.stop`. `--hashes`/`--paper-ids`, `--limit`, `--preview`, `--revert`, `--again`, `--execute`. **새 OCR은 앱·CLI가 처리 전에 검토**(pref `ocr_review`, `ocr_review_wait_minutes`) |
| `fix_ocr_textlayer.py` | 출판사 PDF의 OCR 단어를 PDF 글자층 철자로 교체(`papermeister/textlayer_fix.py` — 서버 `manage.py fix_ocr_textlayer`와 같은 계획). 텍스트 블록만, 1:1로 맞는 닮은 단어만, 글자층이 잃은 háček 글자는 OCR 유지. OCR 캐시(옛것 `.pre-textlayer-<ts>`)·passage·Zotero 사이블링 JSON. `--hashes`, `--execute` ([147](./devlog/20261215_147_OCR_Words_From_The_Text_Layer.md)) |
| `rehash_file.py` | PDF PaperFile의 해시를 실제 파일 해시로 교체(도판 서버가 "다른 판본"으로 업로드를 거부할 때). OCR이 지금 파일을 읽은 것인지 텍스트층으로 확인한 뒤에만 — 해시·도판 행/키·OCR 캐시 이름·사이블링 JSON(로컬 경로 + Zotero 파일명/제목). `--paper-file-ids`, `--execute` |
| `verify_image.py` | OCR 이미지 경로(Pillow) 1-커맨드 검증 |
| `migrate_data_dir.py` | 데이터 디렉터리 `~/.papermeister` → `~/PaleoBytes/PaperMeister` 이동 (`--execute`, `--copy`). **앱을 닫고 실행** |

## 문서 / 릴리스

- **사용자 매뉴얼**: `docs/manual/` (Sphinx, en + ko) → push 시 `docs.yml`이 GitHub Pages 배포.
  버전은 `version.py`에서, 릴리스 노트는 루트 `CHANGELOG.md`에서 **single-source**로 가져온다
  (복사 금지). 한국어 번역은 `locale/ko/LC_MESSAGES/*.po`
  - ⚠️ 닫는 강조 표시 뒤에 조사가 바로 붙으면 RST가 마크업을 통째로 삼킨다.
    `**일시정지**한 뒤` → `**일시정지**\ 한 뒤` 처럼 이스케이프 공백(`\ `)을 넣을 것
- **릴리스**: `CHANGELOG.md`에 섹션 추가 → **ko 카탈로그 갱신**(`cd docs/manual && make gettext && sphinx-intl update -p _build/gettext -l ko` → `.po` 번역 → `sphinx-intl build`) → `version.py` 범프 → `vX.Y.Z` 태그 push.
  ⚠️ CHANGELOG는 매뉴얼에 include되므로 **고치면 ko 번역도 같이 손봐야 한다** — 안 하면 한국어 changelog만 영어로 남는다(085에서 실제 발생).
  `release.yml`이 테스트→3플랫폼 빌드→CHANGELOG 섹션을 노트로 발행. 수동 발행은 `manual-release.yml`
- **설치 프로그램**: `installer/PaperMeister.iss.template` — 사용자 단위(관리자 권한 불필요),
  `%LOCALAPPDATA%\Programs\PaleoBytes\PaperMeister`에 설치, 시작 메뉴 `PaleoBytes` 그룹.
  **`AppId` GUID는 절대 바꾸지 말 것**(바꾸면 업그레이드가 별개 프로그램으로 설치되고 옛 항목이 제어판에 남음).
  **런타임 데이터는 설치/제거가 건드리지 않는다** — `[UninstallDelete]` 추가 금지(그 디렉터리가 사용자 라이브러리)
- **CI**: `test.yml`(ruff+mypy, Linux·Windows 테스트, 커버리지 ratchet) / `security.yml`(pip-audit + lock-check)
  / `codeql.yml` / `docs.yml` / `dependabot-lock-refresh.yml`(Dependabot PR의 lock 자동 재생성)

## Future Phases

- **P16 (진행 중):** 도판 파이프라인 라이브러리 전체 무인 처리 (`figure_queue.py`)
- **Phase 2:** Hybrid search (BM25 + embeddings), LLM query interpretation
- **Phase 3:** Entity extraction (taxon, locality), relation extraction
