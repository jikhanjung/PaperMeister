from django.db import migrations

from library.migration_sql import SQLiteOnly

# Full-text search over figures for the assistant (devlog 20261209_P01): a taxon or a
# specimen number is in a figure's caption or in one of its entries far more reliably
# than near it in the body text. Same shape as 0003: external content (no copy of the
# text), triggers keep it in step, nothing writes the FTS tables directly.
#   figure_fts — name ("Fig. 3", "Plate 12") and caption
#   figure_entry_fts — label, specimen number, description of each entry
FTS = [
    "CREATE VIRTUAL TABLE figure_fts USING fts5("
    "name, caption, content='library_figure', content_rowid='id', tokenize='unicode61')",
    "CREATE TRIGGER figure_fts_ai AFTER INSERT ON library_figure BEGIN "
    "INSERT INTO figure_fts(rowid, name, caption) VALUES (new.id, new.name, new.caption); END",
    "CREATE TRIGGER figure_fts_ad AFTER DELETE ON library_figure BEGIN "
    "INSERT INTO figure_fts(figure_fts, rowid, name, caption) VALUES ('delete', old.id, old.name, old.caption); END",
    "CREATE TRIGGER figure_fts_au AFTER UPDATE OF name, caption ON library_figure BEGIN "
    "INSERT INTO figure_fts(figure_fts, rowid, name, caption) VALUES ('delete', old.id, old.name, old.caption); "
    "INSERT INTO figure_fts(rowid, name, caption) VALUES (new.id, new.name, new.caption); END",
    "INSERT INTO figure_fts(figure_fts) VALUES ('rebuild')",

    "CREATE VIRTUAL TABLE figure_entry_fts USING fts5("
    "label, specimen_number, description, content='library_figureentry', content_rowid='id', "
    "tokenize='unicode61')",
    "CREATE TRIGGER figure_entry_fts_ai AFTER INSERT ON library_figureentry BEGIN "
    "INSERT INTO figure_entry_fts(rowid, label, specimen_number, description) "
    "VALUES (new.id, new.label, new.specimen_number, new.description); END",
    "CREATE TRIGGER figure_entry_fts_ad AFTER DELETE ON library_figureentry BEGIN "
    "INSERT INTO figure_entry_fts(figure_entry_fts, rowid, label, specimen_number, description) "
    "VALUES ('delete', old.id, old.label, old.specimen_number, old.description); END",
    "CREATE TRIGGER figure_entry_fts_au AFTER UPDATE OF label, specimen_number, description "
    "ON library_figureentry BEGIN "
    "INSERT INTO figure_entry_fts(figure_entry_fts, rowid, label, specimen_number, description) "
    "VALUES ('delete', old.id, old.label, old.specimen_number, old.description); "
    "INSERT INTO figure_entry_fts(rowid, label, specimen_number, description) "
    "VALUES (new.id, new.label, new.specimen_number, new.description); END",
    "INSERT INTO figure_entry_fts(figure_entry_fts) VALUES ('rebuild')",
]
UNDO = [
    'DROP TRIGGER IF EXISTS figure_fts_ai', 'DROP TRIGGER IF EXISTS figure_fts_ad',
    'DROP TRIGGER IF EXISTS figure_fts_au', 'DROP TABLE IF EXISTS figure_fts',
    'DROP TRIGGER IF EXISTS figure_entry_fts_ai', 'DROP TRIGGER IF EXISTS figure_entry_fts_ad',
    'DROP TRIGGER IF EXISTS figure_entry_fts_au', 'DROP TABLE IF EXISTS figure_entry_fts',
]


class Migration(migrations.Migration):

    dependencies = [
        ('library', '0006_figures'),
    ]

    operations = [
        SQLiteOnly(FTS, UNDO),
    ]
