from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ('pipeline', '0007_alter_stagerun_stage'),
    ]

    operations = [
        migrations.AlterField(
            model_name='stagerun',
            name='stage',
            field=models.CharField(choices=[('ocr', 'OCR'), ('review', 'OCR review'), ('info', 'Info'), ('refs', 'References'), ('figs', 'Figures'), ('recon', '3-D models'), ('embed', 'Embeddings')], max_length=16),
        ),
    ]
