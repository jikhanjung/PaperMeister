# HANDOFF.md

세션 간 인계용. 새 세션은 이 파일을 먼저 읽는다. **현재 상태와 남은 일만** 둔다 — 지난 일은 `devlog/`(아래 "기록 찾기")에 있다.
정리 전 전문: 12-20 것은 `git show ab0ff22:HANDOFF.md`, 10-22 것은 `git show da5689b:HANDOFF.md`.

---

## 현재 상태 (2026-12-21)

### 서버 (paleoserver, `http://paleolab/PaperMeister/`)

- **0.34.1 운영 중**(01-01 20:48 KST): 학명 인용을 참고문헌으로 잘못 보고 빼던 것과 되살리기의 벡터 색인을 고쳤다. 달라진 1,046편을 다시 임베딩 — [189](./devlog/20270101_189_Names_Are_Not_References.md)
- 직전 판 0.34.0(01-01 20:06 KST): 모바일 화면, 벡터 색인도 같은 날 만들었다 — [188](./devlog/20270101_188_Vector_Index_And_0340.md)
- 직전 판 0.33.9(12-30 18:25 KST): OCR 결과에 쪽이 빠지면 다시 묻는다 — [184](./devlog/20261230_184_OCR_Asks_Again_For_Missing_Pages.md). 빠졌던 19524·16333은 12-30 17:37에 OCR을 다시 걸었다. 16333은 54쪽이 다 들어와 서지정보를 다시 뽑았고(전에는 제목이 비어 있었다) 참고문헌도 다시 걸었다. 19524는 109쪽을 다 읽었다. 전체 19,658편을 조사해 나온 두 편 13376(3, 5쪽)·15836(35~40쪽)도 12-30 19:34까지 다시 읽어 전 쪽이 찼고(7/7, 55/55), 서지정보를 다시 뽑고 참고문헌을 다시 걸었다. 참고문헌은 12-31 08:42까지 네 편 모두 새로 뽑혔다(19524 45건, 13376 26건, 15836 13건, 16333 88건 — 뒤 세 편은 건수가 전과 같다). 19524의 도판도 12-31 13:35 전에 끝나 네 편의 모든 단계가 끝났다. 13376은 새 서지정보의 학술지가 틀려(파일명을 보고 짐작) 사용자 확인 뒤 항목 서지를 "Initial Reports of the Deep Sea Drilling Project"로 고쳤다(연도는 본문에 없어 비움)
- **웹 화면 모바일 대응(01-01, 0.34.0으로 배포)** — 900px 이하에서 한 화면에 하나씩(컬렉션 서랍·목록·문서 전체 화면). 실제 휴대폰 확인이 남았다 — [187](./devlog/20270101_187_Mobile_Layout.md)
- **codex 복구됨(01-01 20:41, `/etc/hosts` 임시 조치), 도판 제출 재개는 사용자 확인 대기** — 19562는 끝났다. 아래 순서로 재개
- **도판 제출을 멈춰 둠(12-31 19:59~)** — ocrserver의 codex가 17:17쯤부터 모두 `workspace routing discovery timed out`으로 실패해, 사용자 확인 뒤 `/srv/pmserver/.env.django`에 `PMSERVER_FIGS_MAX_JOBS=0`을 넣고 워커만 다시 만들었다. **codex가 복구되면 그 줄을 지우고 워커를 다시 만든 뒤, 실패한 19554~19562를 다시 제출해야 한다**. 매시간 보고 때 19562 하나로 복구를 확인한다(01-01 08:00 아직 같은 오류) — 순서는 [186](./devlog/20261231_186_Figure_Lane_Paused_Codex_Timeouts.md)
- **Chandra 워커(이 서버) 12-30 23:23 ~ 12-31 07:26 정지** — DiaRUGA에 GPU를 양보(yield)한 뒤 컨테이너가 GPU 접근을 잃어 돌아오지 못했다. 증상: `chandra-worker-model-1` unhealthy, 로그 `GPU 0 has 0 MiB free`, 컨테이너 안 `nvidia-smi`가 `Failed to initialize NVML: Unknown Error`(호스트는 정상). 조치: `docker restart chandra-worker-model-1`(41초 뒤 서빙). 계기는 모른다. 재발 방지로 12-31 07:36에 `/srv/chandra-ocr-worker/docker-compose.yml`의 `model`에 `/dev/nvidia*` 네 개를 `devices`로 명시하고 컨테이너를 다시 만들었다(옛 파일은 `docker-compose.yml.before-devices-20261231`). 전에는 systemd scope의 `DeviceAllow`에 NVIDIA 장치가 없었고 지금은 있다 — systemd가 규칙을 다시 적용하면 접근이 끊기는 알려진 문제와 맞는다. 실제 양보 뒤에도 돌아온다: 12-31 13:04에 DiaRUGA에 넘기고 13:16에 스스로 다시 떴다. **12-31 10:13에 워커 0.2.2로 교체**([185](./devlog/20261231_185_Chandra_Worker_0_2_2.md)): 장치 네 줄은 이제 `docker-compose.devices.yml`에 있고 `.env`의 `COMPOSE_FILE`로 켠다(compose 파일은 저장소 것 그대로라 덮어써도 된다). `nvidia-smi`가 60초 계속 실패하면 워커가 스스로 끝나 Docker가 다시 띄운다. 되돌리기: `docker-compose.yml.0.2.1-devices`와 `.env.before-0.2.2`
- **빠진 쪽 재요청(0.33.9)이 처음 작동함** — 12-31 10시 무렵 ocrserver 리부팅으로 6쪽이 빠진 19639를 10:26에 다시 요청했고, 12:13에 322쪽이 모두 들어왔다
- **워커 이미지 0.2.3**(`PARALLEL`, 12-31 12:49)을 Docker Hub에 올렸다. 이 서버는 0.2.2 그대로다(PARALLEL=2는 GPU 메모리가 모자라 뜨지 않는다). ocrserver에 새 워커 `rtx5070ti`가 붙어 동시에 8쪽을 읽는다
- **12-30 밤 도판 시간 초과 뒷정리 끝** — 끝까지 답을 못 받은 5개(19355 Fig. 31, 19358 Fig. 8·25·73·74)를 `panel_attempts`를 0으로 돌려 다시 제출했고, 12-31 12:57에 모두 나뉘었다. 나머지는 자동 재제출로 채워졌다
- 직전 판 0.33.8(12-30 10:24 KST): PDF 상한 500 MB → 1 GB. 업로드는 0.33.7(nginx 포함, 1,000 MB 전송 확인), OCR·검토·도판은 0.33.8(ocrserver도 같은 날 올렸다). 500 MB 넘는 PDF의 OCR은 아직 끝까지 돌려 본 적이 없다 — 첫 파일이 오면 확인 — [183](./devlog/20261230_183_Upload_Limit_1GB.md)
- 직전 판 0.33.6(12-29, 0.33.5는 18:10 KST): 처리 현황에 사용자별 표와 OCR 대기열(이어지는 스크롤) — [182](./devlog/20261229_182_Status_By_User_And_OCR_Queue.md). 0.33.6에서 아래 목록 셋을 탭으로 모았다
- 직전 판 0.33.4(12-28 17:39 KST), DB는 PostgreSQL 18(12-16부터, [158](./devlog/20261216_158_Production_Runs_On_PostgreSQL.md)). 계약은 `server/README.md`
- **PDF 처리**(12-21 09:56): 문서 18,953편 중 14,790편이 도판까지 끝남. **OCR 대기 4,159편 70,601쪽**(ocrserver 한 대로 하루 8,000~8,700쪽 → 12-29 전후).
  Info·도판은 밀린 것 없음. 포기: References 35(28편은 데스크톱에서 PARTIAL로 넘어온 것), OCR 1(doc 90 Pillet 1972), 검토 1(doc 12921, ocrserver 자르기 좌표 오류)
- **12-18 21:41 ~ 12-20 오후에 서버가 멈춰 있었다** — 버스에서 떨어진 GPU가 종료를 막았다([161](./devlog/20261217_161_Chandra_Worker.md)). 빠진 NAS 백업은 12-21 01:20에 돌아 `/healthz`는 `ok`로 돌아왔다.
  일요일 되살리기 연습도 빠졌다(마지막 12-16, 9일을 넘기는 12-25부터 `rehearsal_stale`, 다음 차례 12-27 02:50)
- **12-24: yhjeong의 폴더 소스 PAPER(33)에서 온 새 문서 113편(6,932쪽)을 OCR 우선순위 5로 앞세웠다**(나머지 sync 대기는 10, [175](./devlog/20261224_175_Prioritize_yhjeong_Upload.md)). 12-24 아침에 더 온 13편(2,120쪽)도 5. 12-24 밤~12-25 새벽이면 끝난다
- **ocrserver 정전(12-23 13:55 리부팅)으로 review가 12-23 16:22~12-24 10:22 전부 실패**했다 — wrapper가 HDD 마운트보다 1초 먼저 떠서 NVMe 빈 폴더에 붙음. ocrserver가 고쳤고 gave_up 384행은 12-24 10:33 다시 대기로([176](./devlog/20261224_176_OCR_Review_Down_After_ocrserver_Reboot.md)). 재발 방지로 ocrserver docker가 `/mnt/disk1` 마운트를 기다린다(12-24 적용 — HDD가 안 붙으면 OCR 전체가 멈춘다)
- **12-24 10:42~22:41 도판·review가 멈췄다** — ocrserver apt upgrade로 figures_worker가 재시작하며 Codex 로그인 확인이 순간 실패, 래치 정지([177](./devlog/20261224_177_Figures_And_Review_Paused_By_ocrserver_Upgrade.md)). 도판·review가 오래 0이면 ocrserver의 작업자 정지(`/figures/worker/resume`)부터 의심
- **12-24 mirinaelee가 3,361편(134,986쪽)을 올렸다**(12:54~14:59, 우선순위 10). OCR 대기는 약 6,000편 18만 쪽
- **새 문서는 OCR review를 거친다**(`PMSERVER_REVIEW=on`, [149](./devlog/20261215_149_OCR_Review_On_The_Server.md)). **옛 문서 백필은 12-16에 멈췄다** — 다시 읽을 문서라서다. 멈춤 파일 `/srv/pmserver/review_backfill.stop`
- **이 서버 GPU의 Chandra worker 0.2.1이 DiaRUGA에 양보하며 돈다**(12-21~, [163](./devlog/20261221_163_GPU_Yield_For_DiaRUGA.md)). DiaRUGA 검출이 `gpu_lock()` 직후 `/srv/chandra-ocr-worker/signal/yield`를 세우면 worker가 1~2초 안에 모델을 내리고, 신호가 걷히고 GPU가 300초 비면 다시 올라온다(DiaRUGA devlog 356).
  `.env`의 `POWER_MAX_W=150` — 전력 한도가 150 W보다 높으면 올라오지 않는다. 재부팅하면 200 W로 풀리므로 12-30부터 `nvidia-power-limit.service`가 부팅 때 150 W를 건다(원본 `/srv/chandra-ocr-worker/`, 실제 재부팅으로는 아직 시험 전 — 안 걸렸으면 `sudo nvidia-smi -pl 150`). 재시작 정책은 둘 다 `unless-stopped`(gate는 12-30에 다시 만들어 맞췄다). 손으로 멈추기는 `cd /srv/chandra-ocr-worker && docker compose stop`(또는 `signal/yield`를 만든다). 옛 compose는 `docker-compose.yml.0.1.0`·`.0.2.0`. 이미지는 이 서버가 빌드·push한다(koprifossillab 로그인이 여기만 있다, ocrserver 세션이 요청)
- pmsync **0.5.0** 릴리스·서버 반영 완료([153](./devlog/20261216_153_pmsync_Watches_For_New_PDFs.md))

### 데스크톱 (kopridesktop)

- 최신 릴리스 **v0.2.4**(11-12). 그 뒤 들어간 서버 동기화·OCR review 등은 미릴리스다
- 라이브러리(12-07 동기화 뒤): 살아 있는 논문 10,953편
- 도판 큐는 5분 틱으로 돌고, 늦게 들어온 PDF도 잡는다([121](./devlog/20261203_121_Figure_Queue_Picks_Up_Late_Files.md)). 로고로 접힌 도판 3,965
- 라이브러리 미러: 11-29 첫 실행 뒤로 안 돌렸다([P01](./devlog/20261129_P01_Library_Mirror_On_NAS.md) "다음에 돌릴 때"). 사본 `Z:\PaperMeister\library` = ocrserver `/nfs/temp-share/PaperMeister/library`, 집 `/nas/JikhanJung/1. Large Data/PaperMeister/library/`
- 백업: DB는 매일 04:00 jikhanserver `/mnt/disk1/backups/papermeister/`. 전체 사본은 10-22 것 하나([116](./devlog/20261022_116_Library_Copy_Backup_And_Zotero_Cleanup.md))

## 결정 대기

- **벡터 색인(HNSW) 01-01 20:18 완성, 읽어 둔 본문의 임베딩도 끝** — 기본 검색은 아직 `text`. 남은 일: MCP 기본 mode 결정 — [188](./devlog/20270101_188_Vector_Index_And_0340.md)
- **임베딩 하이브리드 검색**(아래는 경과, 12-25 계획 [P01](./devlog/20261225_P01_Hybrid_Search_With_Embeddings.md)): pgvector(같은 PG) + ocrserver `/embed`(`http://172.16.112.150:8080/embed`, 인증 없음) + RRF. 모델 **Qwen3-Embedding-4B**(1024차원), ocrserver GPU 1 vLLM. **0.33.1 운영**(12-25 19:29, db 이미지 pgvector/pgvector:pg18, `embed_schema` 완료, `PMSERVER_EMBED=off`) — [178](./devlog/20261225_178_Embedding_Search_Server_Code.md). **전체 백필 진행 중**(12-25 20:16 KST, 16,925편 우선순위 30 + 시범 Cloudina 116편, 1,600 tok/s, 예상 4–5일 → 12-30 전후). `PMSERVER_EMBED_REST=1.0`(ocrserver가 review −8% 응답 확인, 유지 권고). 12-26 02:30–06:11 KST ocrserver vLLM이 긴 입력(chunked prefill)에서 죽고 멈춤 → ocrserver 입력 상한 2,048토큰, 우리는 `truncate_prompt_tokens` 2000·긴 단어 끊기·시간 초과 60 s/Down 10분([179](./devlog/20261226_179_Embed_Service_Hang_And_Long_Chunks.md)), 06:32 재개(web·worker 모두 on). 끝나면 `embed_schema --index` → `embed_eval` → MCP 기본 mode 결정 **12-28 결정: 조각 본문을 읽기용으로 바꾸고 처음부터 다시 백필**([180](./devlog/20261228_180_Embedding_Reading_Text.md)) — 옛 조각의 39%가 OCR 레이아웃 태그였다. **0.33.2 운영**(12-28 12:52 KST, `chunks.TEXT_VERSION=2`, 태그·쪽머리·참고문헌 제외, 토큰 0.63배). 옛 조각 679,535개를 지우고 전 문서(약 18.6k편)를 처음부터 다시 백필하는 중이다.
- **원문 인쇄 오류**(12-28, [181](./devlog/20261228_181_Printed_Figure_Errata.md), 0.33.3): 논문이 캡션을 틀리게 인쇄한 도판은 캡션을 그대로 두고 `FigureErratum`에 오류·교정을 적는다(`manage.py figure_errata`, MCP `printed_caption_errors`). 기록 61건: confirmed 2(doc 9544 図19↔20, 사용자 PDF 확인), suspected 59(패널 메모 77개 검토에서). 앞 분류군이 다음 항목에 붙던 segs 조립 버그는 0.33.4에서 고쳤고 해당 5개를 다시 연결했다(`manage.py relink_figures`). **남은 일**: suspected 59건 사람 확인(artifact 결과 대기), 상자 crop 2건(65409, 64147)

**서버·OCR**
- **`/data2` SSD 교체** — 운영 DB와 Docker가 있는 디스크에 읽기 실패 기록이 쌓여 있다. 급하지 않지만 바꾸기를 권했다(161). 교체된 블록 601·읽기 실패 37,023이 늘면 바로 옮긴다
- **다시 읽기 3단계를 어디까지**([P02](./devlog/20261216_P02_Reread_Old_OCR.md)) — 순서는 정해졌다(새 PDF → 끊긴 쪽 → temperature 1.0 문서). 키릴·한중일을 먼저 하고, 나머지 40만 쪽은 그 결과를 보고 다시 묻는다
- **백필 때 100쪽 초과 722편**을 야간에만 돌릴지 뺄지(149) / OCR review의 하루 상한(P03)
- **글자층 교정을 다른 출판사 PDF로 넓힐지** — 판별 기준부터, P 문서 먼저([147](./devlog/20261215_147_OCR_Words_From_The_Text_Layer.md))
- **소스를 지울 때 문서를 어떻게 할지** — 서버에는 규칙이 없다. 지금은 소스를 지워도 그 소스에만 있던 문서가 남고 OCR도 계속된다. 12-22 시험 소스 test-pdfs(31)는 사용자 결정으로 문서·PDF까지 지웠다([170](./devlog/20261222_170_Delete_Test_Source_31.md)). 12-23 쓰이지 않는 PDF 사본 25개도 같은 식으로 지웠다([174](./devlog/20261223_174_Unused_PDF_Copies_Deleted.md)). 규칙은 나중에 정한다
- **`seal impression` 예외를 좁힐지** — 지금은 쪽에 찍힌 붉은 소장 도장도 도판으로 남긴다([144](./devlog/20261214_144_Logo_Library.md) 끝)

**라이브러리·데스크톱**
- **P16 범위 밖 200쪽 초과 ~379파일**(초록집·합본, 도판 ~6만 추정)을 돌릴지. 방법은 119 §4
- **Kobayashi & Hamada 1978**(PZNUWJTG, 3쪽) — 5쪽 OA PDF(2dd714c477fa)로 바꿀지
- **라벨 없는 다면 표본 세트 분할**(약 124도판·52편, 119 §2)을 지원할지
- **references 잔여 130편**(give-up 48 — Treatise·化石 합본·단행본 / 직전 PARTIAL 53 / 처리된 PDF 없음 67; 12-03 전에 센 값) — "Retry Failed References…"로 한 번 볼지 영구 제외할지
- **RunPod Reserved Pod 이미지 재빌드·push**(10-22 요청, 멈춤) — `deploy/chandra2-vllm-pod`의 pypdfium2 반영분. 이미지 이름·레지스트리가 저장소에 없다
- **`LOCK_REFRESH_TOKEN`을 Dependabot 시크릿에 넣을지**([123](./devlog/20261208_123_Dependabot_Lock_Refresh_Off_Pull_Request_Target.md)) — 없으면 lock 커밋마다 Approve and run. 열린 Dependabot PR 3개: #66 nh3, #67 platformdirs, #68 markdown

## 결정된 것 (사용자)

- **서버 Figures 동시 작업은 2 그대로**(12-23). 12-23 아침 기준으로 OCR이 끝나고 도판을 기다리는 문서가 126편이었다(가장 오래 기다린 것이 약 4.5시간). 막힌 것은 아니다. 문서 2편 상한(`PMSERVER_FIGS_MAX_JOBS`)과 2분 확인(`figs_stage.POLL`) 때문에 시간당 약 20편이 상한이고, OCR은 시간당 약 25편이다. 저녁(17–19시, 23–0시)에는 도판 서버가 다른 쪽 일로 바빠 작업 하나가 4–30분 걸린다. OCR이 끝나면 따라잡는다. 확인 간격을 1분으로 줄이는 것은 다음 서버 배포 때 넣을 수 있다

다시 묻지 말 것. 바꾸려면 사용자가 먼저 말한다.

- **재OCR 뒤 references 재추출: 하지 않는다** — 511k행은 그대로 둔다
- **같은 DOI·제목인데 다른 문서인 5묶음(118 §2): 그대로 둔다** — 병합도, 메타데이터 수정도, 부록 이동도 하지 않는다.
  본문/부록 2쌍(`10.1098/rsbl.2004.0194` 1745 본문·1746 부록, `10.1038/s41559-020-01291-1` 2314 본문·2315 부록)과
  메타데이터가 틀린 3묶음(diva 1615 Stein 2008·190 Kesidis 2020 학위논문, molbev 925 Tel Aviv 석사논문·915 MBE 논문, Fossils and Strata 4 챕터 2440·538·2159)
  모두 사용자가 "그대로 둠"을 골랐다. 참고: 부록을 Zotero에서 다른 항목 밑으로 옮겨도 동기화는 로컬 PaperFile을 새 부모로 옮기지 않는다(`ingestion.py`는 키로 찾은 기존 행을 그대로 둔다)
- **휴지통으로 간 첨부를 앱에서 숨긴다** — 고쳤다(위 현재 상태, PR #47)
- **passages가 본문이 아닌 파일에서 나온 논문(4482 Geyer 2020 등, PDF가 둘 이상인 32편): 무시한다** — 점검하지 않는다
- **needs_review 일괄 검토(5,066편): 미룬다** — 사용량에 여유가 있을 때 진행한다. 그때 Library "Needs Review" → Metadata 탭 Info 대조, 끝나면 non-dry `reflect_biblio.py` 확인 패스 한 번
- **DOI 필드의 JSTOR SICI 링크 148 + 인코딩된 SICI 3: 그대로 둔다**(10-22)
- **논문이 아닌 문서(검토 노트 등): 그대로 둔다**(10-26)
- **OA 두 배치 1,096편에는 Info를 돌리지 않는다**(12-03, 서지를 doi.org·i2m에서 받았다)
- **논문 라이선스 데이터는 figsplit이 관리한다**(10-22, [R04](./devlog/20261021_R04_Paper_License_Survey.md))
- **서버: 연구소 내부망 전용, 인증은 사용자 ID만, 운영·빌드는 paleoserver**(12-08). 관리자는 jikhanjung만. 서버 컬렉션의 AI 정리는 계획만(12-10, 착수분은 로컬 브랜치 `wip/ai-organize`)
- **OCR 판정 규칙은 wrapper가 모두 갖는다**(12-15) — 이 저장소는 부르기·검사·백업·되돌리기만. 결정 기록은 [P03](./devlog/20261215_P03_OCR_Review_Design.md)
- **이 서버 GPU: DiaRUGA가 먼저, Chandra worker는 DiaRUGA가 안 돌 때만**(12-21). 양보 기능은 이 서버 전용 스크립트가 아니라 **ocrserver가 준비하는 worker 이미지에** 넣는다([163](./devlog/20261221_163_GPU_Yield_For_DiaRUGA.md))

## 사용자 액션 대기

- [ ] **백업 신선도 감시를 서버에** — 백업은 이 PC가 깨어 있을 때만 돈다. 실패 모드가 "조용히 안 돎"이라 서버 쪽에서:
  `find /mnt/disk1/backups/papermeister -name 'papermeister-*.db.gz' -mtime -2 | grep -q . || echo stale`
- [ ] **서버의 옛 `~/backups` 정리** — retention은 새 디렉터리만 청소한다(10-22 기준 9월 파일 3개, 3.3 GB): `ssh jikhanserver "ls -t ~/backups/papermeister-*.db.gz"` 확인 후 삭제
- [ ] **데스크톱 OCR review**([150](./devlog/20261215_150_OCR_Review_On_The_Desktop.md)) — 앱 재시작 → `python scripts/ocr_review.py` dry run → `--limit 20 --execute`로 확인 → `--execute`(했는지 여기서는 모른다)
- [ ] **6355 Manuel 2009** — 진짜 PDF는 12-13에 Zotero에 넣었다(`6YL2H25K`). 데스크톱에서 Zotero 동기화 → 새 파일 OCR, 옛 행(PaperFile 8388·14885) 확인
- [ ] **pmsync를 실제 윈도우 PC에서** — 설치, Zotero 동기화, 트레이, 자동 시작
- [ ] **6988 Barraclough & Nee 2001** — PDF가 없다(붙어 있던 것은 다른 논문). 구하면 넣는다
- [ ] 한지 컬렉션 Info 검토 대기 8편, AI and human 2편(Zotero 쪽이 맞음) — [162](./devlog/20261220_162_HANDOFF_Trimmed.md)

## 남은 일

### 서버

- **다시 읽기**(P02): 2단계(끊긴 쪽을 `force`로 다시 읽어 그 쪽만 바꿔 넣기)와 3단계(한 편씩 보내는 스크립트, 사람이 고친 것이 남는지 시험) 구현. 2단계 목록에 doc 13630 page 2(0부터)를 넣을 것([160](./devlog/20261217_160_How_Each_Page_Was_Read.md))
- **OCR review**: 후보로 안 잡히는 오독이 많다 — 신호 넓히기. `correct_captions`·`revert`가 다른 자리의 교정을 캡션에 옮길 수 있다(150 끝). Claude가 멈춘 것을 알리는 곳이 없다([151](./devlog/20261216_151_Stopped_Claude_And_A_Worker_That_Stays_Up.md))
- **PostgreSQL 6단계**(12-30 이후, 문제없으면): 서버의 SQLite 코드 걷어내기, `deploy.sh`의 백업 전 워커 멈춤 빼기. 그때 사람이 지울 것: `/data/pmserver/db/backup/`의 `.sqlite3`(약 170 GB)와 옛 DB `pmserver.sqlite3.before-postgres-20261216`
- **위키**([P02](./devlog/20261210_P02_Library_Wiki_Plan.md)): 파일럿 끝. 다음은 자동 ingest·backfill → lint. 아직 파이프라인 단계가 아니다
- **References 구간 판정**이 표·도판 캡션까지 LLM에 보내는 경우가 있다(bad JSON의 원인)
- 데스크톱 검색에도 FTS5 문법 고치기([152](./devlog/20261216_152_Queries_FTS5_Cannot_Read.md), 지금은 서버만)
- 3D: 자리를 못 찾은 분할 그림(차이 > 40)의 수를 보고 기준 다듬기([142](./devlog/20261214_142_Segmentation_And_3D_Overlays.md))
- **pmsync를 Rust로**([P01](./devlog/20261221_P01_pmsync_In_Rust.md), 12-21 사용자 결정 — 동기는 설치 파일 41.6 MB): egui 창, `server/syncclient-rs/`, 0.6.0으로 0.5 위에 업그레이드. Python pmsync는 데스크톱용으로 남는다. **R0 끝**([164](./devlog/20261221_164_pmsync_Rust_R0.md)): 뼈대·CI(`pmsync-rs.yml`), 윈도우 설치 파일 3.41 MB(glow)/4.03 MB(wgpu). glow는 OpenGL 2.0이 없는 PC(CI 러너)에서 창이 안 떠 **wgpu(Direct3D 12, WARP) 권고** — R4에서 정한다. **R1 끝**([165](./devlog/20261221_165_pmsync_Rust_R1.md)): 설정·해시 캐시·API·폴더 소스·동기화·CLI, 0.5 파일 그대로 이어받음(서버 계약 시험 `test_pmsync_rs.py`, 윈도우에서도 Python 해시 캐시 적중), 윈도우 TLS는 SChannel. 연구소 서버에서 Python 판과 같은 결과(pm - paleoserver). **R2 끝**([166](./devlog/20261221_166_pmsync_Rust_R2.md)): Zotero 소스(Web API v3 직접, 차단 페이지·429 재시도), `sent/`·Zotero 캐시를 Python과 바이트까지 같게, 계약 시험 `test_pmsync_rs_zotero.py`(가짜 Zotero를 HTTP로). 크기 줄이기(사용자 결정, paleoserver 경유): **wgpu 유지**, egui 내장 글꼴 빼고 OS 글꼴만, Inno lzma2/ultra64 고체 → 설치 파일 **4.43 MB**(창은 아직 빈 것). 연구소 Zotero 라이브러리로도 Python 판과 같은 결과였다(캐시·`sent/` 바이트까지 같음, pm - paleoserver). **R3 끝**([167](./devlog/20261222_167_pmsync_Rust_R3.md)): 감시(`watch.rs`, `watch.py`와 사례 하나하나 같음)와 `pmsync watch` — CLI 명령이 0.5와 같아졌다. `-v`는 요청마다 한 줄(헤더 없음). 계약 시험 `test_pmsync_rs_watch.py`는 숨은 `PMSYNC_WATCH_STEPS`로 시계를 쥐고 Python 감시 사례를 그대로 돌린다. 연구소 서버에서도 폴더·Zotero 감시가 Python 판과 같았다(pm - paleoserver). 실행 파일은 둘로 둔다(167). **R4 끝**([168](./devlog/20261222_168_pmsync_Rust_R4.md)): 창(egui, 0.5와 같은 배치·동작 — 논리는 `pmsync::app`, 창은 그리기만), 엔진 스레드가 동기화·감시를 돌려 트레이에 숨어도 계속, Win32 트레이(풍선 알림, 세션 끝·Restart Manager에 끝남), 한 번만 실행(잠금 파일 + localhost 포트), 자동 시작(HKCU Run), 업데이트, 한/영. 윈도우 글꼴은 Segoe UI + 한글만 맑은 고딕(맑은 고딕은 `\`를 `₩`로 그림). CI가 창 화면을 한/영으로 남긴다(`--self-test` + `PMSYNC_SCREENSHOT`, 아티팩트 `window-wgpu`). 설치 파일 **4.72 MB**. 실제 PC에서 볼 것: 트레이·한글 입력·자동 시작·두 번째 실행·종료 시 끝남·업데이트 설치(168 끝). **R5 준비 끝**([169](./devlog/20261222_169_pmsync_Rust_R5.md)): Rust용 설치 템플릿(`server/syncclient-rs/packaging/`, AppId 같음, `[InstallDelete]` `{app}\_internal`), 릴리스 워크플로 `pmsync-rs-release.yml`(태그 0.6+, `pmsync.yml`은 `pmsync-v0.[0-5].*`만) — 러너에서 **열린 0.5.0 위에 업데이트 → `_internal\` 지워짐 → 0.6.0 뜸, 0.6.0 위에 다시, 제거**까지 통과(실행 50966972601). 실제 PC 확인은 pm - kopridesktop이 진행 중(168 끝 목록 + 백신). 실제 PC(pm - kopridesktop)에서 0.1.0→0.6.0 설치, 트레이, 한글 입력, 재부팅 뒤 트레이로 자동 시작까지 통과(고친 것: 대화 상자 폭, 로그 첫 줄 잘림, `--background` 창 숨김). **0.6.0 릴리스 완료**(12-22, 태그 `pmsync-v0.6.0`, latest 아님). **운영 서버 배포 완료**(12-22 14:51, `fetch_pmsync.sh 0.6.0` — `/api/v1/sync-client`가 0.6.0, 0.5 사용자에게 업데이트가 뜬다. 되돌리기는 downloads/의 0.6.0 두 파일 삭제). **0.6.1 릴리스 완료, 0.6.0 → 0.6.1 자체 업데이트 실제 PC 통과**(12-22, 태그 `pmsync-v0.6.1`, [171](./devlog/20261222_171_pmsync_0.6.1_Zotero_Dialog_Update_Check.md)): Zotero 추가 창(User ID·API 키만 필수, 컬렉션은 불러온 트리에서 체크 — 처음엔 모두 체크, 일부면 회색, 데이터 폴더는 자동), [업데이트 확인] 단추, **0.6.0의 붙여넣기(Ctrl+V) 안 되던 것 고침**. **운영 서버 배포 완료**(12-22 16:16, `fetch_pmsync.sh 0.6.1` — `/api/v1/sync-client`가 0.6.1, 크기·sha256이 릴리스와 같음. 되돌리기는 downloads/의 0.6.1 두 파일 삭제). **0.7.1 릴리스·운영 서버 배포 완료(12-23 12:10, `/api/v1/sync-client`가 0.7.1)**([173](./devlog/20261223_173_pmsync_0.7.1_Steady_Status.md)): 상태 칸 높이 고정, 못 보낸 파일을 파일마다 모아 [목록 보기], PDF가 아니면 올리지 않음(`<data>/problems/`), 기록을 `<data>/logs/`에도. **0.7.0 릴리스 완료(12-23), 창 디자인을 새로 함**([172](./devlog/20261223_172_pmsync_0.7.0_Window_Redesign.md)): 맨 위 색 면이 상태를 문장으로 말하고 올리는 동안 차오른다. **운영 서버 배포 완료**(12-23 10:45, `fetch_pmsync.sh 0.7.0` — `/api/v1/sync-client`가 0.7.0, 크기·sha256이 릴리스와 같음. 되돌리기는 downloads/의 0.7.0 두 파일 삭제), 그 뒤 0.6.1 → 0.7.0 자체 업데이트를 실제 PC에서 확인. **남은 것**: 일부만 고른 컬렉션의 실제 동기화 확인, 감시 꺼짐일 때 자동 시작을 트레이로 할지(사용자 결정).
  **개발은 m710q에서**(12-21 사용자 결정): KOPRI 웹 필터가 `sh.rustup.rs`·`index.crates.io`·`static.crates.io`를 막는다(분류 "자료실", 412바이트 경고 페이지). paleoserver에선 crate를 못 받는다 — Docker `rust` 이미지와 `static.rust-lang.org`은 열려 있다. 실제 서버(연구소 내부망)에 붙는 시험만 여기서
- **이 서버 worker를 며칠 지켜볼 것**(163): 12-17에는 전부하 약 2시간 뒤 GPU가 버스에서 떨어졌다(그때는 전력 한도 없음). `journalctl -k | grep -i xid`, worker 로그(`docker compose logs model`), DiaRUGA 검출이 양보 뒤 제대로 끝나는지. DiaRUGA 쪽 코드는 `work/20261221-paleoadmin`(main 병합 전)
- 정리: `/srv/pmserver/db.moved-20261208`은 지워도 된다

**서버 운영에서 지킬 것**
- `manage.py`는 `docker exec -u app`(또는 `-u 1000`)으로. root로 돌리면 root 소유 파일이 남아 MCP가 500을 내고, 위키는 git이 거부한다
- OCR JSON의 **`.pre-*` 백업을 지우지 말 것** — 교정된 문서의 도판 단계가 그 본문을 계속 읽는다([148](./devlog/20261215_148_Corrected_Text_Keeps_The_Figures.md))
- 배포는 `bump_version.sh` → push → `build.sh` → `/srv/pmserver/bin/deploy.sh X.Y.Z`. 백필 스크립트가 돌고 있으면 먼저 멈춘다(151)
- worker 전체를 멈추기: `pipeline.stop`(160). `PMSERVER_REFS_MAX_JOBS=1`은 Qwen을 검토와 나눠 쓰려고 줄인 값이다(151)
- GPU가 버스에서 떨어진 채로 보통의 `reboot`를 하지 말 것 — 서비스를 내리고 `sync` 뒤 `sudo systemctl reboot --force --force`(161)
- paleoserver 자신에서는 `paleolab`이 안 풀린다 — `http://172.16.116.98/PaperMeister`

### 라이브러리 미러 (P01)
- i2m과 figsplit에 연구소 사본 경로를 알리고 `exchange/`(`Z:\PaperMeister\exchange` = `/nfs/temp-share/PaperMeister/exchange`)를 쓰기 시작한다. dolfinid 경유를 대신한다
- 몇 번 손으로 돌려 본 뒤 주기를 정한다(04:00 백업 뒤에 붙이거나 주 1회). **집 사본의 하드링크된 파일에는 제자리 쓰기를 하지 않는다**

### P16 후속
- 옛 키 행 266개(09-18 ~ 10-17) 다시 제출·수거 — 급하지 않다(119 §7)
- **쌍둥이(같은 PDF가 여러 Zotero 부모에) 처리** — panels 레인이 해시로 합치지 않아 양쪽이 따로 받는다(link는 `propagate_link`로 복사). 그 결과 쌍둥이끼리 DB 도판 결과가 갈린다
  (10-22에 본 39개 중 31개). 캐시 JSON은 하나라 마지막에 쓴 쌍둥이 것이 들어간다
- reading set 확장 방아쇠에 "얇은 답"(`plate_no_entries`·`caption_shared`·`entries_shrank`) 추가 여부 / 항목 설명에 산지·층준 포함(권고: 포함) / 무게 상한 상향
- 러너: 논문 단위 `--status` 표, 서버 `paused_reason` 백오프
- 앱: 상자 수정·라벨 교정 UI 미연결(`figure_curation`), 도판 목록에서 Figures 탭 해당 블록으로 점프(`FiguresTab.show_figure`는 있음)
- `push_sibling_json`은 같은 이름 사이블링 중 `.first()`에만 올린다(10-22에 중복 0으로 정리했지만 구조는 그대로)

### 앱·동기화 백로그
- `extracted` 잔존분 재시도(7/29 실측 10편 — 해당 폴더 Process 한 번) / Process 시작 시 모드 라벨 상시 표시 여부
- 프레임리스 메인 창: Windows 실물에서 최대화 시 작업표시줄 가림·스냅 동작 미확인, `"native_title_bar": true`의 UI 토글 없음
- 앱 Process 창이 `/api/stats` 몫을 **배치 시작 때 한 번만** 읽는다 — 다른 클라이언트가 붙고 떨어지면 12↔6으로 움직이므로 주기 재조회(`reocr_legacy_ocr.py::follow_the_share`가 60초마다 따라가는 형태로 먼저 구현돼 있다)
- Apply Biblio write-back 추가 검증(Zotero version 증가 + `papermeister_meta` in-place, 다른 머신에서 `BiblioAlreadyApplied`로 스킵되는지) / source·folder 단위 batch Reflect + 결과 다이얼로그
- Zotero 동기화: **컬렉션 멤버십 제거가 반영 안 됨**(`PaperFolder.get_or_create`만 — mirror냐 add-only냐 정책. 11-28에 완족류 시대 분류 뒤 옛 연결이 남는 것으로 다시 봄, `ingestion.py:598` 근처) / 앱에서 휴지통 복원 / PaperFile md5 추적(Zotero에서 PDF를 바꿔도 옛 hash 캐시를 씀) /
  `content_type` 컬럼 / itemType 캐시 / OCR JSON 사이블링 attachment title 정규화(지금은 의도적으로 파일명 그대로) / systematic pull sync(지금은 on-demand) / 컬렉션 수준 메타데이터
- **`ocr_json/`(2.0 GB)에 정기 백업이 없다** — 일일 백업은 DB만. OCR 비용 전체가 여기 있다
- **데이터 경로 설정 가능화** — 착수 전제: 프로덕션 20여 곳의 `from .paths import DB_PATH`(import 시점 바인딩)를 접근자로. 규약 원본은 `.guides/desktop/file-locations.md`(§5·§7), 예시는 `../CTHarvester/utils/paths.py`.
  경로 부재 가드(`check_configured_data_dir()`)는 이미 있다
- 저순위: 병렬 OCR 실측, 암호화·파손 PDF 처리, DB 삭제 후 복구 실증, 커버리지(floor 18%)

---

## 환경·운영 상수 (CLAUDE.md에 없는 것)

- **라이브 DB를 WSL에서 읽기**: `/mnt/c/Users/Jikhan Jung/PaleoBytes/PaperMeister/papermeister.db`를 `?mode=ro`(앱·러너가 쓰는 중이면 `&immutable=1`).
  러너가 DB를 여닫는 순간에 걸리면 `disk I/O error`/`unable to open database file` — 잠시 뒤 다시
- **데이터를 바꾸는 스크립트는 Windows Anaconda env에서** — WSL에서 `"/mnt/c/Users/Jikhan Jung/anaconda3/envs/PaperMeister/python.exe" scripts/…`로 직접 부를 수 있다(Windows 설정·client_id·DB writer 그대로). `--execute` 전엔 앱이 닫혀 있는지(`figure_queue.py`는 예외)
- **ocrserver(jikhanserver, 172.16.112.150)는 이 PC 혼자 쓰지 않는다** — OCR 몫은 `?client_id=`로 물어야 내 몫이 온다(서버 전체 12 vs 내 몫 6), 페이지 단위로 하한을 채워 둔다([114](./devlog/20261022_114_April_Batch_ReOCR_And_Fragment_Guard.md)).
  502/503/504는 컨테이너 재기동이라 분 단위 — healthz 폴링으로 기다렸다 이어서([083](./devlog/20260728_083_Container_Restart_Recovery_Wait.md)·[088](./devlog/20260729_088_Refs_Server_Outage_Visible_In_UI.md)).
  도판 워커 수·호출 간격은 **서버가 Codex 사용량에 맞춰 조절**한다 — 러너는 손댈 것 없다
- **jikhanserver SSH**: 별칭과 known_hosts가 Windows 쪽에만 있다 — 한 줄짜리는 `/mnt/c/Windows/System32/OpenSSH/ssh.exe jikhanserver "…"`,
  큰 전송은 WSL `rsync -e "ssh -o UserKnownHostsFile=<CR 뺀 한 줄> -p 2022 -i ~/.ssh/id_ed25519_kopri_desktop"`(Windows known_hosts가 CRLF라 그대로는 실패)
- **기관망(KOPRI)**: TLS 가로채기(CLAUDE.md, `nettls`)에 더해 **웹 필터가 Zotero 파일 다운로드를 가끔 413바이트 차단 페이지로 바꾼다** — "성공"해도 내용이 HTML일 수 있다(116)
- **도판 러너**: 상태 `<data>/figure_queue.json`, 로그 `<data>/logs/figure_queue.log`, **일시정지 = `<data>/figure_queue.stop`**(지우면 재개), 해제 `install-figure-tick.ps1 -Remove`. 재부팅해도 로그온하면 이어진다. 앱은 켜 둬도 된다
- **Zotero 사이블링 푸시 실패**는 로그에서 찾아 다시 올린다: `grep -oh 'not pushed to the Zotero sibling for [0-9a-f]*' logs/figure_queue*` → `paperfile.hash LIKE '<접두>%'` → `figure_share.py --export --paper-ids … --execute`(115).
  쌍둥이가 있으면 단계가 가장 새로운 쌍둥이에서 내보낼 것(116)
- **Zotero 항목을 휴지통으로**: pyzotero `update_item`이 `deleted`를 거부한다 → Web API `PATCH /items/{key}` `{"deleted": 1}` + `If-Unmodified-Since-Version`. 앱 동기화가 trash를 로컬에 미러한다
- **Dependabot PR은 모아서 한 PR로** — lock-refresh 커밋은 CI를 다시 안 돌리고(`LOCK_REFRESH_TOKEN` 없음), 하나씩 병합하면 매번 lockfile이 충돌한다.
  몇 개뿐이면 하나씩 해도 된다(12-08 #50·#52): lock 커밋의 `action_required` 실행을 **워크플로마다** Approve and run → green → squash. 리베이스 댓글이 안 먹히면 `@dependabot recreate`
  브랜치에서 `requirements.txt`를 다 반영 → `make lock` → 테스트 → PR → green이면 병합 후 원 PR은 닫기(PR #43)
- **CI는 push에서만 돈다** — 오래 쉰 뒤 첫 push는 결과를 반드시 확인([090](./devlog/20260813_090_Dependency_Sweep_And_CI_Red_Fortnight.md)). lock 설치는 `python -m pip`(Windows `pip.exe`는 자신을 못 바꾼다)
- **새 런타임 의존성**: `papermeister/about.py` 표에 넣어야 테스트가 통과하고(copyleft 차단), Windows Anaconda env에도 설치해야 라이브가 안 죽는다

## 운영 규칙

- **biblio 추출 뒤 non-dry reflect 한 번** — `reflect_biblio.py --dry-run`은 `status`를 저장하지 않는다. "Needs Review"가 비어 보이면 이 단계가 빠진 것
- **Zotero 출처 Paper를 로컬에서 직접 쓰지 않는다**(P08 §3.5) — 타겟 refresh는 `client._zot.item(key)` → `_parse_item_metadata`
- **`resync_zotero.py`는 위험** — `Paper` drop이 `PaperBiblio`를 cascade 삭제한다. 쓰려면 먼저 PaperBiblio 백업
- **preferences.json을 세션에 노출하지 않는다** — 평문 키. 필요한 값은 `get_pref('key')`로 그 값만
- **세션 마무리**: 이 파일의 "현재 상태"·"남은 일" 갱신 → devlog(결정 과정과 근거) → commit(논리 단위) + push → CI 확인(red면 그 위에 쌓지 않는다)

## 기록 찾기

| 기간 | 무엇 | 어디 |
|---|---|---|
| 03-30 ~ 06-26 | MVP, Zotero, LLM 서지, desktop 앱, 패키징, references 설계, FTS | devlog 001~068 · P01~P13 |
| 06-27 ~ 08-15 | 인용 네트워크, CI·코드 품질, 설정 위치, 백업, 라이선스 감사(v0.1.6·0.1.7), refs 병렬·큐 위생 | 069~092 · P14·P15 · R01~R03 |
| 08-28 ~ 09-09 | TLS, Text 탭 레이아웃, 4월 배치 재OCR·조각 가드 | 093·094 · **114** |
| 09-14 ~ 09-22 | P16 설계·구현(조립·연결·분할·검수·Figures 탭·머신 간 동기화) | P16·P17 · 095~113 · `docs/figure_pipeline_guide.md` · `docs/figure_server_spec_v2.md` |
| 09-23 ~ 10-21 | P16 무인 운영 1차 완주 | **115** · `docs/figure_runner_processing_log.md` |
| 10-21 ~ 10-22 | 논문 라이선스 조사, PDFium 잠금, 백업·사본, Zotero 정리 | R04 · **116** |
| 10-23 | 대기 PDF 27개 OCR~도판, PDF 다운로드 검사·재시도, "et al." 저자 자동 반영 차단 | **117** |
| 10-26 ~ 10-27 | 라이브러리 전체 같은 DOI·제목 중복 142항목 병합(PDF 내용 대조, 다른 문서 5묶음 제외), 한 항목의 같은 논문 PDF 사본 53개 정리 | **118** |
| 11-06 | Dependabot 7개 일괄 반영(PyQt6 6.12 외) | PR #43 |
| 11-24 ~ 11-29 | 완족류·삼엽충 OA 배치(i2m), 200쪽 초과 8편 도판, 두 배치 detect·재시도 보완, link_figures 키 버그, 라이브러리 미러(연구소 NAS 사본 + dolfinid 경유 집 사본, 첫 실행) | **119** · P01(11-29) |
| 12-02 ~ 12-08 | Zotero 동기화 두 번(한지·ESI·AI and human), 한중일 이름 교정, KIGAM 보고서, 옛 논문 Info와 DOI 검사, 도판 큐가 늦은 파일을 잡음, Dependabot | **120·121·123** · **162** |
| 12-07 ~ 12-09 | 서버 S0~S8, 백업·배포, 조수(MCP·웹 채팅) | P01(12-07) · 122·124~135 |
| 12-09 ~ 12-11 | 서버 0.14~0.22: 번역, 사용자·그룹, pmsync 배포, 서버 컬렉션, 위키, SCODA | P01·P02(12-10) · R05·R06 · **162** · `server/README.md` |
| 12-13 | 데스크톱 → 서버 동기화(라이브러리·결과) | 136~139 |
| 12-14 | i2m 3D 모델, 분할 겹쳐 보기, 로고 정리 | P01(12-14) · 140~146 · R07 |
| 12-15 ~ 12-16 | 글자층으로 OCR 교정(Treatise O), OCR review, 멈춤에 견디는 워커 | P02·P03(12-15) · 147~152 |
| 12-16 | pmsync 새 PDF 지켜보기·자동 업데이트, 검색 속도, PostgreSQL 전환 | P01(12-16) · 153~158 |
| 12-16 ~ 12-20 | OCR temperature·끊긴 쪽, 다시 읽기 계획, 이 서버의 Chandra worker, GPU 고장과 재부팅 | P02(12-16) · 159~161 |
| 12-20 ~ 12-21 | HANDOFF 정리, 이 서버 GPU를 DiaRUGA와 나누기(worker 0.2.0 양보), pmsync Rust 계획·R0~R5 | 162 · 163 · P01(12-21) · 164 · 165 · 166 · 167 · 168 · 169 |

릴리스별 변경은 `CHANGELOG.md`, 결정된 설계·규약은 CLAUDE.md와 각 P 문서.
