# P01. 서버 DB를 PostgreSQL로 — 계획

2026-12-16. 사용자 의견("서버 DB는 mysql이나 pgsql로 바꾸는 게 좋겠어")에서 나온 계획. **아직 아무것도 바꾸지 않았다.** 대상은 서버(`server/`)뿐이고, 데스크톱 앱은 SQLite 그대로다.

## 왜

- SQLite는 한 번에 한 곳만 쓴다. 지금 web·worker·assistant·백필 스크립트(`review_ocr`)·관리 명령이 한 파일에 쓴다.
- 12-15 16:53과 12-16 00:01에 `database is locked`(20초 대기를 넘김)로 워커가 죽었다. 누가 잠금을 쥐었는지는 밝히지 못했다. 0.29.7부터는 죽지 않고 다음 차례에 다시 하므로 **급한 일은 아니다.**
- 배포 전 백업은 워커를 멈춰야 끝난다(쓰는 이가 있으면 온라인 백업이 처음부터 다시 한다). 정시 백업도 46~319초로 들쭉날쭉하다.
- `Document`·`Passage`·`Figure`·`FigureEntry`에 열을 더하면 Django가 표를 다시 만들며 검색 트리거를 잃는다(149). PostgreSQL에는 이 함정이 없다.

## 왜 PostgreSQL인가 (MySQL이 아니라)

- 전문 검색에 맡길 수 있는 것이 많다: 구절·접두어·AND/OR/NOT, 악센트 무시(`unaccent`), BM25 확장.
- 마이그레이션(DDL)이 트랜잭션 안에서 되돌려진다. MySQL은 중간에 실패하면 반쯤 바뀐 채 남는다.
- MySQL의 장점은 하나다: phyloserver가 이미 쓰고 있어 운영 경험이 있다. 검색 때문에 PostgreSQL을 고른다.

## 지금 (12-16 운영 DB에서 잼)

- 3.83 GB. 큰 것: `library_passage` 2.21 GB(440,212행, 18.2억 자), `passage_fts` 0.77 GB, `library_reference` 0.25 GB(583,811행), `library_figure` 0.25 GB(206,299행), `figureentry` 406,609행, `figurepanel` 388,813행.
- 검색(한 번씩 잼, 상위 50편): `trilobite` 3.14초(첫 실행), `"Burgess Shale"` 0.32, `Redlichi*` 0.39, `трилобиты` 0.34, `Novák` 0.11, `삼엽충` 0.07초.
- paleoserver: 메모리 62 GB(여유 46), CPU 12, 데이터 디스크 여유 4.2 TB. 운영 자원은 넉넉하다.

### SQLite에 묶인 곳

| 곳 | 무엇 |
|---|---|
| `library/search.py` | 본문·제목 검색: `MATCH`, `bm25()`, `snippet()`, 문법 오류면 구절로 다시 |
| `assistant/tools.py` | 도판·항목 검색(같은 함수들), 도구 설명에 "SQLite FTS5 문법" |
| `library/migrations/0003`, `0007` | FTS5 표 4개와 트리거 12개 |
| `library/backup.py`, `host/offsite_backup.py`, `host/deploy.sh` | 온라인 백업 API, `integrity_check`, 세션 지운 `VACUUM INTO` |
| `pmserver/settings.py`, `settings_test.py` | 엔진·WAL·`IMMEDIATE` |
| `library/importer.py` | 데스크톱 사본(SQLite)을 읽는 쪽 — **그대로 둔다** |

## 옮길 때 걸리는 것

1. **NUL 글자(`\x00`)**: PostgreSQL의 text·jsonb는 받지 않는다. 지금 자료에 있다 — `passage.text` 1,098행, `reference.raw_text` 392, `reference.title` 52, `reference.container` 31, `reference.authors_json` 17, `figure.caption_hint` 65. 지우는 규칙을 정하고, **새로 들어오는 OCR·LLM 답에서도 저장 전에** 걸러야 한다.
   - OCR JSON 파일은 원본이니 고치지 않는다. 검토 교정의 위치(`offset`)도 JSON 기준이라 영향이 없다.
2. 다른 자료 문제는 없었다: 길이를 넘긴 글자 열 0, 정수 열의 다른 형 0, 깨진 외래 키 0.
3. **동시에 쓰기가 되면 드러나는 것**: 지금은 쓰기 트랜잭션이 처음부터 잠금을 쥐어(`IMMEDIATE`) 트랜잭션끼리 줄을 선다. PostgreSQL에서는 겹친다. 읽고 고쳐 쓰는 자리 — `StageRun.data`(JSON), `_replace_passages`(지우고 넣기), 동기화 — 를 훑어 `select_for_update`나 유일 제약을 건다.
4. **시퀀스**: id를 그대로 옮긴 뒤 시퀀스를 맞춘다(안 맞추면 첫 INSERT가 충돌).
5. **정렬**: 글자 정렬 순서가 다르다(목록 순서). 정렬 규칙을 정해 고정한다.

## 검색 — 가장 큰 일, 그래서 첫 단계

지금 동작을 기준으로 세 방법을 비교한다.

| | 방법 | 장점 | 걱정 |
|---|---|---|---|
| A | 내장 전문 검색(`tsvector`, `simple` + `unaccent`, GIN) + `ts_rank_cd`, `ts_headline` | 확장 없음 | BM25가 아니라 순위가 달라진다. 문법을 옮겨야 한다 |
| B | 찾기는 A, 순위는 BM25 확장 | 순위가 지금에 가깝다 | 확장을 넣은 이미지를 관리해야 한다 |
| C | 자료는 PostgreSQL, 검색 색인만 FTS5 파일(언제든 다시 만드는 파생물) | 문법·순위·snippet이 지금 그대로 | 본문이 두 벌, 색인을 맞추는 일이 생긴다 |

- 내장 검색의 한도(공식 문서): `tsvector` 하나 1 MB 미만, 위치는 16,383에서 잘리고, 한 단어의 위치는 256개까지. 쪽 단위 본문이라 대부분 괜찮지만 긴 쪽에서는 구절 검색이 새는 수가 있다 — 10만 자 넘는 쪽 5개, 2만 자 넘는 쪽 107개(최대 407,460자).
- BM25 확장 후보(검색 한 번으로 본 것, **1단계에서 각 저장소로 확인할 것**):
  - `pg_textsearch`(PostgreSQL 라이선스, 1.0 나옴): 구절을 단어 묶음으로 본다는 비교 글이 있다 → 찾기는 A로 하고 순위만 맡긴다. 지원하는 PostgreSQL 버전은 글마다 다르다.
  - `pg_search`(ParadeDB): 구절·접두어를 지원한다고 하나 **AGPL-3.0**이다. 이 저장소는 AGPL을 걷어낸 적이 있다(R03) — 쓰지 않는 쪽으로 둔다.
- 쪼개기: 지금 `unicode61`은 악센트를 무시하고 어간을 줄이지 않는다. A도 `simple`(어간 없음)로 맞춘다. 한국어는 지금도 띄어쓰기 단위라 "삼엽충"이 "삼엽충의"를 못 찾고 `삼엽충*`로 찾는다 — 같게 유지하는 것이 기준이고, 개선은 따로 한다.

**비교 시험**: 사용자가 실제로 쓸 검색어 50개쯤(학명, 구절, 접두어, 인명 악센트, 한국어·러시아어·중국어·일본어, AND/OR/NOT, 문법 오류, 표본 번호). 방법마다 ① 찾은 문서 집합이 지금과 같은가 ② 상위 10편이 얼마나 겹치는가 ③ 시간 ④ 색인 크기·만드는 시간. 다른 것은 눈으로 보고 낫다·못하다를 적는다.

**통과 기준(제안)**: 문서 집합 차이는 모두 설명할 수 있을 것, 상위 10편 겹침이 낮은 검색어는 사용자가 보고 받아들일 것, 흔한 검색어가 지금보다 느리지 않을 것. A로 충분하면 A, 순위가 나쁘면 B, 둘 다 아니면 C.

## 단계

| | 하는 일 | 운영에 닿나 | 다음으로 가는 조건 |
|---|---|---|---|
| 1 | 검색 비교: 백업 사본을 시험용 PostgreSQL 컨테이너에 넣고 A·B·C 시험 | 아니오 | 방법 결정(**사용자**) |
| 2 | 코드: 검색을 한 모듈 뒤로 모으고 두 DB에서 돌게, NUL 거르기, 동시 쓰기 점검, 테스트를 두 DB로 | 배포는 하되 여전히 SQLite | 두 DB에서 테스트 통과 |
| 3 | 백업·복구: `pg_dump` 기반 정시·배포 전·외부 백업, 되살리기 연습 | 아니오 | 되살린 DB의 행 수·검색이 같음 |
| 4 | 이전 예행: 최신 백업으로 처음부터 끝까지, 시간 재기. 시험 서버로 띄워 며칠 써 보기 | 아니오 | 비교 검사 모두 통과 |
| 5 | 전환 | **예** | **사용자 승인** |
| 6 | 안정되면 SQLite 코드(서버 쪽) 걷어내기 | 배포 | 2주 이상 문제없음 |

- **2단계의 NUL 거르기와 동시 쓰기 점검은 DB를 바꾸지 않더라도 쓸모가 있다.**
- 백필(약 12,400편, 여러 주)은 기다리지 않아도 된다. 진행 위치가 DB에 있어 전환 때 멈췄다 이으면 된다.

### 전환 (5단계)

1. 점검 페이지 → 워커·백필·assistant·web 멈춤 → 마지막 SQLite 백업.
2. 이전 명령(새로 만든다): 모델 순서대로 묶음 COPY, NUL 거르기, 시퀀스 맞추기, 색인은 자료를 넣은 뒤에.
3. 검사: 표마다 행 수, 표본 행의 해시(거른 NUL은 따로 셈), 외래 키, 비교 시험의 검색어 다시.
4. 켜고 smoke → 점검 해제. 멈추는 시간은 4단계에서 잰 값으로 알린다.

**되돌리기**: 옛 SQLite 파일은 읽기 전용으로 남긴다. 점검을 풀기 전이면 설정만 되돌리면 된다. 푼 뒤에는 그사이 쓴 것을 잃으므로, 푼 뒤의 문제는 되돌리기보다 고치는 쪽을 먼저 본다.

### 운영 모양

- `postgres` 컨테이너를 compose에 더한다. 버전을 고정하고, 포트는 밖에 열지 않으며, 자료는 `/data/pmserver/pg`. 비밀번호는 `.env.django`와 같은 방식(600, 저장소 밖).
- 백업(`.guides/web/data-safety.md`의 원칙 그대로): `pg_dump -Fc` 매시간 → 목록 읽기로 확인, **하루 한 번은 빈 DB에 실제로 되살려** 행 수를 센다. NAS 사본에는 `django_session` 자료를 넣지 않는다(`--exclude-table-data`). `/healthz`의 백업 나이 검사는 그대로.
- PostgreSQL 주 버전을 올릴 때는 덤프·되살리기가 필요하다. 새로 생기는 운영 일이다.
- 워커·web이 쓰는 이미지에 드라이버(`psycopg`)를 더하고 lock을 다시 만든다.

## 정할 것 (사용자)

1. 1단계(검색 비교)를 시작할지. 운영은 건드리지 않고, paleoserver에 시험 컨테이너 하나와 디스크 10 GB쯤을 쓴다(어림).
2. 비교에 넣을 검색어 — 평소 쓰시는 것이 있으면 가장 좋다. 없으면 만들어 보여 드린다.
3. 방법(A·B·C)은 1단계 결과를 보고 정한다.

## 참고

- PostgreSQL 전문 검색의 한도: <https://www.postgresql.org/docs/current/textsearch-limitations.html>
- pg_textsearch 1.0: <https://www.postgresql.org/about/news/pg_textsearch-v10-3264>
- pg_search와 pg_textsearch 비교(제3자 글): <https://particula.tech/blog/pg-search-vs-pg-textsearch-bm25-postgres>, <https://osrepos.com/compare/paradedb-paradedb-vs-timescale-pg_textsearch>
