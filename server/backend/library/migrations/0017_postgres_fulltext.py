"""Full-text search on PostgreSQL 17 or later (library/fulltext/postgres.py); SQLite has its
FTS5 tables from 0003 and 0007. Generated columns, so there are no triggers to lose and
nothing to keep in step. The names in the functions are qualified: pg_restore fills the
tables with an empty search_path."""
from django.db import migrations

from library.migration_sql import PostgresOnly

WORDS = r"""
CREATE FUNCTION public.pm_words(t text) RETURNS text LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
  SELECT btrim(regexp_replace(regexp_replace(
    (CASE WHEN t ~ '^[\x01-\x7f]*$' THEN lower(t)
          ELSE lower(normalize(regexp_replace(normalize(t, NFD),
               '[̀-ͯ᪰-᫿᷀-᷿⃐-⃿︠-︯]', '', 'g'), NFC)) END)
      COLLATE pg_catalog.pg_c_utf8,
    '([ᄀ-ᇿ぀-ヿ㄰-㆏ㇰ-ㇿ㐀-䶿一-鿿가-힣豈-﫿\U00020000-\U0003134f])',
    ' \1 ', 'g'),
    '[^[:alnum:]²³¹¼-¾⁰-⁹₀-₉]+', ' ', 'g'))
$$"""
# A tsvector holds at most 1 MB: a page that would need more is indexed by its beginning.
VECTOR = """
CREATE FUNCTION public.pm_fts(t text) RETURNS tsvector LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
BEGIN
  RETURN pg_catalog.to_tsvector('pg_catalog.simple'::regconfig, public.pm_words(t));
EXCEPTION WHEN program_limit_exceeded THEN
  RETURN pg_catalog.to_tsvector('pg_catalog.simple'::regconfig, left(public.pm_words(t), 200000));
END $$"""
COUNT = """
CREATE FUNCTION public.pm_count(t text) RETURNS integer LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE AS $$
  SELECT cardinality(string_to_array(public.pm_words(t), ' '))
$$"""
TEXTS = {
    'library_passage': 'text',
    'library_document': "title || ' ' || authors",
    'library_figure': "name || ' ' || caption",
    'library_figureentry': "label || ' ' || specimen_number || ' ' || description",
}


def _forward():
    yield from (WORDS, VECTOR, COUNT)
    for table, text in TEXTS.items():
        yield (f'ALTER TABLE {table} ADD COLUMN fts tsvector GENERATED ALWAYS AS (public.pm_fts({text})) STORED, '
               f'ADD COLUMN fts_words integer GENERATED ALWAYS AS (public.pm_count({text})) STORED')
        yield f'CREATE INDEX {table}_fts ON {table} USING gin (fts)'


def _backward():
    for table in TEXTS:
        yield f'ALTER TABLE {table} DROP COLUMN fts, DROP COLUMN fts_words'
    yield 'DROP FUNCTION public.pm_count(text), public.pm_fts(text), public.pm_words(text)'


class Migration(migrations.Migration):

    dependencies = [('library', '0016_passage_id_doc_page_idx')]

    operations = [PostgresOnly(list(_forward()), list(_backward()))]
