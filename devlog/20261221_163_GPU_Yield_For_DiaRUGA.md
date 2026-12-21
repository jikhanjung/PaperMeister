# 163 — 이 서버 GPU를 DiaRUGA와 나누기

2026-12-21. 코드 변경 없음 — 결정과 요청만 남긴다.

## 계기

사용자가 이 서버의 Chandra OCR worker([161](./20261217_161_Chandra_Worker.md))를 켜 달라고 했다. 그때 GPU(RTX 3060 Ti 8 GB)는
DiaRUGA SAM2 전수 검출(`261220_rs21-gc02_90cm`, 09:44 시작)이 4.7 GB를 쓰고 있었고 남은 메모리는 약 3.3 GB였다.
worker는 시작할 때 7 GiB 이상이 비어 있어야 Q8_0을 올리고, 돌면서 최대 약 6.2 GB를 쓴다. 띄우면 worker가 서지 못하거나
SAM2가 메모리 부족으로 죽는다. 그래서 켜지 않았고, 사용자는 그대로 두기로 했다.

## 결정 (사용자)

- **DiaRUGA가 먼저다.** 계속 돌아야 하는 쪽이라 worker는 DiaRUGA가 GPU를 안 쓸 때만 돈다.
- **양보 기능은 ocrserver가 준비하는 worker에 넣는다.** 이 서버 전용 cron 스크립트(처음에 제안한 `chandra_gate.sh`)는 만들지 않는다.
  설치된 worker는 이미 ocrserver 저장소 `worker/`(c4899ad·c10c979)와 같은 compose·이미지 0.1.0이다.

## 조사한 것

- DiaRUGA의 GPU 작업은 대부분 호스트 cron `/srv/DiaRUGA/bin/poll_nas.sh`(매분, `flock /tmp/DiaRUGA-poll.lock`)가 `docker compose run`으로 띄운다.
  할 일이 없으면 1~2초에 끝나고 GPU를 건드리지 않는다. 새 슬라이드가 오면 그룹핑·합성 뒤 검출(YOLO·SAM2)로 몇 시간 쓴다. 사람이 손으로 돌리기도 한다.
- worker는 언제 내려도 된다. 읽던 쪽은 wrapper가 다른 곳에서 다시 읽고, 쉬는 worker에는 쪽을 보내지 않는다(ocrserver `worker/README.md`).
- worker는 켜질 때 모델을 GPU에 한 번에 올린다. 그래서 worker가 떠 있을 때 DiaRUGA가 시작하면 **DiaRUGA 쪽이 먼저 죽는다.**
  worker가 알아서 비켜 주는 것만으로는 늦고, DiaRUGA가 GPU를 쓰기 **직전에** 미리 알리는 단계가 필요하다.

## ocrserver에 보낸 요청 (12-21, "ocrserver - ocrserver" 세션, Remote Control이라 읽음 확인 없음)

1. 다른 프로세스가 GPU를 쓰기 시작하면 모델을 내려 메모리를 비운다.
2. GPU가 몇 분 동안 계속 비면(다른 compute 프로세스 없음, 남은 메모리가 필요량 이상) 다시 올린다.
3. 우선 쪽이 "곧 쓴다"고 미리 알리는 신호(예: 호스트에서 마운트한 yield 파일)가 있으면 내려가고, 없어지면 조건을 보고 올라온다.
4. 전력 한도가 기대값(.env)보다 높으면 올라오지 않는다. 재부팅하면 `nvidia-smi -pl`이 풀리고, 12-17 Xid 79는 한도 없이 전부하로 돌던 중에 났다.
5. 컨테이너 안에서 다른 GPU 프로세스를 어떻게 알아볼지 확인한다(PID 네임스페이스 때문에 프로세스 목록이 비어 보일 수 있다).

함께 물은 것: 하루에도 여러 번 오르내려도 wrapper가 등록·알림 없이 다시 붙잡는지, 새 태그가 나오면 이 서버에서 할 일(.env 항목, 신호 경로).

## 다음

새 이미지가 오면:
1. `/srv/chandra-ocr-worker`를 새 태그로 갱신한다.
2. DiaRUGA `poll_nas.sh`의 GPU 단계 직전에 양보 신호를 세우고 메모리가 빌 때까지 기다리게 한다(DiaRUGA 저장소에서 고쳐 `sync_to_srv.sh`로 반영).
3. 첫 슬라이드 때 worker가 내려가고, 끝난 뒤 다시 올라오는지 본다.

이 서버가 둘째 OCR로 돌면 하루 약 2,800쪽을 더 읽는다(161).

## 그 뒤 같은 날 — 0.2.0이 와서 띄웠다

- ocrserver가 worker 0.2.0을 만들었다(ocrserver 3459418, 그쪽 devlog 078). yield 파일, 다른 프로그램(메모리 +1,024 MiB), 전력 한도(`POWER_MAX_W`)로 내려가고,
  셋이 모두 풀린 상태가 300초 이어지면 다시 올라온다. 컨테이너 안에서는 `nvidia-smi`가 프로세스를 보여 주지 않아 다른 프로그램은 메모리로만 안다.
  wrapper는 하루 몇 번 오르내려도 등록·알림 없이 다시 붙잡는다(그쪽 답).
- **이미지는 여기서 빌드·push했다**(이 서버만 koprifossillab에 로그인돼 있다, 사용자 승인): `koprifossillab/chandra-ocr-worker:0.2.0`·`latest`,
  digest `sha256:3ae178cec33d1c5196ef81f98f36166f2da15c286f8ee786a73a6d278862c479`.
- **DiaRUGA 쪽은 따로 띄운 세션이 했다**(tmux `DiaRUGA`, DiaRUGA devlog 356, 브랜치 `work/20261221-paleoadmin` 8dcf582). `poll_nas.sh`가 아니라
  `segment_diatoms.py`의 `gpu_lock()` 직후에 신호를 세운다 — 손으로 돌린 검출도 덮는다. 메모리가 SAM2 6,144 / YOLO 2,048 MiB 빌 때까지 최대 60초 기다리고,
  끝·실패·SIGTERM에 걷는다. SIGKILL로 남으면 폴러가 GPU 잠금이 비어 있을 때 걷는다. 합성은 CPU라 다른 GPU 단계는 없다.
- `/srv/chandra-ocr-worker`: compose 0.2.0(옛것 `docker-compose.yml.0.1.0`), `.env`에 `POWER_MAX_W=150`, `signal/`(paleoadmin 755).
  재시작 정책은 `unless-stopped`로 두었다 — 이제 스스로 비키고, 재부팅으로 한도가 풀리면 올라오지 않으므로 12-20의 `no`가 지키던 것을 worker가 지킨다.

실제로 본 것(KST):

| 시각 | 일 |
|---|---|
| 11:42 | 0.2.0 시작. 옛 코드 SAM2(90cm)가 돌던 중이라 `not serving: … 2999 MiB free` |
| 13:09:01 | 90cm 검출 끝 |
| 13:09:02 | 7,719 MiB 비어 Q8_0 올리기 시작 — 처음 시작은 300초를 기다리지 않는다 |
| 13:09:06 | DiaRUGA가 100cm SAM2를 시작하며 yield를 세움 → 0.6초 뒤 모델을 내림. SAM2는 메모리를 기다렸다가 정상으로 돌았다 |
| 15:52 | 100cm 검출 끝, 신호 걷힘 → `waiting until the GPU has been free for 300 s` |
| 15:57:41 | `serving chandra-ocr-2-Q8_0; GPU 0 uses 6125 MiB` |
| 15:58:38 | wrapper(172.16.112.150)의 첫 쪽 200. 생성 약 78 t/s, GPU 96%, 149.5 W(한도 150), 67도 |

**0.2.1(18:08)**: 13:09 같은 틈을 막았다 — 처음 시작 때 GPU가 막혀 있었으면(메모리, yield, 전력) 비고 나서도 300초를 기다린다. GPU가 처음부터 비어 있으면 바로 뜬다(ocrserver 5e966cd). 여기서 빌드·push(digest `sha256:5e58f8061d7e0104f376fda10d465ff947ea2b13ffeb696631ee41c7b97abedc`, 사용자 승인), compose 교체(옛것 `docker-compose.yml.0.2.0`), 18:08:50 `serving`. 2시간 넘게 전부하(17:59 69도, 150 W, Xid 없음)도 지났다.

남은 걱정: 12-17의 Xid 79는 전부하 약 2시간 뒤였다. 그때는 한도가 없었고 지금은 150 W다. 며칠 `journalctl -k`의 Xid와 worker 로그를 본다.

## 그때의 처리 상태 (12-21 09:56)

OCR 완료 14,791편(461,552쪽), 대기 4,159편(70,601쪽). 07:39 이후 2시간 17분에 47편 831쪽, 최근 6시간에 115편 1,992쪽.
Info·References·도판은 OCR을 바로 따라간다. 포기는 OCR 1, References 35, 검토 1로 그대로다. `/healthz`는 `ok`(01:20 NAS 백업 뒤).
