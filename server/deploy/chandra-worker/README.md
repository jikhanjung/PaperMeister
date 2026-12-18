# Chandra worker

Chandra OCR 2를 GPU 하나로 한 쪽씩 읽는 worker. ocrserver wrapper가 HTTP로 부른다. pmserver와 별개인 compose 프로젝트다.

## 이미지 `koprifossillab/chandra-ocr-worker`

이 폴더의 `Dockerfile`로 만든다. llama.cpp 공식 이미지(digest 고정)에 시작 스크립트만 얹었고, **모델은 들어 있지 않다.** 처음 시작할 때 GPU의 남은 메모리를 보고 하나를 `/models`에 받는다.

| 남은 GPU 메모리 | 받는 것 | 크기 |
|---|---|---|
| 12 GiB 이상 | F16 (원본과 같은 정밀도) | 9.7 GB + 0.7 GB |
| 7 GiB 이상 | Q8_0 (8비트) | 5.2 GB + 0.7 GB |
| 그보다 적음 | 시작하지 않는다(`CHANDRA_QUANT=Q6_K`로 억지로 — 시험 안 함) | |

- `CHANDRA_QUANT=F16|Q8_0|Q6_K`로 직접 고를 수 있다.
- 받는 곳은 `prithivMLmods/chandra-ocr-2-GGUF`의 한 리비전이고, 파일마다 sha256을 확인한다(`models.txt`). 다음 시작부터는 받지 않는다.
- 키가 없으면 시작하지 않는다: `/run/secrets/api_key`, `API_KEY_FILE`, `LLAMA_API_KEY` 중 하나. `/health`만 키 없이 열린다.
- HTTPS를 다시 서명하는 망(KOPRI)에서는 호스트의 CA 묶음을 붙이고 `CURL_CA_BUNDLE`로 가리킨다.
- `docker run … which`: 고를 모델만 말한다. `… fetch`: 받기만 한다.

**모델 라이선스**: Datalab의 modified OpenRAIL-M([MODEL_LICENSE](https://github.com/datalab-to/chandra/blob/master/MODEL_LICENSE)). 연구·개인 용도, 또는 매출·투자 각 200만 달러 이하 조직만 쓸 수 있고, Datalab과 경쟁하는 서비스에는 못 쓴다. 이미지는 모델을 배포하지 않는다. 받는 사람이 이 조건을 따른다.

빌드·올리기(paleoserver):

```bash
docker build -t koprifossillab/chandra-ocr-worker:X.Y.Z -t koprifossillab/chandra-ocr-worker:latest server/deploy/chandra-worker
docker push koprifossillab/chandra-ocr-worker:X.Y.Z && docker push koprifossillab/chandra-ocr-worker:latest
```

## 띄우기

```bash
R=/srv/chandra-ocr-worker             # .env(BIND·PORT·ALLOW·MODELS_DIR), api_key(600)도 여기
cp docker-compose.yml gate.conf.template $R/
cd $R && docker compose up -d          # 처음엔 모델 받기(수 분), 그다음 10초 안쪽
docker compose stop                    # 언제든 된다: 읽던 쪽은 wrapper가 다시 읽는다
```

- 모델은 `MODELS_DIR`(이 서버는 `/data/chandra-ocr-worker/models`, uid 1000 소유)에 받는다 — 루트 디스크가 좁아서.
- `BIND=127.0.0.1`이면 이 서버 안에서만 열린다. 내주려면 `172.16.116.98`.
- `ALLOW`의 주소만 들어온다(다른 곳은 403). `/health`·`/v1/models`·`/v1/chat/completions`만 있고, `/health` 말고는 키가 있어야 한다.
- 다른 기계: 이 폴더의 compose·gate 설정을 복사하고 `.env`·`api_key`를 만든다. 필요한 것은 NVIDIA GPU(남은 메모리 7 GiB 이상), Docker, NVIDIA Container Toolkit. ocrserver에 그 주소와 키를 등록한다.
- 키를 바꾸면 `docker compose up -d --force-recreate`.
