"""Test settings: a throwaway secret, DB path and data directory; plain static storage."""
import os
import tempfile

os.environ.setdefault('DJANGO_SECRET_KEY', 'pmserver-tests-only')
os.environ.setdefault('PMSERVER_DATA_DIR', tempfile.mkdtemp(prefix='pmserver-test-'))
# Tests use an in-memory DB; this only gives commands like makemigrations a file they can open.
os.environ.setdefault('DATABASE_PATH', os.path.join(tempfile.mkdtemp(prefix='pmserver-db-'), 'test.sqlite3'))

from .settings import *  # noqa: E402, F403

# The manifest storage needs collectstatic to have run; tests don't. An empty
# STATIC_ROOT keeps WhiteNoise from warning that the directory is missing.
STATIC_ROOT = tempfile.mkdtemp(prefix='pmserver-static-')
STORAGES = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}
