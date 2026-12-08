# 125 — 서버 S1: 문서·업로드·ID 인증 (2026-12-08)

[P01 서버 계획](./20261207_P01_Server_Version_Plan.md)의 S1이다. 완료 기준은 다음과 같다.
두 사용자가 같은 PDF를 올리면 Document는 1개, 소유는 2개다. 각자의 mine에 보이고 all에는 한 줄로 보인다. 해시가 틀린 PUT은 거부된다.
테스트(`tests/test_uploads.py`)와, 실제 gunicorn 컨테이너에 curl로 올려 본 것 모두 이 기준대로 나왔다.

## 만든 것 — `server/backend/library/`

- **모델**(`models.py`):
  - 전역층은 `Document`다. sha256 unique, md5, 크기, 쪽수, 암호화 여부, 처음 올린 사람, 단계 요약 4개(ocr/info/refs/figs, 지금은 모두 pending), 표시 서지를 둔다.
  - 사용자층은 `Source`(upload 소스는 사용자당 하나, 조건부 unique) · `Collection` · `Item` · `ItemFile`(→ Document, 올라오기 전엔 null) · `ItemCollection`이다.
  - 계획의 필드 그대로다. `Item.objects.live()`가 휴지통에 들거나 지워진 항목을 거른다.
- **ID 인증**(`auth.py`, `web.py`):
  - DRF 인증 클래스가 `X-PM-User`를 받는다. 헤더가 없으면 세션에 넘기고, 모르거나 비활성인 ID는 401이다.
    `authenticate_header`를 둬서 DRF가 403이 아니라 401을 준다.
  - 웹은 `/sign-in` ID 폼(모르는 ID 401, 외부 `next`로는 보내지 않는다)과 `/sign-out`(POST)이다. 첫 화면에 들어온 사용자와 Sign in/out이 보인다.
- **blob 저장**(`blobs.py`): `data/tmp/`에 1 MiB씩 받으면서 sha256·md5를 계산한다.
  - 거부: 크기 상한(`PMSERVER_MAX_UPLOAD_MB`, 기본 500, nginx와 같다), 빈 본문, 앞 1 KiB 안에 `%PDF-`가 없는 것, PUT의 해시 불일치.
  - 통과하면 fsync 뒤 `blobs/ab/cd/<sha256>.pdf`로 `os.replace`한다. 이미 있으면 받은 것을 버린다. 임시 파일은 어떤 길로 끝나든 지운다.
- **문서**(`documents.py`): 처음 보는 해시면 `papermeister.pdfdoc`(코어)로 쪽수·암호화를 읽어 Document를 만든다.
  PDFium이 못 여는 PDF도 받는다(쪽수 null). OCR 단계가 보고할 일이다.
  업로드는 내 upload 소스에 **문서 해시를 키로 한 항목**을 만든다. 그래서 같은 PDF를 두 번 올려도 항목 하나다(파일 이름은 최신으로 바뀐다).
- **표시 서지**(`display.py::refresh_display`): 가장 먼저 들어온 살아 있는 항목의 서지(제목이 파일 이름인 항목은 건너뜀) → (S6 Info 자리) → 파일 이름 순이다. 빈 칸은 다음 순위에서 채운다.
- **보이는 범위**(`queries.py`): all은 살아 있는 항목이 하나라도 가리키는 문서다. mine은 그중 내 소스 것이다. 아무도 안 가진 문서는 남기되 목록에서 빠지고, 상세는 관리자만 본다. 같은 PDF가 다시 오면 살아난다.
- **API v1**(`api.py`): `me`, `blobs/lookup`, `PUT blobs/{sha256}`, `uploads`, `documents`(all/mine, 100개씩), `documents/{sha256}`. 표는 `server/README.md`에 있다.
- **사용자 등록**: `manage.py adduser <ID> [--name] [--admin]`. 비밀번호는 만들지 않는다. admin만 `changepassword`로 따로 정한다. 등록할 때 upload 소스도 만든다.
  Django admin에 모델을 모두 붙였다.

## 고른 것

- **PUT blob은 소유를 만들지 않는다.** 소유는 "누가 어떤 항목으로 갖고 있나"인데, PUT에는 그 정보가 없다. S2 스냅샷이 항목을 만들고 `ItemFile.document`를 잇는다. PUT은 바이트만 맡는다.
- **이미 있는 해시로 PUT하면 본문을 1 MiB씩 읽어 버린다.** 처음에는 `read()` 한 번이라 500 MB 합본이면 그만큼 메모리에 올랐다. 클라이언트가 lookup부터 하면 애초에 안 보낸다.
- **multipart 업로드는 Django가 먼저 `data/tmp/`에 쓴다**(`FILE_UPLOAD_TEMP_DIR`). 그다음 `store()`가 다시 읽어 해시를 계산하므로 디스크에 두 번 쓴다. 일회성 올리기라 받아들였다. 대량은 PUT 경로다.
- RUF012(가변 클래스 속성)를 Django·DRF 선언형 파일(`models`·`admin`·`api`)에서만 껐다. `Meta.constraints`, `list_display`, `parser_classes`는 프레임워크가 읽기만 한다.
- `manage.py`가 체크아웃에서 저장소 루트를 `sys.path`에 넣는다(이미지에서는 PYTHONPATH). URLconf가 이제 코어(`pdfdoc`)를 끌어오기 때문이다.
  같은 이유로 서브경로 테스트의 하위 프로세스에도 import 경로를 넘긴다.

## 확인

- `server/backend`에서 `pytest` 39/39 통과. 서버 venv는 `~/venv/pmserver`(README "개발")다. ruff는 저장소 전체가 깨끗하다.
- 이미지 빌드 단계 테스트 39/39, `makemigrations --check` 변경 없음.
- 임시 컨테이너(gunicorn, `/PaperMeister` 서브경로)에서 확인한 것:
  - adduser 2명 → alice 업로드 201, bob 같은 파일 업로드 200.
  - mine은 각자 1개(각자 파일 이름), all은 1개다.
  - 틀린 해시 PUT 400, 모르는 ID 401. `data/tmp` 비어 있음, blob 1개.

## 다음 (S2)

snapshot API(한 트랜잭션, 소스 잠금, 반영 요약, 없는 파일 목록, 절반 넘게 지우는 스냅샷은 `allow_mass_removal` 없이 거부)와 CLI 클라이언트(디렉터리 → Zotero, 해시 캐시).
