from django.apps import AppConfig


class LibraryConfig(AppConfig):
    name = 'library'
    verbose_name = 'Library'

    def ready(self):
        from . import dbtext
        dbtext.install()
        # Django writes multipart uploads here before a view sees them; it must exist.
        from pathlib import Path

        from django.conf import settings
        Path(settings.FILE_UPLOAD_TEMP_DIR).mkdir(parents=True, exist_ok=True)
