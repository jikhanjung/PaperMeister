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

## 그때의 처리 상태 (12-21 09:56)

OCR 완료 14,791편(461,552쪽), 대기 4,159편(70,601쪽). 07:39 이후 2시간 17분에 47편 831쪽, 최근 6시간에 115편 1,992쪽.
Info·References·도판은 OCR을 바로 따라간다. 포기는 OCR 1, References 35, 검토 1로 그대로다. `/healthz`는 `ok`(01:20 NAS 백업 뒤).
