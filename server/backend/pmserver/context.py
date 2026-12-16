"""What every page's template may use."""
from django.conf import settings

from .version import __version__


def site(request) -> dict:
    return {'pm_version': __version__, 'site_note': settings.PMSERVER_SITE_NOTE}
