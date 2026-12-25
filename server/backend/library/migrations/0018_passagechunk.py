"""Chunks to embed (devlog 20261225_P01). The vector column: a float16 BLOB here on SQLite;
on PostgreSQL a halfvec made by `manage.py embed_schema` once pgvector is installed, so this
migration runs on the server's database before the image has the extension."""
import django.db.models.deletion
from django.db import migrations, models

from library.migration_sql import SQLiteOnly


class Migration(migrations.Migration):

    dependencies = [('library', '0017_postgres_fulltext')]

    operations = [
        migrations.CreateModel(
            name='PassageChunk',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('page', models.IntegerField()),
                ('ord', models.IntegerField()),
                ('start', models.IntegerField()),
                ('end', models.IntegerField()),
                ('text_hash', models.CharField(max_length=40)),
                ('model', models.CharField(max_length=128)),
                ('document', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,
                                               related_name='chunks', to='library.document')),
            ],
            options={'indexes': [models.Index(fields=['document', 'page'], name='library_pas_documen_9d0df8_idx')]},
        ),
        SQLiteOnly('ALTER TABLE library_passagechunk ADD COLUMN embedding BLOB',
                   'ALTER TABLE library_passagechunk DROP COLUMN embedding'),
    ]
