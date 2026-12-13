# 137 — 데스크톱에서 PaperMeister 서버로 동기화 (2026-12-13)

사용자 요청: "desktop 에 PaperMeister server 와의 싱크 기능도 넣어줘."

## 무엇을 하나

데스크톱 Rail에 구름 아이콘 **Sync to PaperMeister Server**를 더했다. 이 앱의 Zotero 라이브러리를 서버로 보낸다. 보내는 것은 컬렉션, 항목, PDF 목록이다.

- **PaperMeister Sync(`server/syncclient/pmsync`)의 Zotero 소스를 그대로 쓴다.**
  - 스냅숏, 대량 삭제 가드, 업로드 병렬이 모두 같은 코드다.
  - 자격 증명은 데스크톱 설정의 Zotero user ID와 API 키를 쓴다.
- **서버가 데스크톱 DB에서 가져온 Zotero 소스(id 3)를 갱신한다.** 둘 다 external_id가 `zotero:users/6518039`라서, 서버는 소스를 새로 만들지 않고 기존 소스를 찾는다.
  이것이 HANDOFF의 "MVP 마지막 조건"(가져온 Zotero 소스 위에서 pmsync로 동기화)이다.
  [136](./20261213_136_Zotero_Edited_Volumes_And_Biblio_Fixes.md)에서 Zotero를 고친 것도 이 동기화로 서버 검색에 들어간다.
- **단방향이다.** 서버 결과(OCR·Info·References·도판)는 받지 않는다. 서버는 그것들을 스스로 만든다.

## PDF는 데스크톱 `pdf_cache`에서

`pdf_cache/<attachment key>/<file>`은 Zotero `storage/`와 모양이 같다. pmsync에 `SourceConfig.storage_dir`를 더하고, 데스크톱은 여기에 `pdf_cache`를 넣는다.

- **미리 읽지 않는다.** 서버는 파일을 sha256으로 문서에 잇고, sha256이 없으면 Zotero md5로 잇는다(`snapshot._find_document`).
  그래서 `storage_dir`의 파일 가운데 Zotero가 md5를 준 것은 스냅숏 때 읽지 않는다.
  서버에 없다고 나온 파일만 올릴 때 읽는다. 미리 읽었다면 첫 동기화에서 pdf_cache 약 60 GB를 다 해시해야 했다.
- **올리기 전에 md5를 맞춰 본다.** 캐시 파일의 md5가 Zotero 것과 다르면, 즉 다른 판본이면 Zotero에서 받은 원본을 올린다.
  `rehash_file.py`가 있는 이유와 같은 경우다.
- **이름이 달라도 찾는다.** Zotero 파일 이름으로 없으면 그 폴더의 유일한 PDF를 쓴다.
- 기존 `zotero_dir`(Zotero 데이터 폴더)의 동작은 바꾸지 않았다.

## 화면 — `desktop/views/server_sync_dialog.py`

- 위에는 서버 주소(기본 `http://172.16.116.98/PaperMeister`)와 사용자 ID, [Check]가 있다.
  서버의 `/me`로 확인하고, 맞으면 데스크톱 설정(`server_url`, `server_user_id`)에 저장한다.
- 가운데에는 보내는 라이브러리와 서버의 마지막 동기화 시각이 있다.
- [Sync now]를 누르면 `desktop/workers/server_sync_worker.py`가 QThread에서 동기화한다. 진행은 한 줄로, 결과는 로그로 보인다.
- 서버가 대량 삭제로 거부하면 사용자에게 묻고, 동의할 때만 `allow_mass_removal`로 다시 보낸다.
- 서버가 준 소스 id는 `server_source_id`로 기억한다.
- pmsync의 캐시(Zotero 라이브러리 JSON과 해시)는 PaperMeister Sync와 같은 `~/PaleoBytes/PaperMeisterSync/`에 둔다.
  같은 라이브러리이므로 두 앱이 서로의 캐시를 쓴다.
- 빌드: `PaperMeister.spec`에 `server/syncclient`를 pathex로, pmsync 모듈을 hiddenimports로 넣었다.

## 테스트

- 서버 쪽 `test_pmsync_zotero.py`에 2개를 더했다(live server).
  - `storage_dir`로 올라가고, 서버에 있는 것은 하나도 읽지 않는다.
  - 판본이 다르면 Zotero에서 받는다.
- 데스크톱 `tests/test_server_sync_dialog.py`에 7개를 더했다.
  - 소스 구성과 external_id
  - Zotero가 없으면 꺼짐
  - 등록된 ID만 저장
  - 워커 스레드에서 돌고 로그를 남김
  - 대량 삭제는 묻고 동의할 때만 다시 보냄
  - 소스 id를 기억함
- 데스크톱 731 passed(1 skipped), 서버 233 passed + lookup 1, ruff 깨끗.

## 실제 라이브러리로 dry run (12-13, 서버에 아무것도 보내지 않음)

dry run은 Windows Python(앱과 같은 환경)에서 데스크톱 설정으로 `sync_source(dry_run=True)`를 돌렸다.

- **첫 실행은 실패했다.** dry run이 서버 `blobs/lookup`에 해시를 한 번에 다 보냈는데, 서버는 두 목록을 합쳐 5000개까지만 받는다.
  실제 동기화는 스냅숏을 보내므로 이 경로를 쓰지 않는다.
  pmsync `Server.lookup`이 5000개씩 나눠 묻고 결과를 합치게 고쳤다(테스트 1).
  첫 실행이 받은 Zotero 라이브러리 캐시(32 MB)는 남았다.
- **다시 돌린 결과**:
  - 항목 10,947, PDF 10,957.
  - 읽은 파일은 0개다. pdf_cache를 미리 읽지 않는 것이 된다.
  - 서버에 없는 PDF는 31개다. 12-08 가져오기 뒤에 Zotero에 들어온 것들로 보인다.
  - 캐시가 있으니 7초 걸렸다.
- 실제 동기화는 사용자가 앱에서 처음 누른다. 그때 136의 서지 수정도 서버에 반영된다.

## Windows CI 크래시 (12-13)

`test_server_sync_dialog.py`가 Windows CI에서 가끔 프로세스째 죽었다. 처음에는 segfault(139)였고, 두 번째는 힙 손상(0xc0000374)이었다.

- **원인**: 대화상자가 작업자(worker)를 너무 일찍 놓았다.
  - 작업자는 `done`을 내보낸 뒤에도 잠깐 `run()` 안에 있다. 그 프레임이 `self`를 잡고 있다.
  - 그사이 대화상자가 참조를 놓으면, 마지막 참조는 `run()`의 프레임에 남는다.
  - 그 프레임이 끝날 때 작업자는 작업자 스레드에서, 자기를 부른 PyQt 호출 도중에 해제된다.
- **첫 고침(8a24d59)은 모자랐다.**
  - 정리를 `QTimer.singleShot(0, …)`으로 미뤘을 뿐이다. 참조는 여전히 `thread.wait()` 전에 놓았다.
  - 그래서 드물어졌을 뿐 없어지지 않았다. 139를 push한 CI에서 다시 죽었다.
- **고침**: `_finish`가 작업자를 지역 변수로 잡아 두고, `thread.wait()`가 돌아온 뒤에야 놓는다. 이제 작업자는 늘 GUI 스레드에서, 스레드가 끝난 뒤에 해제된다.
- **테스트** `test_the_worker_is_freed_on_the_gui_thread_after_its_thread_has_ended`
  - 그 순간을 일부러 만든다. `run()`이 끝난 뒤 0.3초 머물게 하고, 작업자가 어느 스레드에서 해제되는지 본다.
  - 옛 코드에서는 리눅스에서도 늘 작업자 스레드에서 해제되어 실패한다. 고친 코드에서는 GUI 스레드다.

## 이어서

- 첫 동기화에서 서버 항목 약 11,000개가 거의 다 바뀐다. 가져오기가 항목 유형·권·호·쪽을 비워 두고, 저자를 데스크톱 이름으로 만들었기 때문이다.
  스냅숏은 요청 하나라서 서버의 120초 제한에 걸릴 수 있었다.
  [138](./20261213_138_Snapshot_In_Pieces.md)에서 나눠 보내게 했다. 서버 0.23.0이 배포된 뒤에 첫 동기화를 한다.
