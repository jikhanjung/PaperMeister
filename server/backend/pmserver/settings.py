"""PaperMeister Server settings.

Every deploy-specific value comes from the environment, so one image serves every
instance. The production host (paleoserver) sets them in `.env.django`; the full
list with defaults is in server/README.md ("운영 계약").
"""
import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent   # server/backend; /app/backend in the image


def _env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).strip().lower() in {'1', 'true', 'yes', 'on'}


def _env_list(name: str) -> list[str]:
    return [v.strip() for v in os.environ.get(name, '').split(',') if v.strip()]


DEBUG = _env_bool('DJANGO_DEBUG')

SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', '')
if not SECRET_KEY:
    if not DEBUG:
        raise ImproperlyConfigured('DJANGO_SECRET_KEY is not set')
    # Development only. A per-process key would split sessions between gunicorn
    # workers, which is why production refuses to start without one.
    from django.core.management.utils import get_random_secret_key
    SECRET_KEY = get_random_secret_key()

# localhost is always allowed: /healthz is probed from inside the container. `web` is
# the compose service name: the assistant container reaches the MCP tools there.
ALLOWED_HOSTS = ['localhost', '127.0.0.1', 'web', *_env_list('DJANGO_ALLOWED_HOSTS')]
CSRF_TRUSTED_ORIGINS = _env_list('DJANGO_CSRF_TRUSTED_ORIGINS')

# Mounted under a sub-path of a shared nginx block (paleoserver: /PaperMeister on
# port 80, beside the sibling lab apps). nginx strips the prefix; Django only puts
# it back when it builds a URL ({% url %}, redirects, STATIC_URL). Empty = root.
FORCE_SCRIPT_NAME = os.environ.get('PMSERVER_SCRIPT_NAME', '').rstrip('/') or None

# The sibling apps on that host share its cookie jar, and phyloserver (at /) uses
# Django's default cookie names — own names and paths keep either app from
# overwriting the other's session or CSRF token.
SESSION_COOKIE_NAME = 'pmserver_sessionid'
CSRF_COOKIE_NAME = 'pmserver_csrftoken'
SESSION_COOKIE_PATH = (FORCE_SCRIPT_NAME or '') + '/'
CSRF_COOKIE_PATH = SESSION_COOKIE_PATH

if _env_bool('DJANGO_BEHIND_TLS_PROXY'):
    SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True

# ── PaperMeister Server ──────────────────────────────────────────────────────

#: web | worker — reported by /healthz so a role mix-up is visible.
#: A line across the top of every page: which server this is, when it is not the real one.
PMSERVER_SITE_NOTE = os.environ.get('PMSERVER_SITE_NOTE', '')
PMSERVER_ROLE = os.environ.get('PMSERVER_ROLE', 'web')

#: PDFs, OCR JSON, crops, worker lock and pause file. A mount in production.
PMSERVER_DATA_DIR = Path(os.environ.get('PMSERVER_DATA_DIR') or BASE_DIR / '.dev' / 'data')

#: Largest PDF accepted, by upload or PUT. nginx's client_max_body_size is a little above it
#: (a form adds its own bytes), so the refusal is this server's own and says why.
PMSERVER_MAX_UPLOAD_BYTES = int(os.environ.get('PMSERVER_MAX_UPLOAD_MB', '1024')) * 1024 * 1024
# Larger PDFs fail OCR at once instead of going to the wrapper. docs/WRAPPER_API.md (a copy
# from 2026-05) says 200 MB, but the live wrapper took 220 MB (12-10): the wrapper decides,
# and its refusal is the run's error. The nginx in front of it takes 500 MB, so this stays
# below the upload limit until that is raised: a larger PDF is kept, its OCR fails at once.
PMSERVER_OCR_MAX_BYTES = int(os.environ.get('PMSERVER_OCR_MAX_MB', '500')) * 1024 * 1024

# OCR stage (pipeline/ocr_stage.py): the ocrserver wrapper. Empty: the stage is off.
PMSERVER_OCR_WRAPPER_URL = os.environ.get('PMSERVER_OCR_WRAPPER_URL', '').rstrip('/')
# The wrapper keeps its caches and job lists per client: the server is not the desktop.
PMSERVER_OCR_CLIENT_ID = os.environ.get('PMSERVER_OCR_CLIENT_ID', 'pmserver-paleoserver')
# Jobs out at the wrapper at once — the server's share; the desktop uses the same GPUs.
PMSERVER_OCR_MAX_JOBS = int(os.environ.get('PMSERVER_OCR_MAX_JOBS', '2'))
# The OCR review (pipeline/review_stage.py, devlog 20261215_P03): the same wrapper's
# /tasks/review. Off unless asked for; off, a new OCR result becomes the text at once.
PMSERVER_REVIEW = os.environ.get('PMSERVER_REVIEW', 'off').strip().lower() in ('1', 'on', 'true', 'yes')
PMSERVER_REVIEW_PROFILE = os.environ.get('PMSERVER_REVIEW_PROFILE', 'paleo')
#: A new document goes on without its review after this long (the review then comes as a backfill).
PMSERVER_REVIEW_HOLD_HOURS = float(os.environ.get('PMSERVER_REVIEW_HOLD_HOURS', '6'))
#: Reviews out at the wrapper at once — new documents and the backfill each have this many.
PMSERVER_REVIEW_MAX_JOBS = int(os.environ.get('PMSERVER_REVIEW_MAX_JOBS', '4'))
#: The library wiki's git repository (wiki.store, devlog 20261210_P02).
PMSERVER_WIKI_DIR = Path(os.environ.get('PMSERVER_WIKI_DIR') or PMSERVER_DATA_DIR / 'wiki')
# Info (S6): Qwen behind the same ocrserver (/llm/v1/chat/completions). Empty → off.
PMSERVER_LLM_URL = (os.environ.get('PMSERVER_LLM_URL') or PMSERVER_OCR_WRAPPER_URL).rstrip('/')
# The figure server (S8) — ocrserver's wrapper, as for OCR, unless set. Shared with the
# desktop's figure queue at ~10 items an hour: the server keeps this many documents
# with a job out.
PMSERVER_FIGURE_URL = (os.environ.get('PMSERVER_FIGURE_URL') or PMSERVER_OCR_WRAPPER_URL).rstrip('/')
PMSERVER_FIGS_MAX_JOBS = int(os.environ.get('PMSERVER_FIGS_MAX_JOBS', '2'))
# i2m (Image2Model): 3-D models of trilobite cranidia, made and kept on ocrserver; the
# server caches them under PMSERVER_RECON_DIR (devlog 20261214_P01). '' turns the stage off.
PMSERVER_I2M_URL = (os.environ.get('PMSERVER_I2M_URL')
                    or (PMSERVER_OCR_WRAPPER_URL + '/i2m' if PMSERVER_OCR_WRAPPER_URL else '')).rstrip('/')
PMSERVER_RECON_DIR = Path(os.environ.get('PMSERVER_RECON_DIR') or PMSERVER_DATA_DIR / 'recon')
# Embeddings (pipeline/embed_stage.py, library/embeddings.py, devlog 20261225_P01): an
# OpenAI-style /v1/embeddings (vLLM on ocrserver). Empty URL → no embedding and no meaning search.
PMSERVER_EMBED_URL = os.environ.get('PMSERVER_EMBED_URL', '').rstrip('/')
#: Sent as `Authorization: Bearer` when set (the nginx path / vLLM --api-key in front of it).
PMSERVER_EMBED_API_KEY = os.environ.get('PMSERVER_EMBED_API_KEY', '')
#: The worker's embed stage — off until the backfill is meant to run (the GPU is shared).
PMSERVER_EMBED = os.environ.get('PMSERVER_EMBED', 'off').strip().lower() in ('1', 'on', 'true', 'yes')
PMSERVER_EMBED_MODEL = os.environ.get('PMSERVER_EMBED_MODEL', 'Qwen/Qwen3-Embedding-4B')
#: Stored dimensions (the model's Matryoshka prefix); changing it means embedding everything again.
PMSERVER_EMBED_DIM = int(os.environ.get('PMSERVER_EMBED_DIM', '1024'))
PMSERVER_EMBED_BATCH = int(os.environ.get('PMSERVER_EMBED_BATCH', '32'))
#: Seconds a worker pass may spend embedding, so the other stages are not kept waiting.
PMSERVER_EMBED_PASS_SECONDS = float(os.environ.get('PMSERVER_EMBED_PASS_SECONDS', '20'))
#: After each backfill request, rest this × the time it took before the next (GPU 1 is shared
#: with Qwen review: 1.0 ≈ half the GPU's time, 0 = no rest). ocrserver tunes it by watching review.
#: Sent as vLLM's truncate_prompt_tokens: an input longer than this is cut, not refused. ocrserver
#: serves at most 2,048 tokens (12-26, after long chunked-prefill inputs crashed the engine) and
#: asks for 2,000 or less. 0 = not sent.
PMSERVER_EMBED_MAX_TOKENS = int(os.environ.get('PMSERVER_EMBED_MAX_TOKENS', '2000'))
PMSERVER_EMBED_REST = float(os.environ.get('PMSERVER_EMBED_REST', '1.0'))
#: A search waits this long for its question's vector, then goes on with words only.
PMSERVER_EMBED_QUERY_TIMEOUT = float(os.environ.get('PMSERVER_EMBED_QUERY_TIMEOUT', '1.5'))
#: Qwen3-Embedding reads a question with an instruction before it; passages go in as they are.
PMSERVER_EMBED_QUERY_INSTRUCTION = os.environ.get(
    'PMSERVER_EMBED_QUERY_INSTRUCTION',
    'Given a question about palaeontology, stratigraphy or geology, retrieve passages of '
    'scientific papers that answer it')
#: What search does when not told: text (bm25 only), semantic (vectors only) or hybrid (both, RRF).
PMSERVER_SEARCH_MODE = os.environ.get('PMSERVER_SEARCH_MODE', 'text').strip().lower()
#: Papers parsed for references at once — Qwen is shared with Info and the desktop (refs_workers 4).
PMSERVER_REFS_MAX_JOBS = int(os.environ.get('PMSERVER_REFS_MAX_JOBS', '3'))

#: The worker heartbeat older than this makes /healthz report `degraded`.
WORKER_STALE_SECONDS = int(os.environ.get('PMSERVER_WORKER_STALE_SECONDS', '120'))

# ── Database ─────────────────────────────────────────────────────────────────

#: Lives in a directory mount (/app/hostdb) so the WAL files sit beside it.
DATABASE_PATH = Path(os.environ.get('DATABASE_PATH') or BASE_DIR / '.dev' / 'pmserver.sqlite3')
if DEBUG:
    # Only in development: in production a missing directory means a missing
    # mount, and creating it would hand the app an empty database.
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)

# Backups (.guides/web/data-safety.md): verified copies beside the DB, in its mount.
#   backup/hourly/  backup/pre_deploy/  backup/manual/   backup/backup_status.json
# The host's daily NAS job reads hourly/ and writes backup/offsite_status.json.
PMSERVER_BACKUP_DIR = Path(os.environ.get('PMSERVER_BACKUP_DIR') or DATABASE_PATH.parent / 'backup')
# On the production host: /healthz turns degraded when backups go stale or fail.
# Off elsewhere (tests, the build smoke, development), where nobody runs them.
PMSERVER_EXPECT_BACKUPS = os.environ.get('PMSERVER_EXPECT_BACKUPS', '') == '1'

DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.sqlite3',
        'NAME': DATABASE_PATH,
        'OPTIONS': {
            # The web and the worker containers write the same file.
            'timeout': 20,                    # busy timeout, seconds
            'transaction_mode': 'IMMEDIATE',  # take the write lock up front, not on upgrade
            'init_command': 'PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;',
        },
    },
}
#: PostgreSQL instead, when its host is named (devlog 20261216_P01). Version 17 or later, made with
#: LOCALE_PROVIDER builtin and the C.UTF-8 locale, so text sorts as it does on SQLite.
if os.environ.get('PMSERVER_PG_HOST'):
    _pg_password = os.environ.get('PMSERVER_PG_PASSWORD', '')
    if os.environ.get('PMSERVER_PG_PASSWORD_FILE'):
        _pg_password = Path(os.environ['PMSERVER_PG_PASSWORD_FILE']).read_text(encoding='utf-8').strip()
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'HOST': os.environ['PMSERVER_PG_HOST'],
            'PORT': os.environ.get('PMSERVER_PG_PORT', '5432'),
            'NAME': os.environ.get('PMSERVER_PG_NAME', 'pmserver'),
            'USER': os.environ.get('PMSERVER_PG_USER', 'pmserver'),
            'PASSWORD': _pg_password,
            'CONN_MAX_AGE': 60,
            'CONN_HEALTH_CHECKS': True,
        },
    }
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

# ── Django ───────────────────────────────────────────────────────────────────

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    'pipeline',
    'library',
    'assistant',
    'wiki',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.locale.LocaleMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'pmserver.admin_gate.AdminGateMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'pmserver.urls'
WSGI_APPLICATION = 'pmserver.wsgi.application'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        # pmserver is not an installed app; its own templates (the front page) live here.
        'DIRS': [BASE_DIR / 'pmserver' / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'pmserver.context.site',
            ],
        },
    },
]

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

# ── Sign-in and API ──────────────────────────────────────────────────────────

LOGIN_URL = 'sign-in'

REST_FRAMEWORK = {
    # X-PM-User for clients, the session for the web (library.auth).
    'DEFAULT_AUTHENTICATION_CLASSES': [
        'library.auth.UserIdAuthentication',
        'rest_framework.authentication.SessionAuthentication',
    ],
    'DEFAULT_PERMISSION_CLASSES': ['rest_framework.permissions.IsAuthenticated'],
    'DEFAULT_RENDERER_CLASSES': ['rest_framework.renderers.JSONRenderer'],
}

# Multipart uploads spill to disk beside the blobs, so storing them stays on one filesystem.
FILE_UPLOAD_TEMP_DIR = str(PMSERVER_DATA_DIR / 'tmp')

# Shared by the gunicorn workers (search keeps a ranked list while the reader scrolls).
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.filebased.FileBasedCache',
                      'LOCATION': str(PMSERVER_DATA_DIR / 'cache'), 'OPTIONS': {'MAX_ENTRIES': 2000}}}

# Korean and English (English is the source language; locale/ko holds the Korean).
# The reader's choice (the header's switch) is a cookie, else the browser's language,
# else Korean — the lab's own.
LANGUAGE_CODE = 'ko'
LANGUAGES = [('ko', '한국어'), ('en', 'English')]
LOCALE_PATHS = [BASE_DIR / 'locale']
# Our own name and path: the sibling apps on this host share the cookie jar.
LANGUAGE_COOKIE_NAME = 'pm_language'
LANGUAGE_COOKIE_PATH = SESSION_COOKIE_PATH
LANGUAGE_COOKIE_AGE = 365 * 24 * 3600
TIME_ZONE = 'Asia/Seoul'
USE_I18N = True
USE_TZ = True

# Collected into the image at build time and served by WhiteNoise, so the
# production host's proxy only has to pass requests through.
# Absolute, with the sub-path: a relative 'static/' only gains FORCE_SCRIPT_NAME
# if the script prefix is set when it is first read, and gunicorn's WSGI setup
# doesn't set it, so WhiteNoise read '/static/' and every page linked there.
# WhiteNoise itself takes FORCE_SCRIPT_NAME back off to match the stripped path.
STATIC_URL = (FORCE_SCRIPT_NAME or '') + '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'whitenoise.storage.CompressedManifestStaticFilesStorage'},
}

# The web chat (assistant app, stage 2). The assistant container runs the turns with a
# model CLI; the CLI reaches the tools at ASSISTANT_MCP_URL (inside compose: the web
# service directly, past nginx).
ASSISTANT_MCP_URL = os.environ.get('PMSERVER_ASSISTANT_MCP_URL', 'http://web:8000/mcp')
ASSISTANT_BACKENDS = _env_list('PMSERVER_ASSISTANT_BACKENDS') or ['claude', 'codex']
ASSISTANT_CLAUDE_MODEL = os.environ.get('PMSERVER_ASSISTANT_CLAUDE_MODEL', 'opus')
ASSISTANT_CODEX_MODEL = os.environ.get('PMSERVER_ASSISTANT_CODEX_MODEL', '')   # '' = Codex's own default
ASSISTANT_CONCURRENCY = int(os.environ.get('PMSERVER_ASSISTANT_CONCURRENCY', '2'))
ASSISTANT_TIMEOUT = float(os.environ.get('PMSERVER_ASSISTANT_TIMEOUT', '900'))
# Tool calls one question may make. Claude used 5–40 over the stage 1 questions; Codex
# once used 587 where Claude used 14.
ASSISTANT_TOOL_BUDGET = int(os.environ.get('PMSERVER_ASSISTANT_TOOL_BUDGET', '120'))
#: A wiki chat turn (devlog 20261210_P02) reads and changes many pages: a bigger budget and more time.
ASSISTANT_WIKI_TOOL_BUDGET = int(os.environ.get('PMSERVER_ASSISTANT_WIKI_TOOL_BUDGET', '300'))
ASSISTANT_WIKI_TIMEOUT = float(os.environ.get('PMSERVER_ASSISTANT_WIKI_TIMEOUT', '1800'))
#: SCODA's MCP server (trilobase's systematics), e.g. http://172.16.116.98:8080/mcp — '' = off.
#: The web serves the `scoda_genus` tool from it; the assistant hands it to the model CLI too.
SCODA_URL = os.environ.get('PMSERVER_SCODA_URL', '')

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'formatters': {
        'plain': {'format': '%(asctime)s %(levelname)s %(name)s %(message)s'},
    },
    'handlers': {
        'console': {'class': 'logging.StreamHandler', 'formatter': 'plain'},
    },
    'root': {'handlers': ['console'], 'level': os.environ.get('PMSERVER_LOG_LEVEL', 'INFO')},
}
