"""An index that answers "which document and page is this passage" without its text, for search."""
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('library', '0015_ocrreviewitem')]

    operations = [
        migrations.AddIndex(
            model_name='passage',
            index=models.Index(fields=['id', 'document', 'page'], name='passage_id_doc_page_idx')),
    ]
