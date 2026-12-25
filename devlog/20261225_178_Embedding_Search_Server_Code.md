# 임베딩 하이브리드 검색 — 서버 코드 (브랜치 embed-search)

2026-12-25. 계획 [P01](./20261225_P01_Hybrid_Search_With_Embeddings.md)의 "순서 2. 서버 코드". **운영에는 아직 안 나갔다** —
브랜치 `embed-search`, 모든 스위치는 꺼진 채로 배포해도 지금과 똑같이 돈다(`PMSERVER_EMBED=off`, `PMSERVER_SEARCH_MODE=text`, 주소 없음).

## 만든 것

| 곳 | 내용 |
|---|---|
| `library/chunks.py` | 쪽 글(passage를 `\n`으로 이음)을 추정 450 토큰·50 겹침으로 자르는 `spans` — CJK 한 글자 ≈ 1토큰, 그 밖의 낱말 ≈ 4자/토큰, 80% 넘으면 문장 끝에서 자름, 80토큰 미만 꼬리는 앞에 붙임 |
| `PassageChunk` (0018) | document·page·ord·start·end·text_hash·model. **본문은 두지 않는다**(쪽 글의 범위만 — 2.5 GB 아낌). 벡터는 Django 필드가 아니다 |
| `library/vectors/` | PG: `halfvec(D)` + HNSW(`halfvec_cosine_ops`), 검색 때 `hnsw.ef_search`·`hnsw.iterative_scan=relaxed_order`. SQLite: float16 BLOB 전수 비교(시험용) |
| `manage.py embed_schema [--index]` | PG에 확장·열·(색인)을 만든다. **열을 마이그레이션이 아니라 명령으로** — 지금 운영 db 이미지(`postgres:18`)엔 pgvector가 없어서, 마이그레이션은 이미지 교체 전에도 돌아야 한다 |
| `library/embeddings.py` | OpenAI 형식 `/v1/embeddings` 클라이언트(`dimensions`=D), L2 정규화, 질문엔 Qwen3 지시문(`Instruct: …\nQuery:`). 오류는 Busy(429/503, Retry-After)·Down·Wrong |
| `pipeline/embed_stage.py` | StageRun `embed`(pipeline 0008). 동기 처리, 한 바퀴 최대 `PMSERVER_EMBED_PASS_SECONDS`(20 s), 배치마다 바로 저장 → 긴 문서는 다음 바퀴에 이어 감. (쪽, 글 해시, 모델)이 같은 조각은 다시 안 보냄. 다 끝나면 없어진 조각 삭제·순서 갱신 |
| `ocr_stage._replace_passages` | passage를 쓰는 유일한 곳 — 여기서 embed를 다시 대기로(OCR·검토·글자층 교정·가져오기 모두 이리 지난다). 단계가 꺼져 있으면 아무것도 안 함 |
| `manage.py embed_backfill` | dry run 기본, `--execute`·`--collection N`(반복)·`--priority`·`--limit`. 단계가 꺼져 있어도 넣는다(켜면 돈다). 옛 모델 조각을 가진 문서도 넣는다 |
| `library/search.py` | `mode` = text·semantic·hybrid. hybrid는 bm25 목록과 벡터 목록(문서별 가장 가까운 조각, 쪽당 하나)을 **RRF k=60**. 질문 벡터 실패·1.5 s 초과면 조용히 text. 발췌에 `via`(words/meaning), 의미 조각은 쪽 글에서 잘라 300자. `similar(user, doc, page)` |
| MCP | `search`에 `mode`, 새 도구 `similar(doc_id, page?, limit?)` — 벡터를 쓸 수 있을 때만 목록에 |
| 웹 | `/search?mode=`(화면 토글은 아직 없음), 캐시 키에 mode |
| `manage.py embed_eval` | 질문 JSON(`q`, `docs`, `kind`)으로 mode별 recall@k·nDCG@k |
| `sqliteimport` | SQLite→PG 이전 도구가 SQLite에만 있는 `embedding` BLOB 열을 건너뛴다(벡터는 옮기지 않음) |
| compose | db 이미지 `pgvector/pgvector:pg18`(같은 PG 18 + vector). 저장소 파일만 — 호스트 사본 교체는 운영 작업 |

새 의존성 없음(pgvector Python 패키지·numpy 안 씀 — 벡터는 SQL 리터럴로 주고받는다).

## 시험

- `tests/test_embed.py` 12개: 조각 범위·겹침·문장 끝·CJK, 단계 꺼짐, 임베딩 후 **바뀐 쪽만 다시 보냄**, 모델 바뀌면 전부 다시,
  503+Retry-After 기다림·차원 틀림은 시도로, 백필 dry run/--limit, 뜻으로만 찾는 문서(가짜 임베딩: 동의어를 같은 차원에),
  질문 벡터 없으면 text, 기본 mode 설정, similar, MCP `mode`·`similar`·목록 숨김.
- 서버 전체: SQLite **374 passed**, PostgreSQL(임시 `pgvector/pgvector:pg18` 컨테이너) **392 passed** — PG에서 sqliteimport 4개가
  처음에 `embedding` 열 차이로 실패해 위처럼 고침. ruff 통과.

## 운영에 내보낼 때 (각 단계 사용자 확인)

1. 브랜치 병합 → 버전 올림 → 빌드·배포. 스위치가 꺼져 있어 동작은 그대로(마이그레이션: 빈 표 하나, stage 선택지).
2. 호스트 compose의 db 이미지를 `pgvector/pgvector:pg18`로 → db 재시작(짧은 정지). 이후 `embed_schema`.
3. ocrserver `/v1/embeddings`(Qwen3-Embedding-4B) 주소를 `PMSERVER_EMBED_URL`에. 시범: `embed_backfill --collection N --execute` + `PMSERVER_EMBED=on`, 평가 질문으로 `embed_eval`.
4. ~~전체 백필은 지금 대기열이 끝난 뒤~~ → 12-25 사용자 결정 변경: **지금 느리게 시작**(아래 "쉬는 시간") → 끝나면 `embed_schema --index` → MCP 기본 mode 결정.

## ocrserver 시범 결과 반영 (12-25 저녁)

ocrserver가 Qwen3-Embedding-4B를 GPU 1에서 vLLM으로 띄워 잰 결과(컨테이너는 내림, 상시 엔드포인트는 백필 때):
`dimensions=1024` 됨(로컬 경로라 `--hf-overrides '{"is_matryoshka": true}'` 필요), 응답은 정규화됨. GPU 1에 +10.1 GB(남는 것 4.4 GB), review 오류 없음.
처리량 약 4,800 tok/s(GPU 1을 Qwen과 나눠) → 백필 약 1.4–1.7일. fp16 대 bf16 코사인 0.9998+, 순위 같음.
질의 지연: 한가할 때 25–55 ms, 백필 중 우선순위 없으면 13–24 **초**, `--scheduling-policy priority` + 묶음 2048이면 0.46–0.92 s.

그래서 서버 코드에:
- 문서 조각 요청 body에 `"priority": 10`(vLLM 확장, 작을수록 먼저), 질의는 없이(0) — `embeddings.BACKFILL_PRIORITY`.
- `PMSERVER_EMBED_API_KEY` → `Authorization: Bearer`(ocrserver가 nginx 경로에 키를 붙여 열 예정).
- 응답의 `usage.prompt_tokens`를 run.data(chunks·tokens)에 쌓고 `embed_backfill`이 조각당 실제 토큰 평균을 보인다 — TARGET 보정용.
  (시범 조각은 OCR 마크다운 1,700자에 평균 693토큰, 글자당 0.41 — HTML 태그가 섞인 원본이라 passage 본문보다 많을 것.)

## 쉬는 시간 (12-25 밤, ocrserver 요청)

ocrserver가 상시 엔드포인트(`<OCR 주소>/embed`, 인증 없음 — 내부망 정책)를 열면서 백필을 대기열을 기다리지 않고 지금
느리게 시작하자고 했고 사용자가 동의했다(A). GPU 1은 평소에도 Qwen 검토로 평균 76% 바쁘고, 시범 때 쉬지 않고 보내니 검토가
시간당 1,859건 → 약 990건으로 줄었다. vLLM은 요청 하나 안의 32개를 연달아 처리하므로 동시 요청을 1로 줄이는 것만으로는
느려지지 않는다 — 요청 사이에 쉬어야 한다.

- `PMSERVER_EMBED_REST`(기본 1.0): 요청 하나가 끝나면 걸린 시간 × 이 값만큼 쉬고 다음을 보낸다. 1.0 ≈ GPU 시간의 절반.
  ocrserver가 검토 속도를 보고 키우자고 하면 env만 바꾼다. 예상 속도 초당 2,000–2,400토큰, 3–4일.
- 쉬는 시간은 바퀴(`PASS_SECONDS`) 안에서만 잔다. 바퀴를 넘기는 쉼은 다음 바퀴들이 바로 돌아가며 기다린다 —
  워커가 다른 단계를 오래 못 보는 일이 없게. 실패한 요청도 걸린 만큼 쉰다(`finally`).
- 시험 `test_the_backfill_rests_between_requests`(가짜 시계). 서버 전체 377 passed, ruff 통과.

## 운영 배포 (12-25 19:29 KST, 사용자 확인)

- `/srv/pmserver/docker-compose.yml` db 이미지 `postgres:18` → `pgvector/pgvector:pg18`(백업 `.bak-20261225-pgvector`), `.env.django`에
  `PMSERVER_EMBED_URL=http://172.16.112.150:8080/embed`, `PMSERVER_EMBED=off`(백업 `.bak-20261225-embed`).
- `deploy.sh 0.33.0`: pre_deploy 덤프 0.80 GB(22,484문서) 뒤 db 포함 재생성, 0.33.0 정상(healthz의 degraded는 예전부터인 `rehearsal_stale`).
  마이그레이션 library 0018·pipeline 0008 적용, `embed_schema` → 확장 vector + `embedding halfvec(1024)` 열.
- `embed_backfill` dry run: 서비스 설정됨, 단계 꺼짐, 열 준비됨, 대상 17,045문서. 엔드포인트에 시험 요청 1개 200(0.06 s).
- 다음: 컬렉션 하나 시범(스위치 켬 + 워커 재시작) → `embed_eval` → 전체.

## 시범과 전체 백필 (12-25 저녁)

- 19:31:50 KST 시범 시작: `.env.django` `PMSERVER_EMBED=on`, `docker compose up -d --no-deps worker`(web·assistant는 재생성 안 함 —
  web 컨테이너는 아직 off라 web에서 쓰는 passage(데스크톱 결과 가져오기 등)는 embed로 안 들어간다. 나중 `embed_backfill`이 줍는다).
  컬렉션 30 "1. Cloudina" 109편 + 실수로 컬렉션 109 "Automatic landmark" 7편, 우선순위 5.
- 속도 약 1,570–1,600토큰/초(ocrserver 측정과 일치), 조각당 실제 466–482토큰(TARGET 450과 맞음), 오류 0.
- ocrserver review 비교: 시작 전 1,744건/h·응답 3.42 s·39.1 tok/s → 시작 후 1,487건/h·3.71 s(+8%)·29.2 tok/s(−25%). k=1.0 유지 권고.
- 20:16:38 KST 사용자 결정으로 전체 백필: 16,925편 우선순위 30. 예상 4–5일. 끝나면 `embed_schema --index`, `embed_eval`, MCP 기본 mode.

## 남은 것 / 열린 점

- 조각 길이 추정은 영어에서 실제보다 큼(1,333자 ≈ 추정 450, 실제 약 300토큰) — 시범에서 응답의 토큰 수를 보고 TARGET 조정.
- vLLM이 `dimensions`(MRL)를 받는지는 ocrserver 시범에서 확인.
- 도판 캡션은 아직 조각에 안 넣었다(계획의 "정할 것").
- 재정렬 모델(Qwen3-Reranker)은 다음 단계.
