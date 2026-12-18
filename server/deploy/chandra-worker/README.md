# Chandra worker → ocrserver 저장소로 옮김

GPU 하나로 Chandra OCR 2를 돌려 ocrserver wrapper에 쪽을 읽어 주는 worker는 **ocrserver가 관리한다**(2026-12-18 양쪽 사용자 결정). 소스·설명서·등록은 그쪽에 있다:

- 소스·설명서: <https://github.com/jikhanjung/ocrserver/tree/main/worker>
- 이미지: `koprifossillab/chandra-ocr-worker` (Docker Hub)

이 서버(paleoserver)의 worker는 그 compose로 띄운다. 설정은 `/srv/chandra-ocr-worker`, 모델은 `/data/chandra-ocr-worker/models`. 경위와 시험 결과는 [devlog 161](../../../devlog/20261217_161_Chandra_Worker.md).
