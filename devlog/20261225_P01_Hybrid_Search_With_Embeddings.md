# P01 — 임베딩(벡터) 검색을 더해 하이브리드 검색으로

2026-12-25 계획. 사용자 제안("MCP로 전문 검색을 서비스하고 있으니 vector DB로 embedding도 같이"), 진행 결정 12-25.
CLAUDE.md "Future Phases — Phase 2: Hybrid search (BM25 + embeddings)"를 서버에서 먼저 한다.

## 목표

- MCP `search`(과 웹 검색)가 **뜻으로 찾기**를 한다 — 질문 단어와 논문 표현이 달라도(boring / drill hole / healed injury),
  **다른 언어로 쓰인 논문**도(중·러·한·독·불 논문을 영어 질문으로).
- **비슷한 대목/논문 찾기**(`similar`)를 새로 연다.
- 지금의 bm25는 **그대로 남긴다** — 학명·지층명·표본 번호처럼 글자가 맞아야 하는 검색은 bm25가 낫다. 둘을 순위 합치기(RRF)로 섞는다.

## 하지 않는 것

- 별도 벡터 DB(Qdrant·Milvus 등). 같은 PostgreSQL에 pgvector — 권한·컬렉션·연도 필터와 bm25를 한 SQL에서 합치고,
  백업·되살리기 연습(pgbackup)에 그대로 들어가게.
- 데스크톱 앱 변경. 데스크톱 검색(SQLite FTS5)은 손대지 않는다.
- LLM 재랭킹, 질의 해석. 필요하면 다음 단계.

## 현재 조건 (12-25 측정)

| 항목 | 값 |
|---|---|
| Passage | 511,688행, 평균 4,329자, 합계 약 22억 자(≈ 5.5억 토큰). 문서 약 2.2만 편(OCR 끝난 것 1.67만) |
| DB | 이미지 `postgres:18` — **pgvector 없음**(pg_trgm만). passage 테이블 4.7 GB |
| paleoserver GPU | RTX 3060 Ti 8 GB — Chandra OCR이 98% 쓰고 DiaRUGA에 양보 중. 임베딩에 쓸 수 없다 |
| ocrserver | wrapper(OCR review·도판·LLM·i2m)가 이미 있다 — 임베딩 엔드포인트를 여기에 더하는 것이 자연스럽다 |

## 설계

### 1. DB: pgvector

- `docker-compose.yml`의 db 이미지를 `pgvector/pgvector:pg18`로(같은 PG 18 + vector 확장, 데이터 디렉터리 호환).
  컨테이너 재생성 = 짧은 정지. 마이그레이션에서 `CREATE EXTENSION IF NOT EXISTS vector`.
- 서버 이미지에 `pgvector`(Python, Django 필드) 추가. **SQLite에서도 코드가 돌아야 한다**(테스트·개발) — 벡터 열은
  PostgreSQL에서만 만들고, SQLite에서는 BLOB에 float16을 넣고 작은 표본을 numpy로 훑는다(테스트용).

### 2. 조각: `PassageChunk`

- passage를 **약 400~500 토큰, 50 토큰 겹침**으로 자른다. 쪽 경계를 넘지 않는다 → 각 조각에 document·page가 있어
  인용 `[doc N p.M]`이 그대로 된다. 도판 캡션(Figure·FigureEntry)도 조각으로 넣는다(`kind`).
- 열: document, page, passage(nullable), figure(nullable), kind, ord, text_hash, `embedding halfvec(D)`, model.
- 예상: 110만~150만 행. D=1024 halfvec로 벡터 ≈ 2.5~3 GB, HNSW(m=16) 색인 비슷한 크기 → **6~8 GB 늘어남**.
- 본문이 바뀌면(OCR review, 글자층 교정 등 passage를 다시 쓰는 곳) 그 문서의 조각을 지우고 다시 임베딩 대기로.
  `text_hash`가 같은 조각은 벡터를 재사용.

### 3. 파이프라인: `embed` 단계

- `StageRun.stage='embed'`. OCR(+review)이 passage를 쓰면 Info·References·Figures와 나란히 넣는다.
- 배치로 조각 텍스트를 ocrserver에 보내 벡터를 받아 저장. 동시 작업 상한(`PMSERVER_EMBED_MAX_JOBS`), 실패 재시도는 기존 단계와 같게.
- **백필**: 끝난 1.67만 편 전체를 우선순위 BACKFILL로. 새 문서가 먼저.

### 4. ocrserver 엔드포인트 (ocrserver 세션에 요청할 계약 초안)

- `POST /embed` `{model, inputs: [str], kind: "passage"|"query"}` → `{model, dim, vectors: [[float]]}`(또는 base64 float16).
- 질의 임베딩은 **검색 때마다** 부르므로 짧은 지연(수십 ms)이 필요 — 배치 백필과 큐를 나눈다(질의 우선).
- 모델 후보(로컬, 다국어): **bge-m3**(1024차원, 8k 문맥, 100+ 언어), **Qwen3-Embedding-0.6B**(1024차원, 다국어, 지시문 지원),
  multilingual-e5-large. 시범에서 둘 이상 비교해 고른다. 모델을 바꾸면 전부 다시 임베딩해야 하므로 `model` 열로 구분.
- 계산량: 5.5억 토큰 1회 — 소형 모델·GPU 한 장으로 대략 하루 안팎(GPU에 따라). 이후엔 새 문서분만(하루 수천 쪽).

### 5. 검색: 하이브리드

- `library/search.py`에 `mode='hybrid'|'text'|'semantic'`. hybrid = bm25 상위 N개 문서 + 벡터 상위 N개 조각(문서로 묶음)을
  **RRF**(k=60)로 합친다. 허용 문서 집합(권한·컬렉션) 필터는 지금 그대로, 벡터 쪽은 HNSW 검색 뒤 필터(넉넉히 뽑아서).
- 결과 모양은 지금과 같다(문서 + 쪽 + 발췌). 벡터로만 찾은 문서는 조각 본문을 발췌로.
- MCP: `search`에 `mode`(기본값은 시범 평가 뒤 결정), 새 도구 `similar(doc_id, page?)`. 웹 검색 화면에도 같은 옵션.
- 질의 임베딩이 실패하면(ocrserver 꺼짐) **bm25만으로 조용히 돌아간다**.

## 시범과 평가 (전체 백필 전에)

1. 컬렉션 하나(약 500편, 다국어가 섞인 것)를 임베딩.
2. 평가 질문 30~50개: 실제 MCP 질의 기록 + 개념형·다국어형·정확명칭형을 고르게. 각 질문에 "맞는 문서" 표시.
3. text / semantic / hybrid를 recall@10, nDCG@10으로 비교, 모델 2개 비교.
4. hybrid가 정확명칭형에서 text보다 나빠지지 않고 개념·다국어형에서 뚜렷이 나으면 전체로.

## 진행

- 12-25 서버 코드 완료(브랜치 `embed-search`, [178](./20261225_178_Embedding_Search_Server_Code.md)) — 운영 미반영.

## 순서

1. ocrserver: GPU 여유·모델 후보·`/embed` 계약 확인 (12-25 요청)
2. 서버 코드: pgvector 필드·`PassageChunk`·조각내기·`embed` 단계·하이브리드 검색·MCP `mode`/`similar` + 테스트(SQLite 경로 포함)
3. 운영: db 이미지 교체(사용자 확인 후, 짧은 정지) → 마이그레이션 → 시범 컬렉션 → 평가
4. 전체 백필 → MCP 기본값 결정 → 매뉴얼·HANDOFF

## 정할 것

- 임베딩 모델(시범 비교 후), 계산 위치(ocrserver GPU 여유에 달림)
- db 이미지 교체 시점(운영 정지)
- MCP `search`의 기본 mode
- 도판 캡션을 같은 색인에 넣을지 따로 둘지(시범에서 결정)

## 위험

- ocrserver GPU 경합: OCR review·도판 작업과 같은 GPU면 백필이 그쪽을 늦춘다 → 백필은 야간/유휴 때, 질의는 우선.
- 디스크·메모리: PG에 6~8 GB 추가, HNSW는 메모리에 올라야 빠르다(shared_buffers 4 GB) — 색인 크기를 보고 조정.
- 모델 교체 비용: 전량 재임베딩. 처음 고를 때 신중히.


## ocrserver 답 (12-25)

아무것도 설치하지 않은 상태의 답. 요지:

- **GPU 메모리는 충분, 빈 시간대는 없다.** GPU 0(RTX 8000 48 GB)은 chandra-a 18.6 GB에 사용률 99–100%, GPU 1(RTX 8000 48 GB)은
  Qwen llama-server 30.5 GB + panels_shadow 3.4 GB에 사용률 40–99%(review 부하). 후보 모델은 FP16 1–2 GB(배치 포함 2–4 GB)라 어디든 상주 가능.
  지난 7일 OCR이 가장 적은 05시도 시간당 240쪽 — 밤에 비는 때가 없다. → **임베딩은 GPU 1에 두고 review가 밀리면 백필을 늦춘다**(GPU 0은 OCR을 직접 늦춤).
- **Turing(sm_75) 제약**: vLLM·TEI 기본 이미지·flash-attention 계열은 Ampere 이상 전제가 많다. **llama.cpp server(`--embedding --pooling`)**가
  가장 쉽다(이미 쓰는 고정 이미지, Turing 검증). Qwen3-Embedding-0.6B는 공식 GGUF, bge-m3도 GGUF 있음. TEI는 Turing 전용 이미지(확인 필요).
  bge-m3의 sparse 출력은 FlagEmbedding/sentence-transformers가 있어야 — llama.cpp·TEI는 dense만.
- **multilingual-e5-large는 최대 512토큰**이라 400–500토큰 조각이 경계에 걸린다 → 후보에서 뺀다. 조각 길이는 모델 토크나이저 기준.
- **처리량(추정)**: 0.6B급 RTX 8000 단독 1만–2만 토큰/초 → 5.5–7억 토큰에 단독 10–20시간, review와 나눠 쓰면 **1–2일**. 새 문서분은 몇 분.
  질의 1건 단독 10–30 ms, 바쁘면 수십–100 ms 이상.
- **계약 의견**(반영):
  - 모델은 서버가 하나로 고정, 다른 `model` 요청은 400. 응답에 `model, revision(파일 sha), dim, normalized` — 이쪽이 벡터와 함께 저장해 재임베딩 대상 판단.
  - kind별 접두어(Qwen3 query instruction 등)는 **서버가 붙인다**.
  - 요청당 상한(예: inputs 64개 또는 합계 32K 토큰), 입력별 `tokens`·`truncated`.
  - `kind=query`는 우선 줄. 백필은 부하가 높으면 429/503 + Retry-After — 클라이언트(embed 단계)가 따른다.
  - 기본 float, `encoding: "f16b64"`로 고름.
  - 경로는 OCR wrapper보다 **LLM 쪽(/llm 계열)**이 맞을 수 있다 — OCR wrapper 재시작 때 검색 질의가 같이 끊기지 않게(ocrserver 쪽 결정).

### 이에 따른 수정

- 후보: **Qwen3-Embedding-0.6B vs bge-m3(dense)**, 둘 다 llama.cpp GGUF로 GPU 1에서. 시범에서 비교.
- `PassageChunk`에 `model`과 함께 `model_revision` 저장. 조각 길이는 고른 모델의 토크나이저로 센다.
- embed 단계는 429/503·Retry-After를 지키고, 질의 경로는 짧은 타임아웃(예: 1.5 s) 뒤 bm25로 물러난다.


## 서빙은 vLLM으로 (12-25 정정)

사용자 지적("vLLM 잘 쓰고 있는데 왜") — ocrserver의 Chandra(chandra-a)가 바로 그 RTX 8000에서 vLLM으로 돈다. ocrserver가 정정하고 다시 조사(설치 없음):

- chandra-a: vLLM 0.21.0, torch 2.11 + CUDA 13.0, attention 백엔드 FLASHINFER, sm_75에서 정상. 단 `--dtype float16`(Turing엔 bf16 없음).
- **Qwen3-Embedding-0.6B**: upstream `vllm/vllm-openai:v0.21.0` + HF 캐시, `--runner pooling`, `--dtype float16`, GPU 1,
  `--gpu-memory-utilization 0.08`(≈3.9 GB). 디코더라 chandra와 같은 attention 경로 — **가장 확실한 후보**. 원래 bf16이라 시범에서 fp16 결과를 bf16과 몇 건 비교.
- **bge-m3**: 인코더(XLM-RoBERTa, 양방향 attention) — vLLM 지원 목록엔 있으나 Turing에서 실제로 도는지 띄워 봐야 안다. sparse는 vLLM에서도 안 나옴.
- vLLM 장점: 연속 배치·CUDA graph로 백필 처리량↑, OpenAI 호환 `/v1/embeddings`, Qwen3 `dimensions`(MRL), HF 원본 가중치(GGUF 변환 걱정 없음),
  `--scheduling-policy priority`(임베딩에서도 되는지 확인 필요). 단점: 이미지 10 GB대, 첫 기동 몇 분, 메모리 1–2 GB 더.
- 처리량: 앞 추정의 위쪽(단독 ~2만 토큰/초). GPU 1을 review와 나눠 쓰므로 **백필 하루 안팎**. 정확한 값은 시범 1만 조각으로.

→ 계약은 `/v1/embeddings`(OpenAI 호환)를 기본으로 하고, 앞 절의 요구(서버 고정 모델·revision·정규화 여부·kind별 접두어·상한·429)는
그 앞의 얇은 래퍼(LLM 쪽 경로)가 맡는다. 시범 순서: **Qwen3-Embedding-0.6B(vLLM) 먼저**, bge-m3는 인코더가 도는지 함께 확인.


## 모델 결정: Qwen3-Embedding-4B (12-25 사용자 결정)

후보 비교(0.6B vs 4B, bge-m3) 없이 **Qwen3-Embedding-4B**로 간다. 근거: 다국어 검색 품질(0.6B보다 뚜렷이 높음), 디코더라 vLLM·Turing 경로가 chandra와 같음,
32K 문맥, 질의 지시문, MRL로 차원을 줄여 저장, Apache 2.0.

- 저장 차원 **1024**(MRL, 원래 2560) — 벡터·색인 크기는 앞 추정 그대로. 시범에서 1024와 2560을 몇 건 비교만.
- vLLM: `--runner pooling --dtype float16`, GPU 1. FP16 가중치 ≈ 8 GB + 여유 → `--gpu-memory-utilization` ≈ 0.22–0.25(약 11–12 GB).
  GPU 1 여유 약 15 GB라 빠듯 — ocrserver가 실제 사용량을 보고 정한다.
- 처리량: 0.6B의 대략 1/5–1/6 → 백필은 GPU 1을 review와 나눠 쓰면 **3–6일** 추정(시범 1만 조각으로 잰다). 새 문서분은 여전히 금방.
- 질의 지연이 0.6B보다 늘어난다 — 질의 우선 줄과 1.5 s 타임아웃(넘으면 bm25만)은 그대로.
- **다음 단계 후보**: 재정렬 모델(Qwen3-Reranker)로 하이브리드 상위 50개 다시 순위. bge-m3는 예비.


## 일정 결정: 전체 백필은 지금 대기열이 끝난 뒤 (12-25 사용자 결정)

ocrserver 재추정 — 4B는 RTX 8000 단독 2–4천 토큰/초, 백필 단독 2–4일·review와 나눠 쓰면 **1주 안팎**. GPU 1에 0.25(≈12 GB)를 쓰면 여유 3 GB 안팎.

그래서 **전체 백필은 지금 돌고 있는 OCR·review·도판 대기열(sclee·mirinaelee 업로드, 12-25 기준 OCR 대기 약 5,600편 17만 쪽)이
다 끝난 뒤**에 한다 — 대략 1월 초 추정. 그 전에는:

- 시범(컬렉션 하나, 약 1만 조각)과 측정만 — GPU를 잠깐 쓰는 정도.
- 서버 코드 준비: `embed` 단계는 **스위치(`PMSERVER_EMBED`)로 꺼 둔 채** 배포할 수 있게. 켜기 전까지 새 문서도 임베딩하지 않는다.
- 백필 순서 지정 옵션(자주 쓰는 컬렉션부터).
