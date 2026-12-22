"""Versioned SQL seed for installation, catalog tables for normal use."""
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS profile_sources(
 source TEXT PRIMARY KEY, metadata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS profile_families(
 source TEXT, algorithm TEXT, metadata TEXT NOT NULL,
 PRIMARY KEY(source, algorithm));
CREATE TABLE IF NOT EXISTS profiles(
 source TEXT, algorithm TEXT, profile INTEGER, parameters TEXT NOT NULL,
 PRIMARY KEY(source, algorithm, profile));
CREATE TABLE IF NOT EXISTS profile_dispatch(
 algorithm TEXT PRIMARY KEY, paths TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS schema_version(
 component TEXT PRIMARY KEY, version INTEGER NOT NULL);
"""
TABLES = ('profile_sources','profile_families','profiles','profile_dispatch')
VERSION = 1
_selected = None


def digest(db):
    h = hashlib.sha256()
    for table in TABLES:
        for row in db.execute(f"SELECT * FROM {table} ORDER BY rowid"):
            h.update(json.dumps(tuple(row), separators=(',', ':')).encode())
    return h.hexdigest()


def ensure_profiles(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='schema_version'").fetchone():
        row = db.execute("SELECT version FROM schema_version WHERE component='profiles'").fetchone()
        if row and row[0] == VERSION:
            return
        if row and row[0] > VERSION:
            raise ValueError("Base de profils plus récente que le logiciel.")
    with db:
        db.execute('BEGIN IMMEDIATE')
        for statement in SCHEMA.split(';'):
            if statement.strip():
                db.execute(statement)
        for table in TABLES:
            db.execute(f'DELETE FROM {table}')
        seed = Path(__file__).with_name('starter.db')
        if seed.exists():
            with closing(sqlite3.connect(seed.resolve().as_uri() + '?mode=ro', uri=True)) as src:
                for table in TABLES:
                    rows = src.execute(f'SELECT * FROM {table} ORDER BY rowid')
                    marks = ','.join('?' for _ in rows.description)
                    db.executemany(f'INSERT INTO {table} VALUES ({marks})', rows)
        else:  # Building the distribution database from the developer reports.
            for line in Path(__file__).with_name('profiles.sql').read_text(encoding='utf8').splitlines():
                db.execute(line)
        check(db)
        db.execute("INSERT OR REPLACE INTO schema_version VALUES ('profiles', ?)", (VERSION,))


def check(db):
    if digest(db) != EXPECTED:
        raise ValueError("Profils matériels altérés. Vérifier la base avant toute opération USB.")


def select_database(path):
    global _selected
    if path.is_file():
        with closing(sqlite3.connect(path)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE name='sources'").fetchone():
                ensure_profiles(db)
                _selected = load(db)


def load(db):
    check(db)
    docs = {key: json.loads(value) for key, value in db.execute("SELECT * FROM profile_sources")}
    for source, algorithm, metadata in db.execute("SELECT * FROM profile_families"):
        docs[source].setdefault('tables', {})[algorithm] = dict(json.loads(metadata), profiles={})
    for source, algorithm, number, parameters in db.execute("SELECT * FROM profiles"):
        group = docs[source] if source == 'p27' else docs[source]['tables'][algorithm]
        group.setdefault('profiles', {})[str(number)] = json.loads(parameters)
    docs['topwin']['dispatch'] = {key: json.loads(value) for key, value in db.execute(
        'SELECT * FROM profile_dispatch')}
    return docs


def documents():
    global _selected
    if _selected is None:
        seed = Path(__file__).with_name('starter.db')
        with closing(sqlite3.connect(seed.resolve().as_uri() + '?mode=ro' if seed.is_file() else ':memory:', uri=True)) as db:
            if not seed.is_file():
                ensure_profiles(db)
            _selected = load(db)
    return _selected
EXPECTED = '18f4a0576047c377533031cb3d68906769252355cd855739c890e4a134adc587'
