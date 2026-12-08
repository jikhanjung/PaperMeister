"""WSGI entry point (gunicorn pmserver.wsgi:application)."""
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'pmserver.settings')

application = get_wsgi_application()
