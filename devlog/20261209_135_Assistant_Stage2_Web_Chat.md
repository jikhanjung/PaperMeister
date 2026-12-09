# 135 — 조수 2단계: 웹 채팅 (`/ask`, Claude·Codex)

계획: [P01](./20261209_P01_Paper_Research_Assistant_Plan.md) 2단계. 1단계 도구·MCP는 [134](./20261209_134_Assistant_Stage1_Tools_MCP.md).

## 결정
- **모델은 CLI 둘**: Claude(`claude -p`, 연구실 계정 `CLAUDE_CODE_OAUTH_TOKEN`)와 Codex(`codex exec`, ChatGPT 로그인 auth.json).
  질문마다 고른다. Qwen은 웹에 넣지 않았다(종합 질문 품질 — 134). 정식 운영은 API 키로 옮긴다.
- **에이전트 루프는 웹 밖**: 새 컨테이너 역할 `assistant`(같은 이미지, `manage.py assistant_worker`). 웹은 `Turn`을 queued로
  저장만 하고, 페이지는 1.5초마다 폴링한다. SSE는 동기 gunicorn 워커 3개를 붙잡으므로 택하지 않았다.
- **도구 한도는 MCP에서**: CLI가 `X-PM-Turn`을 보내면 MCP가 호출을 세고 120번을 넘으면 "지금 답하라"는 오류를 준다.
  Codex에는 호출 상한 플래그가 없고(C02에서 587번), Claude의 `--max-turns`와 의미도 달라, 한 곳에서 같은 방법으로 막는다.
- **대화 맥락**: CLI 세션을 이어 쓰지 않고(`--no-session-persistence`, `--ephemeral`), 앞 질문 4개와 답(6,000자까지)을 프롬프트 앞에 붙인다.
  두 CLI가 같은 방식이고 컨테이너에 상태가 남지 않는다.
- **CLI는 이미지에**: npm 패키지가 네이티브 바이너리를 품고 있어(claude glibc 297 MB, codex static musl 294 MB) `node:22-slim`
  단계에서 받아 바이너리만 복사한다 — 최종 이미지에 Node가 없다. 버전은 ARG로 고정(2.1.340 / 0.175.0).
- 시스템 프롬프트는 `server/backend/assistant/system_prompt.md` 하나(askpapers도 이것을 읽는다) + 웹 메모(Markdown 렌더, 앞 대화, 셸 금지).

## 구현
- `assistant/models.py`: `Conversation`(사용자별) · `Turn`(queued→running→done/failed/cancelled, 답·오류·도구 수·초·비용·usage) · `TurnEvent`.
- `assistant/runner.py`: 두 CLI 실행(빈 임시 디렉터리, 프롬프트는 stdin), stream-json / `--json` 이벤트에서 도구 호출을 뽑아 콜백,
  시간 초과·취소 시 프로세스를 죽인다. askpapers에서 검증한 플래그 그대로.
- `assistant/worker.py` + `assistant_worker` 명령: 큐에서 꺼내(경쟁 안전한 조건부 update) 스레드 풀(기본 2)로 실행, 시작 시
  고아 running을 실패 처리, 파일 잠금으로 한 인스턴스.
- `assistant/chat.py`, `templates/assistant/chat.html`: 3단(대화 목록 | 대화 | 출처 iframe). 진행은 "검색: Redlichia" 같은 줄로,
  끝나면 답 HTML. 취소, 대화 지우기, 예시 질문.
- `assistant/render.py`: Markdown → nh3. `[doc N p.M]`/`[fig N]` 칩(링크·code 안은 건드리지 않음), 인용 도판 썸네일 줄,
  `http://web:8000/…` 링크를 사이트 경로로.
- 배포: Dockerfile `clis` 단계, entrypoint `assistant` 역할(`CODEX_HOME`=데이터 마운트), compose `assistant` 서비스
  (`.env.assistant`는 선택, `extra_hosts chatgpt.com:104.18.32.47`), build.sh 스모크에 `claude/codex --version`.
- 테스트 13개(`tests/test_chat.py`): 큐·권한·한 번에 한 질문, 가짜 러너로 실행·렌더, 실패·이력, 취소, 실행 중 대화 삭제,
  고아 처리, MCP 한도, 프롬프트 이력, **가짜 CLI 실행 파일**로 claude/codex 출력 파싱과 시간 초과·취소.

## 확인
- 서버 테스트 168 통과, ruff 통과, `makemigrations --check` 깨끗.
- 이 호스트의 실제 CLI로 러너만 라이브 MCP에 돌림(Estaingia, 앞 대화 1턴 포함): Claude 16초·도구 7번·$0.17, Codex 33초 — 둘 다 [doc 4126 p.1] 인용.
