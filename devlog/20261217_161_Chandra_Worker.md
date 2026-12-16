# 161 — 이 서버 GPU의 Chandra worker

2026-12-17. 사용자 지시: worker 컨테이너를 여기에 띄우고 ocrserver가 쪽을 나눠 보낸다. ocrserver 쪽 사용자는 만들어 시험하는 것까지 승인했다(wrapper 0.3.31, 운영 배포는 시험 뒤 따로).

## 정한 것

- wrapper가 우리 HTTP 주소로 쪽을 보낸다. Docker 소켓·SSH는 주지 않는다.
- 한 문서에 두 모델의 쪽이 섞여도 된다. 쪽마다 `backend`·`model`이 결과 JSON에 온다. **우리 서버가 이 둘을 남기려면 `ocr.PAGE_READ_FIELDS`에 더하고 배포해야 한다**(0.32.1은 `truncated`·`temperature`만).
- 파일은 [`server/deploy/chandra-worker/`](../server/deploy/chandra-worker/README.md), 도는 곳은 `/data/pmserver/chandra-worker`.

llama.cpp 앞에 nginx를 둔 것은 들어오는 주소를 제한하려는 것이다(호스트 방화벽은 Docker가 연 포트를 막지 못하고, 바꾸려면 sudo가 필요하다).

## 시험 (포트는 127.0.0.1에만)

| 무엇 | 결과 |
|---|---|
| 전체 한도 18,000이 8 GB에 들어가는가 | 예. 최대 6,190 MiB(실제 한도는 18,176) |
| 가장 긴 표 2쪽(스트리밍, 출력 한도 없음) | 13,219·13,270토큰에서 끝남, 전 시험과 같은 길이, 173~175초 |
| 끝나지 않는 글 | 전체 한도에서 `length`로 멈춤, 239초 |
| 연결을 끊으면 | 3초 뒤 GPU 0% |
| 키 없음·틀린 키 | 401 |
| `/health` | 키 없이 200, 모델이 내려가면 502 |
| 읽는 도중 worker를 내리면 | 스트림이 오류 없이 **`finish_reason` 없이** 끝난다 — 받는 쪽이 실패로 봐야 한다 |
| 다시 뜨기 | 7초 |
| 허락하지 않은 주소, 다른 경로 | 403, 404 |

ocrserver의 주소에서 `/health`가 200으로 통과하는 것까지 확인했다(02:45). 쪽을 보내는 시험은 키를 받은 뒤다.

## 남은 것

1. ~~포트 열기~~ — 사용자 승인으로 열었다(`172.16.116.98:8190`, ocrserver 주소만). 키 전달 — 사용자.
2. ocrserver가 wrapper 0.3.31로 시험.
3. `backend`·`model` 저장.
