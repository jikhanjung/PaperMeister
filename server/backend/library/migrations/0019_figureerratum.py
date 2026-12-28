"""Errors printed in the paper about a figure, kept beside the printed caption (devlog 20261228_181)."""
import django.db.models.deletion
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('library', '0018_passagechunk')]

    operations = [
        migrations.CreateModel(
            name='FigureErratum',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('kind', models.CharField(choices=[('swapped_caption', 'caption printed under another figure'),
                                                   ('caption_error', 'printed caption is wrong')], max_length=24)),
                ('status', models.CharField(choices=[('confirmed', 'checked against the PDF'),
                                                     ('suspected', 'found by reading the figure')],
                                            default='suspected', max_length=12)),
                ('summary', models.TextField()),
                ('corrected_caption', models.TextField(blank=True, default='')),
                ('corrected_entries_json', models.TextField(default='[]')),
                ('evidence', models.TextField(blank=True, default='')),
                ('recorded_by', models.CharField(blank=True, default='', max_length=64)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('counterpart', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.SET_NULL,
                                                  related_name='+', to='library.figure')),
                ('figure', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='errata',
                                             to='library.figure')),
            ],
        ),
    ]
