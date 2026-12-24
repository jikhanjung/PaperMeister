# yhjeong이 올린 113편을 OCR 대기열 앞으로

2026-12-24, 운영 서버(paleoserver).

## 무엇을

12-23 15:01 yhjeong이 pmsync 폴더 소스 `PAPER`(source 33)로 PDF 118개를 보냈다. 파일 118개가 가리키는 PDF는 114종(폴더 안 같은 파일 4쌍)이고,
그중 `shaish2007.pdf`(doc 9847)는 이미 OCR이 끝난 문서였다. 새 문서 113편(doc 19015~, 6,932쪽)은 모두
sync 우선순위(10)로 OCR 대기 2,807편 사이에 들어가 있었다.

사용자 요청으로 그 113편의 OCR StageRun(pending) 우선순위를 10 → **5**로 낮췄다(낮을수록 먼저, `order_by('priority', 'id')`).

```python
StageRun.objects.filter(stage='ocr', state='pending', document_id__in=ids, priority=10).update(priority=5)   # 113행
```

## 왜 5인가

- 0(UPLOAD)이 아닌 이유: 웹에서 사람이 방금 올린 문서는 여전히 이것보다 먼저 가야 하고, review 단계는
  우선순위 0을 wrapper에 `high`로 보낸다(`review_stage.py`) — 거기까지 끌어올릴 일은 아니다.
- OCR이 끝나면 `ocr_stage`가 같은 우선순위로 Info·References·Figures를 넣으므로 뒤 단계도 앞에 선다.

## 예상

6,932쪽 ÷ 시간당 약 350쪽 ≈ 20시간. 바꾼 직후 다음 대기 5편이 모두 이 묶음(19015~19019)이었다.
되돌리려면 같은 행을 priority=10으로.

## 12-24 10:10 — 아침에 더 온 13편도

같은 폴더에서 12-24 08:12~08:34에 13편(doc 19128~19140, 2,120쪽)이 더 들어왔다. 사용자 요청으로 이것도 5로.
이 시점 113편 중 OCR 54편이 끝나 있었다(08:19 첫 완료, 최근 1시간 805쪽). 이제 yhjeong 문서 중 우선순위 10으로 남은 OCR은 없고,
우선순위 5 대기는 70편.
