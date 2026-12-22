"""Searchable snapshot. Driver checks remain authoritative at execution time."""
import hashlib
from .assets import restore

DDL = """
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS device_index(
 fingerprint TEXT PRIMARY KEY, manufacturer TEXT, reference TEXT, family TEXT,
 algorithm TEXT, profile INTEGER, origin TEXT, capacity_bytes INTEGER,
 placement TEXT, read_basis TEXT);
CREATE TABLE IF NOT EXISTS operations(
 fingerprint TEXT, operation TEXT, PRIMARY KEY(fingerprint,operation));
CREATE TABLE IF NOT EXISTS voltages(
 fingerprint TEXT, read_mv INTEGER, PRIMARY KEY(fingerprint,read_mv));
CREATE TABLE IF NOT EXISTS logic_vectors(
 library TEXT, record_offset INTEGER, identifier TEXT, vector INTEGER,
 data BLOB, PRIMARY KEY(library,record_offset,vector));
CREATE VIEW IF NOT EXISTS placements AS
 SELECT manufacturer,reference,algorithm,profile,placement FROM device_index WHERE placement IS NOT NULL;
CREATE VIEW IF NOT EXISTS timings AS
 SELECT source,algorithm,profile,field.key AS parameter,field.value AS value
 FROM profiles,json_each(parameters) field
 WHERE field.key LIKE '%delay%' OR field.key LIKE '%time%';
"""


def rebuild(db, devices):
    from .logic_test import library_records, LIBRARY_HASHES
    from .programmer import Programmer

    root = restore(db)
    engine = Programmer.from_resources(root, devices)
    for table in ('device_index', 'operations', 'voltages', 'logic_vectors'):
        db.execute(f'DELETE FROM {table}')
    for device in devices:
        p = engine.profile(device)
        key = device.fingerprint
        db.execute('INSERT INTO device_index VALUES (?,?,?,?,?,?,?,?,?,?)', (
            key, device.manufacturer, device.reference, device.family, device.algorithm,
            device.profile, 'linux' if device.line is None else 'topwin',
            p.capacity if p else None, p.placement if p else None, p.read_basis if p else None))
        if p:
            db.executemany('INSERT INTO operations VALUES (?,?)', ((key, op) for op in p.operations))
            db.executemany('INSERT INTO voltages VALUES (?,?)',
                           ((key, mv) for mv in p.read_voltages_mv or (p.read_vcc_mv,)))
    for library, digest in LIBRARY_HASHES.items():
        path = root / library
        if not path.is_file():
            continue
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            continue
        for offset, record, count in library_records(data):
            db.executemany('INSERT INTO logic_vectors VALUES (?,?,?,?,?)', (
                (library, offset, record.decode('ascii', 'replace'), i + 1,
                 data[offset+7+i*9:offset+16+i*9]) for i in range(count)))
    db.execute("INSERT OR REPLACE INTO schema_version VALUES ('device_index',1)")
