# 170 — 시험 소스 test-pdfs(31)를 문서·PDF까지 지움

2026-12-22, pm - paleoserver.

## 왜

pm - kopridesktop가 사용자 지시를 전했다. jikhanjung의 `test-pdfs` 소스(id 31)를 지워 달라는 것이다.

- 이 소스는 pmsync 0.6.0 실제 PC 시험(168 끝 목록) 중에 생겼다. 사용자가 시험 폴더에 PDF 하나를 넣고 [지금 동기화]를 눌렀다.
- external_id는 `KOPRI-Jikhan-desktop:C:\Users\Jikhan Jung\Downloads\pmsync-rs-r4\test-pdfs`다.

## 확인 (읽기만)

- 항목 1, 파일 1, 컬렉션 1이다. 그 파일의 문서 18988은 다른 어느 소스에도 속하지 않았다(Zotero 3 포함).
- 문서 18988은 논문이 아니었다. 내부 행정 문서(5쪽)였고, OCR 대기(pending) 상태였다.
- **서버에는 소스를 지울 때 문서를 정리하는 규칙이 없다.** 소스만 지우면 문서는 고아로 남는다. 고아 문서는 관리자에게만 보이고(`library/pages.py`), 파이프라인은 계속 돈다.

## 사용자 결정

"지금 경우는 PDF까지 모두 지워줘. 소스를 지울 경우 어떻게 할지는 나중에 결정하자." 규칙은 HANDOFF 결정 대기에 올렸다.

## 한 일

한 `manage.py shell`에서 했다. 지우기 전에 Collector로 무엇이 함께 지워지는지 보고, 예상 밖의 모델이 있으면 멈추도록 assert를 걸었다.

1. Source 31을 지웠다. Collection 1, Item 1, ItemFile 1, ItemCollection 1이 함께 지워졌다.
2. StageRun 1(ocr pending)과 Document 18988을 지웠다.
3. blob `7b/2f/7b2f910b…8460.pdf`(174,611 B)를 지웠다. OCR 전이라 crops·cache에는 남은 것이 없었다.

jikhanjung의 남은 소스는 1, 3, 15, 16, 18로 그대로다. 결과는 pm - kopridesktop에 보냈다.
