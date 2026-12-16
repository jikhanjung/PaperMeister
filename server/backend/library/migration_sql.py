"""SQL in a migration for one kind of database; nothing on the other."""
from django.db.migrations.operations import RunSQL


class _OnlyFor(RunSQL):
    vendor = ''

    def database_forwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == self.vendor:
            super().database_forwards(app_label, schema_editor, from_state, to_state)

    def database_backwards(self, app_label, schema_editor, from_state, to_state):
        if schema_editor.connection.vendor == self.vendor:
            super().database_backwards(app_label, schema_editor, from_state, to_state)


class SQLiteOnly(_OnlyFor):
    vendor = 'sqlite'


class PostgresOnly(_OnlyFor):
    vendor = 'postgresql'
