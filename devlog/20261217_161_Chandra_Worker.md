# 161 — 이 서버 GPU의 Chandra worker

2026-12-17. 사용자 지시: worker 컨테이너를 여기에 띄우고 ocrserver가 쪽을 나눠 보낸다. ocrserver 쪽 사용자는 만들어 시험하는 것까지 승인했다(wrapper 0.3.31, 운영 배포는 시험 뒤 따로).

## 정한 것

- wrapper가 우리 HTTP 주소로 쪽을 보낸다. Docker 소켓·SSH는 주지 않는다.
- 한 문서에 두 모델의 쪽이 섞여도 된다. 쪽마다 `backend`·`model`이 결과 JSON에 온다. 우리 서버는 0.32.2부터 이 둘도 OCR JSON에 남긴다(`ocr.PAGE_READ_FIELDS`; 검토 서버에는 보내지 않는다).
- 파일은 [`server/deploy/chandra-worker/`](../server/deploy/chandra-worker/README.md), 도는 곳은 `/srv/chandra-ocr-worker`(12-18부터; 전에는 `/data/pmserver/chandra-worker`).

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

## ocrserver에서 한 시험 (그쪽이 알려 온 결과)

- 일반 34쪽: 모두 첫 읽기에서 끝남, 평균 30초(최대 57초) → **하루 약 2,800쪽**(로컬 시험의 추정은 3,600쪽).
- 정확도(PDF 글자가 정답인 22쪽): 그쪽 chandra보다 나은 쪽 6, 같은 쪽 9, 못한 쪽 7 — 같은 수준.
- 어려운 3쪽: 13,000토큰대 표는 175초에 끝남. 되풀이 2쪽은 세 번까지 읽어 하나는 끝나고 하나는 잘림.
- 13쪽 문서를 나눠 읽는 중에 연결을 끊음: 그 쪽은 그쪽 chandra가 다시 읽었고 13쪽 모두 ok.
- worker 자체를 내리는 시험은 하지 않았다.

## 남은 것

1. ~~포트 열기~~ — 사용자 승인으로 열었다(`172.16.116.98:8190`, ocrserver 주소만). 키도 사용자가 전달했다.
2. ~~ocrserver의 시험~~ — 통과. wrapper 0.3.31 운영 배포는 그쪽 사용자가 정한다.
3. ~~0.32.2 배포~~ — 사용자 승인으로 배포했다(서버 PostgreSQL 테스트 380 통과).

## 운영 시작 (12-17 04:52)

wrapper 0.3.31이 운영에 올라가 실제 쪽이 온다. 첫 섞인 문서(`cd75d86dcf38`, 27쪽): 배포 전에 읽은 14쪽은 `null`, `local` 10쪽, `paleoserver` 3쪽으로 저장됐다 — 그쪽이 알려 온 값과 맞고, 빠지거나 빈 쪽이 없고 검토까지 끝났다. 이어진 네 문서도 같다.

| | `backend` | `model` |
|---|---|---|
| ocrserver의 chandra | `local` | `chandra-ocr-2` |
| 이 서버의 worker | `paleoserver` | `chandra-ocr-2 Q8_0` |

worker는 알리지 않고 내려도 된다(그쪽이 그 쪽을 다시 읽는다).

## GPU가 떨어져 나감 (12-17 06:44)

운영 시작 1시간 52분 만에 커널이 `Xid 79, GPU has fallen off the bus`를 남기고 GPU가 사라졌다. 이어서 `Node Reboot Required`. 모델 컨테이너는 죽었고(139), 다시 뜨지 못한다. **서버를 재부팅해야 돌아온다.**

- ocrserver는 `/health` 502를 보고 쪽을 보내지 않는다. 그 뒤로도 OCR은 그쪽 혼자 계속했고, 실패한 문서는 없다.
- 원인은 모른다. 흔한 것은 전원 부족·보조전원 접촉, 카드 접촉, 과열이다. 05:00에는 71도·96%였다. 30쪽 시험 때는 이런 일이 없었다 — 쉬지 않고 두 시간 돌린 것은 처음이다.
- 사용자 결정으로 컨테이너 둘을 내리고 재시작 정책을 `no`로 바꿨다. 재부팅해도 저절로 뜨지 않는다.
- 다시 쓸 때: 전원을 끄고 보조전원·카드를 확인 → `sudo nvidia-smi -pl 150`(재부팅하면 풀린다) → `cd /srv/chandra-ocr-worker && docker compose up -d` → ocrserver에 알림.

## 이미지로 (12-18)

사용자 요청: worker를 이미지로 만들어 Docker Hub에 올린다. 모델은 넣지 않고(라이선스상 재배포가 되고, 이미지가 커진다), **처음 시작할 때 GPU의 남은 메모리를 보고 F16(≥12 GiB) 또는 Q8_0(≥7 GiB)을 받는다**(사용자 제안). vLLM이 쓰는 원본 가중치는 실행기가 달라 고르지 않는다 — F16 GGUF가 같은 정밀도다.

- `koprifossillab/chandra-ocr-worker:0.1.0`(Docker Hub 공개, 압축 2.66 GB; 이 서버의 로그인이 연구실 계정이라 그 이름으로 올렸다 — 사용자 결정): llama.cpp 공식 이미지(digest 고정) + `entrypoint.sh` + `models.txt`(리비전·sha256 고정).
- 시험(이 서버 GPU는 고장이라 GPU 없이): GPU가 없으면 69로 멈춤, 틀린 값·키 없음은 64, 받기 18초(0.7 GB)·sha256 확인·두 번째 시작은 받지 않음, 틀린 파일은 `.bad`로 치우고 65, CPU로 떠서 키 있으면 답하고 없으면 401. **GPU로 모델을 고르는 부분과 F16은 돌려 보지 못했다.**
- 기관망이 HTTPS를 다시 서명해 컨테이너의 curl이 거부한다 → 호스트 CA 묶음을 붙이고 `CURL_CA_BUNDLE`. 확인을 끄지는 않았다.
- 모델 라이선스(modified OpenRAIL-M: 연구·개인, 또는 200만 달러 이하 조직; Datalab과 경쟁 금지)는 README와 이미지 라벨에 적었다.
- compose는 이 이미지를 쓴다. 모델 컨테이너는 받기 위해 바깥으로 나갈 수 있게 바뀌었다(전에는 막혀 있었다). 이 서버에서는 GPU가 돌아온 뒤 새 compose로 띄운다.

## 자리를 옮김 (12-18)

사용자 결정: 설정은 `/srv/chandra-ocr-worker`(compose, gate 설정, `.env`, `api_key`), 모델은 `/data/chandra-ocr-worker/models`(`.env`의 `MODELS_DIR`). 루트 디스크가 좁아 모델은 `/data`에 둔다. 옛 `/data/pmserver/chandra-worker`는 지웠다. 컨테이너는 아직 만들지 않았다(GPU 고장). 다시 띄울 때: `cd /srv/chandra-ocr-worker && docker compose up -d`.

## ocrserver로 넘기자고 제안 (12-18)

사용자 판단: worker는 ocrserver wrapper가 쓰고 제어하니 이미지·설명서·등록 목록은 그쪽이 맡는 게 낫다. 각 GPU 기계는 띄우기만 한다. ocrserver 세션에 넘길 내용과 아직 시험 못 한 것(GPU로 고르기, F16)을 보냈다. 그쪽 사용자가 받으면 이 폴더는 안내만 남긴다.

ocrserver 사용자가 받았다: 소스는 `jikhanjung/ocrserver`의 `worker/`(그쪽 commit c4899ad, devlog 077). 우리와 다른 것은 주석과 이미지 source 라벨뿐이고 동작은 같다. 이미지 이름은 그대로(`koprifossillab/chandra-ocr-worker`), 0.1.0은 다시 빌드하지 않았다. 이 저장소의 복사본은 지우고 [안내](../server/deploy/chandra-worker/README.md)만 남겼다. GPU가 돌아오면 `/srv/chandra-ocr-worker`에서 띄우고 ocrserver에 알린다 — 첫 쪽과 `GPU 0: … → Q8_0` 로그 확인.

## 재부팅 (12-18 ~ 12-20)

- **종료가 43시간 멈춰 있었다.** 12-18 21:41:05에 `sudo reboot`, 1초 뒤 systemd의 기록이 끊겼다. 21:44에 커널이 `systemd:1`, `plymouthd`, `setfont`, `Xwayland`가 122초 넘게 막혔다고 남겼고, `nvidia-modeset: Error while waiting for GPU progress`가 5초마다 12-20 16:30:38까지 이어졌다. 버스에서 떨어진 GPU를 화면 코드가 기다리면서 systemd(PID 1)까지 막힌 것으로 본다. 서비스는 그동안 꺼져 있었다.
- **부팅은 2분 9초.** 그중 80초가 `/data`(8 TB HDD)의 fsck다(저널 복구). 정상 종료 뒤의 부팅(12-08)에서는 바로 끝났고, 비정상 종료 뒤의 11-17에도 65초 걸렸다. chkrootkit 20초, 펌웨어 19초, docker 10초.
- 다음에 GPU가 떨어지면 보통의 `reboot`는 멈출 수 있다. 서비스를 먼저 내리고(`docker compose stop`), `sync` 뒤 `sudo systemctl reboot --force --force`나 SysRq(REISUB)를 쓴다.
- 새 이미지가 실제 GPU에서 고른 것: 남은 7,651 MiB → Q8_0(12-20). 전력 한도 150 W로 16:37에 띄워 실제 쪽 2개를 읽었고(최고 63도), 사용자 지시로 16:39쯤 내렸다. 재시작 정책은 `no`.

### `/data2`의 SSD (12-20 점검)

운영 DB와 Docker 전체(`/data2/docker`)가 있는 Crucial MX300 525 GB(`/dev/sdb`): 수명은 11%만 썼지만 교체된 블록 601, 읽기 실패 누적 37,023(남은 기록 5건은 모두 한 자리, LBA 11757592), 읽지 못하는 섹터 1. 커널 기록(10-23 이후)에는 디스크 오류가 없고, 대기 중인 불량 섹터도 0이다. DB 파일 전체 5.56 GB를 체크섬을 보며 읽었고 실패 0. 백업은 다른 디스크(`/data`)와 NAS에 있다. **급하지 않지만 바꾸는 것을 권했다.** 교체된 블록·읽기 실패 수가 늘면 바로 옮긴다.
