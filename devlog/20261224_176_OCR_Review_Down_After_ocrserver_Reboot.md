# ocrserver 정전 리부팅 뒤 OCR review가 전부 실패 — 복구와 재대기

2026-12-24, 운영 서버(paleoserver) + ocrserver.

## 증상

12-23 16:22 KST부터 서버의 review StageRun이 모두
`job <id> failed: screen failed: review input missing: /srv/ocrserver/review/<id>`로 3회 실패 → gave_up.
12-24 10:13까지 384건, 그 사이 review 성공 0건. 마지막 성공은 12-23 13:53. OCR(Chandra)은 공백 없이 계속 돌았다.

## 원인 (ocrserver 세션 조사)

12-23 오후 ocrserver 전원 코드가 빠져 13:55 KST에 리부팅됐다. Docker가 wrapper 컨테이너를 13:55:16에 띄웠고
HDD(`/mnt/disk1`)는 13:55:17에 마운트됐다 — wrapper의 `/review`가 HDD가 아니라 NVMe 쪽 빈 폴더에 붙었다.
wrapper는 거기에 입력을 썼고, 호스트의 screen 작업자는 HDD의 `/srv/ocrserver/review`를 읽어 못 찾았다.

## 복구

- ocrserver(12-24 10:22): NVMe 쪽 입력 1,240개를 HDD로 옮기고(크기 대조) wrapper 재생성. 10:30 새 작업 done 확인.
  재시작 때 정기 정리(REVIEW_TTL_DAYS=7)가 7일 지난 review 폴더 1,298개를 지웠다(평소 동작).
- paleoserver(12-24 10:33, 사용자 확인 후): 이 오류로 gave_up된 review 384행을 다시 대기로.

  ```python
  StageRun.objects.filter(stage='review', state='gave_up', error__contains='review input missing') \
      .update(state='pending', attempts=0, error='', external_id='', next_check_at=None)   # 384행
  ```

  모두 우선순위 30(BACKFILL — 기다리다 풀려난 새 문서의 review가 백필로 넘어간 것)이라 새 문서 review와 몫이 따로다.
  제출은 이 서버의 OCR JSON·PDF로 새로 하므로 ocrserver의 옛 입력은 필요 없다. 다른 이유로 gave_up된 1행은 그대로.

## 남은 일

- ~~재발 방지~~ **적용됨(12-24, ocrserver 사용자가 sudo로)**: `/etc/systemd/system/docker.service.d/wait-disk1.conf`에
  `[Unit] RequiresMountsFor=/mnt/disk1` + daemon-reload. docker.service가 mnt-disk1.mount를 Requires·After로 잡는 것을 확인, 다음 부팅부터.
  대가: HDD가 마운트되지 않으면 Docker가 아예 안 떠 OCR 전체가 멈춘다 — 빈 폴더에 몰래 쓰는 것보다 드러나게 멈추는 쪽.
- wrapper 시작 때 `/review`가 HDD인지 확인하는 기능은 없다(원하면 다음 wrapper 판에, ocrserver 쪽 결정).
