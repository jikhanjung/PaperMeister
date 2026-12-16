# Chandra worker

이 서버의 GPU로 OCR 한 쪽씩 읽는 worker. ocrserver wrapper가 HTTP로 부른다. pmserver와 별개인 compose 프로젝트다.

```bash
R=/data/pmserver/chandra-worker        # .env(BIND·PORT·ALLOW), api_key(600), models/ 도 여기
cp docker-compose.yml gate.conf.template $R/
cd $R && docker compose up -d          # 준비까지 10초 안쪽
docker compose stop                    # 언제든 된다: 읽던 쪽은 wrapper가 다시 읽는다
```

- `BIND=127.0.0.1`이면 이 서버 안에서만 열린다. 내주려면 `172.16.116.98`.
- `ALLOW`의 주소만 들어온다(다른 곳은 403). `/health`·`/v1/models`·`/v1/chat/completions`만 있고, `/health` 말고는 키가 있어야 한다.
- 모델 컨테이너는 바깥으로 나가지 못한다. GPU 메모리 6.2 GB를 쓴다.
- 키를 바꾸면 `docker compose up -d --force-recreate`.
