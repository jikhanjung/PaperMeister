# 업로드 상한 500 MB → 1 GB

2026-12-30, 서버 0.33.7. 사용자 요청: "1GB 로 올려보자."

## 한 파일이 지나가는 길과 상한

| 곳 | 전 | 후 |
|---|---|---|
| nginx `client_max_body_size` (`/etc/nginx/snippets/PaperMeister-subpath.conf`) | 500M | 1040M |
| 서버 `PMSERVER_MAX_UPLOAD_MB` (웹 업로드·pmsync 공통) | 500 | 1024 |
| gunicorn `--timeout` (`GUNICORN_TIMEOUT`) | 120초 | 900초 |
| OCR `PMSERVER_OCR_MAX_MB` | 500 | **500 그대로** |

- nginx를 앱보다 조금 크게 둔다. 넘은 파일은 앱이 `too_large`와 이유를 붙여 거절하고, multipart의 덧붙는 바이트 때문에 1 GB 파일이 먼저 막히지 않는다. `tests/test_blobs.py`가 두 값의 순서를 본다.
- gunicorn sync worker는 요청 본문을 읽는 동안 heartbeat를 보내지 않으므로, 120초 안에 다 못 받은 업로드는 worker째 죽는다(nginx가 `proxy_request_buffering off`로 바이트를 바로 넘긴다). 1 GB면 8.5 MB/s가 필요했다. 900초면 1.2 MB/s. pmsync의 업로드 제한은 1,800초다.
- 대신 멈춘 요청 하나가 worker 셋 중 하나를 최대 15분 잡을 수 있다.

## OCR은 아직 500 MB

ocrserver 앞의 nginx가 500 MB, 검토의 필드 상한(`REVIEW_MAX_UPLOAD_MB`)이 512 MB다(`docs/WRAPPER_API.md`). 그래서 500 MB~1 GB PDF는 서버에 보관되지만 OCR은 바로 `too_large`로 실패한다. ocrserver가 상한을 올리면 `PMSERVER_OCR_MAX_MB=1024`로 맞추고 실패한 것을 다시 돌린다. OCR 제출은 파일을 통째로 메모리에 올린다(`requests`의 multipart).

지금 서버에서 가장 큰 PDF는 494 MB(doc 19673, OCR 대기), OCR까지 끝난 것 중에서는 402 MB(doc 10766)다.

## pmsync에서 막히던 자리

500 MB가 넘는 파일은 목록(snapshot) 보내기까지는 되고, 파일 올리기(`PUT /api/v1/blobs/<sha256>`)에서 nginx가 거절했다. pmsync는 그 파일만 실패로 적고 나머지를 계속 올리며, 다음 동기화 때 다시 시도한다. pmsync 자체에는 크기 제한이 없다 — 상한이 오르면 새 판 없이 다시 올라간다.

## 확인

서버 시험 386 통과·62 건너뜀, ruff 통과. 실제 1 GB 파일 전송은 배포와 nginx 반영 뒤에 본다.
