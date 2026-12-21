# P01 — PaperMeister Sync를 Rust로 다시 만들기

2026-12-21. 계획 문서(구현 전). 사용자 결정: **동기는 설치 파일 크기**, 창은 egui, Python pmsync는 데스크톱용으로 남김, 0.5.x 배포는 새 판이 모든 기능을 갖출 때까지 그대로.

## 왜

윈도우 설치 파일이 **41.6 MB**(포터블 zip 51.5 MB, 0.5.0)다. 코드는 몇백 KB이고 나머지는 Python 런타임과 Qt다.
Rust + egui 한 실행 파일이면 설치 파일 **약 4~6 MB**를 예상한다. 지금 판에서 Qt 모듈을 덜어 내면 20~25 MB가 한계라 그 길은 택하지 않았다.

목표 크기: **설치 파일 ≤ 8 MB**. 넘으면 무엇이 키웠는지(cargo-bloat) 보고 정한다.

## 범위 — 지금 판과 같은 것

기준은 `server/syncclient/pmsync` 0.5.0과 그 시험 `server/backend/tests/test_pmsync*.py`(644줄)다. 동작은 바꾸지 않는다.
**서버는 고치지 않는다** — 같은 API v1, 같은 파일 이름(`PaperMeisterSync_v<X.Y.Z>_Setup.exe`, `PaperMeisterSync-Windows-Portable-v<X.Y.Z>.zip`)이라 `downloads.py`·`fetch_pmsync.sh`가 그대로 쓴다.

| Python 모듈 | 할 일 | 맞춰야 할 것 |
|---|---|---|
| `client.py` | API v1: `me`, `sources`(GET·POST), `sources/<id>/status`, `snapshot`(PUT, gzip, `X-PMSync-Version` 1/2), `blobs/lookup`(5,000개씩), `blobs/<sha256>`(PUT, 스트리밍), `sync-client`, `sync-client/<v>/installer` | 헤더 `X-PM-User`, `User-Agent: PaperMeisterSync/<v>`. 오류 본문 `{error, detail}` → `ServerError(status, code)`. 타임아웃 60 s / 스냅숏 600 s / 업로드 1,800 s. `results/*`는 데스크톱 전용이라 **안 옮긴다** |
| `config.py` | 설정 `<OS config>/PaleoBytes/PaperMeisterSync/preferences.json`, 데이터 `~/PaleoBytes/PaperMeisterSync/`, `PMSYNC_CONFIG_DIR`/`PMSYNC_DATA_DIR` | **같은 파일을 읽고 쓴다** — 0.5에서 올라온 사람의 설정·소스·`server_id`가 그대로 이어져야 한다. 모르는 키는 보존(Python 판도 같은 파일을 쓸 수 있다). 임시 파일 + rename |
| `hashcache.py` | `hashes.sqlite3`, 표 `hashes(path, size, mtime_ns, sha256, md5)` | **같은 표**(rusqlite, bundled). 키는 절대 경로 문자열 — Python `Path.resolve()`와 같은 모양이어야 캐시가 맞는다(윈도우 `\\?\\` 접두사를 붙이지 않는다). mtime_ns 정밀도 |
| `sent.py` | `<data>/sent/<sha256("<base>/api/v1|<id>")[:16]>.json` | 같은 이름·모양 — 감시가 0.5의 기록을 이어받는다 |
| `sources/directory.py` | 폴더 걷기(숨김 제외, `.pdf` 대소문자 무시, 정렬), 항목·컬렉션 모양, `listing`(파일을 안 읽는 목록, 정션 건너뜀) | 키는 `/` 구분 상대 경로 |
| `sources/zotero.py` | **pyzotero 없이 Web API v3를 직접**: 버전(`Last-Modified-Version`), `items?since=`(페이지 100), `collections`, `items/trash`, `deleted?since=`, `items/<KEY>/file`. 캐시 `<data>/zotero/<library>.json` 같은 모양. 첨부 고르기·`storage/`·`storage_dir`·`chosen_collections`(이름/키, 모르는 이름은 오류) | 다운로드는 **PDF인지 확인하고 재시도 3회**(KOPRI 웹 필터가 413바이트 HTML로 바꿔치기 — 데스크톱 `download_pdf_content`, devlog 116). 4xx는 재시도 안 함. `Backoff`/`Retry-After` 존중 |
| `sync.py` | 스캔 → 등록 → 부분 스냅숏(500개씩, 426이면 한 번에) → 전체 스냅숏(404면 다시 등록) → 없는 파일 업로드(같은 내용은 한 번, 3~4개 동시) → `sent` 기록. `send_new`, `merge_summaries`, dry run | 진행 알림 단계 이름(`scanning`…`finished`)은 창과 CLI가 같이 쓴다 |
| `watch.py` | 폴더 1분·Zotero 10분, 90 s 안정, PDF 앞뒤 확인(`%PDF-`, `%%EOF`), 100개 넘으면 보류, 재시도 간격(서버 ≤10분, 파일 5분 → ×2 → 6시간), gone/moved/edited 목록 | 상수와 `Look` 종류(quiet/waiting/sent/held/unsynced/away/error) 그대로. 시험이 시계를 주입한다 |
| `cli.py` | `login`, `add-folder`, `add-zotero`, `sources`, `sync`, `watch`, `status`, `gui`, `--version` | 출력 문구·종료 코드 그대로(워크플로가 `pmsync.exe --version` → `pmsync X.Y.Z`를 본다) |
| `window.py`·`i18n.py` | 아래 "창" | 한/영 문구 표(~160개)를 그대로 옮긴다 |
| `update.py` | 설치본에서만: `sync-client` 확인(로그인 때·6시간마다), 받기·크기·sha256 확인, 업로드가 끝나면 Inno `/SILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS /relaunch=…` | `unins000.exe`가 옆에 있을 때만(포터블 제외) |
| `autostart.py` | HKCU `…\\Run`의 `PaperMeisterSync` = `"<exe>" --background` | 같은 값 이름 — 0.5에서 켜 둔 자동 시작이 이어진다 |

## 창 (egui)

- **crate**: `eframe`(egui, glow), `tray-icon`, `rfd`(폴더 고르기), `interprocess`(한 번만 실행 — 두 번째 실행은 첫 창을 띄우고 끝), `ureq` 또는 `reqwest`(blocking, rustls), `rusqlite`(bundled), `sha2`·`md-5`, `flate2`, `serde_json`, `clap`, `winreg`, `directories`.
  크기를 보고 고른다 — tokio를 끌어오는 `reqwest`보다 `ureq`가 작을 것이다.
- **TLS**: Zotero는 HTTPS이고 KOPRI는 HTTPS를 다시 서명한다(루트 CA는 OS 저장소에만, devlog 093). **OS 신뢰 저장소를 쓴다**(`rustls-platform-verifier` 또는 native-tls). 연구소 서버는 http다.
- **한글 글꼴**: egui 기본 글꼴엔 한글이 없다. 실행 파일에 넣으면 커지므로 **시작할 때 OS 글꼴을 읽는다**(윈도우 `malgun.ttf`, 없으면 다른 CJK 글꼴, 그래도 없으면 영어로). 
- **한글 입력(IME)**: 창에 글자를 넣는 칸이 있다(서버 주소, ID, 소스 이름, Zotero 키). egui의 윈도우 IME를 실제 PC에서 시험한다 — 안 되면 그 칸만 영문 전용으로 두거나 네이티브 입력 상자로.
- 화면 구성·문구·동작은 0.5 창과 같게: 서버·ID·[확인], 소스 목록(마지막 동기화), [폴더 추가] [Zotero 추가] [빼기], [지금 동기화] + "올림 n / 남음 m" + 로그, [새 PDF 지켜보기]·보류 [올리기]·바뀐 파일 목록, 언어, 자동 시작, 업데이트, 트레이(닫으면 트레이로, `--background`는 바로 트레이), 대량 삭제 거부 뒤 묻기, 세션 끝날 때 정리.
- 동기화·감시·업데이트는 작업 스레드, 창은 채널로 진행을 받는다.

## 배포

- 위치: `server/syncclient-rs/`(cargo workspace 하나, lib + bin 둘). **실행 파일 둘**은 지금처럼 `PaperMeisterSync.exe`(창, 콘솔 없음)와 `pmsync.exe`(CLI). 둘이 같은 lib을 정적으로 넣는다 — 크기를 보고 하나로 합칠지 정한다.
- 빌드: GitHub Actions(`windows-latest`, `x86_64-pc-windows-msvc`, `opt-level="z"`·LTO·`strip`·`panic="abort"` 검토). 리눅스에서도 CLI 시험을 돌린다. paleoserver에는 rustup을 사용자 계정에 깐다(개발·시험용, sudo 불필요).
- **설치 프로그램은 같은 Inno 템플릿, 같은 AppId**(`{90F526AF-…}`) — 0.5 위에 그대로 올라가 업그레이드된다. **옛 `{app}\\_internal\\`은 `[InstallDelete]`로 지운다**(PyInstaller의 Python·Qt; 안 지우면 크기를 줄인 의미가 없다). 데이터·설정은 건드리지 않는다.
- 판 번호는 이어서 **0.6.0**. 그러면 0.5.x 사용자는 **자기 업데이트로 Rust 판을 받는다**(서버가 가장 새 설치 파일을 권한다) — 따로 안내할 것이 없다. 태그 `pmsync-v0.6.0`, 워크플로는 새로(`pmsync-rs.yml`) 만들고 옛 `pmsync.yml`은 0.5.x 고칠 때를 위해 남긴다.
- 서버의 "Python이 있는 아무 OS" zip(`downloads.py::sync_zip`)은 Python 판 그대로 둔다. 나중에 리눅스·맥 Rust 빌드를 올릴지는 따로 정한다.

## 남는 것 (Python pmsync)

- 데스크톱 앱의 "Server 동기화"(`desktop/services/server_sync.py`, `server_results.py`)가 Python pmsync를 import한다 — 그대로 둔다.
- 두 판이 **같은 설정·캐시 파일**을 쓴다. 한 PC에서 둘을 동시에 돌리는 것은 지원하지 않는다(지금도 창과 CLI가 같은 파일을 쓰는 것과 같은 수준: SQLite 잠금, 설정은 rename).
- 프로토콜이 바뀌면 두 곳을 고쳐야 한다 — 서버 쪽 계약 시험(아래)이 둘 다 부르게 한다.

## 시험

1. **단위**: Python 시험 644줄의 사례를 Rust로 옮긴다(가짜 서버·가짜 Zotero·주입한 시계). 특히 `merge_summaries`, 부분 스냅숏·426·404, 업로드 중복 제거·실패 기록, 감시의 안정 대기·보류·재시도 간격·moved/edited, `chosen_collections`, KOPRI 바꿔치기 재시도.
2. **호환**: 0.5가 만든 `preferences.json`·`hashes.sqlite3`·`sent/`·`zotero/`를 Rust 판이 읽어 **다시 해시하지 않고**(캐시 적중) 같은 스냅숏을 내는지. 두 판의 스냅숏 JSON을 같은 폴더로 만들어 비교.
3. **서버 계약**: `server/backend` 시험 서버에 Rust CLI를 붙여 `login → add-folder → sync → status`(CI 리눅스).
4. **실제 PC**(사용자): 윈도우에서 0.5 위에 0.6 설치 → 설정·자동 시작이 이어지는지, 트레이, 한글 표시·입력, Zotero(KOPRI망), 감시, 자기 업데이트(0.6.0 → 0.6.1). HANDOFF의 "pmsync를 실제 윈도우 PC에서"와 함께 한다.

## 순서

| 단계 | 내용 | 끝났다는 것 |
|---|---|---|
| R0 | 뼈대: workspace, CI(리눅스·윈도우), `pmsync --version`, 크기 측정 | 빈 창 + CLI가 윈도우에서 뜨고 크기를 안다 |
| R1 | 설정·해시 캐시·API·폴더 소스·동기화·sent | 폴더 소스 `sync`/`status`가 실제 서버에서 Python 판과 같은 결과 |
| R2 | Zotero 소스(Web API 직접) | 연구소 Zotero 라이브러리로 dry run·sync가 Python 판과 같은 스냅숏 |
| R3 | 감시 + CLI 전부 | `pmsync watch` 시험 사례 통과 |
| R4 | 창·트레이·한 번만 실행·자동 시작·업데이트·한/영 | 창으로 0.5와 같은 일을 한다 |
| R5 | 설치 프로그램·워크플로·0.5 위 업그레이드 | 실제 PC 시험 통과 → `pmsync-v0.6.0` 태그 → `fetch_pmsync.sh 0.6.0` |

R5의 태그와 서버 반영은 사용자 확인 뒤에 한다(서버에 올리면 0.5 사용자에게 업데이트가 뜬다).

## 개발 기계 (12-21 추가)

paleoserver에서 R0을 시작했다가 멈췄다. KOPRI 웹 필터가 `sh.rustup.rs`, `index.crates.io`, `static.crates.io`를 막는다(분류 "자료실" — 200으로 412바이트 경고 페이지를 준다. cargo는 `expected value at line 1 column 1`). `static.rust-lang.org`, Docker Hub의 `rust` 이미지(cargo 1.100.1), github.com은 열려 있다. 컨테이너에서 TLS는 호스트 CA 묶음을 `CARGO_HTTP_CAINFO`로 주면 된다.

**사용자 결정: 개발은 KOPRI 망 밖의 m710q에서 한다.** 연구소 서버에 붙는 시험(R1·R2의 "Python 판과 같은 결과", 서버 계약)은 이 망 안에서 한다 — 그때는 빌드한 실행 파일을 가져오거나, CI artifact를 `gh`로 받는다.

## 정하지 않은 것

- 실행 파일 하나로 합칠지(창 + `--cli`) — R0 크기를 보고.
- 리눅스·맥 빌드를 내려받기 쪽에 올릴지.
- 코드 서명 — 지금도 없다. 작은 새 실행 파일이 백신에 걸리는지 R5에서 본다.
