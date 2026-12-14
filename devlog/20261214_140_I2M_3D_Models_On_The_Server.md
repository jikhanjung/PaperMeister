# 140 — i2m 3D 모델을 서버에 (서버 0.25.0, 2026-12-14)

[P01](./20261214_P01_I2M_3D_Models_Cache.md)의 계획을 paleolab에서 구현했다(사용자, 12-14).
i2m(ocrserver)이 삼엽충 cranidium 패널로 만든 3D 모델과 segmentation을 서버가 자기 키로 찾아 캐시한다.
새로 들어온 논문은 서버가 i2m에 만들어 달라고 해서 캐시한다.

## 무엇이 생겼나

- **`ReconModel`**(`library/models.py`, 마이그레이션 `library 0012`): 패널 하나에 행 하나.
  - 키: 문서, 쪽, 도판 bbox, 패널 label·bbox. 붙은 서버 figure(FK, `SET_NULL`). i2m `key`.
    패널에는 FK를 걸지 않는다. `replace_panels`가 패널을 지우고 다시 만들 수 있다.
  - `accepted=False` 행은 i2m 관문에서 떨어졌거나 보낼 수 없던 패널이다. 같은 패널을 다시 보내지 않으려고 남긴다.
  - `origin`: `index`(i2m 배치에서 가져옴) 또는 `generated`(서버가 만들게 함, i2m에 사본 없음).
- **캐시**(`library/recon.py`): `PMSERVER_RECON_DIR`(기본 `<data>/recon`) 아래 `<sha256[:2]>/<key>/`.
  - `mesh.bin.gz`: `V`(float32 xyz)·`F`(uint32 삼각형)·`Cp`·`Cr`(float32 rgb)를 base64에서 풀어 이진으로 이어 붙이고 gzip한 것이다.
    머리 줄에 배열 이름·dtype·바이트 수를 적는다. 552_3a에서 V 187,128 B = 15,594점 × 12 B로 확인했다.
  - `mask.webp`, `parts.webp`: 두 분할 그림을 WebP q85로 다시 저장한 것이다.
  - 파일을 임시 폴더에 다 쓰고 rename한다. 행은 파일이 있을 때만 생긴다.
  - `model_json()`이 i2m의 `recon/<key>.json` 모양을 되살린다(그림은 `data:image/webp`). 보기 페이지가 이걸 읽는다.
- **`manage.py import_recon`**(dry run이 기본, `--execute`, `--limit`, `--workers 4`, `--report`, `--index`):
  - `index.jsonl`을 받아 문서(sha256) → figure(같은 쪽·같은 bbox, 없으면 IoU ≥ 0.8, 보이는 figure 먼저) → 패널(label, 겹치면 패널 bbox)로 맞춘다.
  - 패널은 서버 쪽 label·bbox로 저장한다(예: i2m `3a` → 서버 `3A`). 화면이 서버 패널로 찾기 때문이다.
  - 다시 돌리면 버전이 같고 파일이 있는 것은 받지 않는다. 버전이 바뀐 것만 받는다. 맞춘 figure가 달라졌으면 행만 고친다.
  - 문서가 없는 것(PDF가 바뀐 6편, 111개)은 `--report` TSV에 적는다.
- **3D 모델 단계**(`pipeline/recon_stage.py`, `StageRun.RECON`, 마이그레이션 `pipeline 0006`):
  - Figures 단계가 done으로 끝나면 자동으로 들어간다(`figs_stage._finish`). 옛 문서는 `manage.py recon_queue --server-figures`·`--docs`로 넣는다(dry run이 기본).
  - 보이는 figure에서 고른 패널을 PDF에서 잘라 i2m `POST /recon/make`에 **하나씩** 보낸다. 패스당 45초(워커 heartbeat가 120초에 낡는다). 남으면 다음 패스에 잇는다.
  - i2m이 안 받으면(연결 오류, 5xx, 404, 429) 10분 기다린다. 4xx는 관문 실패처럼 행으로 남긴다.
  - 만든 모델의 키는 `pm<figure id>_<panel order>`다.
- **어느 패널을 보내나**(`recon.dorsal_cranidium_panels`): i2m이 알려 준 기준을 우리 쪽에서 다시 썼다(정규식 코드는 받지 않았다).
  - 항목 설명에 `cranidi`와 `dorsal`이 모두 있고, `dorsal` 앞의 마지막 골편 단어가 `crani-`로 시작해야 한다.
  - 방향 목록을 읽는다. 'dorsal, anterior, ventral, right lateral, and oblique views'처럼 `right/left`·`oblique` 수식어와 `, and`를 받는다.
    목록이 여럿이면('anterior and lateral views, × 5, dorsal view') 순서대로 잇는다. 방향 낱말이 dorsal 하나뿐이면 모든 패널이 dorsal이다.
  - 그 항목만 가리키는 패널(annotation 제외)을 order 순으로 방향과 짝짓는다. 하나면 전부, 개수가 같으면 짝, 아니면 보내지 않는다.
  - i2m `index.jsonl`의 설명으로 확인했다. 그 설명은 120자에서 잘려 있어 완전한 검사는 아니다.
- **보여 주기**
  - 도판 탭의 패널 상자 오른쪽 아래에 "3D" 링크가 붙는다. 새 탭에서 연다.
  - 보기 페이지 `d/<sha256>/recon/<key>`: i2m 보기와 같은 three.js(CDN) 화면이다. 부위·사진·단색 색칠, 기복 배율, 윤곽·부위 그림, 통계를 보여 준다.
    서버 캐시에서 읽으므로 i2m이 꺼져 있어도 되고, 서버가 만든 모델도 보인다. 권한은 문서 보기와 같다(`_visible`).
  - MCP `get_figure`: 모델이 있는 패널에 `model_3d: {url, relief_E}`.
- 설정: `PMSERVER_I2M_URL`(기본 `PMSERVER_OCR_WRAPPER_URL` + `/i2m`), `PMSERVER_RECON_DIR`. `server/README.md`에 적었다.

## MCP에서 가져가기 (0.25.1, 사용자 요청)

- `find_figures`: 3D 모델이 있는 도판에 `panels_with_3d_model`(패널 label 목록). `with_3d_models=true`면 그런 도판만.
- `get_figure`: 모델이 있는 패널의 `model_3d`에 `model_key, relief_E, symmetry`와 주소 다섯:
  `viewer_url`, `model_json_url`(i2m 모양), `ply_url`(binary PLY, `?colours=photo`면 사진 색), `mask_url`·`parts_url`(WebP).
- 새 도구 `get_model_3d(model_key, image=mask|parts|none)`: 표본, 설명, 기복, 대칭, 부위 목록, 통계, 주소, 그리고 분할 그림 하나를 이미지로(모델이 직접 본다).
- 웹 주소: `d/<sha>/recon/<key>.ply`, `d/<sha>/recon/<key>/mask.webp`·`parts.webp`. 권한은 문서 보기와 같다.
  MCP가 주는 주소는 사람이 브라우저(로그인)로 여는 것이다.
- PLY는 i2m 보기의 내보내기와 같은 단위(반폭 E)다. 색은 float32를 0–255로 반올림한다.
- 조수 프롬프트(`assistant/system_prompt.md`)와 `server/askpapers/README.md`에 적었다.
  공용 스킬 문서 `/usr/local/share/papermeister/skill/SKILL.md`는 root 소유라 고치지 않았다(도구 설명은 MCP가 스스로 알린다).

## 서버가 만든 모델의 표본·설명 (0.25.2)

`recon/make` 응답의 `source`에는 표본 번호도 설명도 없다. 그래서 0.25.1까지 서버가 만든 모델은 둘 다 빈칸이었다(`get_model_3d`로 보고 알았다).
이제 패널이 가리키는 도판 항목의 `specimen_number`·`description`을 넣는다(`recon.panel_entry`). 이미 만든 80개는 마이그레이션 `library 0013`이 채운다.

같은 모델을 보다가 하나 더 찾았다. 방향 낱말에 `side`가 없어 'dorsal and side views'가 dorsal 하나로 읽혔다. 그래서 측면 패널(`pm167858_31`)까지 보냈다.
`side`·`profile`·`front`·`end`를 더했다(0.25.3). 그때까지 만든 143개 중 고친 규칙이 보내지 않을 것은 이 모델 하나와 관문 거절 하나뿐이다.

## 확인

- 서버 테스트 266 passed, 1 skipped(새 `tests/test_recon.py` 16개). ruff 전체 통과, makemigrations 검사·번역 검사 통과.
- **실제 PDF로 한 번**: 552_3a 패널(doc e621cebb…, p.147)을 서버 방식으로 잘라(446 dpi, 1025×913 px) `recon/make`에 보냈다.
  관문 통과, 기복 0.937·대칭 0.917이다. 배치 값은 0.933·0.92다. 자르는 좌표 계산이 맞다.
- `recon/make` 응답의 `source`에는 `bbox, hash, label, page, version`만 있다(`key`·`updated` 없음). 그래서 만든 시각은 받은 시각으로 둔다.

## 정한 것 (열린 것에 대한 이번 선택)

- **dismissed 도판의 모델**: 가져온다. figure와 맞추고 행도 둔다. 화면은 보이는 figure만 그리므로 드러나지 않는다. 나중에 도판을 되살리면 그대로 붙는다.
- **같은 표본의 옆·앞 패널 ±30% 검사**: 하지 않았다. 고르는 기준이 방향 목록과 패널 개수를 맞추므로 옆 뷰가 dorsal로 잘못 갈 일은 적다. 잘못 만든 모델이 보이면 그때 넣는다.
- **캐시 백업**: offsite 백업(`blobs`, `ocr_json`)에 넣지 않았다. 가져온 것은 i2m에서, 만든 것은 같은 패널로 다시 만들 수 있다.
- **"삼엽충 논문" 따로 가리기**: 하지 않는다. cranidium이라는 낱말로 거른다.
- 가져온 문서(데스크톱 도판)는 자동으로 단계에 넣지 않는다. i2m 배치가 이미 봤고, 관문에서 떨어진 패널은 목록에 없어 다시 보내게 되기 때문이다.

## 남은 것

- 배포 뒤 `import_recon --execute`(약 4,100개, 2 GB)와 `recon_queue --server-figures --execute`. 둘 다 사용자 확인 뒤.
- 바뀐 PDF 6편(111개): 새 PDF의 문서 id를 찾아 `recon_queue --docs`로 넣는다. 지금 서버 도판은 그 새 PDF에서 데스크톱이 만든 것이다.
- i2m 정규식 코드를 받으면 `dorsal_cranidium_panels`와 대조한다.
