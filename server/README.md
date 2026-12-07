# PaperMeister Server

PaperMeister의 서버 버전이 들어갈 자리다. 아직 코드는 없다. 지금은 계획 단계다.

- 계획: [`devlog/20261207_P01_Server_Version_Plan.md`](../devlog/20261207_P01_Server_Version_Plan.md)
- 구성: Django + SQLite 서버(API, 최소 웹 화면, 파이프라인 워커)와 동기화 클라이언트(PaperMeister Sync)
- 코어 로직은 저장소 루트의 `papermeister/`를 데스크톱과 나눠 쓴다. 복사하지 않는다.
- 운영 규약: `.guides/web/README.md`(비공개 공통 가이드, 심볼릭 링크로 참조만 한다)
