"""Folders already synced get what library.snapshot.with_folder_root gives every new
snapshot (12-10): the folder itself as the top collection — its loose PDFs in it, its
top sub-folders under it. The next sync then changes nothing."""
from django.db import migrations

FOLDER_ROOT = '/'


def forwards(apps, schema_editor):
    db = schema_editor.connection.alias        # not always the default one (library/sqliteimport.py)
    Source = apps.get_model('library', 'Source')
    Collection = apps.get_model('library', 'Collection')
    Item = apps.get_model('library', 'Item')
    ItemCollection = apps.get_model('library', 'ItemCollection')
    for source in Source.objects.using(db).filter(kind='directory'):
        root, _ = Collection.objects.using(db).get_or_create(source=source, key=FOLDER_ROOT,
                                                   defaults={'name': source.name or 'Folder'})
        Collection.objects.using(db).filter(source=source, parent__isnull=True).exclude(pk=root.pk).update(parent=root)
        loose = Item.objects.using(db).filter(source=source).exclude(
            pk__in=ItemCollection.objects.using(db).filter(item__source=source).values('item'))
        ItemCollection.objects.using(db).bulk_create([ItemCollection(item=it, collection=root) for it in loose])


def backwards(apps, schema_editor):
    db = schema_editor.connection.alias        # not always the default one (library/sqliteimport.py)
    Collection = apps.get_model('library', 'Collection')
    for root in Collection.objects.using(db).filter(key=FOLDER_ROOT, source__kind='directory'):
        Collection.objects.using(db).filter(parent=root).update(parent=None)
        root.delete()                     # its memberships go with it


class Migration(migrations.Migration):
    dependencies = [('library', '0008_collection_private')]
    operations = [migrations.RunPython(forwards, backwards)]
