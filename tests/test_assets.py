from unittest.mock import patch
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from top2048.assets import import_bundle
from top2048.catalog import Catalog


class AssetTest(unittest.TestCase):
    def test_offline_restart(self):
        with tempfile.TemporaryDirectory() as work:
            db = Path(work) / "catalog.sqlite3"
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "TopWin.zip"
                with ZipFile(path, "w") as archive:
                    archive.writestr("source/device2048.lst", b"EEP XICOR X2816A,P2816 2\r\n")
                    archive.writestr("source/Blib/demo.bit", bytes(range(256)))
                    archive.writestr("source/TopWinEn.exe", b"excluded")
                    archive.writestr("source/../escape.bit", b"excluded")
                import_bundle(Catalog(db), path)
            catalog = Catalog(db)
            catalog.initialize()
            root = catalog.resource_directory()
            self.assertEqual(catalog.resolve("X2816A").profile, 2)
            self.assertEqual((root / "Blib/demo.bit").read_bytes(), bytes(range(256)))
            self.assertFalse((root / "TopWinEn.exe").is_file())
            with closing(sqlite3.connect(db)) as con, con:
                self.assertEqual(con.execute("SELECT COUNT(*) FROM topwin_assets").fetchone()[0], 2)
                con.execute("UPDATE topwin_assets SET content=X'00'")
            with self.assertRaises(ValueError):
                Catalog(db).resource_directory()

    def test_profile_tables(self):
        from top2048.profile_store import load
        with tempfile.TemporaryDirectory() as work:
            source = Path(work) / 'device2048.lst'
            source.write_bytes(b'EEP XICOR X2816A,P2816 2\r\n')
            catalog = Catalog(Path(work) / "db")
            catalog.import_files(source)
            catalog.save_setting('test', 'ok')
            catalog.import_files(source)
            self.assertEqual(catalog.setting('test'), 'ok')
            with closing(catalog.connect()) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM profiles').fetchone()[0], 665)
                self.assertEqual(db.execute('SELECT reference FROM devices').fetchone()[0], 'X2816A')
                self.assertEqual(load(db)['p27']['profiles']['8']['address_max'], 8191)
                db.execute("UPDATE profiles SET parameters='{}' WHERE algorithm='P27'")
                with self.assertRaises(ValueError):
                    load(db)

    def test_bundled_catalog(self):
        with tempfile.TemporaryDirectory() as work, patch("top2048.catalog.CHECKOUT", Path(work)):
            catalog = Catalog(Path(work) / "new/catalog.sqlite3")
            catalog.initialize()
            self.assertEqual(catalog.path.read_bytes(), Path(__file__).resolve().parents[1].joinpath("top2048/starter.db").read_bytes())
            self.assertEqual(len(catalog.entries()), 3162)
            self.assertEqual(catalog.resolve("X2816A").profile, 2)
            catalog.save_setting('test', 'keep')
            catalog.initialize()
            self.assertEqual(catalog.setting('test'), 'keep')
            with closing(catalog.connect()) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM bitstreams').fetchone()[0], 556)
                self.assertEqual(db.execute('SELECT count(*) FROM topwin_assets').fetchone()[0], 605)
                self.assertEqual(db.execute("SELECT count(*) FROM logic_vectors").fetchone()[0], 3974)
                self.assertEqual(db.execute('SELECT count(*) FROM validations').fetchone()[0], 0)
                db.execute("DELETE FROM topwin_assets WHERE name!='device2048.lst'")
                db.execute("DELETE FROM sources WHERE role='backup'")
                db.commit()
            catalog.initialize()
            self.assertEqual(catalog.setting('test'), 'keep')
            self.assertTrue((catalog.resource_directory() / 'Blib/top2003.bit').is_file())
            with closing(catalog.connect()) as db:
                self.assertEqual(db.execute("SELECT count(*) FROM operations WHERE operation='read'").fetchone()[0], 2144)
