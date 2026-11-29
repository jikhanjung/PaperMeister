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

`public/PaperMeister/library/`에 둔다. kopridesktop에서는 `Z:\PaperMeister\library`, ocrserver에서는 `/nfs/temp-share/PaperMeister/library`다. 2026-11-29에 만들었다. 배치를 **데이터 디렉터리와 같게** 하면, 데이터 디렉터리를 받는 읽기 도구를 경로만 바꿔 그대로 쓸 수 있다. 예를 들어 i2m의 `PAPERMEISTER_DB`나 figsplit의 사본 읽기가 그렇다.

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
- **NAS의 DB는 직접 열지 않는다.** 로컬 디스크로 복사한 뒤 `file:<로컬 사본>?mode=ro&immutable=1`로 연다.
  - 사용자가 11-22에 집 사본에 대해 정한 규칙을 그대로 따른다.
  - 네트워크 파일시스템에서는 SQLite 잠금을 믿을 수 없고, WAL은 공유 메모리가 필요해서 아예 안 된다.
  - `SNAPSHOT.json`의 DB sha256이 로컬 복사본과 같으면 다시 복사하지 않아도 된다.
- PDF와 OCR JSON은 NAS에서 바로 읽어도 된다.
- `.syncing`이 있으면 갱신 중이다. 끝날 때까지 기다리거나, 일부가 새것일 수 있다고 감안한다.
- **PaperMeister 앱을 사본에 직접 물리지 않는다.**
  - `init_db()`가 마이그레이션을 쓰고, 네트워크 공유 위의 WAL DB는 깨질 수 있다.
  - 앱으로 보려면 `mirror_library.py --source <사본> <로컬 데이터 폴더>`로 로컬에 받는다. 같은 대조를 쓰므로 바뀐 것만 받는다.
  - 거기서 바꾼 것은 원본으로 돌아오지 않는다.
- ocrserver에서는 `/nfs/temp-share/PaperMeister/library/`를 본다.
  - figsplit의 10-22 사본(`/mnt/disk1/figsplit-data/papermeister/`)과 i2m의 `PAPERMEISTER_DB`는 NAS 사본을 직접 보도록 바꾸거나, NAS 사본에서 갱신한다.
  - 어느 쪽으로 할지는 각 세션이 정한다. `by_hash` 링크가 필요하면 figsplit이 자기 쪽에서 만든다.

## 집 쪽 — dolfinid 중계 (사용자 결정, 2026-11-29)

**왜 중계가 필요한가**
- 연구소 기계는 사설망 안에 있어서 밖에서 들어올 수 없다. kopridesktop과 ocrserver에는 VPN도 없다.
- 반대로 밖으로 나가는 SSH는 된다.
- 연구소 HTTPS는 가로채이므로, Synology QuickConnect나 Drive처럼 HTTPS로 동기화하는 기능은 믿을 수 없다.
- 그래서 양쪽이 모두 나가서 만날 수 있는 dolfinid(Google Cloud 서울 VM)에 묶음을 맡겨 두고 넘긴다.

**잰 값 (2026-11-29)**
- 연구소에서 dolfinid로 올리기: 약 42 MB/s.
- dolfinid에서 m710q로 받기: 약 37 MB/s.
- dolfinid 디스크: 22 GB 남음. 그래서 한 묶음은 12 GB 이하로 한다.
- dolfinid와 m710q 모두 rsync 3.4.1, Python 3.14가 있다.
- 집에서 받는 곳은 m710q(Ubuntu, 상시 켜 둠)다. 집 NAS `/nas`(NFS, 11 TB 남음)에 집 사본을 둔다.

**dolfinid 쪽 배치** (`~/pm-relay/`는 700, 그 안의 파일은 600)

```
home/MANIFEST.tsv    집 사본에 지금 있는 것 (받는 쪽이 쓴다) — 보내는 쪽의 대조 기준
home/ACK.json        마지막으로 반영한 묶음 id, 집 DB의 sha256
outbox/<id>/part-NNN.tar   묶을 파일 (조각마다 2 GB 이하)
outbox/<id>/deletes.tsv    지울 경로 (마지막 묶음에만)
outbox/<id>/PACKAGE.json   기준 ACK, 원본 세대, 조각별 sha256·크기, 파일 목록, DB 포함 여부, 마지막 여부
outbox/<id>/READY          맨 마지막에 쓴다 — 이게 있어야 받는 쪽이 손댄다
```

**보내는 쪽** — `scripts/mirror_relay.py send`, kopridesktop에서 돈다
1. outbox에 아직 반영되지 않은 묶음이 있으면 아무것도 하지 않는다. 한 번에 하나만 둔다.
2. 원본은 연구소 NAS 사본의 완료된 세대다. `.syncing`이 있으면 멈춘다.
   - 그래서 집 사본은 연구소 사본과 같은 세대, 같은 DB 파일이 된다.
3. 원본 `MANIFEST.tsv`와 `home/MANIFEST.tsv`를 sha256으로 대조해 보낼 것과 지울 것을 정한다.
   - 둘 다 비고 DB sha256도 같으면, 이미 맞춰진 것이다.
4. 묶음 크기는 12 GB와 (dolfinid 남은 공간 − 5 GB) 가운데 작은 쪽이다.
   - **DB와 삭제는 남은 파일이 모두 이번 묶음에 들어갈 때만, 그 마지막 묶음에 넣는다.**
   - 그래야 집 DB가 가리키는 파일이 늘 집 사본에 있다.
5. tar를 로컬 디스크에 만들지 않고 `ssh dolfinid 'cat > …part'`로 흘려 보낸다. 보내면서 sha256을 계산한다.
   - 끝나면 원격에서 이름을 바꾸고, `PACKAGE.json`과 `READY`를 쓴다.

**받는 쪽** — `mirror_relay.py receive`, m710q에서 돈다
1. `READY`가 있고, 그 묶음의 기준 ACK가 자기 ACK와 같은 것만 받는다.
2. 조각을 rsync `--partial`로 받는다. 끊겨도 이어 받는다. 받은 뒤 sha256을 확인한다.
3. 집 사본의 `.incoming/`에 푼 뒤 파일마다 rename해 제자리에 넣는다.
4. 마지막 묶음이면 다음을 한다.
   - DB를 교체한다. 직전 DB는 `db-history/`로 옮긴다.
   - `deletes.tsv`의 파일을 `.trash/`로 옮긴다.
   - `SNAPSHOT.json`과 `README.md`를 쓴다.
5. 집 `MANIFEST.tsv`를 갱신해 `home/`에 올리고, `ACK.json`을 쓴다. 그런 다음 dolfinid의 묶음을 지운다.

**운영**
- 두 쪽 모두 몇 분마다 한 번 도는 틱으로 만든다. 도판 큐처럼 kopridesktop은 작업 스케줄러, m710q는 cron이나 systemd timer다. 그래서 양쪽이 동시에 깨어 있을 필요가 없다.
- 첫 전체 66 GB는 묶음 대여섯 개로 나뉜다. 대략 1~1.5시간 걸린다. 그다음부터는 DB 3.4 GB와 바뀐 파일 몇 GB라 묶음 하나로 끝난다.
- dolfinid는 클라우드 VM이라 나가는 전송에 요금이 붙는다. GB당 약 $0.12이니 첫 회 약 $8, 그 뒤로는 회당 $1 안팎이다.
- 저작권 있는 PDF가 클라우드 VM을 지나가지만, 머무는 것은 묶음 하나가 반영될 때까지뿐이다. 반영되면 바로 지운다.

**집에 이미 파일이 있을 때**
- 같은 배치(`pdf_cache/<att>/<name>`)라면 `mirror_library.py --adopt <폴더>`를 쓴다.
  - 해시를 계산해 `MANIFEST.tsv`를 만들고 `home/`에 올린다.
  - 그러면 sha256이 같은 파일은 다시 보내지 않는다.
- 집에는 이미 10-22 사본이 있다: `/nas/JikhanJung/1. Large Data/papermeister/`.
  - 11-22에 pv 세션이 사용자 요청으로 m710q에서 NAS로 옮겼고, 체크섬 대조 차이 0을 확인했다.
  - 들어 있는 것: `papermeister-20261022-1901.db`(+ `.zst`), `pdf_cache/` 9,933개(약 59 GB), `receive.sh`. `ocr_json`은 없다.
- 이 사본은 고치지 않고 그대로 둔다. 집 사본은 새 폴더(예: `/nas/JikhanJung/1. Large Data/PaperMeister/library/`)에 만든다.
  - 그 폴더의 `pdf_cache`는 기존 것을 **하드링크**로 엮어 만든다(`cp -al`, 같은 NFS export 안이므로 공간을 더 쓰지 않는다).
  - 이 NFS(NFSv4.1)에서 하드링크가 되는지는 아직 모른다. 먼저 작은 폴더 하나로 `cp -al`한 뒤 `stat -c %h`가 2인지 본다. 안 되면 NAS 안에서 복사한다.
  - 엮은 뒤 `--adopt`로 기준 목록을 만든다.
  - 집 사본은 갱신할 때 파일을 rename으로 바꾸고, 지울 때는 `.trash/`로 옮긴다. 하드링크로 이어진 10-22 사본의 내용은 그대로 남는다.
  - **제자리 쓰기는 절대 하지 않는다.** pdf_cache 파일은 0775라 쓰기가 막혀 있지 않으므로, 하드링크된 파일에 덮어쓰면 10-22 사본도 같이 바뀐다(pm - m710q 지적).
    - 바뀐 파일은 언제나 `.part`에 쓴 뒤 rename해서 링크를 끊는다.
    - 같은 이유로 rsync를 쓸 때 `--inplace`·`--append`는 쓰지 않는다. `open(path, 'w')`로 덮어쓰지도 않는다.
    - 테스트로 이것을 확인한다. 하드링크된 원본의 내용이 갱신 뒤에도 그대로인지 본다.
- 그러면 첫 묶음에 들어갈 것은 10-22 이후 들어온 PDF 약 1,250개(약 6 GB), `ocr_json` 전체(2.1 GB), gzip한 DB(약 1.2 GB)다. 합쳐 약 10 GB라 **묶음 하나로 끝난다**.
- 집의 사용자 규칙(11-22): **NAS에 있는 DB는 직접 열지 않는다.** 로컬에 복사한 뒤 `mode=ro&immutable=1`로 연다. PDF는 NAS에서 바로 읽어도 된다.
  - 이 규칙을 연구소 NAS 사본에도 똑같이 적용한다. 위 "읽는 쪽 규칙"의 무거운 질의뿐 아니라 모든 경우다.

집 PC도 사본을 읽기만 한다. 앱으로 보려면 위 "읽는 쪽 규칙"처럼 로컬로 받는다.

## dolfinid 대신 NAS로 주고받기

`public/PaperMeister/exchange/<작업>/`을 쓴다(kopridesktop `Z:\PaperMeister\exchange`, ocrserver `/nfs/temp-share/PaperMeister/exchange`). ocrserver에서도 쓸 수 있는 것을 확인했다. 지금처럼 `SHA256SUMS`를 같이 두고, 받은 쪽이 확인한 뒤 지운다. ocrserver의 세션(i2m, figsplit)과 kopridesktop이 모두 이 공유를 보므로 중간 기계를 거칠 필요가 없다. 3.4 GB tar를 두 번 옮기던 일이 한 번으로 줄어든다.

## 결정할 것

1. ~~위치와 권한~~ — **`public/PaperMeister/`로 정했다**(사용자 결정, 2026-11-29). 그 아래 `library/`(사본)와 `exchange/`(주고받기)를 둔다.
   - `public`은 모두에게 `777`이라, NAS에 접근하는 사람은 누구나 읽고 지울 수 있다. 이것을 알고 택했다. 전용 공유 폴더는 나중에 필요해지면 옮긴다.
   - 그래서 `SNAPSHOT.json`과 `--check`가 중요하다. 누가 건드렸으면 대조에서 드러난다.
2. ~~집 NAS의 종류와 연결 방법~~ — **dolfinid 중계로 정했다**(2026-11-29). 받는 곳은 m710q, 집 사본은 `/nas` 아래에 둔다. 정확한 폴더는 첫 실행 때 정한다. 집 NAS는 NFSv4.1(sec=sys)이고, m710q가 쓴 파일은 NAS에서 한 계정(1024:users)으로 매핑된다.
3. **주기**: 우선 큰 작업이 끝난 뒤 손으로 돌린다. 몇 번 써 보고 익으면 04:00 백업 작업 뒤에 붙이거나 주 1회로 돌린다.

## 할 일 (순서)

1. ~~`scripts/mirror_library.py`와 테스트~~ — 했다(`3fa3f9a`, 테스트 9개). CLAUDE.md 스크립트 표에 넣었다.
2. ~~첫 전체 복사와 ocrserver `--check --full`~~ — 했다(11-29, 아래 "첫 실행").
3. i2m과 figsplit에 경로를 알리고 `exchange/` 사용을 시작한다. **아직 안 했다.**
4. ~~`scripts/mirror_relay.py`와 테스트, 집 `--adopt`, 첫 전체 전송~~ — 했다(`d983cb9`, 테스트 5개, 11-29 아래 "첫 실행").
5. ~~HANDOFF 갱신~~ — 했다. 매뉴얼은 앱 사용자용이라 넣지 않는다. 운영 절차는 이 문서의 "다음에 돌릴 때"와 CLAUDE.md 스크립트 표에 둔다.

## 첫 실행 (2026-11-29)

**연구소 사본** — kopridesktop, Windows python
- `mirror_library.py --target Z:\PaperMeister\library --execute`: 22,207개 파일(62.3 GB)과 DB를 복사했다. SNAPSHOT은 18:40, 커밋 `d983cb9`다.
  - DB 3,433,406,464 B, sha256 `a3c2545eb120…`. paper 10,935 · paperfile 21,990 · figure 106,586.
- ocrserver에서 `--check --full --target /nfs/temp-share/PaperMeister/library`: 22,208항목, missing 0 · wrong size 0 · wrong sha256 0 · not in manifest 0.

**집 준비** — pm - m710q, 사용자 확인 받음
- 10-22 사본에서 `cp -al`이 이 NFS에서 되는 것을 작은 폴더로 먼저 확인했다(`%h` = 2). 그다음 pdf_cache 9,933개를 하드링크로 엮었다.
- `--adopt`: 9,933항목(58.22 GB), 12분 37초. 집 MANIFEST를 dolfinid `home/`에 올렸다.

**첫 묶음** `20261129-184030`
- `send`(kopridesktop, Windows python — WSL의 ssh에는 dolfinid 키가 없다): 기준 ACK 없음, 마지막 묶음.
  - 내용: 파일 12,274개(8.1 GB, 10-22 이후 PDF와 `ocr_json` 전체) + gzip DB, 지울 것 0.
  - 조각 5개, 합 9.3 GB. 조각 sha256은 모두 PACKAGE.json과 같았다.
  - 10-22 사본 덕분에 66 GB 전체가 아니라 묶음 하나로 끝났다.
- `receive --execute`(m710q): 14분 2초, "applied 20261129-184030: 12274 files, DB", exit 0.
- 집에서 `--check --full`: 22,208항목, 0 / 0 / 0 / 0(17분).
- 대조:
  - 집 `RELAY_ACK.json`과 dolfinid `home/ACK.json`의 db_sha256이 연구소 SNAPSHOT과 같다. 집 DB 크기도 db_size와 같다.
  - 집 MANIFEST와 연구소 MANIFEST를 경로·크기·sha256으로 맞춰 보니 22,208행이 모두 같다.
  - mtime만 다르다. 엮어 온 파일은 10-22 사본의 mtime을 그대로 갖기 때문이다.
- dolfinid: outbox가 비었고 여유는 21.6 GB다. 10-22 사본은 파일 수·크기·mtime 모두 그대로다(pm - m710q 확인).
- 빈 `.incoming/` 폴더가 남았다. 다음 받기부터는 receive가 지운다.

## 다음에 돌릴 때

큰 작업이 끝난 뒤 손으로 돌린다.

1. kopridesktop에서 연구소 사본을 갱신한다:
   ```
   python.exe -I scripts\mirror_library.py --target Z:\PaperMeister\library --execute
   ```
   - 도판 큐 잠금을 잡으므로, 큐가 도는 중이면 기다렸다 다시 돌린다.
   - 바뀐 파일만 복사하고 DB는 통째로 바꾼다.
2. (선택) ocrserver에서 `python3 scripts/mirror_library.py --check --target /nfs/temp-share/PaperMeister/library`를 돌린다. 크기만 보려면 `--full`을 뺀다.
3. kopridesktop에서 묶음을 올린다: `python.exe -I scripts\mirror_relay.py send --source Z:\PaperMeister\library --execute`
   - Windows python이어야 한다. ssh 키가 Windows 쪽에 있다.
4. m710q에서 받는다: `python3 scripts/mirror_relay.py receive --home "/nas/JikhanJung/1. Large Data/PaperMeister/library"`
   - 먼저 dry run을 돌리고, 그다음 `--execute`를 붙인다.
   - 묶음이 여럿이면 3과 4를 마지막 묶음까지 번갈아 돌린다. 한 번에 하나만 올라간다.
5. `mirror_relay.py status`로 확인한다. outbox가 비고 ACK의 db_sha256이 연구소 SNAPSHOT과 같으면 끝이다.
