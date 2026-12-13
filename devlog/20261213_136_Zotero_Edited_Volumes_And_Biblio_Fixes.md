# 136 — 편집본의 엮은이·장 저자, 그리고 서지 오류 10건 (2026-12-13)

PalaeoAngelo의 Redlichiida 스캔이 저자와 연도로 원기재 문헌을 찾다가, 서지가 틀린 문서 7편을 놓쳤다.
원기재가 서재에 있었는데도 "없다"로 나왔다. 그 목록이 사용자를 거쳐 넘어왔다.

## 원인

- **편집본에 엮은이만 저자로 올라 있었다.** 서버 검색은 저자 칸도 본다.
  그래서 그 책 안의 장을 쓴 사람, 대개 신속을 세운 사람으로는 책이 걸리지 않았다.
- **성과 이름이 뒤바뀌었다.** 예: `I.T., Zhuravleva`, `SDSUY, KLASU`. 저자가 비었거나 `Unknown`인 문서도 있었다.

서버의 서지는 모두 사용자의 Zotero(6518039) 레코드에서 온다(`library/display.py` 1순위). 그래서 고칠 곳은 Zotero다.

## 확인한 것 (본문 대조)

목록의 제안값을 서버 MCP(`get_document`, `read_pages`)로 본문과 대조했다.

- 6548 p.15의 장 저자는 Л.Н. Репина다. 목록에서 "확인 필요"였던 것이다.
- 1443 p.25에서 Repina의 장이 시작한다.
- 1479는 p.3에 "Под редакцией В.Е. Савицкого"라고 되어 있다. p.4에 Л.И. Егорова, p.100에 Elankaspis Jegorova gen. nov.가 있다.
- 270은 216쪽 책에서 25쪽만 뽑은 발췌다(표제·목차 + 삼엽충 글). 책임 편집은 Г.А. Стукалина다.
  삼엽충 글을 쓴 사람은 Краськов, Чернышева, Романенко, Храмова다.
- 9650과 2594는 같은 아틀라스의 삼엽충 부분을 따로 스캔한 것이다.
  - 본문이 같고, 신속 11개 중 10개가 겹친다.
  - 목차(9650 p.7)는 三叶虫纲 (周志强、李晋僧、曲兴国)이다.
  - 2594의 저자 셋은 스캔 표지에 적힌 메모에서 왔다.
  - 9650의 PDF는 Zotero 항목 둘(VQTKD8HS, RF6FDTEI)에 붙어 있다.

## Zotero에 쓴 것 (사용자 확인 뒤, 10항목)

| doc | 항목 | 바꾼 것 |
|---|---|---|
| 6853 | 4X2BSRTX | 저자를 Sdzuy, Klaus로 |
| 8592 | 3NGQVV7L | 저자를 Matthew, G.F.로, 제목 끝에 `[abstract]` |
| 1443 | 9DQ8J9GS | book으로. 엮은이 Zhuravleva·Meshkova, contributor Repina, 총서 Trudy IGiG 406 |
| 6548 | BQ792CD7 | document에서 book으로. 실제 제목, 엮은이 Zhuravleva, contributor Repina, Nauka 1972 |
| 1479 | UKTMN8IM | book으로. 엮은이 Savitsky, contributor Egorova, Trudy SNIIGGiMS 211, Nedra 1976 |
| 270 | FSSUQPBP | document에서 bookSection으로. 저자 4명, 엮은이 Stukalina, 책 «Новые виды… Вып. 4» |
| 9650 | VQTKD8HS, RF6FDTEI | bookSection으로. 저자 Zhou Zhiqiang·Li Jinseng·Qu Xingguo, 엮은이 Xi'an Institute(기관명) |
| 2594 | 7HKBSHQ6 | 휴지통으로. 사용자 결정: 9650을 남긴다 |
| 5390 | MJ2G282A | 엮은이 Khalfina, 제목 끝에 `[plates only]` |

- 바꾸기 전 레코드는 세션 scratchpad에 JSON으로 남겼다.
- 9650의 두 항목은 합치지 않았다. 레코드만 같게 맞췄다.
- 8766과 10809(Treatise 1997)는 손대지 않았다. 10809는 사용자 Zotero의 항목이 아니라서, 묶는 일은 서버 쪽 몫이다.

## 데스크톱 코드 — 사용자 결정 A

- **엮은이는 `editor`, 장 저자는 `contributor`로 넣는다.** 서지가 정확하다.
  - 서버는 creator 종류를 가리지 않고 저자 칸에 넣는다.
  - 데스크톱은 `author`만 읽고 있었다.
- **`zotero_client._parse_item_metadata`**: author가 없으면 editor, 그다음 contributor를 저자 목록에 쓴다.
  이름 만드는 부분은 `creator_name()`·`creator_names()`로 뺐다.
- **writeback이 이들을 저자로 바꾸거나 지우지 않게 했다**(`zotero_writeback`). 고치기 전에는 세 경로에 문제가 있었다.
  - 자동 채우기(`_compute_patch`)는 author가 0이면 `creators`를 추출 저자로 통째로 바꿨다. 그러면 엮은이가 지워진다.
    이제는 creator가 하나도 없을 때만 채운다. force일 때도 엮은이와 contributor를 남긴다.
  - 비교 화면 적용(`_compute_override_patch`)에서는 데스크톱이 보여 준 엮은이 이름을 그대로 두어도 그 이름들이 author로 다시 들어갔다.
    이제 author가 없는 항목에서는 엮은이·contributor와 같은 이름을 새 저자로 치지 않는다.
  - 타입 승격(`_build_type_upgrade_payload`)에서도 엮은이와 contributor를 남긴다.
- 테스트: `tests/test_zotero_editors.py`에 8개를 더했다. 데스크톱 전체는 721 passed, 1 skipped이고 ruff도 깨끗하다.

## 반영

- **데스크톱**: 다음 Zotero 동기화(앱 시작) 때 레코드가 들어온다.
- **서버**: Zotero 소스는 데스크톱 DB에서 한 번 가져온 것이다. 그래서 pmsync로 그 Zotero 소스를 동기화해야 서버 검색에 나온다.
  이것은 HANDOFF에 적힌 MVP 마지막 조건과 같은 일이다. 그때까지 서버의 해당 문서는 옛 서지로 보인다.
