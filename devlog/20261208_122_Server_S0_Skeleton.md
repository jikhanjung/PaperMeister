# 122 — 서버 S0: Django 골격, 이미지, build.sh (2026-12-08)

[P01 서버 계획](./20261207_P01_Server_Version_Plan.md)의 S0이다. 처리 단계는 아직 하나도 없다. 대신 이후 단계가 올라갈 바닥을 만들었다.
웹과 워커 두 역할, 그 둘을 보는 `/healthz`, 이미지, 그리고 이미지를 검사하고 push하는 스크립트다.

## 사용자 결정 (12-08)

계획의 결정 1~3을 받았다. 계획 문서 본문도 이에 맞춰 고쳤다.

- **운영은 paleoserver에서 한다.** 이 저장소는 Docker 이미지를 만들고 push하는 데까지만 한다.
- **접근은 연구소 내부망만**이다(tier B).
- **인증은 사용자 ID만** 받는다. 몇 명만 제한적으로 쓰기 때문이다.
  - 그래서 계획에서 토큰 모델과 `auth/token` 경로를 뺐다. API는 `X-PM-User` 헤더를 쓰고, 웹은 ID만 받는 로그인 폼을 쓴다. 등록되지 않은 ID는 거부한다.
  - 잘못된 ID나 망가진 스냅샷이 남의 트리를 지우지 않도록, 항목을 절반 넘게 지우는 스냅샷은 `allow_mass_removal` 없이 거부하기로 했다(S2).
- 이 결정으로 확인할 것이 생겼다(S3 전에):
  - paleoserver에서 ocrserver의 wrapper·Qwen·도판 서버에 닿는가.
  - paleoserver에서 NAS 라이브러리 사본이 보이는가.
  - paleoserver에 디스크가 충분한가.

## 만든 것

| 파일 | 내용 |
|---|---|
| `server/backend/pmserver/settings.py` | 배포마다 다른 값은 모두 환경 변수로 받는다. `DJANGO_SECRET_KEY`가 없으면 운영 모드에서 시작하지 않는다. 프로세스마다 다른 키가 생기면 gunicorn 워커끼리 세션이 갈리기 때문이다. SQLite는 WAL, busy timeout 20 s, `transaction_mode="IMMEDIATE"`, `synchronous=NORMAL`이다. 정적 파일은 WhiteNoise로 낸다 |
| `pmserver/health.py` | `/healthz`. 상태는 `ok` / `degraded`(200) / `unhealthy`(503) 셋이다. 워커가 없거나, 멈췄거나, 2분 넘게 조용하거나, **web과 버전이 다르면** degraded다. 쿼리는 인덱스 하나만 쓰고, 오류는 클래스 이름만 낸다 |
| `pipeline/models.py` | `WorkerHeartbeat`(name, state, beat_at, version, pid, host) |
| `pipeline/management/commands/pipeline_worker.py` | 워커 루프. `<data>/pipeline_worker.lock`(flock)으로 한 인스턴스만 돈다. `<data>/pipeline.stop`이 있으면 멈춤 상태로 heartbeat만 쓴다. SIGTERM을 받으면 지금 바퀴를 끝내고 `stopped`를 남긴 뒤 나간다. `--once` 옵션이 있다. 단계는 S3부터 `run_pass`에 붙는다 |
| `server/backend/tests/` | 11개: healthz 7(워커 없음·정상·멈춤·조용함·멈춰 나감·버전 다름·GET만), 워커 3(한 바퀴·멈춤·두 번째 인스턴스 거부), 코어 import 1 |
| `server/deploy/Dockerfile` | 다단계 빌드다. 의존성은 `requirements.lock`을 `--require-hashes`로 설치한다. 기관 CA 묶음은 BuildKit secret으로 선택적으로 받는다. 코어 `papermeister/`와 `backend/`를 싣는다. collectstatic은 빌드 때 한다. OCI 라벨에 버전과 커밋을 넣는다. 빌드 컨텍스트는 저장소 루트이고, 들어갈 것은 `Dockerfile.dockerignore`의 허용 목록으로 정한다 |
| `server/deploy/entrypoint.sh` | `web`은 migrate 후 gunicorn을, `worker`는 `migrate --check`가 통과할 때까지 기다린 뒤 워커를 띄운다. 그 밖의 인자는 서비스 사용자로 그대로 실행한다. 아래 두 가드가 있다 |
| `server/deploy/build.sh` | test → 버전 커밋 → build → image smoke → push. 아래 참조 |
| `server/deploy/docker-compose.yml`, `env.django.example` | paleoserver용 예시. web과 worker는 같은 이미지·같은 태그를 쓰고, `./db` → `/app/hostdb`, `./data` → `/app/data`를 마운트한다 |
| `server/requirements*.txt`·`.lock` | Django 5.2.20(LTS), DRF 3.18.3(S1부터 쓴다), gunicorn 27.0.1, whitenoise 6.12.0, 코어용 requests·platformdirs·pypdfium2·Pillow. **PyQt6와 peewee는 없다** |
| `.github/workflows/server.yml` | `server/**`나 `papermeister/**`가 바뀌면 서버 lock만 설치하고 pytest와 `makemigrations --check`를 돌린다 |
| `Makefile`, `security.yml`, `dependabot.yml`, `dependabot-lock-refresh.yml` | `make lock`·`lock-check`·`lock-upgrade`가 서버 lock도 다룬다(Linux 전용으로 resolve). pip-audit은 서버 lock도 검사한다. Dependabot은 `/server`도 보고, lock 갱신 워크플로가 서버 lock도 커밋한다 |
| `pyproject.toml` | ruff `src`에 `server/backend`를 넣어 `pmserver`·`pipeline`을 first-party로 정렬한다. 서버 테스트는 S101, 마이그레이션은 RUF012·E501을 뺀다 |

### entrypoint의 두 가드

1. **마운트가 없으면 시작하지 않는다(exit 64).**
   - `DATABASE_PATH`가 `/app/hostdb` 아래인데 그 디렉터리가 이미지와 같은 파일시스템이면 마운트가 없는 것이다. `stat -c %d`로 비교한다.
   - 그대로 시작하면 Django가 컨테이너 안에 빈 DB를 만들고, `/healthz`도 ok라고 답한다. 공통 가이드의 "빈 디렉터리 함정"이다. `/app/data`도 같은 방식으로 본다.
2. **root로 돌지 않는다.**
   - root로 시작해 디렉터리를 만들고, 주인이 다른 파일만 고친 뒤(`find ! -uid … -exec chown`), `/app/hostdb` 주인 uid로 gosu한다. 형제 프로젝트의 방식을 따랐다.
   - 마운트가 root 소유면 거부하고 호스트에서 chown하라고 알린다. 형제 프로젝트는 이 경우 root로 남지만, 새 프로젝트에 그 길을 열어 둘 이유가 없다.

### build.sh

- **작업 트리가 깨끗해야 시작한다.** 이미지가 어떤 커밋인지 알 수 있어야 하기 때문이다. `--allow-dirty`로 만든 것은 push하지 않는다.
- 버전은 `pmserver/version.py` 한 곳에 있다. 커밋할 때는 그 파일만 커밋한다(`git commit -- <file>`).
  - `--no-push`이면 커밋하지 않고, 끝날 때 파일을 되돌린다.
  - 태그는 만들지 않는다. 데스크톱 `release.yml`이 `v*` 태그에 반응하기 때문이다.
- image smoke는 모든 검사를 **컨테이너 안에서** 돌린다. WSL과 Docker Desktop 사이 포트 포워딩에 기대지 않기 위해서다. 보는 것:
  - web `/healthz`가 `ok`이고 이미지 버전과 맞는다.
  - `pipeline_worker --once`가 uid 1000으로 돈다. root로 돌리면 root 소유 WAL이 남는다.
  - 코어 6개 모듈이 Qt·peewee 없이 import된다.
  - DB 마운트 없이 띄우면 64로 거부한다.
  - 임시 디렉터리를 마운트하면 DB 파일이 그 디렉터리 주인 uid로 생긴다.
- push한 뒤 digest를 출력한다. 배포 기록에 쓰는 값이다.

## 확인한 것

- 서버 테스트 11/11 통과. `makemigrations --check` 변화 없음. `ruff check .` 통과. `make lock-check` 통과(루트 lock은 바뀌지 않았다).
- 임시 venv에 서버 lock만 설치하고, 실제 SQLite 파일로 다음을 돌렸다.
  - migrate → `migrate --check` 통과, `PRAGMA journal_mode` = `wal`.
  - `pipeline_worker --once` → heartbeat `running 0.0.0`.
  - gunicorn → `/healthz`가 `{"status": "ok", … "worker": {"state": "running", "age_s": 3, "version": "0.0.0"}}`를 돌려줬다.
  - `check --deploy`는 경고 5개를 냈다. 4개는 TLS 관련이다(HSTS, SSL redirect, secure 쿠키 둘). 내부망 HTTP라 예상한 것이고, 쿠키 쪽은 `DJANGO_BEHIND_TLS_PROXY`로 켤 수 있다.
    나머지 1개는 시험에 쓴 짧은 키 때문이다.
- 코어 import 테스트를 처음 돌렸을 때 `paths.py`의 `platformdirs`가 빠져 있었다. 서버 requirements에 넣었다. 이 테스트가 있어야 하는 이유를 바로 보여 준 셈이다.
  - 같이 드러난 import 부작용: `biblio.py`는 import할 때 로그 파일을 연다(FileHandler, delay 없음). 그래서 `logs/`가 미리 있어야 한다.
    `ocr.py`는 import할 때 그 디렉터리를 만든다. 이미지에서는 entrypoint가 `$PAPERMEISTER_DATA_DIR/logs`를 만든다. 진입점으로 옮기는 일은 S6에서 한다.

## 아직 안 된 것

- **이미지를 아직 한 번도 빌드하지 않았다.** Docker Desktop이 꺼져 있었다(`dockerDesktopLinuxEngine` 파이프 없음).
  게다가 WSL에 `docker` 명령이 없다(WSL integration이 꺼져 있다). 그래서 Dockerfile, entrypoint, build.sh의 smoke는 문법 검사만 했다. S0의 완료 기준인 "컨테이너에서 `/healthz`가 ok"는 아직 확인되지 않았다.
  필요한 것: Docker Desktop 켜기 → Settings → Resources → WSL integration에서 이 배포판 켜기 → `docker login`(push할 때) →
  `server/deploy/build.sh 0.1.0 --no-push`로 먼저 확인한다.
- build.sh의 pytest는 `PYTHON`(기본 `python3`)으로 돈다. WSL 시스템 python에는 Django가 없으므로 서버 venv가 필요하다(`server/README.md` "개발").

## 다음

- Docker가 켜지면 `build.sh 0.1.0 --no-push`로 S0을 닫는다.
- S1: Document·Source·Collection·Item 모델, ID 인증(`X-PM-User`, 웹 ID 로그인, `manage.py adduser`), `blobs/` 저장, lookup·PUT blob·uploads·documents(all/mine).
