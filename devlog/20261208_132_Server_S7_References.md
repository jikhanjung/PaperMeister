# 132 — 서버 S7: References (2026-12-08)

[P01](./20261207_P01_Server_Version_Plan.md)의 S7이다. 서버 0.8.x.

## 코어 분리 (`b8adfaf`, 데스크톱 동작은 그대로)

- **`papermeister/ref_match.py`**: `normalize_doi`, `title_tokens`, `surname`, `ref_surname`, `_score_title`, `resolve_one`, 그리고 평범한 행에서 인덱스를 만드는 `build_index(papers, dois)`를 옮겼다.
  - `references.py`는 맨 위에서 peewee 모델을 import하므로 서버가 그대로 쓸 수 없었다.
  - `references.py`는 이 함수들로 인덱스를 만들고 이름을 모두 다시 내보낸다. 스크립트와 테스트의 import는 그대로다.
- **`biblio.extract_references_from_pages(pages, backend, base_url, timeouts)`**: `extract_references_llm`은 쪽을 읽고 Preferences 조회를 callable로 넘긴다.
  예전처럼 참고문헌 절을 찾은 뒤에만 그 조회를 한다.
- 데스크톱 테스트 708개 통과, mypy 깨끗.

## 서버

- **`Reference`**: citing, 파싱 필드, `resolved` → 어느 Document든(사용자 경계를 넘는다), `origin`이 server 또는 import다.
- **`refs` 단계**(`pipeline/refs_stage.py`):
  - OCR이 끝나면 Info와 함께 들어간다.
  - 파싱은 데스크톱 함수 그대로이고, **데몬 스레드 하나**에서 한 번에 한 논문씩 한다. 327개짜리 논문은 수 분 걸린다.
    메인 루프는 heartbeat·OCR·Info를 계속 돌리고, DB 쓰기는 메인 루프만 한다. 데스크톱 `refs_workers`와 같은 나눔이다.
    `ThreadPoolExecutor`는 종료 때 스레드를 기다리므로 쓰지 않았다. 끝나지 못한 파싱은 pending으로 남아 다시 시작한다.
  - 결과 처리:
    - Qwen이 사라졌으면(배치 실패 + ping 무응답) 결과를 버리고 기다린다.
    - PARTIAL은 저장해 보여 주고, 시도로 센 뒤 1시간 뒤 다시 한다. 3번이면 gave_up이다. 데스크톱 `references_attempts`와 같다.
    - 절이 없으면 0개로 done이다.
- **해결**(`library/refs.py`):
  - `ref_match` 인덱스를 서버 Document 전체(표시 서지, 항목 DOI, Info DOI)로 만든다.
  - 자기 자신으로는 해결하지 않는다(같은 Document만. 같은 논문의 다른 PDF Document로는 이어진다).
  - 결과가 바뀐 행만 쓴다.
  - 인덱스 키는 문서·Info·항목·파일 id 최댓값과 6시간 단위 시각이다. Item에는 updated_at이 없어서 제자리 편집은 6시간 안에 반영된다.
- **sweep**: 못 찾은 참고문헌을 인덱스가 바뀌면 다시 본다. 나중에 들어온 논문이 예전 인용에서 찾아지게 하기 위해서다.
  - 처음에는 키가 바뀔 때마다 처음부터 다시 했다. 그런데 Info가 도는 동안은 몇 초마다 키가 바뀌어 끝나지 못한다는 것을 배포 전에 알아챘다.
    그래서 **한 번 시작하면 끝까지** 가고, sweep 사이는 30분 이상 둔다. 패스당 5초 예산이다.
- **가져오기**:
  - 데스크톱 Reference를 논문의 첫 PDF(서버에 있는 것)의 Document 아래로 옮기고 **서버에서 다시 해결한다**. 같은 PDF가 두 부모 밑에 있으면 첫 논문 것만 쓴다.
  - 체크된 논문은 done, PARTIAL은 시도 횟수를 이어받는다. 나머지 OCR된 문서는 가져오기 우선순위로 큐에 넣는다. `--only refs`.
- **웹·API**:
  - References 탭: 인용한 것(서버에 있으면 "서버에 있음" 링크, 목록 밖이면 이름만)과 인용된 곳(서버의 문서).
  - `/api/v1/documents/{sha}/references`.
- **고친 것**: 템플릿에 References 블록을 끼우다 첫 `{% if tab == 'metadata' %}`(탭 링크 안)에 넣어 탭 막대가 깨졌다(0.8.1). 헤드리스 화면에서 보고 고쳤고, 탭 막대를 확인하는 테스트를 더했다.

## 운영

- `import_library --only refs --execute`, 9분 18초:
  - 데스크톱 논문 9,311개의 참고문헌 487,850개를 가져왔다. 202개 논문은 서버에 맞는 문서가 없었다.
  - **73,662개를 서버 문서로 해결했다**(DOI 1,988, 제목 71,630). 데스크톱의 76,795는 PDF 없는 논문까지 대상이었다.
  - 1,266개 문서를 References 단계 큐에 넣었다.
- 단계 상태: done(import) 9,439, gave_up(import) 45, pending 1,268. DB는 2.60에서 2.85 GB로 커졌다.
- 가장 많이 인용된 문서: Treatise on Invertebrate Paleontology(1959) 451, Monographie der Böhmischen Trilobiten(1847) 337, British carboniferous trilobites(1884) 291, South Chosen(1935) 238.
- **끝 조건**:
  - 서버가 직접 파싱한 논문의 참고문헌이 서버 문서로 이어졌다(81개 중 4개, 32개 중 7개).
  - 다른 사용자의 문서로 이어지는 것은 테스트(alice의 논문 → bob의 문서)로 확인했다. 운영 서버의 사용자는 아직 한 명이다.
- Info와 References가 Qwen을 함께 쓰므로 Info가 패스당 8건에서 4건으로 줄었다. heartbeat는 계속 신선하다.

## 남은 것

- 데스크톱 CitedWork(외부 문헌 정규화)와 인용 그래프는 MVP 뒤 일이다(P01).
- 학술지 권호 묶음처럼 다른 논문의 참고문헌이 섞인 PDF는 데스크톱과 같은 결과다(예: South Chosen 1934의 "인용한 것"에 수학 논문들).
- 다음은 S8 도판이다.
