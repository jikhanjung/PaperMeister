# 156 — PostgreSQL 백업과 되살리기 (P01 3단계)

[P01](./20261216_P01_Server_PostgreSQL_Plan.md) 3단계. 운영은 SQLite 그대로이고 **SQLite 쪽 백업은 바뀐 것이 없다.** PostgreSQL로 돌 때만 아래가 쓰인다. 아직 배포·설치하지 않았다.

## 사본 (`library/pgbackup.py`, 명령은 그대로 `manage.py backup_db`)

- `pmserver_<시각>.dump`(pg_dump custom, zstd)와 `….dump.json`(표마다의 줄 수 + sha256) 두 파일.
- 줄 수는 **덤프와 같은 스냅샷**에서 센다(`pg_export_snapshot`). 그다음 사본을 끝까지 읽어 줄 수를 맞춘다 — 잘린 덤프, 빠진 표는 통과하지 못한다. 끝이 잘린 것과 한 줄 모자란 것을 테스트로 확인했다.
- 세션은 처음부터 넣지 않는다. 되살리면 다시 로그인한다. NAS로 보낼 때 지우는 일이 없어졌다.
- 검색 열(`fts`·`fts_words`)도 들어가지 않는다 — 생성 열이라 되살릴 때 다시 계산된다. 그래서 작다.
- 순환·깃발·상태 파일·`/healthz`는 SQLite와 같은 코드다.

## 되살리기 (`manage.py restore_db`)

- **있는 DB에는 쓰지 않는다.** 새 DB를 만들어 넣고, 줄 수·색인·검색·시퀀스를 검사한다. 실패하면 만들던 DB를 지운다.
- `--swap`이 이름을 맞바꾼다. 옛 DB는 `pmserver_before_<시각>`으로 남는다. 접속이 하나라도 있으면 거절한다.
- 본문은 연결 6개로 나눠 넣는다(`copy_in`). 검색 열 계산이 되살리기의 거의 전부이고 한 갈래면 약 13분이다.
- **인자 없이 부르면 연습**이다: 최신 시간별 사본을 임시 DB에 되살려 검사하고 지운다. 주 1회 cron(`host/rehearse_restore.sh`), `/healthz`가 9일을 넘기면 degraded(`rehearsal_stale`). `.guides/web/data-safety.md` §11이 "실제로 되살려 본 프로젝트가 없다"고 적은 자리다.

## 잰 것 (운영 자료 전체, 줄 수 모두 같음)

| | SQLite(지금) | PostgreSQL |
|---|---|---|
| 시간별 사본(검사 포함) | 57~78초 | **20초** (본문을 쉬지 않고 쓰는 중 36초) |
| 사본 크기 | 3.86 GB | **0.67 GB** |
| 되살리기 | 파일 복사 1~2분 | 검사까지 **4분 5초**(DB를 멈추지 않고 만들고, 멈추는 것은 이름을 바꿀 때뿐) |

- 사본을 뜨는 동안 쓰기가 막히지 않는다(최대 4초 기다린 쓰기가 있었다). 배포 때 워커를 먼저 멈추는 까닭도 없어진다 — `deploy.sh`는 6단계에서 고친다.
- SQLite 사본에서 PostgreSQL로 통째로 옮기는 데 **5분 13초**(임시 스크립트, 12개 표). 4단계 이전 명령의 밑그림이다.

## 나머지

- 이미지에 `postgresql-client-18`(PGDG). 서버와 주 버전을 같이 올려야 한다(`Dockerfile`·compose의 `postgres:18`).
- `docker-compose.yml`: `db` 서비스, `profiles: ["postgres"]`라 `.env`에 `COMPOSE_PROFILES=postgres`가 있어야 뜬다. 자료는 `PMSERVER_PG_DATA`(paleoserver는 SSD `/data2`), 사본은 지금처럼 `/data`.
- `offsite_backup.py`: `.dump`는 그대로 복사하고 NAS에서 다시 읽어 sha256을 맞춘다. 호스트에 PostgreSQL 도구가 필요 없다.
- 테스트: SQLite 360(11 건너뜀), PostgreSQL 371. CI에 PostgreSQL 18 클라이언트를 넣어 백업 테스트가 건너뛰어지지 않는다.

## 남은 것 (5단계에서)

- 호스트에 새 스크립트·compose·cron 한 줄 설치.
- 전환 뒤에도 남는 `.sqlite3` 사본은 저절로 정리되지 않는다(순환은 지금 쓰는 종류만 센다). 사람이 지운다 — 되돌릴 사본이라 일부러 그렇다.
