# 임베딩 서비스 멈춤 · 너무 긴 조각 (12-26)

## 무슨 일

- 12-26 02:31 KST ocrserver vLLM(`/embed`)이 500 "EngineCore encountered an issue" → 502 몇 번 → 다시 떴다가 **02:40부터 응답 없음**
  (요청을 받고 답이 없다. 06:09 시험 요청도 30 s 동안 0바이트).
- 우리 워커는 요청마다 **120 s 읽기 시간 초과**를 기다린 뒤 Down → 2분 쉬고 다시 — 4분 중 2분을 막혀 있었다. 그동안 OCR이
  시간당 22편(평소 30편대)으로, 도판도 함께 느려졌다. 임베딩은 708편(20,751쪽)에서 멈춤.
- 별개로 문서 3편(15945·16774·17001)이 400 "maximum context length is 8192 tokens … at least 8193 input tokens"로 3회 → gave_up.
  띄어쓰기 없이 길게 이어진 글(표가 뭉쳐졌거나 깨진 글자층)이 `chunks.spans`에서 **단어 하나 = 단위 하나**라 한 조각이 됐다.

## 한 것

- 06:11 KST 사용자 확인으로 `.env.django` `PMSERVER_EMBED=off`, worker만 재생성. ocrserver 세션에 로그 확인·재시작 요청.
- 브랜치 `embed-fix-long-chunks`:
  - `chunks.MAX_WORD = 64` — 공백 없는 글을 64자마다 끊어 단위로. 이런 글이 있는 쪽의 조각만 해시가 바뀌어 다시 보낸다.
  - `PMSERVER_EMBED_MAX_TOKENS`(기본 8192) → vLLM `truncate_prompt_tokens`. 넘는 입력은 400 대신 잘라 받는다.
    **운영 vLLM이 받는지는 서비스가 멈춰 있어 아직 확인 못 함** — 배포 전에 시험 요청 하나로 확인.
  - 백필 요청 시간 초과 120 → 60 s, Down 뒤 기다림 2 → 10분: 서비스가 멈춰도 워커가 잃는 시간이 약 10%로.
  - 시험 2개 추가, 서버 379 passed, ruff 통과.

## ocrserver 원인·조치 (06:11 KST 재기동)

- 17:30·17:35 UTC vLLM이 "CUDA error: an illegal memory access"로 두 번 죽음 — 둘 다 약 6천 토큰 입력을 chunked prefill로 나눠 처리하던 중.
  세 번째 기동 뒤 17:37부터 요청 하나를 붙든 채 멈춤(health는 200). 그동안 GPU를 붙잡아 review도 느려짐(평균 응답 6.0 s, 14.4 tok/s).
- 조치: **입력 상한 8192 → 2048토큰**, chunked prefill·prefix cache 끔. 2,048을 넘으면 400 → 조각당 2,000 이하로 보내 달라고.
- 우리: `PMSERVER_EMBED_MAX_TOKENS` 기본 **2000**. 운영 서비스에 확인 — 3,000단어 입력에 `truncate_prompt_tokens: 2000`을 붙이면 200(잘라서 받음),
  안 붙이면 400 "maximum context length is 2048". 조각 평균 실제 482토큰이라 잘리는 일은 드물다.

## 재개 (06:32 KST, 사용자 확인)

`.env.django` `PMSERVER_EMBED=on` → `deploy.sh 0.33.1`(이번엔 web·assistant도 재생성되어 web도 on) → gave_up 3편 pending으로. ocrserver에 알림.
