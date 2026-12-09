"""What every page's template may use."""
from .version import __version__


def site(request) -> dict:
    return {'pm_version': __version__}
