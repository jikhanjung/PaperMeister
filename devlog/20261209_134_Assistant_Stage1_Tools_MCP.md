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
