"""Models the server made before 0.25.2 have no specimen or description: i2m's
`recon/make` reply names none. Fill them from the entry the panel shows."""
import json

from django.db import migrations


def fill(apps, schema_editor):
    db = schema_editor.connection.alias        # not always the default one (library/sqliteimport.py)
    ReconModel = apps.get_model('library', 'ReconModel')
    FigurePanel = apps.get_model('library', 'FigurePanel')
    FigureEntry = apps.get_model('library', 'FigureEntry')
    for m in ReconModel.objects.using(db).filter(origin='generated', description='').exclude(figure=None):
        panel = (FigurePanel.objects.using(db).filter(figure_id=m.figure_id, label=m.label, bbox_figure_1000=m.panel_bbox)
                 .first())
        orders = json.loads(panel.entry_orders_json or '[]') if panel else []
        if len(orders) != 1:
            continue
        entry = FigureEntry.objects.using(db).filter(figure_id=m.figure_id, order=orders[0]).first()
        if entry:
            m.specimen, m.description = entry.specimen_number, entry.description
            m.save(update_fields=['specimen', 'description'])


class Migration(migrations.Migration):
    dependencies = [('library', '0012_recon')]
    operations = [migrations.RunPython(fill, migrations.RunPython.noop)]
