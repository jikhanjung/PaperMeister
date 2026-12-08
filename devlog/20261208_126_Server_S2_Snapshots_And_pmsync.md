# 126 — 서버 S2: 스냅샷 반영과 PaperMeister Sync CLI (폴더·Zotero) (2026-12-08)

[P01 서버 계획](./20261207_P01_Server_Version_Plan.md)의 S2다. 이번에 한 것은 서버 쪽, CLI 클라이언트, 폴더 소스, Zotero 소스다. PyQt6 창은 아직이다.
서버는 0.3.0으로 운영(`/srv/pmserver`)에 올렸다.

## 서버 — `library/snapshot.py`, API

- `POST/GET /api/v1/sources`: zotero · directory. 같은 (kind, external_id)를 다시 등록하면 같은 소스를 돌려준다.
  `GET /collections?source=`, `GET /sources/{id}/status`(개수와 아직 없는 파일)도 더했다.
- `PUT /sources/{id}/snapshot`: 소스 **전체**를 받는다(JSON, gzip 가능). **한 트랜잭션**으로 차이를 반영한다.
  - 새 항목·컬렉션은 만들고, 바뀐 것은 고친다.
  - 스냅샷에서 빠진 것에는 `removed_at`을 찍는다(행은 지우지 않는다). 다시 나타나면 되살린다.
  - 소속 컬렉션은 통째로 바꾼다.
  - 파일은 sha256으로, 그게 없으면 md5로 Document에 붙인다. md5가 같은 Document가 둘이면 sha256을 기다린다.
  - 응답은 반영 요약과 **서버에 바이트가 없는 파일 목록**이다.
- **잠금**: DB가 모든 트랜잭션을 IMMEDIATE로 연다. 그래서 쓰기 잠금을 처음에 잡고, 스냅샷 둘이 엇갈리지 않는다.
- **대량 삭제 거부**: 살아 있는 항목의 절반 넘게, 그리고 5개 이상을 지우려는 스냅샷은 `allow_mass_removal` 없이 409로 거부한다.
  작은 폴더에서 몇 개 지우는 것은 평범한 일이라 하한을 두었다. 모양이 틀린 스냅샷은 통째로 400이다.
- `X-PMSync-Version`이 받는 프로토콜(1)이 아니면 426과 받는 버전 목록을 돌려준다.
- PDF가 PUT이나 업로드로 들어오면 그 바이트를 기다리던 ItemFile을 모두 붙인다(sha256, 또는 sha256 없이 md5).
- `Collection.removed_at`을 더했다(마이그레이션 0002).

## PaperMeister Sync — `server/syncclient/pmsync/`

- CLI: `python -m pmsync login | add-folder | add-zotero | sources | sync [--dry-run] [--allow-mass-removal] | status`.
  login은 `GET /me`로 ID를 확인한 뒤에만 저장한다.
- 설정은 R02 규약대로 OS 설정 위치 `PaleoBytes/PaperMeisterSync/preferences.json`에 둔다. 캐시는 `~/PaleoBytes/PaperMeisterSync/`에 둔다.
  - 해시 캐시: SQLite, (경로, 크기, mtime) → sha256·md5. 바뀌지 않은 폴더는 다시 읽지 않는다.
  - Zotero 캐시: `zotero/<library>.json`.
- 동기화 순서는 스캔 → gzip 스냅샷 PUT → 없는 파일만 3개씩(최대 4개) 스트리밍으로 올리기다.
  실패한 업로드는 다음 동기화의 missing 목록에 다시 나오므로 그때 올라간다.
- **폴더 소스**: PDF 하나가 항목 하나다(키는 상대 경로). PDF가 있는 하위 폴더가 컬렉션이다. 숨김 파일과 폴더는 건너뛴다.
- **Zotero 소스**:
  - 컬렉션은 키로 받는다. 항목은 일반 항목이거나, 부모 없는 PDF 첨부면 그 첨부 자체다. 파일은 PDF 첨부와 Zotero의 md5다.
  - 로컬 데이터 폴더(`--zotero-dir`, `storage/<키>/`)에 파일이 있으면 sha256도 싣고 거기서 올린다.
    없으면 **서버에 없는 것만** 업로드 작업자 안에서 Web API로 받고, 올린 뒤 지운다. 받은 파일이 쌓이지 않는다.
  - 서버가 이미 가진 PDF는 md5로 붙고, 내려받지 않는다.
  - 라이브러리 버전으로 증분한다. 버전이 같으면 item 호출이 0이고, 바뀌면 `items(since)`와 `deleted(since)`다.
    `/items`는 휴지통 항목을 빼고 주므로 휴지통 키는 매번 전부 받는다. 동기화 뒤 휴지통에 간 항목은 trashed로 보내고, 복원하면 되살아난다.
    **첫 동기화 전에 이미 휴지통에 있던 항목은 서버가 모른다.** 살아 있지 않으니 상관없다.
  - `--collection`(키나 이름, 여러 번 가능)은 그 컬렉션과 그 아래만 보낸다. 계획의 완료 기준이 "컬렉션 몇 개"이기 때문이다(전체는 11k 항목, 61 GB).
    모르는 이름은 오류다. 오타가 "아무것도 안 보냄 → 전부 삭제"로 이어지면 안 된다.
  - pyzotero는 데스크톱의 `ZoteroClient`를 거쳐 실제로 쓸 때만 import한다. 서버 lock에는 없다. 테스트는 가짜 Zotero를 넣는다.
- 연결 오류(이름이 안 풀림, 시간 초과)는 traceback이 아니라 한 줄로 알린다.

## 테스트

`server/backend/tests`, 74/74 통과.
- `test_snapshot.py`(21): 서버 쪽 완료 기준을 본다. 두 번째 동기화는 missing 0이다. 옮기거나 이름을 바꿔도 Document가 그대로다. 지운 컬렉션은 사라지고 되살아난다.
  그 밖에 md5 연결·늦게 붙기, 대량 삭제 409, gzip, 틀린 스냅샷 7종, 426, 남의 소스 404를 본다.
- `test_pmsync.py`(6): CLI를 pytest-django `live_server`에 붙여 실제로 동기화한다. 두 번째 실행은 업로드 0, 해시 0이다. 옮기거나 이름을 바꿔도 다시 처리하지 않는다.
  폴더를 지우면 컬렉션이 사라진다. dry-run은 아무것도 바꾸지 않는다. 모르는 ID와 연결 실패도 본다.
- `test_pmsync_zotero.py`(7): 가짜 Zotero + live server. 받은 것은 없는 둘뿐이고, 받은 파일은 지워진다. 두 번째 실행은 Zotero item 호출도 업로드도 0이다.
  Zotero에서 지운 컬렉션은 사라진다. 영구 삭제와 휴지통·복원을 본다. bob은 alice의 PDF를 md5로 붙이고 내려받기 0이다. 컬렉션 선택과 오타 이름도 본다.
- **테스트 DB를 파일로 바꿨다.** 메모리 SQLite(shared cache)는 병렬 업로드에 곧바로 "table is locked"를 낸다. 운영의 WAL·busy timeout은 파일에만 적용된다.
  다섯 번 반복해도 흔들리지 않았다. 이미지 테스트 단계에도 클라이언트를 넣었다(이미지 자체에는 없다).

## 운영에서 확인한 것

- 0.3.0 배포. 마이그레이션 0002 적용, `/healthz` ok.
- 운영 서버에 대고 쓰기 없는 명령만 돌렸다(임시 설정): `login`(jikhanjung, 서버 0.3.0), 임시 폴더 dry-run("2개 올릴 예정"), 모르는 ID 401.
- **paleoserver 자신에서는 `paleolab` 이름이 풀리지 않는다.** 연구실 PC는 hosts로 푼다. 서버에서 시험할 때는 `http://172.16.116.98/PaperMeister`를 쓴다.

## 남은 것 (S2)

- PyQt6 창(서버 주소·ID [확인]·소스 목록·[지금 동기화]·로그).
- 실제 Zotero로 끝까지 돌리기: 사용자 Zotero 자격 증명과 데이터 폴더가 있는 기계(연구실 Windows PC)에서 `--collection`으로 몇 개만.
  운영에 실제 논문이 올라가므로 사용자 확인 뒤에 한다.
