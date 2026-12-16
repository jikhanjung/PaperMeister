# 152. FTS5가 읽지 못하는 검색어를 다듬어 다시 찾기

2026-12-16. 서버 검색(웹·API·assistant/MCP 도구). 배포 전.

## 문제

assistant 대화 기록의 검색어(P01)를 다시 돌려 보니 본문 검색어 252개 중 11개, 도판 검색어 78개 중 3개가 FTS5 문법 오류였다. 오류가 나면 검색어 전체를 한 구절로 다시 찾아 거의 언제나 0건이 된다. 모델에게는 오류가 아니라 "없음"으로 보인다.

- 따옴표 없는 낱말 속 부호: `Cuen-Romero`, `M'Coy`, `St.`, `Kobayashi,`, `Табл.`
- 괄호 옆에 낱말을 바로 붙임: `Lichidae (peculiar OR unusual)` — FTS5는 괄호 옆에서는 `AND`를 생략할 수 없다.

## 고친 것

- `papermeister/search_rank.py`
  - `repair_query`: 부호가 든 낱말에 따옴표(`"Cuen-Rom"*`처럼 접두어는 유지), 괄호 옆에 `AND`, 짝이 안 맞는 괄호·갈 곳 없는 연산자·부호만 있는 조각은 뺀다. `a AND NOT b` → `a NOT b`. 맨 앞 `NOT`은 빼면 뜻이 반대가 되므로 다듬지 않는다.
  - `fts_attempts`: 그대로 → 다듬은 것 → 전체를 한 구절.
- `library/search.py`(본문·제목)와 `assistant/tools.py`(도판·항목)가 이 순서로 시도한다. **FTS5가 읽는 검색어는 전과 똑같이 동작한다.**
- 데스크톱 `papermeister/search.py`도 같은 문제가 있지만 이번에는 고치지 않았다(요청은 서버). `fts_attempts`를 쓰면 된다.

## 확인

- 실제로 실패한 14개를 운영 DB에서 읽기 전용으로: 10개가 찾는다(본문 2~199편, 도판 5·7편). 나머지 4개는 그 낱말이 모두 나오는 쪽이 없다.
- 테스트: `tests/test_search_rank.py` 17개, 서버 310개 통과.
