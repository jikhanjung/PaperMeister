# ocrserver apt upgrade 뒤 도판·review 작업자가 12시간 멈춤

2026-12-24, 운영 서버(paleoserver) + ocrserver.

## 증상

12-24 22:39 점검: 서버의 figs 마지막 done 10:37, review 마지막 done 10:44. 그 뒤 12시간 0건, 오류 없이 답만 안 옴
(figs submitted 2 — doc 19037 link·19038 panels, review submitted 68). OCR(Chandra)은 정상(3시간 110편).
review가 멈춰 새 문서는 OCR 뒤 6시간 기다렸다가 검토 없이 넘어갔다(`PMSERVER_REVIEW_HOLD_HOURS=6`).

처음엔 10:33에 다시 넣은 review 384행(176)이 figures_worker를 막은 것으로 의심했으나 아니었다.

## 원인 (ocrserver 세션 조사)

12-24 10:40 ocrserver 호스트에서 apt upgrade(libc6 등) → figures_worker 10개가 10:42:26 재시작 →
시작 때의 Codex 로그인 확인(10:42:47)이 출력 없이 실패 → "ChatGPT login required" 판정 → wrapper가 작업자 전체를 일시정지.
이 정지는 `/figures/worker/resume`을 불러야만 풀리는 래치다. 실제 로그인은 정상이었다(`codex login status` = Logged in using ChatGPT).

## 복구

ocrserver 사용자 확인 후 22:41 KST 정지 해제. 이쪽에서 22:49 확인: figs done 2건(19037·19038), 새로 2건 제출.
review는 이 시점 아직 done 0(submitted 71, pending 540) — screen이 도는 데 시간이 걸린다. 다시 넣은 review 384행은 그대로 둔다.

## 제안 (ocrserver로 보냄, 적용은 그쪽 결정)

- 로그인 확인을 몇 번 다시 시도한 뒤에만 "로그인 필요"로 판정, 빈 출력·비정상 종료는 '확인 실패'로 구분
- 정지 중에도 주기적으로 다시 확인해 정상이면 스스로 풀리게
- 래치 정지가 걸리면 알림 — 이번엔 12시간 동안 아무도 몰랐다
