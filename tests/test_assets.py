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
            self.assertFalse((root / "TopWinEn.exe").exists())
            with closing(sqlite3.connect(db)) as con, con:
                self.assertEqual(con.execute("SELECT COUNT(*) FROM topwin_assets").fetchone()[0], 2)
                con.execute("UPDATE topwin_assets SET content=X'00'")
            with self.assertRaises(ValueError):
                Catalog(db).resource_directory()
