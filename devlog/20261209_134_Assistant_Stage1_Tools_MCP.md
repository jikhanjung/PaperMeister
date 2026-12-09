# 134 — 조수 1단계: 논문 모음 도구를 MCP로, `claude -p`·API 러너, 평가 질문

2026-12-09 · 서버 0.12.0 · 계획 [P01](./20261209_P01_Paper_Research_Assistant_Plan.md)

## 결정 (사용자, 12-09)
- Claude API 사용 가능. 연구실 전체가 쓴다. `claude -p`로도 쓸 수 있게.

## 만든 것
- `server/backend/assistant/tools.py` — 읽기 전용 순수 함수 8개: `search`, `get_document`(서지·초록·컬렉션·섹션 목차·도판/참고문헌/피인용 수),
  `read_pages`(1-based, 30쪽·`max_chars` 상한, `continue_from`), `find_figures`(캡션 + 도판 항목), `get_figure`(이미지 포함),
  `references`, `cited_by`, `list_collections`. 결과마다 `doc_id`·`page`·`figure_id`와 웹 URL — 답의 인용 `[doc N p.M]`·`[fig N]`.
  OCR 레이아웃 HTML은 읽기용 텍스트로(헤딩 `##`, running head 제거, 그림은 `[figure]`).
- 마이그레이션 0007 — `figure_fts`(name, caption), `figure_entry_fts`(label, specimen_number, description). external-content + 트리거,
  `passage_fts`와 같은 모양. 배포 때 rebuild(도판 16.4만·항목 35만, 몇 초).
- `server/backend/assistant/mcp.py` — `POST /mcp`. JSON-RPC 한 요청에 JSON 한 응답(세션·SSE 없음, GET 405), `X-PM-User` 로그인,
  도구 결과는 text(JSON) + image 블록. 호출마다 로그(`pmserver.assistant`).
- `server/askpapers/` — 표준 라이브러리만 쓰는 러너. `--backend claude`(`claude -p`, 우리 MCP만, `--tools ""`로 내장 도구 끔,
  빈 임시 폴더에서 실행해 CLAUDE.md를 안 읽음) / `--backend api`(Messages API 도구 루프, 시스템·도구 캐시). 공통 `system_prompt.md`.
  `--eval questions.json`으로 답·전 과정 jsonl·summary.tsv.
- `questions.json` — 31문항(F 도판 8 · R 지역 6 · L 문헌 7 · C 인용 4 · S 종합 7), 서버 DB에서 자료 유무를 확인하고 골랐다. 문항마다 `expect`.

## 첫 실행 (claude -p, opus)
| id | 시간 | 도구 호출 | 비용 추정 | 소감 |
|---|---|---|---|---|
| F01 Redlichia 도판 종별 | 129 s | 11 | $1.07 | 280개 중 종별로 묶음, 한·중·러·불 문헌 도판까지, 각 link |
| L01 Estaingia 명명자 | 26 s | 5 | $0.27 | Pocock 1964 원기재를 직접 읽음, *Hsuaspis* nomen nudum 관계까지 |
| R01 횡단산맥 캄브리아 지질사 | 80 s | 14 | $0.98 | Myrow 2002·Betts 2024 중심, 단락마다 쪽 인용 |

비용은 `claude -p`가 보고하는 API 환산 추정이다(구독 사용량으로 나간다).

## 남은 것
- `--backend api` 실행 확인(이 기계에 API 키 없음).
- 나머지 28문항 실행, 답을 읽고 gold 문서 목록과 도구 개선점 정리 → 2단계(웹 채팅) 설계 입력.
- 관찰: 링크가 길다(sha256 URL) — 웹 채팅에서는 칩으로 바꿀 것.

## 32문항 전부 (claude -p, opus, 12-09 저녁)
- 문항당 26–176 s, 도구 5–29회, 비용 추정 $0.27–1.54(합 약 $30, 구독 사용량). 결과 `server/askpapers/runs/20261209-claude/`(git 밖).
- **인용 대조:** 답의 `[doc N]` 479건 전부가 그 대화의 도구 결과에 나온 문서였다(지어낸 인용 0).
- 훑어본 답: S05 Hyolith 연구사를 시기별·쪽 인용으로, L05 "같은 지층이지만 같은 시료는 아님"을 정확히 구분, C02 인용 논문 ~95편과 라이브러리 중복 등록까지, F04 도판 11개를 이미지로 직접 확인.

## Qwen 백엔드 (`--backend qwen`, ocrserver Qwen4-35B-A3B)
도구 호출(OpenAI 형식)은 된다. 그러나 16K 슬롯에서:
1. 도구 없이 답을 지어냄 — Hyolith 질문에 0회 호출, 무관한 doc 16·20·22를 인용. `tool_choice: required`는 llama.cpp가 강제하지 않는다 → 첫 답에 호출이 없으면 버리고 "도서관을 먼저 찾아라"고 다시 묻는다(2회까지).
2. 접힌 결과를 잊고 같은 검색·읽기를 반복(160회, 최대 턴에서 멈춤) → 똑같은 호출은 결과 대신 "이미 했다", 도구 25회 예산 뒤엔 도구 없이 답하게.
3. 한국어 답에 한자·중국어가 섞인다.
고친 뒤 Hyolith: 25회·90 s, 원문(Sun 2018, Liu 2020) 근거로 4단계 정리 — 쓸 만하지만 같은 쪽을 겹쳐 읽고 용어 번역이 어색하다.
러너는 서버의 `exceed_context_size_error`에서 실제 n_ctx를 읽어 맞춘다(기본 32K 가정). ocrserver에 `LLM_PARALLEL=2`(요청당 32K)를 요청했다(12-09, 미적용).

## Codex 백엔드 (`--backend codex`, codex-cli 0.165, ChatGPT 로그인)
- 이 서버에서는 `chatgpt.com`의 한 주소(172.64.155.209)로 가는 요청이 시간 초과 — 사용자가 `/etc/hosts`에 `104.18.32.47 chatgpt.com`을 넣어 풀었다(주소가 바뀌면 다시 끊길 수 있음).
- `approval_policy="never"`만으로는 exec가 MCP 호출을 전부 거절한다 → `mcp_servers.papermeister.default_tools_approval_mode="approve"`.
- 4문항: C02 216 s·587회(`read_pages` 365 — `cited_by` 대신 참고문헌을 직접 읽음, 인용 91편), F01 232 s·119회(도판 39개, `get_figure` 53), R01 93 s·31회, S05 100 s·37회. 인용 전부 도구 결과에 있음(지어낸 것 0). 입력 토큰 32만–75만(대부분 캐시).
