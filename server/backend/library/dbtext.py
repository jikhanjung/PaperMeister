"""No NUL character reaches the database.

PDF text layers, OCR and language models now and then give one (12-16: 1,098 passages, 392
references). SQLite keeps it, PostgreSQL refuses the row. One gate on every statement's
parameters, rather than a rule each place that saves text would have to remember. The OCR
JSON files are originals and keep theirs.
"""
from django.db.backends.signals import connection_created


def clean(value):
    """`value` without NULs: itself when it has none."""
    if isinstance(value, str):
        return value.replace('\x00', '') if '\x00' in value else value
    if isinstance(value, dict):
        out = {clean(k): clean(v) for k, v in value.items()}
        return out if out != value else value
    if isinstance(value, (list, tuple)):
        out = [clean(v) for v in value]
        return type(value)(out) if any(a is not b for a, b in zip(out, value, strict=True)) else value
    obj = getattr(value, 'obj', None)        # psycopg's Json/Jsonb
    if isinstance(obj, (str, dict, list)) and (cleaned := clean(obj)) is not obj:
        return type(value)(cleaned, getattr(value, 'dumps', None))
    return value


def _gate(execute, sql, params, many, context):
    if params is not None:
        params = [clean(p) for p in params] if many else clean(params)
    return execute(sql, params, many, context)


def _install(sender, connection, **kwargs):
    if _gate not in connection.execute_wrappers:
        connection.execute_wrappers.append(_gate)


def install() -> None:
    connection_created.connect(_install, dispatch_uid='library.dbtext')
