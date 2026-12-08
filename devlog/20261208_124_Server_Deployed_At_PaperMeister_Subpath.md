# 124 — 서버를 paleoserver `/PaperMeister/`에 띄우고 paleolab에 카드를 달다 (2026-12-08)

S0 이미지(0.1.0)를 빌드한 뒤 실제로 띄웠다. 그 과정에서 서브경로 지원(0.1.1)과 첫 화면(0.1.2)을 더했다.

## 어디에 얹었나

- **이 체크아웃이 있는 기계가 paleoserver다**(hostname `paleo-server`). 개발·빌드·운영을 한 곳에서 한다.
- 사내 VPN은 80 포트만 통과시킨다. 80은 phyloserver 블록(`server_name 172.16.116.98 paleolab`)이 잡고 있다.
  그래서 형제 앱(DiaRUGA·Siriopsis·Houdini 등)처럼 **80 포트의 서브경로 `/PaperMeister/`**에 얹었다. 컨테이너는 `127.0.0.1:8010`이다.
- nginx 조각은 `server/deploy/nginx/PaperMeister-subpath.conf`다. `/etc/nginx/snippets/`에 복사하고, phyloserver 블록의 Houdini 줄 뒤에 include 한 줄을 넣었다(사용자가 sudo로 실행).
  - 백업은 `/etc/nginx/phyloserver.bak-20261208`(sites-enabled 밖)에 있다.
  - `/papermeister/`(소문자)는 301로 정식 주소에 보낸다.
  - 502/504가 나면 `/srv/pmserver/www/PaperMeister-unavailable.html`을 보여 준다.
  - 업로드(S1)를 생각해 `client_max_body_size 500M`, `proxy_request_buffering off`로 두었다.
- 운영 디렉터리는 `/srv/pmserver/`(paleoadmin 소유)다: `docker-compose.yml`(저장소 예시 그대로), `.env`(`IMAGE_TAG`, `PORT=8010`), `.env.django`(600, 시크릿 새로 생성), `db/`, `data/`, `www/`.

## 서브경로에서 걸린 것 (0.1.1)

- `PMSERVER_SCRIPT_NAME=/PaperMeister` → `FORCE_SCRIPT_NAME`. nginx가 prefix를 떼서 넘기고, Django는 URL을 만들 때만 prefix를 되붙인다(Siriopsis와 같다).
- **`STATIC_URL = 'static/'`(상대)이면 모든 페이지가 `/static/…`을 가리켰다.**
  - Django는 상대 `STATIC_URL`에 script prefix를 *처음 읽을 때* 붙이고, 그 값을 캐시한다.
  - gunicorn의 WSGI 설정(`django.setup(set_prefix=False)`)은 그 시점에 prefix를 넣지 않는다. WhiteNoise 미들웨어가 그때 읽으므로 `/static/`으로 굳었다.
  - 이제 `STATIC_URL`을 `(FORCE_SCRIPT_NAME or '') + '/static/'`로 절대 경로로 둔다. WhiteNoise는 `FORCE_SCRIPT_NAME`을 스스로 떼고 맞춰 낸다.
- 처음 쓴 테스트(`django.setup()` + 요청 밖 `reverse()`)는 이 버그를 못 잡았다. 테스트는 이제 gunicorn과 같은 조건으로 확인한다:
  - `set_prefix=False`로 띄우고 `STATIC_URL`을 먼저 읽는다.
  - 관리 화면 리다이렉트는 `WSGIHandler`로 실제 요청을 보내 확인한다. Django 테스트 `Client`는 요청마다 script prefix를 넣지 않아서다.
- 쿠키 이름을 `pmserver_sessionid`/`pmserver_csrftoken`으로, 경로를 `/PaperMeister/`로 바꿨다. 같은 호스트의 phyloserver(`/`)가 Django 기본 이름을 쓰기 때문이다.
- `env.django.example`의 호스트를 80 블록 이름(`paleolab`, `172.16.116.98`, `paleo-server`)으로 맞췄다.

## 첫 화면 (0.1.2)

S0에는 `/healthz`와 `/admin/`뿐이라 카드가 가리킬 `/PaperMeister/`가 404였다.
루트에 `/healthz`와 같은 내용(상태·버전·DB·워커)을 보여 주는 페이지를 넣었다. 로그인은 없다. `health.report()` 하나를 둘이 같이 쓴다. 문서와 로그인은 S1에서 들어온다.

## 확인

- 빌드 단계 테스트 15/15, image smoke 통과. 실행 중인 이미지는 `0.1.2`(`fc22e44`)다.
- nginx를 거쳐 확인한 것:
  - `paleolab`·`172.16.116.98`·`paleo-server` 세 Host 모두 `/PaperMeister/healthz`가 200이고 `status: ok`, 워커 `running · 0.1.2`다.
  - `/PaperMeister/admin/` → `/PaperMeister/admin/login/`, 정적 CSS 200.
  - 소문자 `/papermeister/`는 301이다.
- paleolab(`/srv/paleolab/index.html`)에 **Literature → PaperMeister** 카드를 Taxonomy와 Coding work 사이에 넣었다. 백업은 `index.html.bak-20261208_130337-papermeister`다.
  headless Chromium 스크린샷으로 형제 카드와 같은 꼴인지 봤다. `cards.js` 바탕 그림은 넣지 않았다(자료가 생기면).

## 남은 것

- phyloserver 저장소의 nginx 사본(`deploy/nginx/phyloserver.conf`)에 include 한 줄을 반영해야 한다(다른 저장소).
- Docker Hub push는 하지 않았다. 빌드한 그 기계에서 띄우므로 지금은 필요 없다.
- 관리자 계정은 아직 없다. 필요하면 `/srv/pmserver`에서 `docker compose run --rm web python manage.py createsuperuser`.
- 백업: `/srv/pmserver/db`를 백업 대상에 넣는 일은 S1에서 데이터가 생길 때 한다.
