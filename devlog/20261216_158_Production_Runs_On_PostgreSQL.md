# 158 — 운영이 PostgreSQL로 옮겨졌다 (P01 5단계, 서버 0.32.0)

12-16 16:14:44. 예행([157](./20261216_157_Moving_To_PostgreSQL_Rehearsed.md))의 검사가 모두 통과하자 사용자가 "바로 전환하자"고 정했다(시험 서버를 며칠 써 보는 일은 건너뜀).

| 시각 | |
|---|---|
| 16:03:54 | 점검 화면, 워커·assistant·web 멈춤(답변 중인 질문 없음) |
| 16:05:14 | 마지막 SQLite 백업(`backup/manual/…_last-sqlite.sqlite3`) |
| 16:14:25 | `import_sqlite` 끝 — 9분 7초, 표 31개 2,215,410행이 모두 같음 |
| 16:14:44 | 0.32.0, 점검 해제. **멈춘 시간 10분 50초** |

- 예행(5분 41초)보다 오래 걸렸다: 원본이 하드디스크(`/data`)에 있었다. 예행 때는 SSD에 두고 읽었다(다른 작업의 부하도 있어 따로 재지는 않았다).
- 실패하면 점검을 풀기 전에 설정을 되돌리고 SQLite로 다시 켜는 스크립트로 돌렸다. 쓰일 일은 없었다.

## 바뀐 뒤 확인한 것

- 6분 동안 OCR 6·검토 13·Info 5·References 5·도판 6건이 새 DB에서 끝났다. 잠금·오류 로그 없음. 백필도 이어 돈다.
- 검색(권한까지 거친 전체 시간): `trilobite` 0.85초, `삼엽충` 0.11초, `Olenellus` 0.16초. MCP 검색도 된다.
- 첫 시간별 백업 31초·0.68 GB(직전 SQLite 백업은 부하 속에서 **811초**·3.88 GB), 되살리기 연습 5분 5초, NAS 사본 성공. `/healthz` ok.
- **아직 못 본 것**: 실제 사용자의 assistant 대화, 업로드.

## 호스트

- `/srv/pmserver`: compose에 `db`, `.env`에 `COMPOSE_PROFILES=postgres`·`PMSERVER_PG_DATA=/data2/pmserver/pg`, `.env.django`에 `PMSERVER_PG_*`, `.pg_password`(600). 전환 전 설정은 `*.bak-20261216-sqlite`.
- cron에 일요일 02:50 되살리기 연습을 더했다.
- 옛 DB는 `/data/pmserver/db/pmserver.sqlite3.before-postgres-20261216`(읽기 전용). **SQLite로 되돌리면 16:04 뒤에 쓴 것을 잃는다** — 고치는 쪽을 먼저 본다.
- 시험 서버와 시험 자료는 지웠다.

## 남은 것

- 2주 이상 문제없으면 6단계: 서버의 SQLite 코드 걷어내기.
- 사람이 지울 것(안정된 뒤): `backup/{hourly,pre_deploy,manual}`의 `.sqlite3`(순환은 `.dump`만 센다, 약 170 GB), 옛 DB 파일.
- `deploy.sh`는 아직 백업 전에 워커를 멈춘다. PostgreSQL에서는 필요 없지만 해롭지도 않다.
