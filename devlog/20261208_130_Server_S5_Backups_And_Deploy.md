# 130 — 서버 S5: 백업·배포 동사·운영 계약 (2026-12-08)

[P01](./20261207_P01_Server_Version_Plan.md)의 S5다. 운영은 S1부터 이미 paleoserver에 있었으므로, S5에서는 남은 운영 조각을 채웠다.
공통 가이드 `.guides/web/`(data-safety·deployment·operations)를 따랐다. 서버 0.6.x.

`.guides` 링크가 이 체크아웃에 없었다(gitignore된 링크라 클론에 따라오지 않는다). 형제 프로젝트처럼 `../kopri-devdocs/guides`로 걸었다.

## 만든 것

- **`manage.py backup_db`**(`library/backup.py`)
  - SQLite online backup(4096쪽씩 끊어 써서 writer를 오래 막지 않는다)을 한다.
  - 사본을 `journal_mode=DELETE`로 바꿔 파일 하나로 만든 뒤, **사본에** `integrity_check`와 문서 수 > 0을 본다. 통과하면 이름을 얻고 시각순으로 순환한다(hourly 24 / pre_deploy 20 / manual 순환 안 함).
  - 실패하면 정리하지 않는다. `…_INTEGRITY_FAIL.corrupt` 하나와 `backup/INTEGRITY_FAIL` 깃발을 남기고 exit 1로 끝난다.
  - 깃발은 사람이 지울 때까지 남는다.
- **`deploy/host/`** — `/srv/pmserver/bin/`에 사본을 설치해 쓴다:
  - `backup_hourly.sh`: 버리는 web 컨테이너(`compose run --rm`) 안에서 `backup_db`를 돌린다. DB는 컨테이너 안에서만 연다(§14).
  - `offsite_backup.py`(호스트 python 표준 라이브러리만):
    - NAS 마운트를 확인하고, 2시간 안의 검증된 시간별 사본을 고른다.
    - 그 사본을 긁어 낸 복사본에서 `django_session`을 지우고 `VACUUM INTO`로 NAS에 `.part`를 쓴다. NAS 쪽에서 읽기 전용으로 검사한 뒤 rename한다. 같은 날 두 번째는 `.2`가 된다.
    - 나이로 계단식 정리한다.
    - `--files`면 PDF·OCR JSON을 `rsync --ignore-existing`으로 더하기만 한다.
  - `deploy.sh X.Y.Z`: 이미지 확인 → 배포 전 사본(실패하면 중단) → `.env`의 `IMAGE_TAG` 한 줄만 고침 → `up -d` → smoke(90초 안에 web·worker 새 버전, DB ok, 깃발 없음). 실패하면 되돌릴 명령을 알려 준다.
  - `crontab.PaperMeister`:
    - 매시 :50. 비킨 것: DiaRUGA·ForGIA :20·:25, GSM :40.
    - 매일 01:20. 비킨 것: ASM 02:10, phyloserver 03:00.
    - 모두 `flock`과 `timeout`을 건다.
- **`/healthz`**: `PMSERVER_EXPECT_BACKUPS=1`(운영 `.env.django`)일 때 `backup` 블록을 붙인다. 다음 중 하나면 degraded다.
  - 시간별 사본이 2시간을 넘김
  - NAS 사본이 2일을 넘김
  - 어느 한쪽이 실패
  - 깃발이 있음
  테스트·빌드 smoke·개발에서는 아무도 백업을 돌리지 않으므로 보지 않는다.
- **웹 수정**: PDF 탭이 "paleolab에서 연결을 거부했습니다"로 막혔다. Django 기본 `X-Frame-Options: DENY` 때문이었다. PDF 응답에만 `SAMEORIGIN`을 준다(0.6.1).
- `server/README.md`에 호스트 설치·배포·백업·되살리기 절을 더하고 운영 계약 표를 맞췄다.

## 운영에서 확인한 것

- 첫 시간별 사본: 2.60 GB, 문서 10,757, 31초(compose run 포함 33초). 파일 주인은 paleoadmin이고 `-wal`·`-shm`이 남지 않는다.
- `deploy.sh 0.6.1`(같은 버전 재시작): 배포 전 사본 45초, smoke까지 47초 걸렸다. `/healthz`에서 `offsite_never`만 남았다.
- **되살리기 연습**(data-safety §11, 이 계정에서 처음):
  - 시간별 사본을 버리는 디렉터리에 놓고 0.6.1 이미지를 띄웠다.
  - `/healthz` db ok, `Burgess Shale` 검색 상위 3개가 운영과 같았다. `/me`의 사용자·소스도 그대로였다. 끝나고 지웠다.
- 첫 NAS 사본은 29분 걸렸다.
  - DB 2.60 GB: VACUUM INTO 1분, NFS 위 integrity_check 4분
  - PDF 10,757개(58 GB): 21분
  - OCR JSON 10,756개: 3분
  - 다음부터는 새 파일만 간다.
  - NAS는 파일 권한을 777로 바꿔 버린다. umask 027이 듣지 않는다. 그래서 세션을 지우는 것이 실제 방어다.
- 17:50 cron이 처음 돌아 시간별 사본을 떴다. 그 뒤 `/healthz`가 `ok`다(hourly·offsite 둘 다 ok).
- cron 조각을 붙였다. 작업 줄이 14개에서 16개가 됐고 다른 프로젝트 줄은 그대로다. 붙이기 전 crontab은 scratchpad에 남겼다.

## 남은 것

- 공통 가이드 `operations.md` §9 cron 시간표에 PaperMeister 두 줄(:50, 01:20)을 더해야 한다. 가이드는 kopri-devdocs 저장소라 여기서 고치지 않았다.
- nginx `limit_req`(업로드·검색·crop)와 점검 깃발 → 503은 아직 없다. 내부망 몇 명이 쓰는 도구라 미뤘다.
- `/srv/pmserver/{db,data}.moved-20261208` 옛 자리는 사용자가 지우기로 정할 때까지 둔다.
- MVP의 마지막 조건: **내부망의 다른 PC에서 동기화 클라이언트로 한 소스를 동기화**하는 것. 가져온 jikhanjung Zotero 소스 위라면 처음 올릴 것이 0이어야 한다.
