# PaperMeister Server

PaperMeister의 서버 버전이다. Django + SQLite 서버(API, 최소 웹 화면, 파이프라인 워커)와 동기화 클라이언트(PaperMeister Sync)로 이루어진다.

- 계획: [`devlog/20261207_P01_Server_Version_Plan.md`](../devlog/20261207_P01_Server_Version_Plan.md). S1~S8(업로드·동기화·OCR·검색·웹 화면·백업·Info·References·도판)까지 운영 중이다(paleoserver `/PaperMeister/`).
- 코어 로직은 저장소 루트의 `papermeister/`를 데스크톱과 나눠 쓴다. 복사하지 않는다.
- 역할 분담(12-08 결정): **운영도 이미지 빌드도 paleoserver에서** 한다. 개발 기계는 코드와 버전을 push한다.
- 운영 규약: `.guides/web/README.md`(비공개 공통 가이드, 심볼릭 링크로 참조만 한다).

```
server/
  backend/        Django 프로젝트 (manage.py, pmserver/, pipeline/, tests/)
  deploy/         Dockerfile · entrypoint.sh · build.sh · bump_version.sh · docker-compose.yml(paleoserver용 예시) · env.django.example
  requirements.txt / requirements.lock            이미지가 설치하는 것 (PyQt6·peewee 없음)
  requirements-dev.txt / requirements-dev.lock    + pytest
```

## 개발

```bash
# 개발 venv는 저장소 하나에 하나: ~/venv/PaperMeister (CLAUDE.md "Commands" — 데스크톱 lock도 함께)
uv venv --seed --python 3.12 ~/venv/PaperMeister && . ~/venv/PaperMeister/bin/activate
uv pip install -r requirements-dev.lock && uv pip install -r server/requirements-dev.lock

cd server/backend
python -m pytest                                   # 테스트 (in-memory DB)
DJANGO_DEBUG=1 python manage.py migrate            # 개발 DB: server/backend/.dev/
DJANGO_DEBUG=1 python manage.py adduser alice       # 사용자 ID 등록
DJANGO_DEBUG=1 python manage.py runserver
DJANGO_DEBUG=1 python manage.py pipeline_worker    # 다른 터미널에서
```

의존성을 바꾸면 저장소 루트에서 `make lock`을 돌린다(데스크톱 lock과 함께 서버 lock도 만든다).

## 버전 올리기 (개발 기계)

```bash
server/deploy/bump_version.sh 0.2.0     # version.py만 커밋한다
git push
```

버전은 `server/backend/pmserver/version.py` 한 곳에 있다. 데스크톱의 `version.py`와 `vX.Y.Z` 릴리스 태그와는 별개다.

## 이미지 빌드 (paleoserver)

```bash
git pull
server/deploy/build.sh                  # test → build → image smoke. 버전은 version.py에서 읽는다
server/deploy/build.sh --push           # + Docker Hub push (docker login 필요)
server/deploy/build.sh --allow-dirty    # 커밋 안 된 변경을 X.Y.Z-dirty로만 (push 불가)
```

- 호스트에는 **git과 docker만** 있으면 된다. 테스트는 Dockerfile의 `test` 단계에서 돈다. docker 그룹이 아니면 `DOCKER="sudo docker"`를 쓴다.
- 작업 트리가 깨끗해야 한다(이미지가 어떤 커밋인지 알 수 있게). 이미지에는 버전과 커밋이 라벨로 붙는다.
- 같은 버전을 다른 커밋으로 다시 빌드하려 하면 거부한다. 버전을 먼저 올린다.
- 운영 배치(`/srv/pmserver`)는 건드리지 않는다. 시험은 버리는 컨테이너와 임시 디렉터리로만 한다.
- image smoke는 다음을 본다. 하나라도 실패하면 거기서 멈춘다.
  - web `/healthz`가 `ok`이고 버전이 맞는다.
  - worker 한 바퀴가 돈다.
  - 코어가 Qt·peewee 없이 import된다.
  - DB 마운트 없이 띄우면 거부한다(exit 64).
  - 마운트가 있으면 그 주인 uid로 쓴다.
- 끝나면 `/srv/pmserver/.env`의 `IMAGE_TAG`를 그 버전으로 바꾸고 거기서 `docker compose up -d`.

## 사용자와 API (S1)

- **인증은 사용자 ID 하나다**(12-08 결정). API는 모든 요청에 `X-PM-User: <ID>` 헤더, 웹은 `/sign-in`의 ID 폼으로 세션을 연다.
- **사용자 관리**(0.15): 관리자는 웹 `/users`에서 사용자를 추가하고, 끄고 켜고(지우지 않는다 — 끄면 로그인·API·MCP가 막히고 열린 세션도 다음 요청에서 끝난다), 이름을 고친다. 자기 계정은 끌 수 없다.
- **그룹과 비공개 컬렉션**(0.16.0, `library/queries.py`): "전체"는 이제 **내 것 + 같은 그룹 사람들의 것**이다. 그룹이 없는 사람은 자기 것만 본다. 컬렉션 주인은 웹에서 컬렉션을 **비공개**로 할 수 있고, 그러면 그 컬렉션과 그 아래 컬렉션에 든 항목은 그룹에게 안 보인다(다른 공개 컬렉션에도 들어 있어도 — 비공개가 이긴다). 그룹 사람들의 공개 컬렉션 트리는 라이브러리 왼쪽 "내 그룹의 공유"에서 고를 수 있다. 같은 규칙을 목록·검색·문서·API·MCP 도구가 함께 쓴다. 그룹은 관리자가 `/users`에서 만들고 지정한다(Django `Group`). `private`은 서버만의 표시라 동기화가 건드리지 않는다.
- **관리자는 jikhanjung 하나**(12-09 결정). 웹에서 관리자를 만들거나 해제하지 않는다 — 서버의 `manage.py adduser --admin`뿐.
- **관리자 페이지 비밀번호**(`pmserver/admin_gate.py`): `/status`·`/users`·`/admin/`은 ID 로그인에 더해 관리자 비밀번호를 한 번 묻고, 마지막 관리자 페이지에서 한 시간 동안 열린다(`/users`의 "잠그기"로 바로 닫음). 5번 틀리면 15분 잠긴다. 비밀번호는 Django 계정 비밀번호다 — 바꾸려면 `docker exec -it pmserver-web-1 python manage.py changepassword jikhanjung`. 그 밖의 화면과 API는 여전히 ID만 받는다.
- **관리자만 보는 범위**(아무 목록에도 없는 문서)도 웹에서 이 비밀번호를 넣은 뒤에만 열린다. **API와 MCP에는 관리자 범위가 없다** — ID만 받으므로 관리자도 모두와 같은 범위다(0.15.2).
  등록되지 않았거나 비활성인 ID는 401이다. `/healthz`만 ID 없이 열린다.
- 등록은 관리자가 한다: `docker compose run --rm web python manage.py adduser <ID> [--name "이름"] [--admin]`.
  `--admin`은 Django admin(`/admin/`)용 비밀번호를 `changepassword <ID>`로 따로 정해야 한다.

| 경로 | 하는 일 |
|---|---|
| `GET /api/v1/me` | 나, 내 소스, 서버 버전 |
| `POST /api/v1/blobs/lookup` | `{"sha256": [...], "md5": [...]}` → 서버에 있는 것 (`{"sha256": [...], "md5": {md5: sha256}}`), 합쳐 5,000개까지 |
| `PUT /api/v1/blobs/{sha256}` | 본문이 PDF 바이트. 해시가 맞을 때만 받는다: 새로 201, 있으면 200, 틀리면 400 `hash_mismatch`. 소유는 만들지 않는다(S2 스냅샷이 만든다) |
| `POST /api/v1/uploads` | multipart `file`(+ 선택 `collection`). 내 upload 소스에 항목이 생긴다. 같은 PDF를 다시 올리면 같은 항목 |
| `GET /api/v1/documents?scope=all\|mine&page=&page_size=` | 목록(100개씩, 최대 500). `mine`은 각 문서에 `my_items`(내 서지)가 붙는다 |
| `GET /api/v1/documents/{sha256}` | 표시 서지, 단계 상태, 내 항목. 아무도 안 가진 문서는 관리자에게만 |
| `GET /api/v1/documents/{sha256}/references` | `{state, cites: [{n, authors, year, title, where, doi, raw, method, score, document}], cited_by: [...]}` (S7) |
| `GET /api/v1/documents/{sha256}/figures` | `{state, figures: [{id, page, bbox_page_1000, name, kind, caption, entries: [{order, label, specimen_number, description}], panels: [{label, bbox_figure_1000, entries: [order…]}], reasons}]}` (S8) |
| `POST /api/v1/results/wanted` | `{"sha256": [...]}`(5,000개까지) → `{"wanted": {sha256: ["ocr", "info", "refs", "figs"]}}`. 내 문서 중, 데스크톱이 만든 결과를 받을 단계만 알려 준다. 서버가 아직 하지 않았고 지금 하고 있지도 않은 단계다. 도판은 서버의 OCR이 데스크톱 것일 때만 받는다(데스크톱 동기화, devlog 139). 서버에 References 행이 이미 있으면 그 단계는 `refs:finished`로 온다. 끝난 파싱만 받는다는 뜻이다(0.24.1) |
| `PUT /api/v1/documents/{sha256}/results` | 문서 하나의 데스크톱 결과(JSON, gzip 가능): `{"ocr": OCR JSON, "info": [행], "refs": {"checked", "attempts", "rows"}, "figs": {"figures", "entries", "panels"}}`, 일부만 보내도 된다. 행 모양은 `papermeister/desktop_rows.py`(가져오기와 같다). 받을 때 단계마다 다시 확인하고 `saved` / `kept`(서버 것이 있거나 만드는 중) / `rejected: …`로 답한다 |

- 거부는 `{"error": 코드, "detail": …}`이다: `not_pdf` 415(앞 1 KiB 안에 `%PDF-` 없음), `too_large` 413(`PMSERVER_MAX_UPLOAD_MB`, 기본 1024 — nginx 상한은 1040M으로 조금 크다), `empty`·`hash_mismatch`·`bad_hash` 400.
- PDF는 `data/blobs/ab/cd/<sha256>.pdf`에 한 번 쓰고 고치지 않는다. 받는 중에는 `data/tmp/`에 두고, 검사가 끝나면 rename한다.

## 처리와 검색 (S3)

- **OCR 단계**(`pipeline/ocr_stage.py`): 워커가 ocrserver wrapper에 PDF를 내고, 30초마다 확인해 거둔다.
  - 결과 JSON은 `data/ocr_json/ab/cd/<sha256>.json`에 wrapper가 준 그대로 둔다. Passage는 `papermeister.ocr_text`로 데스크톱과 같게 나눈다.
  - 쪽 커버리지가 절반 미만이거나 텍스트가 없으면 틀린 답이다. 세 번 틀리면 `gave_up`이다.
  - 절반을 넘어도 빠진 쪽이 있으면 바로 받지 않고 10분 뒤 문서를 다시 보낸다(두 번까지, 시도로 세지 않는다). 그래도 빠진 쪽은 읽을 수 없는 쪽으로 보고 받아들이며, 번호를 OCR StageRun의 `data['missing_pages']`(1부터)에 남긴다.
    wrapper가 꺼져 있으면 시도로 세지 않고 2분 뒤에 다시 본다. 200 MB 넘는 PDF와 암호 걸린 PDF는 곧바로 `failed`다.
  - 우선순위: 웹 업로드 > 동기화 > 가져오기. 이미 있는 미처리 문서를 웹으로 올리면 맨 앞으로 간다.
- **OCR 검토**(`pipeline/review_stage.py`, [P03](../devlog/20261215_P03_OCR_Review_Design.md)): `PMSERVER_REVIEW=on`일 때만. 판정 규칙은 wrapper가 가지며, 서버는 부르고 검사하고 저장한다.
  - 새 문서: OCR JSON은 쓰지만 passage와 다음 단계는 검토가 끝나야 생긴다. 실패·취소·`HOLD_HOURS` 초과면 OCR 그대로 진행한다.
  - 이미 본문이 있는 문서: `manage.py review_backfill --limit N [--execute]`로 넣는다. 고친 본문은 백업 뒤 들어가고, 도판은 그대로(캡션 글자만), References는 다시 뽑는다.
  - 미리보기·수동 `manage.py review_ocr --docs N,… [--execute]`, 되돌리기 `manage.py review_revert --docs N,… [--execute]`.
  - **`<sha>.json.pre-*` 백업은 지우지 않는다** — 고친 문서의 도판 단계가 그 본문을 읽는다.
- **Info 단계**(S6, `pipeline/info_stage.py`): OCR이 끝나면 같은 우선순위로 들어간다.
  - 첫 쪽들을 Qwen(ocrserver `/llm/v1/chat/completions`)에 묻는다. 프롬프트·파싱은 데스크톱과 같다(`papermeister.biblio.extract_biblio_from_pages`).
  - 결과는 `InfoExtraction`에 쌓고 덮어쓰지 않는다. 가장 새 것이 표시 서지의 2순위다.
    그 DOI는 본문에 찍혀 있을 때만 표시 서지에 쓴다(`papermeister.doi_guard`, 데스크톱 devlog 120).
  - 호출이 동기라서 한 패스에 40초 예산을 두고, 문서 사이마다 heartbeat를 쓴다.
  - Qwen이 꺼져 있으면 시도로 세지 않고 2분 뒤에 다시 본다. 타임아웃은 Qwen이 ping에 답할 때만 시도로 센다.
    JSON이 아닌 답은 시도로 세고, 세 번이면 `gave_up`이다. 첫 쪽에 글자가 없으면 `failed`다.
- **References 단계**(S7, `pipeline/refs_stage.py`): OCR이 끝나면 들어간다.
  - 블록 찾기·나누기·Qwen 파싱은 데스크톱 것이다(`papermeister.biblio.extract_references_from_pages`).
  - 한 논문이 몇 분 걸릴 수 있어 파싱은 워커 안의 데몬 스레드 하나에서 한 번에 한 논문씩 한다. DB는 메인 루프만 쓴다.
  - Qwen이 사라지면 결과를 버리고 기다린다. PARTIAL은 저장해 보여 주고 시도로 센 뒤 한 시간 뒤 다시 한다(세 번이면 gave_up). 참고문헌 절이 없으면 0개로 done이다.
- **해결**(`library/refs.py`): 데스크톱의 판정(`papermeister.ref_match`: DOI 일치, 아니면 제목 점수)을 서버의 **모든 Document**에 건다. 사용자 경계를 넘는다.
  - 인덱스는 문서·Info·항목이 늘거나 6시간이 지나면 다시 만든다. 자기 자신으로는 해결하지 않는다.
  - 못 찾은 참고문헌은 인덱스가 바뀌면 백그라운드 sweep이 다시 본다(30분에 한 번 이하, 한 번 시작하면 끝까지). 그래서 나중에 들어온 논문도 예전 인용에서 찾아진다.
- **Figures 단계**(S8, `pipeline/figs_stage.py`): OCR이 끝나면 들어간다. 판정은 모두 데스크톱 것이다(`papermeister.figures`·`figure_store`·`figure_detect`·`figure_link`·`figure_panels`). 서버는 `library/figure_rows.DjangoStore`로 쓰기만 맡는다.
  - 먼저 규칙으로 조립한다(외부 서비스 없음). OCR 텍스트가 바뀌었을 때만 다시 한다.
  - 그다음 detect → link → panels 중 할 일이 있는 첫 단계를 도판 서버(ocrserver `/figures`)에 작업 하나로 낸다. 끝나면 데스크톱의 검사로 답을 반영하고 다음으로 간다. 할 일이 없으면 done이다.
  - 행의 키(`detect_key`·`link_key`·`panel_key`)가 무엇이 끝났는지 말한다. 그래서 데스크톱에서 가져온 문서는 물을 것이 없다.
  - 이미 답을 받은 요청은 다시 내지 않는다(`StageRun.data['asked']`). 같은 요청에는 캐시된 같은 답이 오므로 끝없이 묻게 된다.
  - 도판 서버는 데스크톱 도판 큐와 함께 쓰고 시간당 ~10항목을 처리한다. 그래서 서버는 작업을 낸 문서를 `PMSERVER_FIGS_MAX_JOBS`(2)개까지만 둔다.
    200쪽을 넘는 문서는 조립만 한다. 서버가 꺼져 있으면 기다리고, 답이 하나도 없는 작업은 시도로 센다(세 번이면 gave_up).
- **3D 모델 단계**(`pipeline/recon_stage.py`, [P01](../devlog/20261214_P01_I2M_3D_Models_Cache.md)·[140](../devlog/20261214_140_I2M_3D_Models_On_The_Server.md)): Figures가 done이면 들어간다.
  - 항목 설명이 cranidium dorsal인 패널(`library/recon.dorsal_cranidium_panels`)을 PDF에서 잘라 i2m `POST /recon/make`에 하나씩 보낸다(동기, 2–5초, 병렬 금지). 패스당 45초.
  - 답은 모두 `ReconModel` 행으로 남는다. 모델이거나, 관문에서 떨어진 기록이다. 그래서 한 패널은 한 번만 묻는다. i2m은 이렇게 만든 것을 저장하지 않으므로 서버 캐시가 유일한 사본이다.
  - 10-22 배치로 i2m이 이미 만든 모델은 `manage.py import_recon [--execute]`로 받는다. 가져온 문서를 다시 보려면 `manage.py recon_queue --server-figures|--docs … [--execute]`.
  - 도판 패널 상자에 "3D" 링크, 보기는 `d/<sha256>/recon/<key>`(캐시에서, i2m 없이), MCP `get_figure`의 패널에 `model_3d`.
- 작업 표는 `StageRun`(문서 × 단계)이다. 관리자 화면에서 상태와 오류를 본다.
- 환경 변수(`.env.django`):

| 변수 | 기본 | 뜻 |
|---|---|---|
| `PMSERVER_OCR_WRAPPER_URL` | (비어 있음 → OCR 꺼짐) | 예: `http://172.16.112.150:8080` |
| `PMSERVER_OCR_CLIENT_ID` | `pmserver-paleoserver` | wrapper가 데스크톱과 캐시·목록을 구분하는 이름 |
| `PMSERVER_OCR_MAX_MB` | `1024` | 이보다 큰 PDF는 OCR에 보내지 않고 바로 `too_large`로 실패. 업로드 상한과 같다. ocrserver는 12-30부터 `/ocr`·`/tasks/review`·`/pdfs`에서 1 GiB PDF를 받는다(nginx 1100m). PDF를 통째로 메모리에 올리므로 `PMSERVER_OCR_MAX_JOBS`를 함부로 늘리지 않는다 |
| `PMSERVER_OCR_MAX_JOBS` | `2` | 한꺼번에 wrapper에 내놓는 작업 수. 서버 몫이다. GPU는 데스크톱과 나눠 쓴다 |
| `PMSERVER_REVIEW` | `off` | `on`이면 OCR 결과를 wrapper의 `/tasks/review`로 검토한 뒤 본문으로 삼는다(아래 OCR 검토) |
| `PMSERVER_SITE_NOTE` | 없음 | 모든 화면 위에 띄우는 한 줄. 시험 서버임을 알릴 때 쓴다 |
| `PMSERVER_REVIEW_PROFILE` | `paleo` | 검토 규칙 묶음 |
| `PMSERVER_REVIEW_HOLD_HOURS` | `6` | 새 문서가 검토를 기다리는 최대 시간. 넘으면 OCR 그대로 진행하고 검토는 백필로 이어 간다. Claude가 멈춰 있으면(로그인 풀림·사용량 한도) 기다리지 않고 바로 진행한다 |
| `PMSERVER_REVIEW_MAX_JOBS` | `4` | wrapper에 내놓는 검토 수. 새 문서와 백필이 각각 이만큼 |
| `PMSERVER_LLM_URL` | `PMSERVER_OCR_WRAPPER_URL`과 같음 | Info의 Qwen 주소. 비면 Info가 꺼진다 |
| `PMSERVER_FIGURE_URL` | `PMSERVER_OCR_WRAPPER_URL`과 같음 | 도판 서버(ocrserver wrapper의 `/figures`) 주소. 비면 Figures 단계가 꺼진다 |
| `PMSERVER_FIGS_MAX_JOBS` | `2` | 도판 서버에 작업을 내놓은 문서 수. 데스크톱 도판 큐와 시간당 ~10항목을 나눠 쓰므로 작게 둔다 |
| `PMSERVER_I2M_URL` | `PMSERVER_OCR_WRAPPER_URL` + `/i2m` | i2m(Image2Model) 주소. 3D 모델 단계와 `import_recon`이 쓴다. 비면 그 단계가 꺼진다 |
| `PMSERVER_RECON_DIR` | `<PMSERVER_DATA_DIR>/recon` | 3D 모델 캐시(메시 gzip + 분할 그림 WebP, 모델당 ~0.45 MB). offsite 백업에는 들지 않는다(다시 만들 수 있음) |
| `PMSERVER_REFS_MAX_JOBS` | `3` | 참고문헌을 동시에 파싱하는 문서 수(데스크톱 `refs_workers`). Qwen을 Info와 함께 쓴다 |
| `PMSERVER_EMBED_URL` | 없음 | 임베딩 서비스(OpenAI 형식 `/v1/embeddings`, ocrserver vLLM) 주소. 비면 임베딩도 뜻 검색도 없다(아래 임베딩 검색) |
| `PMSERVER_EMBED_API_KEY` | 없음 | 있으면 `Authorization: Bearer`로 보낸다(ocrserver nginx 경로의 키) |
| `PMSERVER_EMBED` | `off` | `on`이면 워커의 embed 단계가 돈다. 켜기 전엔 새 문서도 임베딩하지 않는다(GPU를 나눠 쓰므로 백필 시점에 켠다) |
| `PMSERVER_EMBED_MODEL` | `Qwen/Qwen3-Embedding-4B` | 요청에 넣는 모델 이름. 바꾸면 `embed_backfill`이 전부 다시 넣는다 |
| `PMSERVER_EMBED_DIM` | `1024` | 저장 차원(MRL). halfvec 열의 차원이라 바꾸려면 열을 지우고 전부 다시 |
| `PMSERVER_EMBED_BATCH` | `32` | 요청 한 번에 보내는 조각 수 |
| `PMSERVER_EMBED_PASS_SECONDS` | `20` | 워커 한 바퀴에 임베딩에 쓰는 최대 시간. 긴 문서는 다음 바퀴에 이어 간다 |
| `PMSERVER_EMBED_MAX_TOKENS` | `2000` | vLLM `truncate_prompt_tokens`로 보낸다 — 이보다 긴 입력은 잘라서 받는다(0이면 안 보냄). ocrserver 상한은 2,048(12-26) |
| `PMSERVER_EMBED_REST` | `1.0` | 요청 하나가 끝나면 그 요청에 걸린 시간 × 이 값만큼 쉬고 다음을 보낸다(GPU 1을 Qwen 검토와 나눠 쓴다. 1.0이면 GPU 시간의 약 절반, 0이면 쉬지 않음) |
| `PMSERVER_EMBED_QUERY_TIMEOUT` | `1.5` | 검색이 질문 벡터를 기다리는 시간(초). 넘으면 단어 검색만 |
| `PMSERVER_EMBED_QUERY_INSTRUCTION` | 고생물 질문용 문장 | Qwen3-Embedding 질문 앞에 붙이는 지시문(`Instruct: …\nQuery:`). 비우면 안 붙인다 |
| `PMSERVER_SEARCH_MODE` | `text` | 검색이 따로 말이 없을 때의 방식: `text`(bm25) · `semantic`(벡터) · `hybrid`(둘을 RRF로) |

- **검색**: `GET /api/v1/search?q=…[&scope=all|mine][&collection=<id>][&limit=50]`.
  - 본문(`passage_fts`)과 표시 서지(`document_fts`, 제목·저자)를 bm25로 찾는다. 문서 단위로 `limit`개, 문서마다 스니펫 5개까지(일치는 `**…**`).
  - DB별 질의는 `library/fulltext`에만 있다. `PMSERVER_PG_HOST`(와 `_PORT`·`_NAME`·`_USER`·`_PASSWORD` 또는 `_PASSWORD_FILE`)를 주면 PostgreSQL 17+로 돈다 — **운영은 2026-12-16부터 PostgreSQL이다**(devlog 158).
  - 순서는 데스크톱의 제목 3단(`papermeister.search_rank`)이다. FTS5 문법 오류면 검색어를 다듬어(`search_rank.repair_query` — `M'Coy`·`Cuen-Romero`에 따옴표, 괄호 옆에 `AND`) 다시 찾고, 그래도 안 되면 전체를 한 구절로 찾는다.
  - `collection`은 내 컬렉션 id다(`GET /collections?source=`가 준다). 그 아래 컬렉션까지 포함한다.
- FTS 테이블은 마이그레이션 0003이 만들고 트리거가 맞춘다. 직접 쓰지 않는다.

## 임베딩 검색 ([P01](../devlog/20261225_P01_Hybrid_Search_With_Embeddings.md))

- **조각**(`library/chunks.py`, `PassageChunk`): 쪽마다 passage를 이어 붙인 글을 약 450 토큰(추정), 50 토큰 겹침으로 자른다. 조각은 쪽을 넘지 않고 글자 범위(start·end)만 둔다 — 본문은 passage에 있다.
- **벡터**(`library/vectors`): PostgreSQL에서는 `halfvec(PMSERVER_EMBED_DIM)` 열 + HNSW(cosine). 이 열은 마이그레이션이 아니라 **`manage.py embed_schema`**가 만든다 — db 이미지에 pgvector가 있어야 하기 때문(`pgvector/pgvector:pg18`, compose). `--index`는 HNSW 색인(백필 뒤가 싸다). SQLite는 0018의 BLOB(시험용, 전수 비교).
- **embed 단계**(`pipeline/embed_stage.py`): `PMSERVER_EMBED=on` + 주소 + 열이 있을 때만. passage가 바뀌면(OCR·검토·글자층 교정) 다시 대기로 가고, 같은 쪽·같은 글의 조각은 다시 보내지 않는다. 429/503(Retry-After)·꺼짐은 기다리고, 쓸 수 없는 답(차원 다름 등)은 시도로 센다.
- **백필**: `manage.py embed_backfill`(dry run) → `--execute`, `--collection N`(여러 번)·`--priority`·`--limit`. 모델이 바뀌면 옛 모델 조각을 가진 문서도 넣는다. 끝난 문서라도 지금 모델 조각이 없으면 다시 넣는다. `--drop-stale`은 다른 모델(또는 텍스트 판) 조각을 먼저 지운다.
- **조각의 본문**(`chunks.page_text`, 텍스트 판 `chunks.TEXT_VERSION`=2, 모델 태그에 `/t2`로 붙음): OCR 레이아웃 HTML의 태그·bbox, 쪽머리·쪽번호, 참고문헌 목록을 뺀 읽기용 본문이다. 그림은 설명(alt)과 안의 문장 줄만 남긴다. 이 규칙을 바꾸면 `TEXT_VERSION`을 올리고 `embed_backfill --drop-stale --execute`로 다시 넣는다 (devlog 180).
- **검색**(`library/search.py`): `mode` = `text` | `semantic` | `hybrid`(bm25 목록과 벡터 목록을 RRF k=60으로). 질문 벡터를 못 얻으면(꺼짐·느림) 어느 mode든 `text`. 발췌에는 `via`(`words`/`meaning`)가 붙는다. 웹 검색은 `?mode=`, MCP `search`는 `mode` 인자, 새 MCP 도구 `similar(doc_id, page?)`(벡터가 있을 때만 목록에 나온다).
- **평가**: `manage.py embed_eval 질문.json --user ID [--modes text,semantic,hybrid] [--k 10]` — recall@k·nDCG@k(읽기 전용).

## 조수 도구 — MCP (P01 1단계, 0.12.0)

`POST /mcp` — 논문 모음 도구(검색·쪽 읽기·도판 찾기·도판 이미지·참고문헌·피인용·컬렉션)를 MCP로 내놓는다.
streamable HTTP이지만 요청마다 JSON 한 덩이로 답한다(세션·SSE 없음, GET은 405). 로그인은 API와 같은
`X-PM-User: <ID>` 헤더이고, 읽기 전용이다. 도구는 `assistant/tools.py`의 순수 함수이고 MCP는 얇은 어댑터
(`assistant/mcp.py`)다 — 웹 채팅(2단계)도 같은 함수를 부른다. 도판 검색을 위해 `figure_fts`(이름·캡션)와
`figure_entry_fts`(항목 라벨·표본번호·설명)를 0007에서 만들었고 트리거로 따라간다(`passage_fts`와 같은 모양,
직접 쓰지 말 것). 모델 쪽(Claude Code, `claude -p`, API 러너)과 평가 질문은 [`askpapers/`](askpapers/README.md).

**원문 인쇄 오류**(`FigureErratum`, 0019, devlog 181): 논문 자체가 캡션을 틀리게 인쇄한 도판은 캡션·항목을
인쇄된 그대로 두고 오류와 교정을 따로 적는다 — `swapped_caption`(두 도판 캡션이 뒤바뀜, 상대 도판의 캡션·항목이
교정)과 `caption_error`(그 밖의 틀림, `summary`), `confirmed`(사람이 PDF로 확인)·`suspected`. `get_figure`는
`printed_caption_errors`에 교정까지, `find_figures`는 표시만, 웹 Figures 탭은 캡션 위에 띠로 보인다. 기록하면
캡션이 잠긴다(`caption_locked`). 기록·목록은 `manage.py figure_errata`(`--swap A B` / `--error A --summary`,
`--evidence`, `--confirmed`, `--execute`; 인자 없으면 목록).

## 조수 — 웹 채팅 (P01 2단계, 0.13.0)

`/ask` — 질문하면 모델이 위 MCP 도구로 라이브러리를 뒤져 출처를 달아 답한다. 모델은 질문마다 고른다: **Claude**(`claude -p`,
연구실 계정 로그인) 또는 **Codex**(`codex exec`, ChatGPT 로그인). 둘 다 이미지에 들어 있는 CLI다(Dockerfile `clis` 단계, 버전 고정).

- **흐름**: 웹은 질문을 `Turn`(queued)으로 저장만 한다. `assistant` 컨테이너(`manage.py assistant_worker`)가 꺼내 CLI를 돌리고,
  CLI는 `http://web:8000/mcp`로 도구를 부른다(그래서 `ALLOWED_HOSTS`에 `web`이 늘 있다). 도구 호출은 `TurnEvent`로 남고 페이지가
  1.5초마다 폴링한다 — 웹 워커는 모델을 기다리지 않는다.
- **한도**: 질문당 도구 호출 `PMSERVER_ASSISTANT_TOOL_BUDGET`(기본 120). CLI가 `X-PM-Turn` 헤더를 보내면 MCP가 세고, 넘으면
  "지금 답하라"는 오류를 돌려준다(어느 CLI에서나 같은 방법). 시간 `PMSERVER_ASSISTANT_TIMEOUT`(기본 900초), 동시 실행
  `PMSERVER_ASSISTANT_CONCURRENCY`(기본 2), 대화당 한 번에 한 질문.
- **대화**: 앞 질문 4개와 답(각 6,000자까지)을 다음 질문 앞에 붙인다. 취소·대화 지우기는 실행 중인 CLI를 죽인다. 워커가 재시작되면
  돌던 질문은 실패로 표시된다(이어 돌릴 수 없다).
- **답 표시**: Markdown → nh3 허용 목록(`assistant/render.py`). `[doc N p.M]`은 오른쪽 패널에 그 쪽 Text를, `[fig N]`은 도판을 연다.
  인용한 도판은 답 아래에 썸네일로 모인다. CLI가 만든 `http://web:8000/…` 링크는 이 사이트 경로로 바꾼다.
- **로그인(호스트에서 한 번)**
  - Claude: 아무 기계에서 연구실 계정으로 `claude setup-token` → `/srv/pmserver/.env.assistant`에
    `CLAUDE_CODE_OAUTH_TOKEN=…` (chmod 600). 이 파일은 `assistant` 컨테이너만 읽는다(없어도 스택은 뜬다).
  - Codex: `codex login`한 기계의 `~/.codex/auth.json`을 `${PMSERVER_STORAGE}/data/assistant/codex/auth.json`으로 복사
    (서비스 사용자 소유, 600). Codex가 토큰을 그 자리에서 갱신한다.
  - 이 망에서 `chatgpt.com`의 한 주소가 시간 초과라 compose가 `extra_hosts`로 104.18.32.47에 고정한다. Codex가 갑자기 답을 못
    하면 여기부터 본다.
- 테스트 단계의 결정이다: 구독 로그인 하나를 여럿이 쓴다. 정식 운영은 API 키(사용자별 사용량·상한)로 옮긴다(P01 결정 절).
- 환경 변수: `PMSERVER_ASSISTANT_BACKENDS`(기본 `claude,codex`), `PMSERVER_ASSISTANT_CLAUDE_MODEL`(기본 `opus`),
  `PMSERVER_ASSISTANT_CODEX_MODEL`(기본 비움 = Codex 기본), `PMSERVER_ASSISTANT_MCP_URL`.
- **SCODA**(trilobase의 계통분류 DB, `PMSERVER_SCODA_URL`, 비우면 꺼짐): paleoserver에서는 `.env`에
  `PMSERVER_SCODA_URL=http://172.16.116.98:8080/mcp`(컨테이너 안에서는 `127.0.0.1`도 `host.docker.internal`도 안 된다).
  켜면 두 가지가 붙는다. ① 우리 MCP의 `scoda_genus(name)` — SCODA에는 이름으로 찾는 질의가 없고 `genera_list`(trilobita
  5,155속, 900 KB)는 모델 맥락에 안 들어가므로, 웹이 그 목록과 `assertion_list`를 패키지 버전마다 한 번 읽어 메모리에 두고
  이름 하나에 J&A 원문 줄·출처별 주장·하위 동물이명·프로필별 위치를 한 번에 돌려준다(`assistant/scoda.py`, 근접 철자 제안 포함).
  이름 찾기는 SCODA의 `search_taxa`(engine 0.3.14)가 한다 — 전에는 `genera_list` 전체를 메모리에 들고 있었다.
  예산에 센다. ② 모델 CLI에 SCODA 서버 자체(`mcp__scoda`, 읽기 전용)도 넘겨 나머지 질의(`taxon_children`, `family_genera` …)를
  쓰게 한다 — 이쪽 호출은 예산에 안 들어가고 질문 시간 한도만 걸린다. 지침은 `assistant/scoda_prompt.md`(켜졌을 때만 붙는다).
  `trilobita` 말고 Treatise 패키지 10개도 찾을 수 있다(engine 0.3.13부터). 그쪽 SYNONYM_OF는 한때 상위명→하위명으로 거꾸로 들어가
  있었으나 trilobase v0.3.8(2026-12-11)에서 하위명→상위명으로 바로잡혔다(brachiopoda·graptolithina·mollusca·porifera).
  나머지 6개 패키지는 동물이명 자료가 아예 없다.

## 웹 화면 (S4)

ID로 로그인한 뒤 쓴다. 서버가 템플릿으로 그리며 JS 프레임워크는 쓰지 않는다(`library/pages.py`, `library/templates/library/`).

| 경로 | 화면 |
|---|---|
| `/library?scope=mine[&collection=|&source=][&sort=title|authors|year&dir=asc|desc][&d=sha256]` | 목록은 제목·저자·연도 열이고 머리를 눌러 정렬한다(빈 값은 늘 뒤). 페이지 대신 끝없는 스크롤(`&page=N&part=1`이 다음 행만 준다). | 데스크톱처럼 3단이다: 왼쪽 소스·컬렉션 트리(맨 위에 전체 문서), 가운데 내 항목(내 서지, 하위 컬렉션 포함), 오른쪽 고른 문서(`/d/…?embed=1`을 iframe으로). 문서를 바꿔도 보던 탭이 유지되고, 고른 문서는 URL `d=`에 남는다. 패널 사이 경계를 끌어 폭을 바꾸고(브라우저에 기억, 두 번 누르면 되돌림), 목록 왼쪽 위 ◀ 단추나 `\` 키로 트리를 접는다 |
| `/library?scope=all` | 목록에 오른 모든 문서(표시 서지). 같은 3단 화면이다 |
| `/search?q=&scope=&collection=[&d=]` | 검색. 라이브러리와 같은 3단이다. 전체를 순위 매긴 뒤(최대 1,000건) 끝없는 스크롤로 50건씩 붙인다(순위 목록은 10분 캐시). 스니펫은 레이아웃 태그를 걷고 일치를 표시한다. 쪽 번호를 누르면 오른쪽 패널이 Text 탭의 그 쪽을 연다 |
| `/d/<sha256>?tab=metadata|pdf|text|refs|figs[&at=…]` | 문서. Text는 100쪽씩 나눠 보여 준다. References는 인용한 것(서버에 있으면 링크)과 서버에서 이 문서를 인용한 문서다. Figures는 도판(PDF에서 잘라 냄)과 그 위의 패널 상자, 옆의 캡션·항목이다(40개씩). 상자와 항목에 커서를 올리면 서로 강조된다 |
| `/d/<sha256>/pdf`, `/d/<sha256>/fig/…` | PDF(inline), 그림 crop(`data/crops/`에 캐시, 지워도 다시 만든다) |
| `/upload` | PDF 하나를 내 Uploads에 올린다(OCR 우선순위 맨 앞) |
| `/download` | PaperMeister Sync(`syncclient/pmsync`)를 zip으로 내려받는다(0.17.0, `library/downloads.py`). zip은 요청 때 만든다 — pmsync + Zotero 소스가 쓰는 코어 4개(`papermeister/__init__·paths·zotero_client·file_utils`) + `requirements.txt` + Windows 실행용 `pmsync-gui.bat` + 이 서버 주소가 박힌 `README.txt`. 이미지에 `/app/syncclient/pmsync`가 들어간다. 설치 안내에 이 서버 주소와 내 ID가 채워져 나온다. **Windows 설치 프로그램**은 `<data>/downloads/`에 있는 가장 새 `PaperMeisterSync_v*_Setup.exe`(와 포터블 zip)를 맨 위에 내놓는다 — GitHub `pmsync.yml`이 만들고 `deploy/fetch_pmsync.sh X.Y.Z`가 가져온다([syncclient/README](syncclient/README.md)) |
| `GET /api/v1/sync-client` | 다운로드 폴더의 가장 새 PaperMeister Sync 설치 파일: `{"version", "name", "size", "sha256"}`, 없으면 `{"version": null}`. 설치본이 자동 업데이트에 쓴다(0.30.0). 파일은 `GET /api/v1/sync-client/<버전>/installer` |
| `/status` | 관리자: 워커 상태, 멈춤 스위치, 단계별 개수, 실패와 [다시] |
| `/ask[?c=N]` | 조수(웹 채팅). 왼쪽 대화 목록, 가운데 대화, 오른쪽 출처 패널. 위 "조수 — 웹 채팅" 절 |

- Text 탭의 HTML은 OCR 모델이 만든 것이므로 nh3 허용 목록으로 거른다. 스크립트·스타일·이벤트 속성은 빠지고, 그림은 서버 자신의 crop URL만 남는다.
- 제목의 Zotero 서식(`<i>`·`<b>`·`<sub>`·`<sup>`)은 서식으로 보인다. 나머지 태그는 걷고 글자만 남긴다(`library/templatetags/rich.py`).
- **언어**(0.14.0): 한국어·영어. 원문(msgid)은 영어이고 한국어는 `backend/locale/ko/LC_MESSAGES/django.po`에 손으로 둔다.
  고르는 순서: 헤더의 언어 메뉴(쿠키 `pm_language`) → 브라우저 언어 → 한국어. 이 서버에도 이미지에도 GNU gettext가 없어
  `python -m pmserver.i18n missing|compile|check`(표준 라이브러리)로 번역 빠짐을 찾고 `.mo`를 만들어 **커밋한다** —
  `tests/test_i18n.py`가 빠진 번역과 낡은 `.mo`를 잡는다. 템플릿에서 변수가 든 문장은 `{% blocktranslate trimmed %}`만 쓴다.
  저장되는 메시지(조수의 오류)는 영어 id로 저장하고 보여 줄 때 번역한다. 모델의 답은 질문 언어를 따른다.
- 볼 수 있는 범위는 API와 같다. 문서는 로그인한 누구나 본다. 소스·컬렉션은 자기 것만, 아무도 갖지 않은 문서는 관리자만 본다.

## 데스크톱 라이브러리 가져오기

NAS 사본(`scripts/mirror_library.py`)을 한 사용자의 것으로 들여온다(`library/importer.py`).
1. DB를 서버 데이터 영역으로 복사한다. 공유 폴더에서 바로 열지 않는다.
   `SNAPSHOT.json`의 `db_sha256`과 같은지 확인하고, `SNAPSHOT.json`·`MANIFEST.tsv`도 함께 둔다.
2. 사본을 읽기 전용으로 마운트해 돌린다. `--execute` 없이 돌리면 세기만 한다.

```bash
cp /nfs/temp-share/PaperMeister/library/papermeister.db /data/pmserver/data/import/papermeister-<날짜>.db
cd /srv/pmserver && docker compose run --rm -T -v /nfs/temp-share/PaperMeister/library:/library:ro web \
  python manage.py import_library --db /app/data/import/papermeister-<날짜>.db --library /library \
  --user jikhanjung --execute
```

- **들어오는 것**:
  - 데스크톱의 Zotero 라이브러리가 그 사용자의 Zotero 소스가 된다. 키와 external id가 pmsync와 같아서, 나중의 Zotero 동기화가 같은 행에 얹힌다.
  - PDF는 blob과 Document로 들어온다.
  - OCR JSON은 `<data>/ocr_json/ab/cd/<sha256>.json`에 두고, 거기서 Passage를 만든다(OCR 단계 done, source `import`).
    OCR JSON이 없는 문서는 OCR 단계에 가져오기 우선순위로 넣는다.
- 데스크톱 Info(PaperBiblio)는 `InfoExtraction`(origin `import`)이 된다. 데스크톱 파일 해시로 잇는다. 해시가 낡은 파일의 Info는 다른 판본을 읽은 것일 수 있어 가져오지 않고, 서버가 다시 뽑는다.
  OCR이 있는데 Info가 없는 문서는 Info 단계에 가져오기 우선순위로 넣는다. 이미 가져온 라이브러리에는 `--only info --execute`로 이 단계만 돌린다.
- 데스크톱 References는 논문의 첫 PDF(서버에 있는 것)의 Document 아래로 들어오고, 서버 문서 전체를 대상으로 **다시 해결한다**.
  데스크톱에서 끝난 논문은 done, PARTIAL은 데스크톱 시도 횟수를 이어받는다. 나머지 OCR된 문서는 가져오기 우선순위로 큐에 넣는다. `--only refs --execute`.
- 데스크톱 도판(Figure·FigureEntry·FigurePanel)은 PDF의 Document 아래로 필드 그대로 들어온다. 키 문자열까지 같아서 서버 단계가 다시 묻지 않는다.
  같은 PDF가 Zotero 부모 여럿에 있으면 캡션이 가장 많은 파일의 행을 쓴다. 들어온 문서는 done이고, 데스크톱 도판이 없는 OCR된 문서는 Figures 단계에 넣는다. `--only figs --execute`.
- 다시 돌려도 된다. 있는 PDF는 다시 읽지 않고, 있는 JSON은 다시 복사하지 않는다.
- 데스크톱 해시가 실제 바이트와 다른 PDF는 실제 해시로 저장하고 보고한다. 사본에 없는 파일은 나중 동기화로 넘긴다.

## 운영 계약 (paleoserver가 알아야 할 것)

| 항목 | 내용 |
|---|---|
| 역할 | 컨테이너 인자 `web`(migrate 후 gunicorn :8000) / `worker`(web의 migrate를 기다린 뒤 `pipeline_worker`). 그 밖의 인자는 서비스 사용자로 그대로 실행한다(예: `python manage.py createsuperuser`) |
| 마운트 | `/app/hostdb` ← DB **디렉터리**(SQLite + WAL), `/app/data` ← PDF·OCR JSON·잘라 낸 그림·워커 잠금. **없으면 시작을 거부한다** |
| 저장 위치 | `db/`·`data/`는 `.env`의 `PMSERVER_STORAGE` 아래(없으면 compose 파일 옆). paleoserver는 `/data/pmserver` — 라이브러리가 ~65 GB라 루트 디스크(`/srv`)에 두지 않는다(12-08 옮김) |
| 사용자 | 컨테이너는 `/app/hostdb` 주인 uid로 돈다(`APP_RUN_UID`로 바꿀 수 있다). root 소유면 거부한다. 호스트에서 `db/`와 `data/`를 서비스 사용자로 만든다 |
| 환경 변수 | `deploy/env.django.example` 참조. 필수는 `DJANGO_SECRET_KEY`와 `DJANGO_ALLOWED_HOSTS`다 |
| 포트 | 컨테이너 8000. compose 예시는 `127.0.0.1:8010`에 묶는다. 내부망에 바로 열려면 `BIND_ADDR` |
| 서브경로 | paleoserver는 80 포트 `/PaperMeister/`에 얹는다(`deploy/nginx/PaperMeister-subpath.conf`, 502/504 안내와 점검 페이지 `deploy/www/` → `/srv/pmserver/www/`). **점검**: 깃발이 있으면 nginx가 503 점검 페이지(15초마다 새로 고침)를 낸다 — `/srv/pmserver/maintenance-deploy.flag`는 `deploy.sh`가 컨테이너를 바꾸는 동안만, `/srv/pmserver/maintenance.flag`는 사람이 거는 계획 점검(`touch`/`rm`). nginx가 prefix를 떼고, `PMSERVER_SCRIPT_NAME=/PaperMeister`가 Django가 만드는 URL·`STATIC_URL`·쿠키 경로에 되붙인다. 쿠키 이름은 `pmserver_sessionid`/`pmserver_csrftoken` — 같은 호스트의 phyloserver(`/`)가 Django 기본 이름을 쓴다 |
| 정적 파일 | 이미지 안에 있고 WhiteNoise가 낸다. 프록시는 그냥 넘기기만 하면 된다 |
| `/healthz` | 인증 없음. `{"status": "ok" \| "degraded" \| "unhealthy", "version", "role", "db", "worker": {"state", "age_s", "version"}, "backup": {…}}`. `degraded`도 200이다(워커가 없거나 멈췄거나 2분 넘게 조용하거나 web과 버전이 다를 때, 그리고 `PMSERVER_EXPECT_BACKUPS=1`이면 백업이 멈췄거나 실패했을 때 — 아래 "백업"). `unhealthy`는 503 |
| 워커 멈춤 | `data/pipeline.stop`을 만들면 멈추고, 지우면 다시 돈다. 멈춘 동안에도 heartbeat는 계속 쓴다 |
| 일회성 명령 | `docker compose run --rm web python manage.py …`로 돌린다(entrypoint를 거쳐 서비스 uid로 돈다). `docker compose exec`는 기본이 root라 root 소유 WAL 파일을 남길 수 있다. 남아도 다음 시작 때 entrypoint가 주인을 되돌린다 |
| 마이그레이션 | web 컨테이너가 시작할 때만 한다. 호스트에서 `manage.py migrate`를 돌리지 않는다 |
| 업데이트 | 새 버전을 `build.sh`로 만든 뒤 `/srv/pmserver/bin/deploy.sh X.Y.Z`(아래). web과 worker는 **같은 태그로 함께** 올린다(다르면 `/healthz`가 degraded) |

## 호스트 설치 (paleoserver)

호스트 스크립트는 저장소의 `server/deploy/host/`에 있고, cron과 사람은 **`/srv/pmserver/bin/`의 사본**을 부른다(저장소 클론이 아니다). 고치면 다시 설치한다.

```bash
install -m 755 server/deploy/host/{backup_hourly.sh,deploy.sh,offsite_backup.py} /srv/pmserver/bin/
install -m 644 server/deploy/host/crontab.PaperMeister /srv/pmserver/bin/
mkdir -p /data/pmserver/logs
(crontab -l; cat /srv/pmserver/bin/crontab.PaperMeister) | crontab -    # 처음 한 번. 붙인 뒤 crontab -l 로 다른 줄 확인
```

`.env.django`에 `PMSERVER_EXPECT_BACKUPS=1`이 있어야 `/healthz`가 백업을 본다.

### 배포 — `bin/deploy.sh X.Y.Z`

1. 이미지가 이 호스트에 있는지 본다(`build.sh`가 만든다).
2. worker를 멈추고(지금 패스를 마친다) 지금 버전으로 **배포 전 사본**을 뜬다(`backup/pre_deploy/`, 20개). worker가 쓰는 동안에는 SQLite 온라인 백업이 쓸 때마다 처음부터 다시 시작해 끝나지 않는다(0.22.2 배포 때 10분 넘게 돌았다). 실패하면 worker를 다시 켜고 배포하지 않는다. 성공하면 3의 `up -d`가 새 버전으로 켠다.
3. `.env`의 `IMAGE_TAG`만 고치고(다른 줄은 건드리지 않는다) `docker compose up -d`.
4. smoke: 90초 안에 `/healthz`가 새 버전(web·worker 둘 다), DB ok, 무결성 깃발 없음이어야 한다. 아니면 되돌릴 명령을 알려 주고 실패로 끝난다.

되돌리기는 `bin/deploy.sh <이전 버전>`이다. 새 버전의 마이그레이션이 스키마를 바꿨다면 그 배포 전 사본을 되살려야 한다(아래).

## 백업 (.guides/web/data-safety.md)

| 갈래 | 언제 | 어디 | 보관 |
|---|---|---|---|
| 시간별 | cron 매시 :50, `bin/backup_hourly.sh` → 컨테이너 안 `manage.py backup_db` | `/data/pmserver/db/backup/hourly/` | 24개(하루치) |
| 배포 전 | `deploy.sh` | `…/backup/pre_deploy/` | 20개 |
| 손으로 | `bin/backup_hourly.sh --kind manual --note <말>` | `…/backup/manual/` | 사람이 지운다 |
| 일별 NAS | cron 01:20, `bin/offsite_backup.py --prune --files` | `/nfs/temp-share/PaperMeister/server-backup/{db,blobs,ocr_json}` | DB는 7일 전부·30일까지 주 1개·그 뒤 달 1개. PDF·OCR JSON은 지우지 않는다 |

- 사본은 SQLite online backup으로 뜨고, 파일 하나(`journal_mode=DELETE`)로 만든 뒤 **사본에** `integrity_check`와 문서 수를 본다. 통과해야 이름을 얻는다.
  실패하면 아무것도 정리하지 않고 `…_INTEGRITY_FAIL.corrupt` 하나와 `backup/INTEGRITY_FAIL` 깃발을 남긴다. 깃발은 사람이 보고 지울 때까지 `/healthz`를 degraded로 둔다.
- NAS로 가는 DB에서는 `django_session`을 지우고 VACUUM한다(세션 키가 곧 쿠키다). NAS는 누구나 읽는 공유 폴더다.
- 호스트는 살아 있는 DB를 열지 않는다. NAS 일은 검증된 시간별 사본만 읽는다(2시간 넘게 묵었으면 실패로 남긴다).
- `/healthz`의 `backup`: 시간별 2시간, NAS 2일을 넘기거나, 실패했거나, 깃발이 있으면 degraded다. 결과는 `backup/backup_status.json`·`offsite_status.json`, 로그는 `/data/pmserver/logs/`.
- 크기: DB 2.6 GB(시간별 사본 약 35초), 시간별+배포 전으로 최대 약 115 GB를 `/data`에 쓴다.

### 되살리기

```bash
cd /srv/pmserver && docker compose down
mv /data/pmserver/db/pmserver.sqlite3 /data/pmserver/db/pmserver.sqlite3.broken-$(date +%Y%m%d)   # -wal·-shm도 함께 옮긴다
cp /data/pmserver/db/backup/<갈래>/pmserver_<시각>.sqlite3 /data/pmserver/db/pmserver.sqlite3
docker compose up -d && curl -s http://127.0.0.1:8010/healthz
```

### PostgreSQL로 돌 때 (운영, devlog 156·158 — 위의 파일 복사 절차는 SQLite일 때만)

- `db` 서비스는 `.env`에 `COMPOSE_PROFILES=postgres`가 있을 때만 뜬다. `PMSERVER_PG_DATA`(자료, SSD), `PMSERVER_PG_PASSWORD_FILE`도 `.env`에, 앱이 쓰는 `PMSERVER_PG_HOST=db`·`PMSERVER_PG_PASSWORD`는 `.env.django`에 둔다.
- SQLite에서 옮기기: `manage.py import_sqlite <백업.sqlite3>`(devlog 157, 약 6분). 비어 있는 DB에만 들어가고, 모든 행을 원본과 맞춘 뒤에야 이름을 받는다.
- PostgreSQL 자료 폴더를 `db/`·`data/` 안에 두지 않는다 — entrypoint가 소유자를 바꿔 DB가 멈춘다.
- 사본은 `pmserver_<시각>.dump`와 `….dump.json`(줄 수·sha256) **두 파일이 한 벌**이다. 갈래·순환·NAS는 위와 같다. 세션은 들어 있지 않다.
- 매주 되살리기 연습(`bin/rehearse_restore.sh`): `/healthz`의 `backup.rehearsal`이 9일을 넘기면 degraded다.

```bash
cd /srv/pmserver
C="docker compose run --rm -T --no-deps web python manage.py"
$C restore_db /app/hostdb/backup/<갈래>/pmserver_<시각>.dump --into pmserver_back   # 서버가 도는 채로, 약 4분. 검사까지 한다
docker compose stop web worker assistant
$C restore_db --swap pmserver_back                                                  # 지금 DB는 pmserver_before_<시각>으로 남는다
docker compose up -d && curl -s http://127.0.0.1:8010/healthz
```

PDF·OCR JSON(`data/`)은 DB와 따로 산다. NAS의 `blobs/`·`ocr_json/`는 같은 구조이므로 잃은 것은 거기서 되돌린다.

