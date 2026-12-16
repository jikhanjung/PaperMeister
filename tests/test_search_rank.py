"""papermeister.search_rank: a query FTS5 refuses, made readable."""
import sqlite3

import pytest

from papermeister.search_rank import fts_attempts, repair_query


@pytest.fixture(scope='module')
def fts():
    db = sqlite3.connect(':memory:')
    db.execute("CREATE VIRTUAL TABLE f USING fts5(text, tokenize='unicode61')")
    return db


@pytest.mark.parametrize('query, repaired', [
    ("Cladochonus M'Coy 1847", 'Cladochonus "M\'Coy" 1847'),
    ('Sundberg Cuen-Romero', 'Sundberg "Cuen-Romero"'),
    ('Vermont St. Albans', 'Vermont "St." Albans'),
    ('Kobayashi, 1935 "Family X"', '"Kobayashi," 1935 "Family X"'),
    ('Lichidae (peculiar OR unusual)', 'Lichidae AND ( peculiar OR unusual )'),
    ('(a1 OR b1) (c1 OR d1) e1', '( a1 OR b1 ) AND ( c1 OR d1 ) AND e1'),
    ('Табл. 46', '"Табл." 46'),
    ('Cuen-Rom* Redlich*', '"Cuen-Rom"* Redlich*'),
    ('"Eau Claire', '"Eau Claire"'),
    ('Redlichia AND NOT China', 'Redlichia NOT China'),
    ('OR Redlichia OR', 'Redlichia'),
    ('Redlichia () - & (China', 'Redlichia China'),
    ('Redlichia OR ()', 'Redlichia'),
    ('NOT China', ''),                  # not "China"
    ('', ''), ('- . ()', ''),
])
def test_repair(fts, query, repaired):
    assert repair_query(query) == repaired
    if repaired:
        fts.execute('SELECT rowid FROM f WHERE f MATCH ?', [repaired]).fetchall()


def test_the_query_itself_comes_first_and_the_phrase_last():
    assert fts_attempts('Redlichia') == ['Redlichia', '"Redlichia"']
    assert fts_attempts("M'Coy 1847") == ["M'Coy 1847", '"M\'Coy" 1847', '"M\'Coy 1847"']
    assert fts_attempts('NOT China') == ['NOT China', '"NOT China"']
