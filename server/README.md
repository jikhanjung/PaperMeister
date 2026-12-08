# PaperMeister Server

PaperMeister의 서버 버전이다. Django + SQLite 서버(API, 최소 웹 화면, 파이프라인 워커)와 동기화 클라이언트(PaperMeister Sync)로 이루어진다.

- 계획: [`devlog/20261207_P01_Server_Version_Plan.md`](../devlog/20261207_P01_Server_Version_Plan.md). 지금은 **S0(골격)**까지 만들었다.
- 코어 로직은 저장소 루트의 `papermeister/`를 데스크톱과 나눠 쓴다. 복사하지 않는다.
- 역할 분담(12-08 결정): **이 저장소는 이미지를 만들어 push하는 데까지**만 한다. 운영은 paleoserver에서 한다.
- 운영 규약: `.guides/web/README.md`(비공개 공통 가이드, 심볼릭 링크로 참조만 한다).

```
server/
  backend/        Django 프로젝트 (manage.py, pmserver/, pipeline/, tests/)
  deploy/         Dockerfile · entrypoint.sh · build.sh · docker-compose.yml(paleoserver용 예시) · env.django.example
  requirements.txt / requirements.lock            이미지가 설치하는 것 (PyQt6·peewee 없음)
  requirements-dev.txt / requirements-dev.lock    + pytest
```

## 개발

```bash
python3.12 -m venv ~/venv/pmserver && . ~/venv/pmserver/bin/activate
pip install --require-hashes -r server/requirements-dev.lock

cd server/backend
python -m pytest                                   # 테스트 (in-memory DB)
DJANGO_DEBUG=1 python manage.py migrate            # 개발 DB: server/backend/.dev/
DJANGO_DEBUG=1 python manage.py runserver
DJANGO_DEBUG=1 python manage.py pipeline_worker    # 다른 터미널에서
```

의존성을 바꾸면 저장소 루트에서 `make lock`을 돌린다(데스크톱 lock과 함께 서버 lock도 만든다).

## 이미지 만들기 · push

```bash
server/deploy/build.sh 0.1.0              # test → 버전 커밋 → build → image smoke → push
server/deploy/build.sh 0.1.0 --no-push    # 로컬에서만 (버전 커밋 안 함)
```

- Docker Desktop이 떠 있어야 하고, **Settings → Resources → WSL integration**에서 이 배포판을 켜야 한다(WSL의 `docker` 명령).
- `docker login`이 되어 있어야 push된다. 이미지: `honestjung/papermeister-server:X.Y.Z`와 `:latest`.
- 작업 트리가 깨끗해야 한다(이미지가 어떤 커밋인지 알 수 있게). 버전은 `server/backend/pmserver/version.py` 한 곳이고,
  build.sh가 `Bump server version to X.Y.Z` 커밋을 만든다. 데스크톱 릴리스의 `vX.Y.Z` 태그와는 별개다.
- pytest는 `PYTHON`(기본 `python3`)으로 돈다. 위 개발 venv를 켜고 돌리거나 `PYTHON=~/venv/pmserver/bin/python`을 준다.
- image smoke는 다음을 본다. 하나라도 실패하면 push하지 않는다.
  - web `/healthz`가 `ok`이고 버전이 맞는다.
  - worker 한 바퀴가 돈다.
  - 코어가 Qt·peewee 없이 import된다.
  - DB 마운트 없이 띄우면 거부한다(exit 64).
  - 마운트가 있으면 그 주인 uid로 쓴다.

## 운영 계약 (paleoserver가 알아야 할 것)

| 항목 | 내용 |
|---|---|
| 역할 | 컨테이너 인자 `web`(migrate 후 gunicorn :8000) / `worker`(web의 migrate를 기다린 뒤 `pipeline_worker`). 그 밖의 인자는 서비스 사용자로 그대로 실행한다(예: `python manage.py createsuperuser`) |
| 마운트 | `/app/hostdb` ← DB **디렉터리**(SQLite + WAL), `/app/data` ← PDF·OCR JSON·잘라 낸 그림·워커 잠금. **없으면 시작을 거부한다** |
| 사용자 | 컨테이너는 `/app/hostdb` 주인 uid로 돈다(`APP_RUN_UID`로 바꿀 수 있다). root 소유면 거부한다. 호스트에서 `db/`와 `data/`를 서비스 사용자로 만든다 |
| 환경 변수 | `deploy/env.django.example` 참조. 필수는 `DJANGO_SECRET_KEY`와 `DJANGO_ALLOWED_HOSTS`다 |
| 포트 | 컨테이너 8000. compose 예시는 `127.0.0.1:8010`에 묶는다. 내부망에 바로 열려면 `BIND_ADDR` |
| 정적 파일 | 이미지 안에 있고 WhiteNoise가 낸다. 프록시는 그냥 넘기기만 하면 된다 |
| `/healthz` | 인증 없음. `{"status": "ok" \| "degraded" \| "unhealthy", "version", "role", "db", "worker": {"state", "age_s", "version"}}`. `degraded`도 200이다(워커가 없거나 멈췄거나 2분 넘게 조용하거나 web과 버전이 다를 때). `unhealthy`는 503 |
| 워커 멈춤 | `data/pipeline.stop`을 만들면 멈추고, 지우면 다시 돈다. 멈춘 동안에도 heartbeat는 계속 쓴다 |
| 일회성 명령 | `docker compose run --rm web python manage.py …`로 돌린다(entrypoint를 거쳐 서비스 uid로 돈다). `docker compose exec`는 기본이 root라 root 소유 WAL 파일을 남길 수 있다. 남아도 다음 시작 때 entrypoint가 주인을 되돌린다 |
| 마이그레이션 | web 컨테이너가 시작할 때만 한다. 호스트에서 `manage.py migrate`를 돌리지 않는다 |
| 업데이트 | `.env`의 `IMAGE_TAG`를 바꾸고 `docker compose pull && docker compose up -d`. web과 worker는 **같은 태그로 함께** 올린다(다르면 `/healthz`가 degraded) |
