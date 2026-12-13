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

## Windows CI 크래시, 두 번째 (12-14)

위 고침 뒤에도 Windows CI가 한 번 죽었다(`12175d6`, 사용자의 배포 기록 커밋). 이번에는 대화상자 테스트 안이 아니었다.
그 뒤 `test_smoke`의 픽스처를 준비하던 중 가비지 컬렉터 안에서 access violation이 났다.

- **지난 크래시 기록**(Tests 워크플로)
  - 12-10 `4e4773e`·`fe92db1`: 테스트가 다 통과한 뒤 프로세스가 끝날 때 segfault. 대화상자가 생기기 전이다.
  - 12-13 `aabff9d`·`67f700d`: 대화상자 테스트의 `wait()` 안. 위에서 고쳤다.
  - 12-13 `12175d6`: 이번 것. 가비지 컬렉터 안이다.
- **조사**: pytest 플러그인으로, 테스트가 끝날 때마다 그 테스트가 남긴 순환 참조 쓰레기를 모아 Qt 객체를 셌다(scratchpad, 커밋하지 않음).
  - UI 테스트 상당수가 Qt 위젯을 순환 참조에 남긴다. 람다 슬롯이 자기 창을 잡는 식이다. Figures 탭, 상세 패널, 논문 목록, SourceNav 등.
  - PaperMeister Sync 창(`pmsync/window.py`) 테스트는 C++ 쪽이 살아 있는 객체를 남긴다. 창(Python 소유), `QThread`, 그리고 작업자 스레드에 속한 `SyncWorker`다.
    창은 동기화가 끝나도 작업자와 스레드를 놓지 않는다.
  - 그 창 하나(언어를 바꾸는 테스트의 것)는 다음 Qt 테스트가 이벤트를 처리할 때에야 쓰레기가 된다. 람다 슬롯의 프록시가 `deleteLater`로 지워지면서다.
    그 테스트가 대화상자의 동기화 테스트였다. 그 테스트에서는 작업자 스레드가 Python 코드를 돌린다.
  - Python은 메모리를 할당하는 스레드에서 컬렉터를 돌린다. 그러면 위젯이 GUI 스레드가 아닌 곳에서 해제될 수 있다. Windows에서는 그게 힙을 망가뜨리고, 크래시는 나중 수집에서 드러날 수 있다.
  - 리눅스에서 재현해 봤다. 순환 참조에 든 위젯을 다른 스레드의 `gc.collect()`로 해제하면 해제는 되는데(wrapper 0), 죽지도 경고하지도 않는다. 크래시가 Windows에서만 나는 것과 맞다.
- **고침**(`tests/conftest.py`): `free_qt_garbage()`가 Qt를 쓴 테스트(`qapp` 픽스처)마다 끝에서 메인 스레드로 정리한다.
  - 순서: Qt가 미뤄 둔 삭제를 내보내고(`sendPostedEvents(None, DeferredDelete)`), `gc.collect()`. 해제가 또 삭제를 미룰 수 있어 최대 3번 돈다.
  - 세션 끝(`qapp` 정리)에도 한 번 돈다. 인터프리터가 제 순서로 허물기 전에 치운다. 12-10의 종료 시 segfault에도 도움이 될 것이다(확인은 못 함).
  - 같은 플러그인으로 다시 보면, 이제 어느 테스트 뒤에도 C++ 쪽이 살아 있는 Qt 객체가 순환 참조에 남지 않는다.
  - 모든 테스트 뒤에 돌리면 리눅스에서 62초가 86초가 됐다. `qapp`을 쓴 테스트로 한정하니 차이가 없다(51·65초).
- **확인하다 찾은 진짜 버그**: 위 고침(`7c3f801`)의 Windows 테스트 잡을 세 번 더 돌렸다. 네 번 중 한 번(2번째)이 죽었다.
  이번에는 `test_pmsync_window.py`의 언어 바꾸기 테스트 안, `lang_box.setCurrentIndex(...)`에서 메인 스레드 하나만 있을 때였다.
  - **원인**: PaperMeister Sync 창의 `set_language`가 언어 상자의 `currentIndexChanged` 신호 안에서 돈다.
    거기서 `QWidget().setLayout(self.layout())`로 옛 레이아웃을 버리는데, 임시 위젯이 그 줄 끝에서 바로 지워지며 언어 상자도 같이 지워진다.
    Qt는 신호가 돌아온 뒤에도 그 상자로 일을 계속한다(다음은 `currentTextChanged`). 이미 해제된 메모리를 쓰는 것이다. 리눅스는 우연히 넘어가고 Windows는 가끔 죽는다.
    테스트만의 문제가 아니라 **앱에서 언어를 바꿀 때도 같다.**
  - **고침**(`pmsync/window.py`): 옛 레이아웃을 창의 자식인 숨긴 위젯에 옮기고 `deleteLater()`한다. 신호가 끝나고 이벤트 루프가 돌 때 지워진다.
    pmsync 0.3.0은 아직 태그(릴리스)하지 않았으므로 버전은 그대로 둔다.
  - **테스트** `test_the_language_box_outlives_its_own_signal`: 신호를 보낸 상자가 `setCurrentIndex`가 돌아온 뒤에도 살아 있고, 미뤄 둔 삭제를 내보내면 사라지는지 본다.
    옛 코드에서는 리눅스에서도 이미 지워져 있어 실패한다.
  - 데스크톱 코드에 같은 모양(`QWidget().setLayout`)은 없다. `setParent(None)` 두 곳(Figures 탭, References 창)은 그 위젯의 신호 밖에서 부르므로 해당하지 않는다.
- **남은 것**
  - 가비지 컬렉터 쪽 크래시는 Windows에서 재현하지 못했다. 그 고침은 CI가 여러 번 green인 것으로만 확인된다.
  - 앱 자체에도 같은 위험이 이론적으로 있다. 순환 참조에 든 Python 소유 Qt 객체를 작업자 스레드의 수집이 해제할 수 있다.
    흔한 대책은 자동 수집을 끄고 GUI 스레드 타이머로 `gc.collect()`를 부르는 것이다. 앱에서 원인 모를 크래시가 보이면 그때 한다.

## 이어서

- 첫 동기화에서 서버 항목 약 11,000개가 거의 다 바뀐다. 가져오기가 항목 유형·권·호·쪽을 비워 두고, 저자를 데스크톱 이름으로 만들었기 때문이다.
  스냅숏은 요청 하나라서 서버의 120초 제한에 걸릴 수 있었다.
  [138](./20261213_138_Snapshot_In_Pieces.md)에서 나눠 보내게 했다. 서버 0.23.0이 배포된 뒤에 첫 동기화를 한다.
