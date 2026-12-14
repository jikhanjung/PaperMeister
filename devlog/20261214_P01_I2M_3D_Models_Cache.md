# P01: i2m 3D 모델·segmentation을 PM 서버에 캐시 (계획)

Image2Model(i2m)이 문헌의 삼엽충 cranidium 패널로 만든 3D 모델과 segmentation을 PaperMeister 서버의 도판에 잇는다.
이 문서는 결정과, 이어서 할 사람이 알아야 할 사실을 모은다. 구현은 paleolab에서 pull해 이어서 한다(사용자, 12-14).

## 결정 (12-14, 사용자)

- **i2m 결과는 ocrserver에 그대로 둔다.** 원본은 i2m이다.
- **PM 서버(paleolab)가 자기 키로 조회해 캐시한다.** 3D 모델과 segmentation을 paleolab에 둔다.
- **새 삼엽충 논문이 들어오면 PM 서버가 i2m API로 만들게 하고 캐시한다.** 대상은 cranidium 패널이다.
- 연결 키는 **(PDF sha256, page, figure `bbox_page_1000`, 패널 label)**이다. ID는 쓰지 않는다.
  - i2m의 figure ID는 figsplit 스냅숏 `papermeister-20261022-1901.db`(데스크톱 DB 사본)의 것이라 데스크톱 ID와 같다. 예: i2m 552 = 데스크톱 552.
  - 서버는 데스크톱 DB를 가져올 때 ID를 새로 준다(`library/importer.py`의 `Figure(document_id=…, **r)`). 같은 도판이 서버에서는 94417이다.
  - 위치는 셋 모두 같다. 서버 figure 이미지 주소 `d/<sha256>/fig/<page>/<x0>/<y0>/<x1>/<y1>`이 스냅숏의 (file_hash, page, bbox)와 정확히 같다.
- 모델 데이터와 그림은 저작권 때문에 **내부망에만** 둔다(i2m 쪽 조건). paleolab도 내부망이다.

## i2m 쪽 (ocrserver, 세션 "i2m - ocrserver")

- 모델 4,220개(서로 다른 패널), figure 1,279개, PDF 364개. 처음에 4,324개라 했던 것은 같은 패널이 두 번 든 행 104개를 센 것이다.
- PM 서버는 이미 이 호스트에 닿는다. OCR·Qwen·도판 서버가 같은 `http://172.16.112.150:8080`이다(`PMSERVER_OCR_WRAPPER_URL`).

### 지금 있는 API (`http://172.16.112.150:8080/i2m/`)

| 주소 | 내용 |
|---|---|
| `GET recon/index.jsonl` | 전체 목록. `application/x-ndjson`, 4,220줄, 약 2 MB. 한 줄이 패널(=모델) 하나 |
| `GET recon/lookup?hash=&page=&bbox=x0,y0,x1,y1[&label=][&min_iou=0.8]` | 그 figure(또는 패널)의 모델 목록. 같은 쪽에서 IoU ≥ 0.8이면 맞는 것으로 본다 |
| `GET recon/<key>.json` | 모델 하나(아래 형식) |
| `?model=<key>` | 3D 보기 페이지(회전, 부위 색, 사진 색). 예: `http://172.16.112.150:8080/i2m/?model=552_3a` |

- `index.jsonl` 필드: `key, file_hash, page, bbox[x0,y0,x1,y1], figure_name, label, panel_bbox_figure_1000, specimen, desc, relief_E, view("?model=<key>"), model("recon/<key>.json"), version, updated`
  - `version`은 아래 `recon/version`의 digest, `updated`는 그 모델을 만든 시각(UTC)이다. 12-14에 4,220행 모두 `ee15bc36f952`였다.
  - `view`·`model`은 `/i2m/` 기준 상대 주소다.
  - `page`는 서버·데스크톱의 `page`와 같은 번호다(0부터).
- `lookup` 응답: `{count, models: [{key, label, specimen, desc, relief_E, bbox_iou, view, model}]}`
- `recon/<key>.json`(예: `552_3a`, 3,334,934 바이트, gzip 6이면 1,745,343)
  - `mask_png`, `parts_png`: `data:image/png;base64,…`. **segmentation은 이 파일에 들어 있다.**
    - `mask_png`는 사진 위에 분할 윤곽을 그린 그림이고, `parts_png`는 부위 분할 그림이다.
    - 순수 마스크가 따로 필요하면 `POST http://172.16.112.150:8080/i2m-seg/segment`에 패널을 보내 `format=png`로 받는다.
  - `V`, `F`: 메시(정점·면, base64 배열). `Cp`, `Cr`: 색(부위 색, 사진 색).
  - `legend`: 부위 10개의 이름과 색. 예: anterior border, glabella, occipital ring.
  - `stats`: `width_px, height_px, half_width_px, relief_E, symmetry, seconds(약 1.1), vertices, faces`
  - `source`: index 한 줄과 같은 필드.
- 크기: 4,220개를 그대로 두면 약 14 GB, gzip이면 약 7 GB다. 대부분은 두 그림이다. 캐시는 아래 "캐시에 두는 것"처럼 줄여 약 2 GB로 둔다.

### 모델 파일의 크기 (12-14, 무작위 20개)

| 무엇 | 중앙값(범위) |
|---|---|
| 모델 파일 전체(JSON) | 3.2 MB (1.5–4.8 MB) |
| `mask_png`(PNG) | 약 900 KB (186 KB–1.5 MB) |
| `parts_png`(PNG) | 약 800 KB (175 KB–1.4 MB) |
| 메시 `V`·`F`와 꼭짓점 색 `Cp`·`Cr`(이진, gzip) | 약 200–300 KB. 꼭짓점 9천–1만 8천 개 |
| `mask_png`를 WebP(q85)로 | 약 100 KB (23–269 KB) |
| 원래 패널 사진(긴 변 ≤ 1024 px) JPEG q90 / WebP q85 | 약 150 KB / 약 85 KB |

- 600 dpi에서 패널의 긴 변은 중앙값 1,080 px(523–2,633)이다. i2m은 1024 px로 줄이므로 두 그림도 그 크기다.
- 파일이 큰 까닭은 사진 같은 그림을 무손실 PNG로 두고, 모든 이진 자료를 base64 글자로 JSON에 넣은 것이다(⅓ 더 커진다).
- 3D 모델 자체는 원래 사진(JPEG)과 크기가 비슷하다.

## 서버와 맞춰 본 결과 (12-14, 읽기만)

`index.jsonl`을 받아 PDF마다 서버 `GET /api/v1/documents/<sha256>/figures`(364회)와 맞췄다.
figure는 (page, bbox)가 정확히 같은 것을 먼저 찾고, 없으면 같은 쪽에서 IoU ≥ 0.8인 것을 찾았다.
패널은 label을 대소문자 그대로 비교하고, 안 되면 패널 bbox IoU로 찾았다.

| 패널 수 | 결과 |
|---|---|
| 4,088 | figure가 정확히 맞음 |
| 21 | figure가 IoU로 맞음(figure 2개) |
| 4,009 | 위 둘 중 label이 정확히 하나로 맞음 |
| 100 | 위 둘 중 같은 figure에 같은 label이 둘 있음 → 패널 bbox로 골라야 한다 |
| 111 | 서버에 PDF가 없음(404) |

- 111개는 PDF 6개다: `3590403641e0` `655c0ff4f66a` `731b44ea1e6d` `cb43581182cd` `e0710674c449` `ee5e9e385db0`(앞 12자리).
  - 데스크톱 DB에도 그 sha256은 없고, 그 figure ID(66422, 5308, 57819…, 24517…, 66346…, 60978…)도 없다.
  - 다른 sha256에서 같은 쪽·같은 bbox인 figure도 없다. 10-22 뒤에 PDF가 바뀌었고, 새 PDF의 도판은 위치가 다르다.
  - 그래서 위치로는 못 잇는다. 새 PDF로 i2m이 다시 만들게 하는 것이 맞다(아래 "새 논문" 단계).
- 서버 도판은 11-29 데스크톱 DB 사본에서 왔다. 그 뒤 서버가 새 문서에 만든 도판은 i2m 목록에 없다.
- 10-22에 이미 있던 데스크톱 도판(ID ≤ 99041) 중 그 뒤 조립·detect·패널을 다시 한 것은 약 100개다. lookup으로 하나씩 물어봤고, 모델이 붙은 것은 0개였다.
- 서버의 `documents/<sha256>/figures`는 dismissed와 쪽 자리표(assembly `page`) 행을 뺀다(`figure_rows.shown`). 가져오기는 DB를 직접 보고, dismissed에 붙는 모델을 어떻게 할지 정해야 한다.
- 서버는 가져온 도판을 다시 나누지 않는다. 웹·MCP에도 패널을 고치는 기능이 없다. 그래서 label은 11-29 상태 그대로다.
  패널은 서버 도판 단계의 `figure_rows.replace_panels`가 새 문서에만 만든다.

## i2m의 답 (12-14, i2m 커밋 a246b39)

### 생성 API — `POST http://172.16.112.150:8080/i2m/recon/make` (multipart)

- 필드
  - `image`: 패널 이미지. figure에서 그 패널만 자른 것으로, 표본 하나, dorsal, 앞쪽이 위.
  - `hash`, `page`, `bbox`(`"x0,y0,x1,y1"`), `label`: PM 키. 응답의 `source`에 그대로 돌아온다.
  - `force`: 선택. 관문에서 떨어져도 메시를 만든다.
- 해상도: i2m 배치는 figure를 600 dpi로 잘라 패널을 뽑았다. 서버는 긴 변 1024 px로 줄인다. **긴 변 1024 px 이상**이면 충분하고, 30 MB 이하여야 한다.
- 응답
  - `gate`: `{accepted, why, symmetry, area_fraction, sides_touched}`. 관문은 배치(i2m 039)와 같다: 대칭 ≥ 0.8, 패널 변에 둘 이상 닿지 않음, 면적 5–90%.
  - 떨어지면 `gate`와 `source`만 온다.
  - 통과하면 `recon/<key>.json`과 같은 형식(메시, `mask_png`, `parts_png`, `stats`, `legend`)에 `gate`와 `source`가 더해진다. `source`에 `version`이 있다.
- 처리: **동기, CPU, 한 번에 하나.** 요청당 2–5초, 시간당 1천 개 정도가 한계다.
  - **병렬로 보내지 말고 하나씩 차례로 보낸다.** 서버가 잠금으로 한 줄로 세우므로 동시에 보내면 기다리는 시간만 길어진다.
  - GPU는 쓰지 않는다(두 장 모두 다른 작업이 쓴다).
- **i2m은 이 API의 사진과 결과를 저장하지 않는다.** 새로 만든 모델은 PM 캐시가 유일한 사본이다. 잃어도 같은 패널로 다시 만들 수 있다.
- 확인: 552_3a를 다시 만들면 기복 0.93으로 배치 값(0.933)과 같다(i2m 쪽 확인).

### 어떤 패널을 보낼지 — PM 쪽에서 캡션으로 판정한다

i2m의 기준이다(i2m 037 `mseg_candidates.py`, 039 `recon_batch.py`). i2m은 정규식 코드를 그대로 보내 주겠다고 했다. 구현할 때 i2m 세션에 달라고 하면 된다.

- 항목 설명(entry description)에 `cranidi`와 `dorsal`이 모두 있어야 한다.
- `dorsal` 앞에 마지막으로 나오는 골편 단어가 `crani-`로 시작해야 한다.
  - 골편 단어: cranidium/a, cranium, cephalon, pygidium, librigena, hypostome, thorax, shield, exoskeleton, protaspis, carapace, valve
- 패널의 방향은 캡션의 방향 목록에서 정한다.
  - 예: "dorsal, lateral and anterior views"를 그 항목의 패널 label 순서와 짝지어 'dorsal'인 패널만 쓴다.
  - 방향이 하나뿐이면 모든 패널이 그 방향이다. 개수가 안 맞으면 unknown으로 보고 쓰지 않는다.
- **i2m의 관문은 마스크 모양만 본다.** cranidium인지, dorsal인지는 가리지 못한다(옆 뷰도 통과한다). 그래서 이 판정이 PM 쪽에 있어야 한다.
- 배치에는 관문이 하나 더 있었다. 같은 표본의 옆·앞 패널이 있으면 길이와 폭이 ±30% 안에 들어야 한다. 생성 API에는 이 검사가 없다.
- 이 기준은 cranidium이라는 낱말로 거르므로, "삼엽충 논문"을 따로 가리지 않아도 될 수 있다.

### 버전 — `GET http://172.16.112.150:8080/i2m/recon/version`

- 응답(12-14): `{"pipeline":"i2m-recon-1","mask":"mseg2@969e36351e0f","height":"wpm_final@9281eaf139f6","parts":"seg_s1@5b727c6e8449","digest":"ee15bc36f952"}`
  - 값은 가중치 sha256 앞 12자리다.
- `index.jsonl` 각 행과 `recon/<key>.json`의 `source`, `/recon/make` 응답의 `source`에 `version`(digest)이 있다. 앞의 둘에는 `updated`(만든 시각, UTC)도 있다.
- **digest가 바뀌면 모델이 바뀐 것이다.** 캐시를 다시 받는다(새로 만든 것은 다시 만든다).

### 그 밖에

- 바뀐 PDF 6개(111개)는 새 PDF로 `/recon/make`를 돌리는 데 i2m도 동의했다.
- label이 겹치는 100개는 `panel_bbox_figure_1000`으로 고른다.

## 제안 설계 (PM 쪽)

정해지지 않은 것은 i2m 답과 아래 "열린 것"에 달려 있다.

- **행**: 모델 하나에 한 행. 예: `ReconModel`.
  - 키: document, page, figure bbox, 패널 label, 패널 bbox. i2m `key`. 붙은 서버 figure(FK).
  - 패널 행에 FK를 걸지 않는다. `replace_panels`가 패널을 지우고 다시 만들 수 있다. 보여 줄 때 label(겹치면 bbox)로 찾는다.
  - 메타데이터: specimen, desc, relief_E, symmetry, legend, i2m `version`(digest), `updated`, 가져온 시각, 출처(`index` | `generated`), 관문 결과(`gate`).
- **캐시에 두는 것**(사용자 결정, 12-14): **3D 모델 + 분할 그림 둘을 WebP로.** 모델당 약 0.45 MB, 4,220개에 약 2 GB다.
  - 3D 모델: `V`·`F`·`Cp`·`Cr`를 base64에서 풀어 이진으로, gzip해서 둔다. `legend`·`stats`·`source`·`gate`는 행에 둔다.
  - `mask_png`·`parts_png`: WebP(q85 근처)로 다시 저장한다. i2m에 기대지 않고 분할을 보여 줄 수 있다.
  - 원래 패널 사진은 두지 않아도 된다. 서버가 PDF에서 언제든 다시 자른다.
  - 위치 예: `PMSERVER_DATA_DIR/recon/<sha256[:2]>/<key>/` 아래 `mesh.bin.gz`, `mask.webp`, `parts.webp`.
  - 원본 JSON이 다시 필요하면 i2m에서 키로 다시 받는다. 단 `/recon/make`로 새로 만든 것은 i2m에 없으므로, 그때 받은 JSON에서 위처럼 바꿔 둔 것이 유일한 사본이다(같은 패널로 다시 만들 수는 있다).
  - 서버가 이 파일들을 내주면 보기 페이지가 i2m 없이도 돈다(나중 일).
- **처음 가져오기**: 관리 명령. 예: `manage.py import_recon`.
  - `index.jsonl`을 받아 위 방식으로 서버 figure에 맞추고, `recon/<key>.json`을 받아 캐시한다.
  - 몇 개씩만 동시에 받는다. 멈췄다 다시 돌리면 이어서 한다(있는 파일은 건너뛴다).
  - 안 맞은 것을 보고한다. 지금 기준으로 111개(PDF 6개)다.
- **다시 가져오기**: 같은 명령을 다시 돌린다. `version`이 바뀐 것만 다시 받는다.
- **새 논문**: 도판 단계 뒤의 새 단계. 예: `StageRun` stage `recon`.
  - 대상: 위 "어떤 패널을 보낼지"의 기준으로 고른 cranidium dorsal 패널.
  - 서버가 패널을 긴 변 1024 px 이상으로 잘라(`library/pages.py`의 `figure_crop`이 이미 figure를 잘라 낸다) `/recon/make`에 보내고, 결과를 캐시한다.
  - 생성 API가 동기이고 한 줄로 서므로, 워커가 **하나씩 차례로** 보낸다. 내기·거두기를 나눌 필요가 없다. 한 개 2–5초다.
  - 관문에서 떨어진 것도 행으로 남긴다(`gate`). 같은 패널을 다시 보내지 않기 위해서다.
  - 바뀐 PDF 6개도 이 단계로 다시 만든다.
- **보여 주기**: 도판 페이지와 MCP `get_figure`의 패널 항목에 "3D 모델" 링크를 단다.
  - 우선은 i2m 보기 페이지(`?model=<key>`)로 보낸다.
  - 이 화면들은 다른 세션이 만들었다(`library/pages.py`, `assistant/tools.py`). 고칠 때 그 구조를 따른다.

## 열린 것

- dismissed 도판에 붙는 모델을 가져올지.
- "삼엽충 논문"을 따로 가릴지. i2m 기준이 cranidium이라는 낱말로 거르므로 필요 없을 수도 있다.
- 배치에 있던 "같은 표본의 옆·앞 패널과 길이·폭 ±30%" 검사를 PM 쪽에서도 할지.
- 새로 만든 모델은 PM 캐시가 유일한 사본이다. 서버 백업에 캐시 폴더를 넣을지(다시 만들 수는 있다).

## 참고

- i2m 대화와 이 분석은 12-14 pm - kopridesktop 세션에서 했다. 맞춰 본 스크립트는 저장소에 넣지 않았다. 방법은 위 "서버와 맞춰 본 결과"에 적었다.
- 서버 배포는 사용자가 한다. 개발 쪽은 `server/deploy/bump_version.sh X.Y.Z`로 버전을 올려 push하고, 빌드·배포는 서버 호스트에서 한다(CLAUDE.md "서버 버전").
