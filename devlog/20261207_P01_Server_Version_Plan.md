# P01 — PaperMeister 서버 버전: Django + SQLite + Docker, 그리고 동기화 클라이언트 (2026-12-07)

> **12-08 결정 반영**(사용자): 운영은 **paleoserver**에서 하고, **이미지 빌드도 paleoserver에서** 한다(이 저장소를 체크아웃해서).
> 이 기계에는 Docker가 없어도 된다. 버전은 여기서 올려 push한다.
> 접근은 **연구소 내부망만**이다. 몇 명만 쓰므로 인증은 **사용자 ID만** 받는다(비밀번호·토큰 없음). 아래 본문은 이 결정에 맞춰 고쳤다.

## 왜

지금 PaperMeister는 한 사람이 한 기계에서 쓰는 앱이다. 라이브러리(살아 있는 논문 10,953편, PDF ~11k, OCR·Info·References·도판 결과)는
kopridesktop의 SQLite 하나에 있고, 다른 사람이 쓰려면 사본을 받아 가야 한다(i2m·figsplit, [P01 미러](./20261129_P01_Library_Mirror_On_NAS.md)).

원하는 것(사용자 요청):

- 서버가 **API로 PDF를 받고**, OCR → Info(서지정보) 추출 → References 추출 → 도판 분할을 서버에서 돌린다. 서지정보로 검색도 된다.
- 로그인한 사람은 누구든 **전체 논문**을 보고, **자기가 올린 것만** 볼 수도 있다.
- 사용자가 자기 **폴더 구조**(Zotero 컬렉션 또는 디렉터리 트리)를 서버에 동기화한다. 그래서 **동기화 전용 클라이언트**를 따로 두고,
  거기서 **사용자 ID**를 넣는다.
- Django + SQLite, Docker로 올린다. 저장소 안에 디렉터리를 하나 따로 만든다.

## 범위

만든다:

- `server/` 아래에 Django 서버(API, 최소 웹 화면, 파이프라인 워커)와 동기화 클라이언트를 만든다.
- 기존 라이브러리의 처리 결과를 해시로 가져오는 명령을 만든다. 11k편을 GPU로 다시 돌리지 않기 위해서다.

이번 계획에서 만들지 않는다:

- **GPU 모델을 서버 컨테이너에 넣지 않는다.** OCR(chandra), Qwen, 도판 서버(codex)는 지금처럼 ocrserver에 있고, 서버는 그 클라이언트다.
  RefServer는 OCR·임베딩·Ollama를 컨테이너 안에서 돌리다가 GPU 메모리 관리에 품을 많이 썼다. 그 프로젝트에서 가져오는 교훈은 이것 하나다.
- 사용자 Zotero에 쓰지 않는다(Info 반영, OCR JSON 사이블링 업로드). 서버는 사용자의 Zotero 키를 갖지 않는다.
- 서지 대조·수정 화면(큐레이션), 임베딩 검색, 도판 검수 시트는 만들지 않는다.
- 데스크톱 앱 기능은 바꾸지 않는다. 코어(`papermeister/`)를 서버와 나눠 쓰기 위한 분리만 한다(아래 "코어 나눠 쓰기").

## 기본 방향

1. **PDF는 내용으로 식별한다.** PDF 하나가 `Document` 하나다(sha256). 두 사람이 같은 PDF를 올려도 저장과 처리는 한 번만 한다.
   처리 결과는 모두 Document에 붙는다.
2. **사용자 것은 그 위의 얇은 층이다.** 소스(Zotero 라이브러리 / 디렉터리 / 직접 올리기) → 컬렉션 트리 → 항목 → 파일(= Document 참조).
   "내 논문"은 내 소스의 살아 있는 항목이 가리키는 Document다. 내가 직접 올렸는지, 이미 서버에 있어서 안 올렸는지는 상관없다.
3. **소스는 클라이언트만 읽는다.** Zotero 키와 로컬 경로는 클라이언트 기계를 떠나지 않는다. 서버는 클라이언트가 보낸 스냅샷
   (트리 + 항목 + 파일 해시)을 받아 차이만 반영하고, 자기에게 없는 파일만 올려 달라고 한다.
4. **서버는 오케스트레이터다.** 웹 프로세스는 접수만 한다. 처리는 워커 컨테이너가 DB의 작업 표를 보고 외부 GPU 서비스에 내고 거둔다.
   Celery와 Redis는 쓰지 않는다. SQLite 한 호스트에 서비스를 더 붙일 이유가 없다.
5. **코어는 나눠 쓰고, 스키마는 Django가 갖는다.** 데스크톱의 판정 로직(`figures.py`, `ocr_layout.py`, 참고문헌 블록 찾기, 해결 점수 등)은
   그대로 import한다. peewee에 묶인 부분은 순수 함수와 어댑터로 나눈다. 데스크톱은 peewee 어댑터를, 서버는 Django 어댑터를 쓴다.
   한 DB에 ORM 둘은 두지 않는다.
6. **운영은 공통 웹 가이드의 계약을 따른다**(`.guides/web/README.md`): 라이브 DB에 호스트에서 쓰지 않는다.
   빌드는 원래 운영 호스트 밖에서 하는 것이 원칙이지만, tier B 내부 도구는 같은 호스트에서 빌드해도 된다고 가이드가 허용한다. 그래서 paleoserver에서 빌드한다(12-08).
   라이브 DB에 호스트에서 쓰지 않고, 백업은 검증한 뒤에 받아들이며, 표준 동사 다섯 개를 둔다. 가이드는 비공개라 여기 옮기지 않고 참조만 한다.

## 디렉터리

형제 저장소가 아니라 **이 저장소 안에 `server/`**를 둔다. 코어를 패키지로 배포하지 않고 그대로 나눠 쓸 수 있고, 코어를 고치면 데스크톱 테스트와
서버 테스트가 한 CI에서 같이 돈다.

```
server/
  README.md
  backend/                    Django 프로젝트 (manage.py)
    pmserver/                 settings · urls · wsgi · version.py (서버 SemVer, 데스크톱 version.py와 별개)
    accounts/                 사용자(ID만) · 인증 클래스
    library/                  Document · Source · Collection · Item · ItemFile, 파일 저장소, 스냅샷 반영
    pipeline/                 StageRun 작업 표 · pipeline_worker 명령 · 단계 어댑터(ocr/info/refs/figs)
    search/                   FTS5 테이블·트리거(마이그레이션 RunSQL) · 질의
    api/                      DRF v1
    web/                      템플릿 화면
    importer/                 import_desktop_library 명령
    tests/
  syncclient/                 PaperMeister Sync — pmsync 패키지 (CLI + PyQt6 창)
    pmsync/
    tests/
  deploy/
    Dockerfile  docker-compose.yml  entrypoint.sh  build.sh  preflight.sh  remote-prod.sh
    host/                     deploy.sh · smoke.sh · rollback.sh · maintenance.sh · backup_db.py (이미지에 실려 간다)
    nginx/                    server 블록 예시
  requirements.txt / requirements.lock    서버 전용 (PyQt6 없음)
```

- Docker 빌드 컨텍스트는 저장소 루트다(`docker build -f server/deploy/Dockerfile .`). `.dockerignore`로 `desktop/`, `docs/`, `build/`, `dist/`,
  데스크톱 `tests/` 등을 뺀다.
- 서버 이미지에는 PyQt6가 없다. 지금 코어에서 Qt를 import하는 것은 `about.py` 하나다. 서버 CI가 "서버가 쓰는 코어 모듈은 Qt를 끌어오지 않는다"를 테스트로 지킨다.
- 동기화 클라이언트는 Django를 모르고, 코어 중 `zotero_client.py`와 `file_utils.py`만 쓴다.
- 배포 스크립트의 모양은 가이드의 기준 구현(fsis2026 `deploy/`)에서 가져온다. 새로 짜지 않는다.

## 데이터 모델

### 전역층 — 내용 (모든 사용자가 공유)

| 모델 | 주요 필드 | 비고 |
|---|---|---|
| `Document` | sha256(unique), md5, size, page_count, encrypted, first_uploader, created_at, 단계 요약(ocr/info/refs/figs 상태), 표시 서지(title, authors, year, journal, doi, display_source) | URL에서도 sha256으로 가리킨다 |
| `Passage` | document, page, text | `passage_fts`(external-content FTS5) + 트리거. 데스크톱 P13과 같은 모양 |
| `InfoExtraction` | document, title, authors_json, year, journal, volume, issue, pages, doi, abstract, doc_type, language, confidence, source, model_version, extracted_at | 비파괴로 쌓는다. 데스크톱 `PaperBiblio`와 같은 원칙 |
| `Reference` | citing_document, order_index, raw_text, 파싱 필드, resolved_document, match_method, match_score, source, model_version | 해결 대상은 서버의 Document 전체다. 사용자 경계를 넘어 연결된다 |
| `Figure` / `FigureEntry` / `FigurePanel` | 데스크톱 스키마를 document 기준으로 옮긴다 | S8. **필드 이름은 데스크톱과 같게** 둔다(아래 "코어 나눠 쓰기") |
| `StageRun` | document, stage, state, priority, attempts, key, external_id, next_check_at, error, updated_at | 작업 표(아래 "파이프라인") |

### 사용자층 — 누가 어떤 구조로 갖고 있나

| 모델 | 주요 필드 | 비고 |
|---|---|---|
| `User` | Django auth | 관리자가 ID를 등록한다. 가입은 없다. 등록되지 않은 ID는 거부한다(오타가 새 사용자를 만들지 않게). 비밀번호는 Django admin을 쓰는 관리자에게만 있다 |
| `Source` | user, kind(zotero / directory / upload), name, external_id, source_version, last_snapshot_at | upload 소스는 사용자마다 하나씩 자동으로 만든다 |
| `Collection` | source, parent, key, name | key는 Zotero 컬렉션 키 또는 상대 경로다 |
| `Item` | source, key, item_type, title, creators_json, year, date, journal, volume, issue, pages, doi, raw_json, trashed, removed_at | 사용자의 서지다. 내 Zotero에 있는 그대로다 |
| `ItemFile` | item, key, filename, md5, sha256, size, document(올라오기 전에는 null) | |
| `ItemCollection` | item, collection | Zotero 항목은 여러 컬렉션에 들어갈 수 있다 |

### 보이는 범위

- **전체**: 살아 있는 항목이 하나라도 가리키는 Document 전부다. 로그인한 사람은 누구나 본다.
- **내 것**: 내 소스의 살아 있는 항목이 가리키는 Document다. 소스와 컬렉션 트리로 좁힐 수 있다(하위 컬렉션 포함).
- **남의 컬렉션 트리**: 기본은 보이지 않는다(결정 4). 논문 자체는 전체 보기에서 보인다.
- **아무도 안 가진 Document**(모두 지운 것): 지우지 않는다. OCR과 도판은 다시 만들기 비싸다. 전체 목록에서는 숨기고 관리자 화면에만 보인다.
  같은 PDF가 다시 들어오면 그대로 살아난다.

### 표시 서지 — 전체 목록에 무엇을 보여 주나

Document 하나가 여러 사람의 항목에 걸릴 수 있고, 각자 Zotero의 서지가 다를 수 있다.

- **내 것 보기**에서는 내 항목의 서지를 보여 준다.
- **전체 보기**에서는 Document의 표시 서지를 보여 준다. 정하는 순서는 다음과 같다.
  1. 살아 있는 항목 가운데 가장 먼저 들어온 것의 서지. 단, 제목이 파일 이름인 항목은 건너뛴다.
  2. Info 추출.
  3. 파일 이름.

  빈 칸은 다음 순위에서 채운다. Info에서 DOI를 채울 때는 **본문에 찍혀 있는 DOI만** 쓴다.
  데스크톱의 가드와 같다([120](./20261203_120_Info_For_Older_Papers_And_DOI_Guard.md): 틀린 DOI 17개 중 15개를 막았다).
- 항목이나 추출이 바뀌면 `refresh_display(document)`로 다시 계산한다. 시그널이 아니라 명시적인 함수로 부른다.
- PDF가 둘 붙은 항목(본문 + 부록)은 전체 보기에서 두 줄로 나온다. 부록은 Info의 doc_type으로 표시한다. 둘을 묶는 것은 나중 일이다.

## 파일 저장

`/app/data`(호스트 `/srv/pmserver/data`)에 둔다.

```
blobs/ab/cd/<sha256>.pdf    원본 PDF. 한 번 쓰고 고치지 않는다
ocr/<sha256>.json           OCR 결과 원본(wrapper가 준 그대로). 텍스트의 진실
crops/…                     도판·그림을 잘라 만든 PNG 캐시. 지워도 된다
tmp/                        받는 중인 업로드
```

- 업로드는 `tmp/`에 스트리밍으로 받는다. sha256을 계산하고 `%PDF`로 시작하는지 확인한 뒤, 같은 파일시스템 안에서 rename한다.
  이미 있는 파일이면 받은 것을 버린다. 제자리 쓰기는 없다.
- 데스크톱과 달리 OCR JSON 이름에 Zotero 파일 이름을 쓰지 않는다. 해시만 쓴다. 도판 결과를 JSON에 되써 넣지도 않는다. 도판은 DB에만 둔다.
- PDF를 내려줄 때는 Django가 권한을 확인하고, 실제 전송은 nginx `X-Accel-Redirect`가 한다.

## API (v1)

인증은 **사용자 ID 하나**다(12-08 결정). API는 모든 요청에 `X-PM-User: <ID>` 헤더를 싣고, 웹은 ID만 받는 로그인 폼으로 세션을 연다.
`/healthz`를 빼면 모든 경로가 ID를 요구한다. 커스텀 헤더 인증은 브라우저가 다른 사이트에서 대신 보낼 수 없으므로 API에는 CSRF가 필요 없다.
비밀번호나 토큰이 필요해지면 그때 인증 클래스만 더한다. 경로는 바뀌지 않는다.

| 메서드 · 경로 | 하는 일 |
|---|---|
| `GET /api/v1/me` | 나, 내 소스, 서버 버전 |
| `POST /api/v1/blobs/lookup` | sha256·md5 목록을 받아 서버에 있는 것을 알려 준다 |
| `PUT /api/v1/blobs/{sha256}` | PDF 본문을 받는다. 서버가 해시를 다시 계산해 맞을 때만 받는다. 이미 있으면 200, 새로 받으면 201 |
| `POST /api/v1/uploads` | 일회성 올리기(multipart, 선택: 컬렉션 이름). 내 upload 소스에 항목이 생긴다 |
| `GET` · `POST /api/v1/sources` | 내 소스 목록, 등록 |
| `PUT /api/v1/sources/{id}/snapshot` | 트리 + 항목 전체를 받아 반영한다. 반영 요약과 서버에 없는 파일 목록을 돌려준다 |
| `GET /api/v1/sources/{id}/status` | 이 소스의 단계별 진행 |
| `GET /api/v1/collections?source=` | 내 컬렉션 트리 |
| `GET /api/v1/documents?scope=all\|mine&collection=&stage=&page=` | 목록 |
| `GET /api/v1/documents/{sha256}` | 표시 서지, 단계 상태, 내 항목 |
| `GET /api/v1/documents/{sha256}/pdf` · `/text` · `/info` · `/references` · `/figures` | 결과 |
| `POST /api/v1/documents/{sha256}/reprocess` | 단계를 다시 돌린다(그 문서를 가진 사용자 또는 관리자) |
| `GET /api/v1/search?q=&scope=&collection=&limit=` | 본문 + 제목·저자 검색 |
| `GET /healthz` | 버전, 역할, DB, 불변식, 워커 상태 |

## 동기화

### 프로토콜

소스 하나를 한 번 동기화하는 순서는 다음과 같다.

1. 클라이언트가 소스를 읽어 **스냅샷**을 만든다. 컬렉션 트리 전체와 항목 전체(서지, 소속 컬렉션, 파일 목록)가 들어간다.
   파일마다 클라이언트가 아는 해시를 싣는다. 디렉터리 소스는 sha256(로컬 캐시)을, Zotero 소스는 API가 주는 md5를 싣는다.
   Zotero 파일이 로컬 저장소에 있으면 sha256도 싣는다.
2. `PUT /sources/{id}/snapshot`을 보내면 서버가 **한 트랜잭션**으로 차이를 반영한다. 새 항목은 만들고, 바뀐 항목은 고치고,
   스냅샷에 없는 항목과 컬렉션에는 removed_at을 찍는다. 파일은 sha256이나 md5로 기존 Document에 붙인다.
   응답에는 **서버에 없는 파일 목록**이 들어 있다.
3. 클라이언트가 없는 파일만 `PUT /blobs/{sha256}`로 올린다. 파일이 올라오는 즉시 기다리던 ItemFile에 붙고 OCR 작업이 생긴다.

```json
{"source_version": "zotero:122667",
 "collections": [{"key": "CB8C8EC3", "parent": "…", "name": "Earth Science Informatics"}],
 "items": [{"key": "ABCD1234", "item_type": "journalArticle", "title": "…",
            "creators": [{"last": "…", "first": "…"}], "year": 2026, "journal": "…", "doi": "…",
            "collections": ["CB8C8EC3"], "trashed": false,
            "files": [{"key": "XYZ98765", "filename": "a.pdf", "md5": "…", "sha256": null, "size": 1234567}]}]}
```

- 스냅샷은 매번 **전체**를 보낸다. 증분이 아니다. 11k 항목이 gzip으로 몇 MB라 충분하고, 증분과 달리 빠뜨린 변경이 쌓이지 않는다.
  Zotero를 읽는 쪽(클라이언트)은 라이브러리 버전으로 증분해서 캐시한다.
- 파일을 옮기거나 이름을 바꿔도 해시가 같으므로 Document는 그대로다. **다시 처리하지 않는다.** 디렉터리 소스에서는 항목 하나가 지워지고
  새 항목이 생긴 것으로 보인다.
- Zotero 휴지통 항목은 `trashed`로 실어 보낸다. 서버는 지운 항목처럼 다룬다.
- 같은 소스의 스냅샷 둘이 겹치지 않도록 소스 단위로 잠근다.
- 클라이언트는 `X-PMSync-Version` 헤더를 보낸다. 서버가 받을 수 없는 옛 버전이면, 무엇을 받아야 하는지 알려 주는 오류를 돌려준다.

### 소스 종류

| 소스 | 컬렉션 | 항목 | 파일 바이트 |
|---|---|---|---|
| Zotero | 컬렉션(키) | 부모 항목(키). 부모 없는 PDF는 첨부 자체를 항목으로 본다 | ① 로컬 Zotero 데이터 폴더의 `storage/<첨부 키>/`(또는 NAS 사본). linked file은 그 경로 ② 없으면 Web API로 받는다. **서버에 없는 것만** 받는다 |
| 디렉터리 | 하위 폴더(상대 경로) | PDF 파일 하나(상대 경로) | 그 파일 |
| 업로드 | (선택) 이름 붙인 컬렉션 | 올린 파일 하나 | API로 직접 |

Zotero가 첨부마다 md5를 주는 것이 중요하다. 클라이언트는 PDF를 내려받기 전에 서버가 그 파일을 갖고 있는지 물을 수 있다.
그래서 기존 라이브러리를 가져온 뒤 사용자의 첫 Zotero 동기화는 **내려받기도 올리기도 0**이어야 한다. 이것을 가져오기의 시험으로 쓴다.

## 동기화 클라이언트 — PaperMeister Sync

```
┌ PaperMeister Sync ───────────────────────────────────────┐
│ 서버    [ https://pmserver.…           ]                 │
│ 사용자 ID [ jikhan ]                         [확인]        │
│                                                          │
│ 소스                                    마지막 동기화     │
│  ● Zotero (내 라이브러리)                  12-07 15:02    │
│  ● 폴더 D:\papers\trilobites → "삼엽충"     12-06 09:41    │
│  [Zotero 추가] [폴더 추가] [빼기]                          │
│                                                          │
│ [지금 동기화]   올림 3 / 남음 0 · 서버 OCR 12/15 · Info 9/15 │
│ ─ 로그 ──────────────────────────────────────────────── │
└──────────────────────────────────────────────────────────┘
```

- 서버 주소와 **사용자 ID**를 넣는다. [확인]은 서버에 그 ID가 등록돼 있는지만 본다(`GET /api/v1/me`). ID를 바꾸면 그 사용자로 동기화한다.
- 소스를 추가한다.
  - Zotero: 라이브러리 ID, API 키, 로컬 Zotero 데이터 폴더(선택).
  - 폴더: 경로와 서버에 보일 이름.
- CLI도 같은 일을 한다: `python -m pmsync login|sync|status`, `sync --source NAME --dry-run`. 작업 스케줄러로 주기 실행할 때 쓴다.
- 설정은 R02 규약의 OS 설정 위치 `PaleoBytes/PaperMeisterSync/preferences.json`에 둔다(서버 주소, 사용자 ID, 소스).
  Zotero 키는 평문으로 둔다. 데스크톱과 같은 결정이다([R02](./20260728_R02_Config_File_Location_Convention.md)).
  해시 캐시(경로, 크기, mtime → sha256)와 Zotero 캐시는 `~/PaleoBytes/PaperMeisterSync/`에 둔다. 앱 이름이 다르므로 데스크톱 데이터와 섞이지 않는다.
- 올리기는 2~4개를 병렬로 한다. 실패한 것은 다음 동기화에서 다시 올린다. 서버가 없는 목록을 다시 주기 때문이다.
  수백 MB짜리 합본도 스트리밍으로 올린다.
- 한 기계에서 여러 사용자 프로필을 쓰는 것과 설치 프로그램(데스크톱 가이드의 인스톨러 신원 규약), 트레이 주기 동기화는 MVP 뒤에 한다.

## 파이프라인

### 워커

- 같은 이미지로 두 번째 컨테이너 `worker`를 띄운다: `manage.py pipeline_worker`. 인스턴스는 하나만 돈다.
  데이터 폴더의 OS 파일 잠금으로 지킨다. 데스크톱 `figure_queue.lock`과 같은 방식이다.
- 웹은 처리하지 않는다. 업로드나 재처리 요청이 오면 `StageRun`을 만들기만 한다.
- 워커 루프는 세 단계다.
  1. 이미 낸 작업 가운데 확인할 때가 된 것을 거둔다.
  2. 서비스별 상한 안에서 대기 작업을 낸다.
  3. 잠깐 쉰다.

  내기와 거두기를 나눴으므로, 워커가 재시작돼도 `external_id`로 이어 간다. 도판 레인의 키·커서 방식과 같다.
- 멈춤은 `data/pipeline.stop` 파일이나 관리자 화면 스위치로 한다. 데스크톱 `figure_queue.stop`과 같은 의미다.
- 서비스가 내려가 있으면 시도로 세지 않고 기다린다. Qwen은 GPU 1 학습 때문에 내려가는 일이 있다. 시도로 세는 것은 답이 틀렸을 때뿐이다.
  3회 틀리면 gave_up으로 둔다. 데스크톱 `references_attempts`와 같은 이유다. 이렇게 하지 않으면 파싱할 수 없는 문서가 줄 앞을 영원히 차지한다.
- 우선순위는 다음 순서다: 사람이 지금 올린 것 > 동기화로 들어온 것 > 가져오기·재처리.
- 워커는 heartbeat를 DB에 쓰고, `/healthz`가 그 나이를 본다.

### 단계

| 단계 | 앞 단계 | 외부 서비스 | 쓰는 코어 |
|---|---|---|---|
| `ocr` | 업로드 | ocrserver wrapper `/ocr`(PDF를 올리고 job을 거둔다). RunPod serverless는 대체 경로 | `ocr.wrapper_submit/poll/collect`, `text_extract`의 쪽 커버리지 검사(절반 미만이면 거부)·`split_into_passages` |
| `info` | ocr | Qwen(ocrserver, OpenAI 호환) | `biblio.extract_first_pages`, `extract_biblio_llm`(qwen) |
| `refs` | ocr | Qwen | `biblio.extract_references_block` · `split_reference_entries` · `extract_references_llm`, `references.resolve_one` |
| `figs:assemble` | ocr | 없음(규칙) | `figures.py` |
| `figs:detect` · `link` · `panels` | assemble | 도판 서버 `/pdfs`, `/figures/workspace`, `/figures/{kind}` | `figure_detect` · `figure_link` · `figure_panels`(분리 필요) |

- 데스크톱 Info가 쓰는 `claude -p`(Haiku·Sonnet)는 서버에서 쓰지 않는다. 개인 Max 플랜 로그인이고 컨테이너에 맞지 않는다.
  서버 Info는 Qwen으로 한다. 표지나 한중일 문서용 비전 패스는 나중에 따로 백엔드를 붙인다.
- 서버는 ocrserver에 **새 client_id**(`pmserver-…`)로 붙는다. wrapper와 도판 서버의 캐시·목록에서 데스크톱과 구분된다.
- wrapper에 PDF를 한 번 올리면 OCR과 도판이 같이 쓴다(`/pdfs/{hash}`).
- 도판 서버는 워커가 하나이고 항목 사이에 최소 간격이 있어서 **시간당 ~10항목**을 처리한다. 이 용량을 데스크톱 5분 틱과 나눠 쓴다.
  그래서 서버는 서버 몫의 큐 깊이 상한을 따로 두고, 기본은 낮은 우선순위로 둔다(결정 7).

## 코어 나눠 쓰기

원칙: 판정 로직은 한 곳에만 둔다. 서버를 위해 복사하지 않는다. 사본은 원본과 어긋나고, 어긋났다고 알려 주지도 않는다(devlog 087의 `.guides` 사본 일).

| 모듈 | 서버에서 | 할 일 |
|---|---|---|
| `ocr_layout.py`, `figures.py`, `pdfdoc.py` | 그대로 쓴다 | 없음. `pdfdoc.LOCK`도 그대로 지킨다 |
| `figure_client.py` | 그대로 쓴다 | `from_preferences()` 대신 생성자에 주소와 client_id를 넘긴다 |
| `ocr.py` | wrapper 경로 | 설정을 preferences 대신 인자로 받는 `configure(...)`를 더한다 |
| `biblio.py` | 프롬프트, 파싱, Qwen 호출, 참고문헌 블록 찾기·나누기 | `file_hash`로 데스크톱 `ocr_json/`을 읽는 함수에서 **쪽 목록을 받는 함수**를 한 겹 벗겨 낸다. 데스크톱은 기존 이름 그대로 그 함수를 부른다 |
| `references.py` | 점수 함수(`normalize_doi`, `title_tokens`, `_score_title`, `resolve_one`) | 인덱스 빌드는 Django 쪽에서 새로 만든다 |
| `search.py` | `query_terms`, 제목 재랭킹(`_title_tier`) | `_title_tier`는 `search()` 안의 중첩 함수라 모듈 수준으로 꺼낸다. SQL은 Django 쪽에서 다시 쓴다 |
| `text_extract.py` | 쪽 커버리지 판정, `split_into_passages`, `_pages_from_raw` | `PaperFile` 의존을 걷어 낸다 |
| `zotero_writeback._doi_is_printed` | 본문 DOI 가드 | `Passage` 질의 대신 텍스트를 받는 순수 함수로 나눈다 |
| `figure_link` · `figure_panels` · `figure_detect` · `figure_store` | 요청 만들기, 응답 검증, 판정 | **가장 큰 일**(S8). 질의·저장하는 함수만 어댑터로 나눈다. Django `Figure` 모델의 필드 이름을 데스크톱과 같게 두면, 행을 읽기만 하는 함수(`_figure_item`, `reading_set`, `validate_link_result` …)는 그대로 돈다. 타입은 Protocol로 맞춘다 |
| `zotero_client.py`, `file_utils.py` | 동기화 클라이언트에서 쓴다 | `TMP_DIR` 같은 데스크톱 경로를 주입받게 한다 |
| `ingestion.py`, `zotero_writeback.py`(가드 제외), `biblio_reflect.py`, `ui/` | 쓰지 않는다 | — |

- 코어 분리는 서버 커밋과 따로 낸다. 조건은 데스크톱 테스트가 전부 그대로 통과하는 것이다. 동작은 바뀌지 않는다.
- 분리는 그 단계가 필요해질 때 그 단계 것만 한다. 도판 분리를 OCR보다 먼저 하지 않는다.
- 서버 컨테이너는 `PAPERMEISTER_DATA_DIR=/app/data/core`로 띄운다. `biblio.py`가 import할 때 붙이는 로그 핸들러처럼 데스크톱 경로를 보는 부분이
  컨테이너 안을 가리키게 하기 위해서다. 그다음에 그런 import 부작용을 진입점으로 옮긴다.

## 검색

- 데스크톱 P13과 같은 모양으로 만든다. `passage_fts`(external-content, text만)와 문서 단위 `document_fts(title, authors)`를 두고,
  트리거로 동기화한다. Django ORM은 FTS5를 모르므로 마이그레이션의 `RunSQL`로 만든다. FTS 테이블에 직접 쓰지 않는다.
- 질의는 raw SQL로 한다. `bm25`, `snippet`, distinct 문서 단위 `limit`, 제목 3단 재랭킹은 데스크톱 `search.py`와 같다.
- `document_fts`에는 표시 서지를 넣는다. 그래서 서지정보(제목·저자)로 찾는 검색과 본문 검색이 한 번에 된다.
- `scope=mine`이면 내 살아 있는 항목의 Document로 거른다. 컬렉션으로 좁힐 때는 하위 컬렉션까지 포함한다.

## 웹 화면 (최소)

- Django 템플릿으로 서버에서 렌더링한다. JS는 최소로 쓴다. 화면 용어는 데스크톱을 따른다(Info).
- 화면 목록:
  - 로그인
  - 목록: 전체 ↔ 내 것. 내 것은 소스·컬렉션 트리로 좁힌다
  - 검색: 스니펫을 보여 준다
  - 상세 탭
    - Metadata: 표시 서지, 내 항목의 서지, Info 추출, 단계 상태
    - PDF: 브라우저 뷰어
    - Text: `ocr_layout`이 만든 HTML. 그림은 PDF에서 잘라 캐시한다
    - References
    - Figures(S8 뒤)
  - 올리기
  - 처리 현황(관리자): 단계별 대기·실패, 워커 상태, 멈춤 스위치
- legacy 마크다운 OCR(~28%)은 서버에서 HTML로 바꾼다. 데스크톱 sanitizer가 막던 들여쓰기 누적은 Qt 렌더러의 문제였다.
  브라우저용 마크다운 렌더러에서는 다르게 나타날 수 있으므로 실제 문서로 확인한다.

## 기존 라이브러리 가져오기

`manage.py import_desktop_library --mirror <사본> [--execute]` — 운영 컨테이너 안에서 돌리고, 사본은 읽기 전용으로 마운트한다.

- 원천은 [P01 라이브러리 사본](./20261129_P01_Library_Mirror_On_NAS.md)(`/nfs/temp-share/PaperMeister/library`)이다.
  사본의 DB는 직접 열지 않는다. 로컬로 복사한 뒤 `mode=ro&immutable=1`로 연다.
- **전역층만 가져온다.**
  - Document: `pdf_cache`의 파일을 해시 확인 뒤 `blobs/`로 복사한다.
  - OCR JSON → Passage, PaperBiblio → InfoExtraction, Reference, Figure·Entry·Panel.
  - 가져온 단계의 StageRun은 done으로 둔다.
- **사용자층**(내 Zotero 트리와 항목)은 가져오지 않는다. 사용자층은 동기화 클라이언트가 만든다. 가져오기 뒤 첫 동기화에서
  md5가 전부 맞아 올릴 것이 0이어야 한다(위 "소스 종류").
- `PaperFile.hash`와 실제 파일의 sha256이 다르면(`rehash_file.py`가 생긴 이유), 파일은 가져오되 파생 결과는 가져오지 않고 다시 돌린다.
- 멱등이고 재개할 수 있다. 이미 있는 것은 건너뛴다. 데스크톱이 결과를 더 만든 뒤 다시 돌려 빠진 것만 채울 수 있다.
  **원본은 계속 데스크톱이다.**
- 단계가 생길 때마다 그 단계 가져오기도 같이 만든다(OCR은 S3, Info는 S6, References는 S7, 도판은 S8).
- 크기: PDF 61 GB, OCR JSON 2.1 GB, 서버 DB 몇 GB.

## 배포·운영

**역할 분담(12-08 결정)**: 운영도 이미지 빌드도 paleoserver에서 한다. paleoserver가 이 저장소를 체크아웃해 `server/deploy/build.sh`로 이미지를 만든다.
개발 기계(이 저장소)는 코드와 버전(`server/deploy/bump_version.sh`)을 push한다.
paleoserver 쪽(compose, 리버스 프록시, 백업, `/srv` 배치)은 거기서 한다. 이 저장소는 그쪽이 쓸 수 있게
이미지가 기대하는 것(환경 변수, 마운트, 포트, 역할, `/healthz`)을 `server/README.md`에 적고 compose 예시를 둔다.

아래는 가이드(`.guides/web/`) 계약에 맞춰 이미지가 갖출 것과, paleoserver에 권하는 운영 방식이다.

- **이미지**: `honestjung/papermeister-server:X.Y.Z` + `:latest`(형제 프로젝트와 같은 이름 관례). paleoserver에서 만들고 그대로 쓴다. Docker Hub push는 `--push`로 고른다.
  정적 파일은 빌드 때 모으고 WhiteNoise로 낸다. 그래서 프록시는 그냥 넘기기만 하면 된다.
  컨테이너는 root로 시작해 `/app/hostdb` 주인 uid로 내려간다(형제 프로젝트의 gosu 방식). 마운트 주인과 프로세스 uid가 저절로 맞는다.

- **tier B다**(연구소 내부망만, 몇 명이 쓰는 내부 도구). 사용자층은 클라이언트가 다시 만들 수 있지만, OCR과 도판 결과를 다시 만들려면 GPU로 몇 주가 걸린다.
  tier는 잃었을 때의 비용으로 정한다.
- **compose**
  - 서비스는 둘이다: `web`(gunicorn)과 `worker`(같은 이미지).
  - 포트는 기본으로 127.0.0.1에만 열고 앞에 리버스 프록시를 두는 것을 권한다(점검 플래그 503, 업로드 경로에만 큰 `client_max_body_size`).
    프록시 없이 내부망에 바로 열지는 paleoserver에서 정한다. PDF 전송을 `X-Accel-Redirect`로 넘기는 것은 nginx가 있을 때만 켜고, 없으면 Django가 직접 보낸다.
- **마운트**: `/srv/pmserver/db` → `/app/hostdb`(디렉터리 마운트, WAL), `/srv/pmserver/data` → `/app/data`.
  env 파일은 가이드대로 셋으로 나눈다. 비밀(RunPod 키 등)은 이미지에 넣지 않는다.
- **entrypoint**: `migrate`는 web만 한다. worker는 마이그레이션이 다 적용될 때까지(`migrate --check`) 기다렸다가 시작한다. 둘이 동시에 migrate하지 않게 하기 위해서다.
- **SQLite 설정**
  - WAL과 `busy_timeout`을 쓴다.
  - Django `transaction_mode="IMMEDIATE"`를 쓴다(5.1부터 있다). 읽던 트랜잭션이 쓰기로 올라갈 때 BUSY가 나는 것을 막는다.
  - 트랜잭션은 짧게 유지한다. 가져오기 배치는 1,000행 단위로 커밋한다.
  - 가이드의 "테이블마다 논리적 주인 하나"를 따른다. 사용자층은 web이 쓰고, 파생층은 worker가 쓴다. StageRun은 web이 만들고 worker가 고친다.
- **`/healthz`**: version, role, DB 연결, 불변식(Document 수 > 0), 워커 heartbeat 나이를 본다. heartbeat가 오래됐으면 degraded다.
- **백업**
  - 세 가지를 둔다: 매시 online backup(무결성 검사, 실패하면 정리하지 않음), 배포 전 스냅샷, 외부에서 끌어가는 일일 사본.
  - 호스트를 떠나는 사본에서는 `django_session`을 지운다.
  - `blobs/`와 `ocr/`는 한 번 쓰고 고치지 않으므로 하드링크 스냅샷이 거의 공짜다.
- **동사**: preflight / deploy / seed(없음, 선언만 한다) / smoke / rollback.
- **빌드**(paleoserver, `server/deploy/build.sh`): 깨끗한 체크아웃에서 test(Docker 빌드 단계) → build → image smoke 순서로 한다. 호스트에는 git과 docker만 있으면 된다.
  image smoke는 만든 이미지를 버리는 DB로 띄워 web `/healthz`가 ok이고 버전이 맞는지, worker 한 바퀴가 도는지, 코어가 Qt 없이 import되는지, 마운트 가드가 도는지 본다.
  운영 배치(`/srv/pmserver`)는 건드리지 않는다. 같은 버전을 다른 커밋으로 다시 빌드하려 하면 거부한다.
- 빌드 컨테이너 안의 pip가 기관 TLS 가로채기에 걸리면 호스트의 CA 묶음을 BuildKit secret으로 넘긴다(데스크톱 [093](./20260828_093_TLS_Interception_OS_Trust_Store.md)과 같은 원인).
  12-08에 kopridesktop WSL에서 확인한 바로는 PyPI가 가로채이지 않았다. 그래도 넘길 길은 열어 둔다.
- 무인 실패 알림 채널은 paleoserver 쪽에서 정한다.

## 보안·저작권

- **ID만 받는 인증은 신뢰 경계를 연구소 내부망에 둔다는 뜻이다.** 내부망에서 등록된 ID를 아는 사람은 그 사람으로 행동할 수 있다.
  몇 명만 쓰는 내부 서버라 이것을 받아들인다(12-08 결정). 그래서 서버를 내부망 밖으로 내보내지 않는다.
- 잘못된 ID나 망가진 스냅샷이 남의 트리를 지우지 않도록, 스냅샷이 한 소스의 항목을 절반 넘게 지우려 하면 거부한다.
  정말 지울 때는 `allow_mass_removal`을 붙여 다시 보낸다(아래 S2). 지운 것도 removed_at만 찍으므로 되돌릴 수 있다.
- 관리자(Django admin)는 비밀번호로 들어간다. 문서를 지우거나 사용자를 만드는 일은 거기서만 한다.
- PDF는 대부분 저작권이 있는 논문이다. 연구실 안에서 나눠 보는 것과 공개 서버에 올리는 것은 다르다. 외부에 공개한다면 PDF 내려받기를 소유자로 제한하거나
  OA만 공개한다. 라이선스 데이터는 figsplit이 관리한다([R04](./20261021_R04_Paper_License_Survey.md)).
- 업로드 검사
  - `%PDF`로 시작하는지 확인하고, 크기 상한을 둔다.
  - 암호화된 PDF는 받되 OCR은 failed(encrypted)로 둔다.
- PDFium은 문서가 달라도 스레드 안전하지 않다. gunicorn을 스레드 워커로 띄우면 그림 잘라내기가 `pdfdoc.LOCK`을 거쳐야 한다. `pdfdoc`을 쓰면 저절로 그렇게 된다.
- nginx `limit_req`를 업로드, 검색, 잘라내기 경로에 건다.

## 단계

각 단계에 "끝났다고 보는 기준"을 둔다.

### S0 — 골격
- `server/` 배치, Django 5.2 LTS + DRF, 환경 변수 설정, `/healthz`, 서버 version.py.
- Dockerfile(slim, 다단계, test 단계 포함), compose(web + worker — worker는 아직 빈 루프), entrypoint, `.dockerignore`, `build.sh`(test → build → image smoke).
- CI: 서버 테스트 잡(Linux)을 더한다. 코어 import가 Qt를 끌어오지 않는지 테스트하고, ruff·mypy 범위에 `server/`를 넣는다.
- 끝: 로컬 `docker compose up`에서 `/healthz`가 ok를 준다.

### S1 — 문서·업로드·인증
- 모델: Document, Source, Collection, Item, ItemFile, ItemCollection. Django admin을 붙인다.
- ID 인증: API는 `X-PM-User` 헤더, 웹은 ID만 받는 로그인 폼. 등록되지 않은 ID는 401.
- `blobs/` 저장(스트리밍, 해시 확인, rename), lookup / PUT blob / uploads, documents 목록(all / mine).
- 사용자 ID는 admin이나 `manage.py adduser <ID>`로 등록한다.
- 끝: 두 사용자가 같은 PDF를 올리면 Document는 1개, 소유는 2개다. 각자의 mine에 보이고 all에는 한 줄로 보인다. 해시가 틀린 PUT은 거부된다.

### S2 — 동기화
- snapshot API: 한 트랜잭션, 소스 잠금, 반영 요약, 없는 파일 목록. 항목을 절반 넘게 지우는 스냅샷은 `allow_mass_removal` 없이 거부.
- 클라이언트는 CLI부터 만든다. 디렉터리 소스 → Zotero 소스(로컬 저장소, Web API 내려받기) 순서이고, 해시 캐시를 둔다.
  그다음 PyQt6 창(사용자 ID 입력)을 만든다.
- 끝:
  - 폴더 트리 하나와 Zotero 컬렉션 몇 개를 동기화한다.
  - 두 번째 실행은 올리기 0이다.
  - 파일을 옮기거나 이름을 바꿔도 다시 처리하지 않는다.
  - Zotero에서 컬렉션을 지우면 서버에서도 사라진다.

### S3 — 파이프라인·OCR·검색
- StageRun, `pipeline_worker`, 서비스별 상한, 멈춤, heartbeat.
- OCR 단계(wrapper): 쪽 커버리지 검사, Passage 저장, FTS5(마이그레이션 RunSQL + 트리거). 검색 API(scope, 컬렉션, 스니펫).
- 코어 분리: `ocr.py` 설정 주입, `text_extract`의 순수 부분.
- 가져오기 1: Document + OCR JSON + Passage.
- 끝:
  - 새 PDF를 올리면 몇 분 뒤 검색에 걸린다.
  - 워커를 중간에 죽였다 살려도 같은 job을 이어서 거둔다.
  - 가져온 문서는 OCR을 다시 내지 않는다.
  - 사본 전체를 가져온 뒤, 표본 질의 몇 개에서 데스크톱과 같은 논문들이 나온다.

### S4 — 최소 웹 화면
- 로그인, 목록(all / mine, 트리), 검색, 상세(Metadata · PDF · Text), 올리기, 처리 현황.
- 끝: 브라우저만으로 올리고 → 처리를 확인하고 → 검색하고 → 본문을 읽을 수 있다.

### S5 — paleoserver에 올리기
- 이 저장소: MVP 버전을 올려 push하고, `server/README.md`의 운영 계약(환경 변수, 마운트, 역할, 가져오기 명령)을 최신으로 맞춘다.
- paleoserver(사용자): pull → `build.sh`, compose, 프록시, 백업. 첫 가져오기는 운영 컨테이너 안에서 한다.
- 끝: paleoserver에서 `/healthz`가 ok이고 버전이 맞으며, 내부망의 다른 PC에서 동기화 클라이언트로 한 소스를 동기화할 수 있다.

**── 여기까지가 MVP다: 업로드, 동기화, OCR, 본문·서지 검색, 전체 / 내 것 보기 ──**

### S6 — Info
- Qwen 백엔드, InfoExtraction, 표시 서지 계산, 본문 DOI 가드(순수 함수로).
- 코어 분리: `biblio`가 file_hash 대신 쪽 목록을 받게 한다.
- 가져오기 2: PaperBiblio.
- 끝: 제목이 파일 이름이던 문서가 추출한 제목으로 보인다. 본문에 없는 DOI는 표시 서지에 들어가지 않는다.

### S7 — References
- 블록 찾기·나누기·LLM 파싱, 서버의 Document 전체를 대상으로 한 해결 인덱스, 상세의 References 탭(인용한 것 / 인용된 것).
- 가져오기 3: Reference. 해결은 서버에서 다시 한다. 대상 문서 집합이 다르기 때문이다.
- 끝: 새 논문의 참고문헌이 서버에 있는 다른 사람의 논문으로 연결된다.

### S8 — 도판
- assemble(규칙, 외부 서비스 없음) → link → panels → detect 순서로 붙인다. 도판 서버 상한과 우선순위를 둔다.
- 코어 분리가 가장 큰 일이다(위 표).
- 가져오기 4: Figure · Entry · Panel. Figures 탭(도판 전체, 패널 상자, 항목)을 만든다.
- 끝: 새 논문 하나가 서버에서 assemble → 캡션 → 패널까지 끝난다. 같은 PDF의 결과를 데스크톱과 나란히 놓고 보면 같다.

### 그 뒤 (이번 계획 밖)
- 클라이언트가 서버 추출 결과를 받아 사용자 확인 뒤 Zotero에 반영하기.
- 서지 대조·수정 화면.
- CitedWork 정규화와 인용 그래프.
- 임베딩 검색(Phase 2).
- 비전 Info.
- 클라이언트 설치 프로그램.
- 데스크톱 앱이 서버를 원격 라이브러리로 읽기.

## 결정

### 정해진 것 (12-08, 사용자)

| # | 무엇 | 결정 |
|---|---|---|
| 1 | 운영 호스트 | **paleoserver**. 이미지 빌드도 거기서 한다(같은 날 정정 — 처음엔 "여기서 build·push"였다) |
| 2 | 접근 범위 | **연구소 내부망만**(tier B) |
| 3 | 인증 | **사용자 ID만**. 몇 명만 제한적으로 쓴다 |

paleoserver로 정해지면서 확인할 것이 생겼다(S3·S5 전에).

- paleoserver에서 ocrserver의 wrapper·Qwen·도판 서버 포트에 닿는가. 서버는 이 셋의 클라이언트다.
- paleoserver에서 NAS 라이브러리 사본(`public/PaperMeister/library`)이 보이는가. 가져오기의 원천이다.
- 디스크: PDF 61 GB + OCR JSON 2 GB + DB + 스냅샷이 들어갈 자리.

### 추천값으로 시작하는 것

각 결정이 실제로 필요해지는 단계를 적었다. 그때 다시 본다.

| # | 무엇 | 추천 | 필요한 때 |
|---|---|---|---|
| 4 | 남의 컬렉션 트리 | 보이지 않는다. 논문 자체는 전부 보인다 | S4 |
| 5 | 아무도 안 가진 문서 | 남기고 숨긴다 | S2 |
| 6 | 기존 라이브러리 가져오기 | 한다 | S3 |
| 7 | 서버 업로드의 도판 처리 | 자동으로 하되 낮은 우선순위로, 서버 몫 상한을 둔다 | S8 |
| 8 | 위치 | 이 저장소의 `server/` | 지금(이 계획대로) |
| 9 | Info LLM | Qwen. 비전 패스와 다른 백엔드는 나중에 | S6 |

## 위험

- **SQLite 쓰기 경합**(web, worker, 대량 동기화가 같이 쓴다): WAL, IMMEDIATE, 짧은 트랜잭션, 테이블별 주인으로 막는다.
  11k 항목 스냅샷 반영은 몇 초 걸린다. 그 동안은 다른 쓰기가 busy_timeout 안에서 기다린다.
- **코어 분리가 데스크톱을 깨뜨릴 수 있다**: 분리 커밋은 따로 내고, 데스크톱 테스트 통과를 조건으로 둔다. 도판 분리는 마지막에 한다.
- **ocrserver 용량을 데스크톱과 나눠 쓴다**: 서비스별 상한과 서버 몫을 둔다. Qwen은 학습 때문에 내려가는 시간이 있다.
- **두 라이브러리가 어긋날 수 있다**: Zotero 쓰기와 큐레이션은 데스크톱이 하므로 원본은 계속 데스크톱이다. 서버는 가져오기를 다시 돌려 따라잡는다.
  서버에서 고친 것이 데스크톱으로 돌아가는 길은 이번 계획에 없다.
- **큰 업로드**(수백 MB 합본): 스트리밍으로 받고, nginx 상한과 타임아웃을 맞춘다.
- **저장 공간**: PDF 61 GB에 스냅샷이 더해진다. paleoserver 디스크로 확인한다.
- **ID만 받는 인증**: 내부망 안에서는 누구나 등록된 ID로 행동할 수 있다. 내부망 밖으로 내보내지 않는 것과 대량 삭제 거부로 막는다.

## 할 일 (지금)

1. S0(골격)을 만든다 — 12-08 시작.
2. paleoserver 확인 세 가지(위 "정해진 것" 아래)를 S3 전에 본다.
