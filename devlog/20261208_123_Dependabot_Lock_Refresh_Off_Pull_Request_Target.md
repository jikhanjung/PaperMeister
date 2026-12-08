# 123 — Dependabot lock refresh: `pull_request_target` → `pull_request` (2026-12-08)

`Dependabot lock refresh`가 12-07 19:05Z부터 매번 `startup_failure`였다. 그래서 Dependabot PR의 lock이 갱신되지 않았고, 그 PR들의 Security(lock-check)가 실패했다.

## 원인

**GitHub가 공개 저장소의 `pull_request_target`을 기본으로 막는다.** 워크플로 파일 문제가 아니었다.

- 마지막 성공(11-09)과 첫 실패(12-07) 사이에 `dependabot-lock-refresh.yml`은 바뀌지 않았다. `pull_request_target`은 main의 파일을 쓰고, `308c1ac`의 수정은 첫 실패 뒤였다.
- 같은 PR에서 `pull_request`로 도는 Tests·CodeQL은 정상이었다.
- `gh run view`와 REST API는 "This run likely failed because of a workflow file issue"만 준다. job도, check run도 0개다.
  **실제 이유는 공개 실행 페이지의 annotation에만 있었다**:
  > GitHub restricts `pull_request_target` on public repositories by default. To allow the event trigger, configure an Actions policy.
  > (https://gh.io/securely-using-pull_request_target#default-policy-for-pull_request_target)
- 저장소 Actions 정책 API는 `koprifossillab` 토큰으로 403이었다(읽을 권한 없음).

## 고친 것 (`9afed89`)

선택지는 둘이었다. 사용자가 1을 골랐다.
1. 트리거를 `pull_request`로 바꾼다.
2. 저장소 설정에서 `pull_request_target`을 다시 허용한다.

1을 고른 이유는 두 가지다. 설정을 건드리지 않아도 되고, 공개 저장소에서 위험한 트리거를 아예 쓰지 않게 된다.
Dependabot이 띄운 `pull_request` 실행은 기본 토큰이 읽기 전용이다. 하지만 `permissions: contents: write`를 주면 PR 브랜치에 push할 수 있다.

- paths에 `server/requirements.txt`·`server/requirements-dev.txt`를 더했다. 루트 Dependabot 항목이 이 파일들도 올리고(`894cbee`), `make lock`이 서버 lock도 만든다.
- 주석에 적었다: `LOCK_REFRESH_TOKEN`은 이제 **Dependabot 시크릿**에 넣어야 한다. Dependabot이 띄운 실행은 Actions 시크릿을 못 읽는다.

## 확인

- **#50**(PyQt6 6.12.1)
  - `@dependabot rebase` 뒤 lock refresh가 성공했고, lock 커밋 `6420eac`를 push했다.
  - 그 커밋의 CI는 `action_required`였다. 기본 토큰으로 push하면 CI가 다시 돌지 않는다(루프 방지). 사용자가 워크플로마다 Approve and run 했다. CodeQL만 승인한 뒤 Tests·Security를 따로 승인해야 했다.
  - 모두 green이 된 뒤 squash 병합했다(`bb6e3a3`).
- **#52**(pyzotero 1.18)
  - `@dependabot rebase`를 두 번 달았지만 Dependabot이 반응하지 않았다. Dependabot Updates 작업도 생기지 않았다.
  - `@dependabot recreate`로 새 main 위에 다시 만들어졌고, 이번 lock 커밋(`8fd264d`)은 승인 없이 CI가 돌아 green이었다. squash 병합했다(`e35d31f`).
- main CI(`e35d31f`)는 Tests·Security·CodeQL 모두 성공이다. 열린 PR은 0개다.

## 그 밖에

- 이 체크아웃의 원격이 `git@github.com:`(koprifossillab 키)이라 push가 거부됐다.
  `~/.ssh/config` 주석대로 `git@github-jikhanjung:jikhanjung/PaperMeister.git`으로 바꿨다. 저장소 로컬 `user.name`/`user.email`도 `Jikhan Jung <honestjung@gmail.com>`으로 설정했다(사용자 승인).
- Dependabot 명령 댓글은 쓰기 권한이 있는 계정(jikhanjung)으로 달아야 한다. 활성 gh 계정은 koprifossillab이라 이 세션에서는 사용자가 직접 달았다.
