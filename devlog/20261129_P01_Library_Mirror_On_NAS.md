# P01 — 라이브러리 사본을 NAS에 두고 바뀐 것만 갱신하는 절차 (2026-11-29)

## 왜

라이브러리(DB + PDF + OCR JSON)를 다른 기계로 옮긴 적은 몇 번 있었지만, 매번 손으로 했고 형식도 매번 달랐다.

- 10-22 figsplit용 전체 사본은 jikhanserver의 `/mnt/disk1/figsplit-data/papermeister/`에 있다. rsync로 바로 보냈고, `by_hash` 링크가 붙어 있다([116](./20261022_116_Library_Copy_Backup_And_Zotero_Cleanup.md) §3).
- 같은 날 데이터 디렉터리 전체 백업도 rsync `--copy-dest`로 했다.
- i2m과 주고받는 배치는 dolfinid를 거쳤다. tar와 `SHA256SUMS`를 올리고, 받은 쪽이 확인한 뒤 지웠다.

원하는 모양은 다음과 같다.

- kopridesktop이 원본이고, 쓰는 곳은 여기 하나뿐이다.
- NAS에 사본을 하나 두고, ocrserver와 나중에 집 PC들은 그 사본을 **읽기만** 한다.
- 갱신할 때 DB는 통째로 보낸다. 파일은 목록을 대조해 바뀐 것만 보낸다.

## 현재 환경 (2026-11-29 확인)

원본 `C:\Users\<user>\PaleoBytes\PaperMeister`:

| 항목 | 크기 | 비고 |
|---|---|---|
| `papermeister.db` | 3.2 GB | WAL |
| `pdf_cache/` | 61 GB, 11,180 파일 | 대부분 PDF. djvu·doc·html 등 Zotero 첨부가 일부 섞여 있다 |
| `ocr_json/` | 2.1 GB, 11,027 파일 | 도판 단계가 `figures` 키를 계속 고쳐 쓴다 |
| `tmp/` | 2.9 GB | 넣지 않는다 |
| `logs/`, `figure_queue.*`, `zotero_collections.json` | 작음 | 넣지 않는다 |
| `preferences.json` | 7/28 이전 사본 | **평문 키**가 들어 있다. 절대 넣지 않는다 |

NAS는 `paleonas`의 `volume1/public` 공유 하나다. `#recycle` 폴더와 uid 1027로 보아 Synology다. 20 TB 가운데 17 TB가 비어 있다.

- kopridesktop에서는 `Z:`(SMB `\\paleonas\public`)와 `N:`(NFS)로 보인다.
- ocrserver에서는 `/nfs/temp-share`(NFSv3, systemd automount)로 보인다.
- 이 공유는 파일과 폴더가 모두 `777`이다. NFS는 `sec=sys`라서 클라이언트가 말하는 uid를 그대로 믿는다.

## 사본의 모양

`<공유>/PaleoBytes/PaperMeister/`에 둔다. 배치를 **데이터 디렉터리와 같게** 하면, 데이터 디렉터리를 받는 읽기 도구를 경로만 바꿔 그대로 쓸 수 있다. 예를 들어 i2m의 `PAPERMEISTER_DB`나 figsplit의 사본 읽기가 그렇다.

```
papermeister.db                 스냅샷 (online backup, journal_mode=DELETE — WAL 파일 없음)
pdf_cache/<att key>/<name>      원본과 같은 경로
ocr_json/<name>.<hash8>.json    원본과 같은 이름
MANIFEST.tsv                    path, size, mtime_ns, sha256 — DB를 포함한 모든 파일
SNAPSHOT.json                   만든 시각·원본 기계·커밋·DB sha256·논문/PDF/도판 수·파일 합계
README.md                       누가 쓰는지, 어떻게 읽는지
.syncing                        갱신 중 표시 (끝나면 지운다)
.trash/<ts>/                    지난번에 있었는데 이번에 없어진 파일 (한 세대만 보관)
db-history/papermeister-<ts>.db 직전 DB 하나
```

## 갱신 절차 — `scripts/mirror_library.py` (새로 만들 것)

저장소 관례대로 기본은 dry run이고, `--execute`일 때만 쓴다. 표준 라이브러리만 쓴다. 그래야 kopridesktop(Windows, 쓰기)과 ocrserver·집 PC(Linux, 검사·받기)에서 같은 파일이 돈다.

1. **준비**
   - 대상이 보이는지와 여유 공간을 확인한다.
   - `figure_queue.lock`(OS 파일 잠금)을 잡는다. 잡고 있는 동안 5분 틱은 시작하지 않고 그냥 넘어가므로, 멈춤 파일이 필요 없다.
   - 데스크톱 앱이 떠 있으면 경고한다. 앱의 동기화와 처리가 DB와 `ocr_json`을 쓰기 때문이다.
2. **DB 스냅샷**
   - SQLite online backup으로 로컬 임시 파일에 받는다. `_db_snapshot.py`와 같은 방식이다.
   - 받은 파일을 `journal_mode=DELETE`로 바꾸고 `PRAGMA quick_check`를 돌린다.
   - sha256과 행 수를 기록한다.
3. **원본 목록**
   - `pdf_cache`와 `ocr_json`을 훑어 경로, 크기, `mtime_ns`를 모은다.
   - sha256은 NAS의 지난 `MANIFEST.tsv`에 같은 경로·크기·mtime 항목이 있으면 그 값을 쓰고, 없을 때만 계산한다.
   - 그래서 첫 회만 66 GB를 다 읽고, 그다음부터는 바뀐 파일만 읽는다. 해시 캐시를 따로 두지 않는다. NAS의 목록이 곧 캐시다.
4. **대조**
   - 새 목록과 NAS의 `MANIFEST.tsv`를 비교해 추가, 변경(sha256이 다름), 삭제로 나눈다.
   - dry run은 여기까지 하고 건수와 바이트만 보여 준다.
5. **복사**
   - `.syncing`을 만든다.
   - 추가·변경된 파일을 `<이름>.part`로 쓴 뒤 rename하고, 크기를 확인한다.
   - `--verify`를 주면 다시 읽어 sha256까지 맞춘다.
6. **DB 교체**: 직전 DB를 `db-history/`로 옮기고, 새 스냅샷을 `.part`로 쓴 뒤 rename한다.
7. **삭제분**: `.trash/<ts>/`로 옮기고, 그 전 세대의 `.trash`는 지운다.
8. **마무리**
   - `MANIFEST.tsv`와 `SNAPSHOT.json`을 맨 마지막에 `.part`로 쓴 뒤 rename한다.
   - `.syncing`을 지우고 큐 잠금을 푼다.

**순서의 이유**: 파일을 먼저 넣고, 그다음 DB를 바꾸고, 지우는 것은 맨 끝에 한다. 그러면 갱신 도중에 읽는 쪽이 옛 DB를 보든 새 DB를 보든, 거기 적힌 파일이 사본에 있다. 반쯤 쓴 파일은 `.part`라서 보이지 않는다.

**`--check`**: 사본을 `MANIFEST.tsv`와 대조한다. 기본은 크기만 보고, `--full`이면 sha256까지 본다. ocrserver에서 돌리면 NFS로 보이는 것이 kopridesktop이 쓴 것과 같은지 확인할 수 있다.

**규모**
- 첫 회는 약 66 GB다. 원본 sha256 계산에 몇 분, 복사에 1 GbE 기준 15~30분이 든다.
- 그다음부터는 바뀐 PDF와 OCR JSON, 그리고 DB 3.4 GB만 보낸다.
- 이번 삼엽충·완족류 묶음 뒤라면 PDF 약 1,100개(약 5 GB)와 도판이 붙은 `ocr_json` 수천 개(1~2 GB)다.

## 읽는 쪽 규칙

- **사본은 읽기만 한다.** 쓰는 곳은 kopridesktop 하나다.
- SQLite는 `file:<사본>/papermeister.db?mode=ro&immutable=1`로 연다.
  - 네트워크 파일시스템에서는 SQLite 잠금을 믿을 수 없고, WAL은 공유 메모리가 필요해서 아예 안 된다.
  - 무거운 질의는 로컬 디스크로 복사해서 돌린다.
- `.syncing`이 있으면 갱신 중이다. 끝날 때까지 기다리거나, 일부가 새것일 수 있다고 감안한다.
- **PaperMeister 앱을 사본에 직접 물리지 않는다.**
  - `init_db()`가 마이그레이션을 쓰고, 네트워크 공유 위의 WAL DB는 깨질 수 있다.
  - 앱으로 보려면 `mirror_library.py --source <사본> <로컬 데이터 폴더>`로 로컬에 받는다. 같은 대조를 쓰므로 바뀐 것만 받는다.
  - 거기서 바꾼 것은 원본으로 돌아오지 않는다.
- ocrserver에서는 `/nfs/temp-share/PaleoBytes/PaperMeister/`를 본다.
  - figsplit의 10-22 사본(`/mnt/disk1/figsplit-data/papermeister/`)과 i2m의 `PAPERMEISTER_DB`는 NAS 사본을 직접 보도록 바꾸거나, NAS 사본에서 갱신한다.
  - 어느 쪽으로 할지는 각 세션이 정한다. `by_hash` 링크가 필요하면 figsplit이 자기 쪽에서 만든다.

## 집 쪽 — 두 번째 단계

같은 형식을 집 NAS로 한 번 더 복제한다. 스크립트로는 `mirror_library.py --source <KOPRI 사본> <집 사본>`이고, 두 `MANIFEST.tsv`의 sha256을 대조해 바뀐 것만 옮긴다. 운반 방법은 집 NAS의 종류와 연결에 달려 있다.

- **둘 다 Synology인 경우**: NAS끼리 복제한다(Hyper Backup이나 Snapshot Replication). 코드가 필요 없다. 그래도 받은 뒤 `--check --full`로 확인한다.
- **양쪽 NAS가 다 보이는 기계가 있는 경우**: 그 기계에서 위 스크립트를 돌린다.
- **둘 다 아닌 경우**: 바뀐 분만 외장 디스크로 옮긴다. 첫 회 뒤에는 몇 GB 수준이다.

집 PC도 사본을 읽기만 한다. 앱으로 보려면 위와 같이 로컬로 받는다.

## dolfinid 대신 NAS로 주고받기

`<공유>/PaleoBytes/exchange/<작업>/`을 쓴다. 지금처럼 `SHA256SUMS`를 같이 두고, 받은 쪽이 확인한 뒤 지운다. ocrserver의 세션(i2m, figsplit)과 kopridesktop이 모두 이 공유를 보므로 중간 기계를 거칠 필요가 없다. 3.4 GB tar를 두 번 옮기던 일이 한 번으로 줄어든다.

## 결정할 것

1. **위치와 권한**
   - `public` 공유는 모두에게 `777`이다. 그런데 라이브러리에는 재배포할 수 없는 PDF와 개인 연구 DB가 들어 있다. i2m도 dolfinid에서 일부러 700/600을 썼다.
   - **권장**: Synology에 전용 공유 폴더를 만든다. SMB는 본인 계정만, NFS는 ocrserver IP만 허용한다.
   - `public` 안의 폴더는 `chmod`로 막기 어렵다. SMB 쪽 uid(1027)와 NFS 쪽 uid가 서로 다르기 때문이다.
2. **집 NAS의 종류와 연결 방법**: 두 번째 단계 때 정한다.
3. **주기**: 우선 큰 작업이 끝난 뒤 손으로 돌린다. 몇 번 써 보고 익으면 04:00 백업 작업 뒤에 붙이거나 주 1회로 돌린다.

## 할 일 (순서)

1. `scripts/mirror_library.py`와 테스트를 만든다. 테스트는 임시 디렉터리에서 대조, 해시 재사용, 삭제분 보관, 쓰기 순서, `--check`를 본다. CLAUDE.md 스크립트 표에도 넣는다.
2. 위치가 정해지면 첫 전체 복사를 한다. 시점은 삼엽충·완족류 도판 단계와 i2m 전달이 끝난 뒤다. 복사 뒤 ocrserver에서 `--check --full`을 돌린다.
3. i2m과 figsplit에 경로를 알리고 `exchange/` 사용을 시작한다.
4. 매뉴얼(운영 절)과 HANDOFF를 갱신한다.
