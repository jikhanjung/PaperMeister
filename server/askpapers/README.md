# askpapers — 논문 모음에 묻기 (P01 1단계)

서버(`/PaperMeister/mcp`)가 논문 모음 도구를 MCP로 내놓는다. 여기 있는 것은 그 도구에 모델을 붙이는 방법들이다.
계획: [`devlog/20261209_P01_Paper_Research_Assistant_Plan.md`](../../devlog/20261209_P01_Paper_Research_Assistant_Plan.md)

## 1. Claude Code에서 대화로 (가장 간단)

```bash
claude mcp add --transport http papermeister http://172.16.116.98/PaperMeister/mcp --header "X-PM-User: <내 ID>"
```

그다음 Claude Code에서 그냥 묻는다: "Redlichia 도판 모아줘". 도구 이름은 `mcp__papermeister__*`.
`--scope user`를 붙이면 어느 폴더에서든 쓸 수 있다.

## 2. 한 번 묻고 답만 받기 — `askpapers.py`

표준 라이브러리만 쓴다. 연구소 망에서 서버에 닿는 어느 기계에서나 돈다.

```bash
export PAPERMEISTER_USER=<내 ID>
python3 askpapers.py "태백산 분지 캄브리아기 층서를 요약해줘"            # claude -p (구독 사용량)
python3 askpapers.py --backend api "…"                                  # Claude API (ANTHROPIC_API_KEY, 토큰 과금)
python3 askpapers.py -v "…"                                             # 도구 호출을 보며
```

| 백엔드 | 무엇 | 모델 기본값 | 비용 |
|---|---|---|---|
| `claude` | `claude -p`. 서버를 유일한 MCP 서버로, 내장 도구(파일·셸·웹)는 끈다. 빈 임시 폴더에서 돌아 프로젝트 CLAUDE.md도 안 읽는다 | `opus` | Claude 구독 사용량 |
| `codex` | `codex exec`. 서버를 MCP 서버로 붙이고(`-c mcp_servers…`), 사용자 설정은 무시, 빈 임시 폴더에서 읽기 전용 샌드박스. 시스템 프롬프트는 질문 앞에 붙인다. 먼저 `codex login` | Codex 기본 | ChatGPT 구독 또는 OpenAI 키 |
| `qwen` | ocrserver Qwen4(요청당 128K, 이미지 가능). 대화가 60K를 넘으면 오래된 결과를 접는다. 도구 없이 답하면 다시 묻고, 같은 호출 반복은 막고, 도구 40회 예산 | `qwen` | 없음 |
| `api` | Messages API 도구 루프를 여기서 돈다. 도판 이미지는 이미지 블록으로 모델에 간다 | `claude-opus-5-5` | API 토큰 |

시스템 프롬프트는 두 백엔드가 같은 [`system_prompt.md`](../backend/assistant/system_prompt.md)를 쓴다(웹 채팅과 같은 파일).

## 3. 평가 — `questions.json`

```bash
python3 askpapers.py --eval questions.json --out runs/<이름> [--only F01,R02] [--backend api]
```

질문마다 `runs/<이름>/<id>.md`(답 + 보고 싶은 것), `<id>.jsonl`(도구 호출까지 전부), `summary.tsv`(시간·호출 수·비용).
`runs/`는 git에 넣지 않는다. 질문 분류: F 도판 모으기 · R 지역·지층 · L 문헌 찾기 · C 인용 따라가기 · S 종합.

## 도구

| 도구 | 하는 일 |
|---|---|
| `search` | 본문·제목·저자 전문 검색(FTS5 문법). 논문별 쪽·snippet |
| `get_document` | 서지, 초록, 컬렉션, 쪽 수, 도판·참고문헌 수, 피인용 수, 섹션 목차(쪽) |
| `read_pages` | 쪽 원문(1부터, 한 번에 30쪽, `max_chars`에서 끊고 `continue_from`) |
| `find_figures` | 도판 캡션 + 도판 항목(표본 라벨·번호·설명) 검색, image_url |
| `get_figure` | 도판 하나 전부 + 이미지(모델이 직접 본다). 3D 모델이 있는 패널에는 `model_3d`(보기·PLY·JSON·분할 그림 주소) |
| `get_model_3d` | 3D 모델 하나: 표본, 기복, 부위 목록, 내려받을 주소, 분할 그림 하나(모델이 직접 본다) |
| `references` / `cited_by` | 참고문헌 목록(보유 논문은 `in_library`) / 이 논문을 인용한 보유 논문 |
| `list_collections` | 컬렉션 트리(id로 검색 범위를 좁힌다) |

쪽 번호는 어디서나 1부터다. 답의 인용 형식은 `[doc N p.M]`, `[fig N]`.
