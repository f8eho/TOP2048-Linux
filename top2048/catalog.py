"""Import reproductible des catalogues TopWin et consultation locale."""

from .assets import LISTS, replace_assets, restore

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from .profile_store import ensure_profiles
from . import catalog_index
from contextlib import closing, nullcontext
from dataclasses import dataclass
from pathlib import Path

FAMILIES = {
    "EP": "EPROM", "EPR": "EPROM", "EEP": "EEPROM / Flash", "SER": "Série",
    "MPU": "Microcontrôleur", "PLD": "Logique programmable", "RAM": "RAM",
    "TES": "Test logique",
}
OPERATIONS = ("read", "blank-check", "write", "verify", "erase")
ENTRY = re.compile(
    r"(?P<family>\S+)\s+(?P<manufacturer>\S+)\s+(?P<reference>[^,]+),"
    r"\s*(?P<algorithm>[^,\s]+)\s+(?P<profile>\d+)(?P<tail>.*)"
)
PARAMETER = re.compile(r"([a-zA-Z][\w]*)\s*=\s*(.+)")
DATABASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    role TEXT PRIMARY KEY, path TEXT NOT NULL, sha256 TEXT NOT NULL,
    parser_version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS source_lines (
    role TEXT NOT NULL REFERENCES sources(role) ON DELETE CASCADE,
    line INTEGER NOT NULL, raw TEXT NOT NULL,
    kind TEXT NOT NULL, section TEXT NOT NULL, fingerprint TEXT,
    family TEXT, manufacturer TEXT, reference TEXT, algorithm TEXT,
    profile INTEGER, parameters TEXT, unknown TEXT,
    PRIMARY KEY (role, line)
);
CREATE INDEX IF NOT EXISTS source_fingerprint ON source_lines(role, fingerprint);
CREATE TABLE IF NOT EXISTS validations (
    fingerprint TEXT NOT NULL, marked_part TEXT NOT NULL,
    operation TEXT NOT NULL, evidence TEXT NOT NULL,
    PRIMARY KEY (fingerprint, marked_part, operation)
);
"""
CATALOG_VIEWS = """
CREATE VIEW IF NOT EXISTS devices AS
 SELECT * FROM source_lines WHERE role='active' AND line IN
 (SELECT MIN(line) FROM source_lines WHERE role='active' AND kind='entry' GROUP BY fingerprint);
CREATE VIEW IF NOT EXISTS bitstreams AS
 SELECT name,sha256,length(content) AS size_bytes,content FROM topwin_assets WHERE name LIKE '%.bit';
CREATE VIEW IF NOT EXISTS manufacturers AS SELECT DISTINCT manufacturer FROM devices;
CREATE VIEW IF NOT EXISTS families AS SELECT DISTINCT family,algorithm FROM devices;
"""
PARSER_VERSION = 2


@dataclass(frozen=True)
class I2CAddition:
    capacity: int
    address_pins_to_vss: str
    address_pin_to_vcc: str = ""
    bank_shift: int = 1


I2C_1025 = I2CAddition(131072, "A0 (1), A1 (2)", address_pin_to_vcc="A2 (3)", bank_shift=3)
I2C_ADDITIONS = {
    "AT24C256C": I2CAddition(32768, "A0 (1), A1 (2), A2 (3)"),
    "AT24CM01": I2CAddition(131072, "A1 (2), A2 (3)"),
    "AT24CM02": I2CAddition(262144, "A2 (3)"),
    "24AA1025": I2C_1025,
    "24LC1025": I2C_1025,
    "24FC1025": I2C_1025,
}
CATALOG_ADDITIONS = (
    ("Microchip", "I2C24", "i2c", tuple(I2C_ADDITIONS)),
    ("Winbond", "SPI25", "spi", ("W25Q32JVSSIQ",)),
)
DIP32_FLASH_ALIASES = {
    "v29c51002t90p": ("MOSEL", "V29C51002T", "V29C51004", 4),
    "v2951002t90p": ("MOSEL", "V29C51002T", "V29C51004", 4),
    "w29c020c": ("WINBOND", "W29C020", "SST29EE", 5),
    "w29c020c90b": ("WINBOND", "W29C020", "SST29EE", 5),
}
ALIASES = {
    "mbm276430": ("FUJITSU", "MBM2764-21V", "P27", 8),
    "m2751225f1": ("ST", "27512", "P27", 14),
    "m2751225fi": ("ST", "27512", "P27", 14),
    "25q32jvsiq": ("WINBOND", "W25Q32JVSSIQ", "SPI25", 0),
    **DIP32_FLASH_ALIASES,
}
CHECKOUT = Path(__file__).resolve().parents[1]


def default_database():
    if "XDG_DATA_HOME" not in os.environ and (CHECKOUT / "topwinen/device2048.lst").is_file():
        return CHECKOUT / "data/catalog.sqlite3"
    directory = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return directory / "top2048" / "catalog.sqlite3"


def compact(text):
    return "".join(char for char in text.casefold() if char.isalnum())


@dataclass(frozen=True)
class Device:
    fingerprint: str
    line: int | None
    family: str
    manufacturer: str
    reference: str
    algorithm: str
    profile: int
    parameters: tuple
    unknown: tuple
    section: str
    raw: str

    @property
    def label(self):
        return f"{self.manufacturer} {self.reference}"

    @property
    def category(self):
        return FAMILIES[self.family]

    def matches(self, query):
        if not query:
            return True
        alias = ALIASES.get(compact(query))
        if alias == (self.manufacturer, self.reference, self.algorithm, self.profile):
            return True
        searchable = f"{self.label} {self.category} {self.algorithm}".casefold()
        return all(word in searchable for word in query.casefold().split())


def source_rows(data):
    section = ""
    for line, raw in enumerate(data.decode("gb18030", errors="surrogateescape").splitlines(), 1):
        # SQLite TEXT accepts Unicode. Escape undecodable bytes on the affected lines.
        raw = raw.encode("utf-8", errors="backslashreplace").decode("utf-8")
        value = raw.strip().rstrip("\x1a")
        fields = {}
        kind = "blank"
        if value.startswith("#"):
            kind = "section"
            if value.casefold() != "#end":
                section = value[1:].strip()
        elif value.startswith(("//", "-", ";")):
            kind = "comment"
        elif value:
            kind = "unparsed"
            # One known entry has an empty column before the algorithm.
            match = ENTRY.fullmatch(re.sub(r",\s*,", ",", value, count=1))
            if match and match["family"] in FAMILIES:
                kind = "entry"
                fields = {key: match[key].strip() for key in
                          ("family", "manufacturer", "reference", "algorithm")}
                fields["profile"] = int(match["profile"])
                parameters, unknown = [], []
                for item in (piece.strip() for piece in match["tail"].split(",")):
                    if parameter := PARAMETER.fullmatch(item):
                        parameters.append(parameter.groups())
                    elif item:
                        unknown.append(item)
                fields["parameters"] = json.dumps(parameters, ensure_ascii=False)
                fields["unknown"] = json.dumps(unknown, ensure_ascii=False)
                canonical = {**fields, "family": FAMILIES[fields["family"]]}
                fields["fingerprint"] = hashlib.sha256(
                    json.dumps(canonical, sort_keys=True, ensure_ascii=False).encode()
                ).hexdigest()
        yield line, raw, kind, section, fields


class Catalog:
    def __init__(self, path):
        self.path = Path(path)
        self._assets = None

    def connect(self):
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def import_files(self, active, backup=None):
        sources = []
        lists = {}
        for role, path in (("active", active), ("backup", backup)):
            if path is not None:
                path = Path(path).resolve()
                data = path.read_bytes()
                lists[LISTS[len(sources)]] = data
                sources.append((role, str(path), hashlib.sha256(data).hexdigest(),
                                list(source_rows(data))))
        if not any(row[2] == "entry" for row in sources[0][3]):
            raise ValueError("Le catalogue principal ne contient aucune entrée TopWin reconnue.")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as connection:
            connection.executescript(DATABASE_SCHEMA + CATALOG_VIEWS + catalog_index.DDL)
            ensure_profiles(connection)
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                replace_assets(connection, active, lists)
                if backup is None:
                    connection.execute("DELETE FROM sources WHERE role = 'backup'")
                for role, path, digest, rows in sources:
                    previous = connection.execute(
                        "SELECT sha256, parser_version FROM sources WHERE role = ?", (role,)
                    ).fetchone()
                    if previous and tuple(previous) == (digest, PARSER_VERSION):
                        connection.execute("UPDATE sources SET path = ? WHERE role = ?", (path, role))
                        continue
                    connection.execute("DELETE FROM sources WHERE role = ?", (role,))
                    connection.execute("INSERT INTO sources VALUES (?, ?, ?, ?)",
                                       (role, path, digest, PARSER_VERSION))
                    columns = ("fingerprint", "family", "manufacturer", "reference",
                               "algorithm", "profile", "parameters", "unknown")
                    connection.executemany(
                        """INSERT INTO source_lines VALUES
                           (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                        ((role, line, raw, kind, section, *(fields.get(key) for key in columns))
                         for line, raw, kind, section, fields in rows),
                    )
                catalog_index.rebuild(connection, self.entries(db=connection))
        self._assets = None
        return self.report()

    def report(self):
        with closing(self.connect()) as connection:
            result = {}
            fingerprints = {}
            for source in connection.execute("SELECT * FROM sources ORDER BY role"):
                role = source["role"]
                summary = dict(source)
                summary["counts"] = dict(connection.execute(
                    "SELECT kind, COUNT(*) FROM source_lines WHERE role = ? GROUP BY kind", (role,)
                ))
                fingerprints[role] = {row[0] for row in connection.execute(
                    "SELECT DISTINCT fingerprint FROM source_lines WHERE role = ? AND kind = 'entry'",
                    (role,),
                )}
                summary["distinct"] = len(fingerprints[role])
                summary["unparsed"] = [dict(row) for row in connection.execute(
                    "SELECT line, raw FROM source_lines WHERE role = ? AND kind = 'unparsed'", (role,)
                )]
                result[role] = summary
            if "backup" in result:
                result["comparison"] = {
                    "active_only": len(fingerprints["active"] - fingerprints["backup"]),
                    "backup_only": len(fingerprints["backup"] - fingerprints["active"]),
                }
        return result

    def entries(self, role="active", *, include_additions=True, db=None):
        with (closing(self.connect()) if db is None else nullcontext(db)) as connection:
            rows = connection.execute("""
                SELECT fingerprint, line, family, manufacturer, reference, algorithm,
                       profile, parameters, unknown, section, raw
                FROM source_lines WHERE role = ? AND line IN (
                    SELECT MIN(line) FROM source_lines
                    WHERE role = ? AND kind = 'entry' GROUP BY fingerprint
                )
                ORDER BY manufacturer COLLATE NOCASE, reference COLLATE NOCASE, line
            """, (role, role))
            devices = []
            for row in rows:
                fields = dict(row)
                fields["parameters"] = tuple(tuple(item) for item in json.loads(fields["parameters"]))
                fields["unknown"] = tuple(json.loads(fields["unknown"]))
                devices.append(Device(**fields))
        if role == "active" and include_additions:
            existing = {(device.manufacturer.casefold(), device.reference.casefold()) for device in devices}
            for manufacturer, algorithm, namespace, references in CATALOG_ADDITIONS:
                for reference in references:
                    if (manufacturer.casefold(), reference.casefold()) in existing:
                        continue
                    devices.append(Device(
                        fingerprint=hashlib.sha256(f"top2048:{namespace}:{reference}".encode()).hexdigest(),
                        line=None, family="SER", manufacturer=manufacturer.upper(), reference=reference,
                        algorithm=algorithm, profile=0, parameters=(), unknown=(),
                        section=f"Extension Linux · fiches {manufacturer}", raw="",
                    ))
            devices.sort(key=lambda device: (device.manufacturer.lower(), device.reference.lower(), device.line or 0))
        return devices

    def validation(self, device):
        with closing(self.connect()) as connection:
            return tuple(connection.execute(
                """SELECT operation, marked_part, evidence FROM validations
                   WHERE fingerprint = ? ORDER BY operation, marked_part""", (device.fingerprint,)
            ))

    def resource_directory(self):
        if self._assets is None:
            with closing(self.connect()) as db:
                if not db.execute("SELECT 1 FROM sqlite_master WHERE name='topwin_assets'").fetchone():
                    return self.active_source().parent  # pre-beta database
                self._assets = restore(db)
        return self._assets

    def setting(self, key):
        with closing(self.connect()) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='settings'").fetchone():
                return None
            row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
            return row[0] if row else None

    def save_setting(self, key, value):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))

    def active_source(self):
        with closing(self.connect()) as connection:
            row = connection.execute("SELECT path FROM sources WHERE role = 'active'").fetchone()
        return Path(row["path"])

    def record_validation(self, device, operation, marked_part, evidence):
        marked_part, evidence = marked_part.strip(), evidence.strip()
        if operation not in OPERATIONS or not marked_part or not evidence:
            raise ValueError("Indiquer une opération, le marquage complet et la preuve de l'essai.")
        with closing(self.connect()) as connection, connection:
            connection.execute("""
                INSERT INTO validations (fingerprint, marked_part, operation, evidence)
                VALUES (?, ?, ?, ?)
                ON CONFLICT (fingerprint, marked_part, operation)
                DO UPDATE SET evidence = excluded.evidence
            """, (device.fingerprint, marked_part, operation, evidence))

    def resolve(self, selector):
        if not selector.strip():
            raise ValueError("Indiquer une référence de circuit.")
        entries = self.entries()
        key = compact(selector)
        alias = ALIASES.get(key)
        matches = [
            entry for entry in entries if entry.fingerprint.startswith(selector.casefold())
            or key in (compact(entry.label), compact(entry.reference))
            or alias == (entry.manufacturer, entry.reference, entry.algorithm, entry.profile)
        ]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise ValueError(f"Référence inconnue « {selector} ». Utiliser la commande list.")
        variants = ", ".join(f"{d.label} [{d.fingerprint[:12]}]" for d in matches[:10])
        raise ValueError(f"Référence ambiguë « {selector} ». Choisir un identifiant affiché ({variants}).")

    def _upgrade_bundled_assets(self, db):
        # Only the previous bundled catalog, never a user import.
        if db.execute("SELECT COUNT(*) FROM topwin_assets").fetchone()[0] >= 605:
            return
        starter = Path(__file__).with_name("starter.db")
        with closing(sqlite3.connect(starter.resolve().as_uri() + "?mode=ro", uri=True)) as seed:
            digest = seed.execute("SELECT sha256 FROM sources WHERE role='active'").fetchone()[0]
            with db:
                db.execute("BEGIN IMMEDIATE")
                if not db.execute("SELECT 1 FROM sources WHERE role='active' AND path=? AND sha256=?",
                                  ("embedded:device2048.lst", digest)).fetchone():
                    return
                db.executemany("INSERT OR IGNORE INTO topwin_assets VALUES (?,?,?)",
                               seed.execute("SELECT name,sha256,content FROM topwin_assets"))
                if not db.execute("SELECT 1 FROM sources WHERE role='backup'").fetchone():
                    db.execute("INSERT INTO sources VALUES (?,?,?,?)",
                               seed.execute("SELECT * FROM sources WHERE role='backup'").fetchone())
                    db.executemany("INSERT INTO source_lines VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                   seed.execute("SELECT * FROM source_lines WHERE role='backup'"))
                catalog_index.rebuild(db, self.entries(db=db))
        self._assets = None

    def initialize(self):
        if self.path.is_file():
            with closing(self.connect()) as connection:
                if connection.execute(
                    "SELECT 1 FROM sqlite_master WHERE name = 'sources'"
                ).fetchone():
                    ensure_profiles(connection)
                    if not connection.execute("SELECT 1 FROM schema_version WHERE component='device_index' AND version=1").fetchone():
                        if connection.execute("SELECT 1 FROM sqlite_master WHERE name='topwin_assets'").fetchone():
                            connection.executescript(CATALOG_VIEWS + catalog_index.DDL)
                            with connection:
                                connection.execute("BEGIN IMMEDIATE")
                                catalog_index.rebuild(connection, self.entries(db=connection))
                    sources = {row["role"]: row for row in connection.execute("SELECT * FROM sources")}
                    if "active" in sources:
                        if sources["active"]["path"] == "embedded:device2048.lst":
                            self._upgrade_bundled_assets(connection)
                        if all(row["parser_version"] == PARSER_VERSION for row in sources.values()):
                            return
                        paths = {role: Path(row["path"]) for role, row in sources.items()}
                        if all(path.is_file() for path in paths.values()):
                            self.import_files(paths["active"], paths.get("backup"))
                        return
        starter = Path(__file__).with_name("starter.db")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if not self.path.exists():
            # Publish the completed copy atomically without replacing a concurrent import.
            with tempfile.NamedTemporaryFile(dir=self.path.parent) as tmp:
                tmp.write(starter.read_bytes())
                tmp.flush()
                try:
                    os.link(tmp.name, self.path)
                except FileExistsError:
                    pass
        with closing(self.connect()) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table'").fetchone():
                with closing(sqlite3.connect(starter.resolve().as_uri() + "?mode=ro", uri=True)) as src:
                    src.backup(db)
            elif not db.execute("SELECT 1 FROM sqlite_master WHERE name='sources'").fetchone() or not db.execute(
                    "SELECT 1 FROM sources WHERE role='active'").fetchone():
                raise ValueError("Base existante sans catalogue actif. Utiliser import-catalog.")
