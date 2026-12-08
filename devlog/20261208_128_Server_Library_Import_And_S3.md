# 128 — 서버: NAS 라이브러리 가져오기와 S3(파이프라인·OCR·검색) (2026-12-08)

[P01](./20261207_P01_Server_Version_Plan.md)의 "기존 라이브러리 가져오기"와 S3다. 서버 0.4.1 운영 중이다.

## 가져오기 — `manage.py import_library`

사용자 결정(12-08): NAS 사본을 **jikhanjung의 것으로** 그대로 들여온다. 동기화 시험은 이미 했으므로 이렇게 한다.
계획은 "사용자층은 동기화 클라이언트가 만든다"였다. 결정에 따라 가져오기가 사용자층도 만든다.
- 사본 DB(3.2 GB)를 `/data/pmserver/data/import/papermeister-20261129.db`로 복사했다. sha256이 `SNAPSHOT.json`과 같다.
  공유 폴더에서는 열지 않는다. 열 때는 `mode=ro&immutable=1`이다. Info·References·도판 가져오기(S6·S7·S8)도 이 사본을 원천으로 쓴다.
- 데스크톱의 Zotero 라이브러리 6518039는 jikhanjung의 Zotero 소스가 된다.
  - external id(`zotero:users/6518039`)와 컬렉션·항목·첨부 키가 pmsync와 같다. 그래서 나중의 Zotero 동기화가 같은 행에 얹힌다.
  - 저자 `"Last, First"`는 Zotero creators 모양으로 바꾼다. 독립 첨부(18개)는 item_type `attachment`로 둔다.
- PDF는 `pdf_cache/<첨부 키>/<이름>`을 읽어 blob과 Document로 만든다. 4개씩 병렬로 읽고, DB 작업은 한 스레드에서 한다.
  이미 서버에 있는 PDF는 다시 읽지 않는다. 그래서 몇 번을 다시 돌려도 된다.
- OCR JSON은 데스크톱 이름의 `.{hash[:8]}.json`으로 찾아 `ocr_json/ab/cd/<sha256>.json`에 둔다.
  데스크톱 해시가 실제 바이트와 다르면 OCR JSON을 복사하지 않는다. 계획대로 그 OCR은 다른 바이트의 것일 수 있어서다. 실제로는 0건이었다.
- 결과(57 MB/s, 약 20분):
  - PDF 10,542개(60.3 GB) 저장, 새 문서 10,393개, 이미 있던 것 386개(첫 폴더 동기화분)
  - PDF가 아닌 첨부 46개(djvu·doc·html·zip…)는 건너뜀. 사본에 없는 첨부 75개는 데스크톱에서 `skipped`였던 것이다.
  - OCR JSON 10,756개
  - 스냅샷: 컬렉션 567, 항목 11,089, 파일 10,928 모두 연결, 빠진 파일 0
  - PDFium이 열지 못하는 PDF 2개는 문서는 되지만 쪽수를 모른다.

## S3

- **코어 분리**(데스크톱 동작은 그대로이고 테스트도 전부 통과한다):
  - `papermeister/ocr_text.py`: 쪽 나누기, Passage 나누기, 쪽 커버리지 규칙. `text_extract`는 같은 이름으로 다시 내보낸다.
  - `papermeister/search_rank.py`: 질의어 추출과 제목 3단. 제목 3단은 `search()` 안에 중첩돼 있던 것이다.
  - `ocr.configure(wrapper_url, client_id)`: preferences를 읽지 않고 wrapper를 쓴다.
- **모델**: `Passage`와 FTS5 두 개(`passage_fts` external content, `document_fts` 제목·저자). 트리거가 맞추고, 마이그레이션 0003이 만든다. `StageRun`(작업 표)도 더했다.
- **OCR 단계**: wrapper에 `pmserver-paleoserver`라는 별도 client id로 낸다. 한꺼번에 2개까지 내놓고, 30초마다 확인해 거둔다.
  - 거둔 결과는 커버리지를 검사한 뒤 JSON과 Passage로 저장한다.
  - wrapper가 꺼져 있으면 시도로 세지 않고 기다린다. 틀린 답은 세고, 세 번이면 `gave_up`이다.
  - wrapper가 잊은 job은 시도로 세지 않고 다시 낸다. 200 MB 넘는 PDF와 암호 걸린 PDF는 곧바로 `failed`다.
  - 우선순위는 업로드 > 동기화 > 가져오기다.
- **가져오기 2**: OCR JSON에서 Passage를 만든다(source `import`). 10,756개 문서, Passage 381,086개, 약 25분.
  - **운영에서 처음 돌렸을 때 "database is locked"가 났다.** 문서 목록을 열린 커서로 읽는 동안 워커가 heartbeat를 썼다.
    WAL에서는 그렇게 낡은 읽기 스냅샷을 쓰기로 올릴 수 없고, SQLite는 기다리지 않고 바로 실패한다. id를 먼저 다 읽도록 고쳤다(0.4.1).
- **검색** `GET /api/v1/search`: 데스크톱과 같은 SQL 모양이다(bm25, 문서 단위 limit, 스니펫 5개, 제목 3단). all / mine / 컬렉션(하위 포함)으로 거른다.
  컬렉션 목록 API는 이제 id를 준다.

## S3 완료 기준 — 운영에서 확인

- **새 PDF를 올리면 몇 분 뒤 검색에 걸린다**: 글자를 넣은 시험 PDF를 PUT하고 37초 뒤 `passage_fts`에서 찾았다(실제 wrapper). 확인한 뒤 문서·blob·JSON을 지웠다.
- **워커를 죽였다 살려도 이어서 거둔다**: 상태가 DB(`external_id`, `next_check_at`)에만 있다. 테스트로 확인했다. 운영에서도 배포 때마다 워커가 재시작된다.
- **가져온 문서는 OCR을 다시 내지 않는다**: 10,757개 중 10,756개가 done(import)이다. wrapper에 낸 것은 OCR JSON이 없던 1개뿐이다.
  그것은 PDFium도 열지 못하는 깨진 PDF(Pillet 1972 도판)라 세 번 실패하고 `gave_up`이 됐다.
- **표본 질의에서 데스크톱과 같은 논문**: 데스크톱 DB 사본에 데스크톱 검색과 같은 로직을 돌려 서버 검색(jikhanjung, mine)과 PDF 해시로 대조했다.
  질의는 trilobite, Burgess Shale, agnostid, Antarctica Cambrian, brachiopod, phylogenetic analysis, Ordovician, geometric morphometrics, Korea, 삼엽충의 10개다.
  **10개 모두 1위가 같고 상위 10개는 전부 겹친다.** 상위 20개는 phylogenetic analysis만 19/20이다.
  데스크톱 Passage는 논문 단위이고, 서버는 문서(PDF) 단위라서 생기는 차이다.
- 응답 시간: 대부분 0.1–0.4초다. 본문 일치가 7만 곳을 넘는 `trilobite`만 1.7초다.

## 알게 된 것

- 스니펫에 Chandra2 레이아웃 HTML(`<div data-bbox…>`)이 그대로 섞인다. 데스크톱 Passage와 같은 모양이다. S4 웹 화면에서 태그를 걷어 보여 준다.
- 서버 DB는 2.5 GB다(Passage + FTS).

## 다음

- S4 최소 웹 화면: 목록, 검색(스니펫 정리), 상세(Metadata · PDF · Text), 올리기, 처리 현황.
- S2의 남은 하나인 실제 Zotero 동기화는 이제 가져온 jikhanjung 소스 위에 얹어 보면 된다. 첫 동기화에서 올릴 것이 0이어야 한다.
