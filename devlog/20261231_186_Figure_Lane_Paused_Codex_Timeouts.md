# 186. codex 연결 실패로 도판 제출을 멈춤 (2026-12-31)

## 증상

- 16:24쯤부터 ocrserver의 panels 항목이 평소 약 30초에서 260~600초로 느려지고 `session exceeded 600s`가 났다.
- 17:17쯤부터 detect·link·panels가 모두 `codex exit 1: workspace routing discovery timed out`으로 실패했다(시도마다 약 240초).
- 워커 10개는 살아 있고 정지 상태도 아니었다. status.openai.com에 공지는 없었다(17:36). Claude를 쓰는 검토, OCR, 임베딩은 정상.
- 원인은 모른다. codex가 OpenAI에 연결하는 단계로 짐작한다. ocrserver 세션에 확인을 요청했다(20:00).

## 한 일 (사용자 승인)

19:59에 `/srv/pmserver/.env.django`에 `PMSERVER_FIGS_MAX_JOBS=0`을 더하고(전에는 줄이 없어 기본값 2)
`docker compose up -d --no-deps worker`로 워커만 다시 만들었다. 백업은 `.env.django.bak-20261231-figs`(600).
웹은 다시 만들지 않았다. `/healthz` ok, 임베딩이 이어지는 것을 확인했다.

0이면 새 문서를 시작하지 않는다. **이미 제출된 문서는 결과를 받은 자리에서 다음 요청을 바로 내므로**
(`figs_stage.run_pass`) 19561·19562는 세 번 실패할 때까지 간다.

## 복구되면

1. `.env.django`에서 `PMSERVER_FIGS_MAX_JOBS=0` 줄을 지우고 `cd /srv/pmserver && docker compose up -d --no-deps worker`.
2. 실패한 문서를 다시 연다: gave_up 19555(detect)·19556(link)·19557(detect)·19558(link)·19559(detect)·19560(detect),
   그리고 19561·19562의 결과를 보고. 시도 횟수(`detect_attempts`·`link_attempts`·`panel_attempts`)를 0으로 돌리고
   `figs_stage.enqueue(doc, priority=run.priority, reopen=True)`.
3. 19554는 `done`이지만 도판 294169·294171이 나뉘지 않았다(`panel_attempts` 3). 같이 되돌린다.
4. 19260(12-30)은 이번 장애와 무관하다 — 37·46·52쪽이 열리지 않는 PDF다.

## 복구 확인용 제출 (2027-01-01, 사용자 승인)

- 19561(detect)·19562(link)도 12-31 20:40·20:53에 gave_up이 됐다. 다시 열 문서는 19554~19562 전부다.
- 제출을 멈춘 동안은 복구를 알 수 없어, 매시간 보고 때 19562의 link 항목 하나만 직접 제출한다.
  `link_attempts`를 0으로, `run.attempts`를 2로 두고 `figs_stage.step(run, now)`를 부른다. `PMSERVER_FIGS_MAX_JOBS=0`은 그대로이고,
  응답이 없으면 한 번에 gave_up으로 돌아간다. 성공하면 그 문서의 다음 단계는 이어서 나간다.
- 07:47 제출 → 08:00 실패. 세 번 모두 같은 오류(`workspace routing discovery timed out`). 아직 복구되지 않았다.
