# 180 — 임베딩 조각에서 레이아웃 태그와 참고문헌 목록 빼기 (0.33.2)

2026-12-28. 서버 0.33.2. 앞 기록: [178](./20261225_178_Embedding_Search_Server_Code.md), [179](./20261226_179_Embed_Service_Hang_And_Long_Chunks.md).

## 계기 — 의미 검색이 쓸모 있다는 사례를 만들다가

사용자 요청: "전문검색으로는 못 찾는 내용을 임베딩이 찾는 사례를 만들어 보자." 백필 32% 시점(12-28 12:40 KST)에
운영 DB에서 `library.search.search(mode=...)`로 찾고 원문을 확인한 사례:

| 질문 | 전문검색 | 의미 검색이 찾은 것 |
|---|---|---|
| "삼엽충은 어떻게 탈피했나" | 0건. 영어 키워드 "trilobite moulting"·"molting"으로도 아래 논문은 안 나온다 | 1위 Hahn 외 2006 *Zum Häutungs-Vorgang bei Karbon-Trilobiten* (doc 10447, 독일어, 본문에 moult/ecdysis 없음) |
| "why are some fossils replaced by fool's gold" | "pyrite replacement" 상위 200편 밖 | 1848 *Mémoire sur la composition du test des trilobites* (doc 10711 p4, 프랑스어, "remplacé par ce métal") |
| "작은 관 모양 화석에 뚫린 구멍은 포식의 증거인가" | "Cloudina boring predation"에 doc 9649 없음(세 단어가 다른 쪽에 흩어짐) | *Borings in Cloudina*, Bengtson & Zhao 1992, doc 9649 그림 4 "possible predatory holes" |
| "삼엽충 눈의 렌즈는 무엇으로 이루어져 있나" | "trilobite eye lens calcite"에 doc 10715 없음 | Treatise 눈 장, *L'œil des Phacopidae* (doc 10715, 프랑스어, "calcite" 없음) |

한계도 보였다. 아직 임베딩 안 된 문서는 당연히 못 찾고, 일부 질문에서는 상위가 참고문헌 목록 조각이었다.
그리고 의미 검색 발췌에 `<div data-bbox=… data-label=…>`가 그대로 보였다.

## 문제 — 조각의 39%가 태그

`chunks.page_text`는 쪽의 passage를 그대로 이었고, passage는 Chandra2의 레이아웃 HTML이다. 무작위 조각 1,500개에서
글자의 **39.4%**가 태그였고, 참고문헌 목록 같은 조각이 9.1%였다. 벡터에 좌표 숫자가 섞이고, GPU 시간의 40% 가까이를
태그에 썼다.

## 고친 것

- **`library/chunks.py::page_text`가 읽기용 본문을 만든다.**
  - 구조화된 쪽(`ocr_layout.parse_blocks`): 쪽머리·쪽번호는 버린다.
  - 그림 블록은 alt 설명과, 6단어 이상인 줄만 남긴다. DSDP 시추 기재표처럼 OCR이 'Figure'로 분류한 표가 있어서다. 처음엔 alt만 남겼다가 이런 쪽이 통째로 비는 것을 표본에서 보고 고쳤다.
  - 'Bibliography' 블록은 버리고, 참고문헌 제목 뒤는 다음 제목까지 버린다.
  - 줄의 60% 이상이 인용처럼 시작하는 블록(3줄 이상)도 버린다.
  - 마크다운 쪽(옛 OCR)도 같은 규칙을 문단 단위로 적용한다.
  - 한 줄에 참고문헌 하나씩 이어진 쪽(앞 쪽에서 넘어온 목록)은 긴 문장 블록만 남긴다.
- **판정은 코어의 것을 쓴다.** `papermeister/biblio.py`에 `is_references_heading`·`is_back_matter_heading`·`looks_like_citation`를 공개 함수로 더했다. 참고문헌 추출이 쓰는 정규식과 같다.
  - 번호 붙은 줄은 연도가 있을 때만 인용으로 본다. 그래야 "2. Methods"가 인용으로 잡히지 않는다.
  - 데스크톱 동작은 바뀌지 않는다.
- **`chunks.TEXT_VERSION = 2`를 모델 태그에 붙였다**(`…@1024/t2`). 본문 규칙이 바뀌면 판을 올려 전부 다시 넣는다.
- **`embed_backfill`**
  - 끝난(DONE) 문서라도 지금 모델 조각이 없으면 다시 넣는다.
  - `--drop-stale`은 다른 모델이나 판의 조각을 먼저 지운다.

## 표본 측정 (운영 쪽 400장, 로컬에서 새 규칙)

- 추정 토큰이 782k에서 492k로 줄었다(**0.63배**).
- 본문의 60% 넘게 빠진 쪽은 25장이다. 대부분 참고문헌 쪽이고, 나머지는 시추 기재표의 표 칸이다(문장 줄은 남음).
- 분류 장의 동의어 목록("Dictyomitra koslovae Foreman, 1975, p. 614 …")도 인용으로 보고 빠진다. 학명 찾기는 전문검색 몫이라 받아들였다.

## 운영

사용자 결정(12-28): 백필을 처음부터 다시 한다. 0.33.2 배포 → `embed_backfill --drop-stale --execute`.
기존 32%(조각 약 68만)는 지운다. 남은 일이 0.63배로 줄어서, 처음부터 해도 이어 가는 것(0.68)보다 늦지 않다.
배포 결과는 아래에 덧붙인다.

### 12-28 12:52 KST 배포

- `deploy.sh 0.33.2`가 성공했다(healthz ok, worker 0.33.2).
- `embed_backfill --drop-stale --execute`: 옛 조각 **679,535개**를 지우고, 끝났던 8,343편을 다시 넣었다. 아직 안 했던 10,258편은 이미 대기 중이었다.
- 새 조각(`…/t2`)이 만들어지는 것과 태그가 없는 것을 확인했다.
- 숫자 표는 칸이 줄마다 " |"로 남는다. 태그가 없어진 만큼 짧아졌지만 숫자 표 자체는 여전히 잡음이다. 다음 판에서 볼 수 있다.
- 실행 기록(`StageRun.data`)의 토큰 합계는 옛 값에 이어서 쌓인다. 그래서 처리량은 시간당 차이로 본다.
