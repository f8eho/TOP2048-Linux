"""Private, byte-exact TopWin resources. Never execute imported files."""
import hashlib
from pathlib import Path
import tempfile

LIBS = ("Ttl74.lib", "Cmos40.lib", "Cmos45.lib")
FOLDERS = {prefix + folder: ".bit" for prefix in ("", "v3.50/")
           for folder in ("Blib", "Blib2", "Blib3", "place2")}
FOLDERS.update({"place": ".bmp", "v3.50/place": ".bmp"})
LISTS = ("device2048.lst", "BACKUP/device2048.lst")


def resources(source, lists):
    root = Path(source).resolve().parent
    yield from lists.items()
    for name in LIBS:
        path = root / name
        if path.is_file() and not path.is_symlink():
            yield name, path.read_bytes()
    for folder, suffix in FOLDERS.items():
        directory = root / folder
        if not directory.is_dir() or directory.resolve() != directory:
            continue
        for path in directory.iterdir():
            if path.suffix.lower() == suffix and not path.is_symlink() and path.is_file():
                yield path.relative_to(root).as_posix(), path.read_bytes()


def replace_assets(db, source, lists):
    db.execute("""CREATE TABLE IF NOT EXISTS topwin_assets (
        name TEXT PRIMARY KEY, sha256 TEXT NOT NULL, content BLOB NOT NULL)""")
    db.execute("DELETE FROM topwin_assets")
    db.executemany("INSERT INTO topwin_assets VALUES (?,?,?)",
                   ((name, hashlib.sha256(data).hexdigest(), data)
                    for name, data in resources(source, lists)))


def restore(db):
    # Existing drivers expect Paths. Each instance gets a private temporary tree.
    tmp = tempfile.TemporaryDirectory(prefix="top2048-")
    try:
        for name, digest, data in db.execute("SELECT name,sha256,content FROM topwin_assets"):
            p = Path(name)
            if name not in LIBS + LISTS and (
                p.parent.as_posix() not in FOLDERS or p.suffix.lower() != FOLDERS[p.parent.as_posix()]
            ):
                raise ValueError(f"Nom de ressource invalide : {name}")
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError(f"Ressource altérée : {name}")
            dest = Path(tmp.name) / p
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        return tmp
    except Exception:
        tmp.cleanup()
        raise


def import_bundle(catalog, source):
    from zipfile import BadZipFile
    try:
        return _import_bundle(catalog, source)
    except (BadZipFile, RuntimeError) as error:
        raise ValueError(f"Archive ZIP illisible : {error}") from error


def _import_bundle(catalog, source):
    """Import one trusted TopWin directory, list or ZIP without running the installer."""
    from zipfile import ZipFile, is_zipfile
    if source.is_dir():
        source = source / LISTS[0]
    if source.suffix.lower() == ".zip":
        if not is_zipfile(source):
            raise ValueError("Invalid ZIP")
        with ZipFile(source) as archive, tempfile.TemporaryDirectory() as work:
            matches = [p for p in archive.namelist() if Path(p).name == LISTS[0]
                       and Path(p).parent.name.upper() != "BACKUP"]
            if not matches:
                raise ValueError("device2048.lst absent")
            folder = min(matches, key=lambda n: (n.count("/"), n)).removesuffix(LISTS[0])
            total = 0
            for item in archive.infolist():
                if not item.filename.startswith(folder):
                    continue
                name = item.filename[len(folder):]
                p = Path(name)
                if name not in LIBS + LISTS and (
                    p.parent.as_posix() not in FOLDERS or p.suffix.lower() != FOLDERS[p.parent.as_posix()]
                ):
                    continue
                total += item.file_size
                if total > 64 * 1024**2:
                    raise ValueError("ZIP > 64 MiB")
                dest = Path(work) / p
                dest.parent.mkdir(parents=True, exist_ok=True)
                with dest.open("xb") as out:
                    out.write(archive.read(item))
            return import_bundle(catalog, Path(work))
    if source.name != LISTS[0] or not source.is_file():
        raise ValueError("device2048.lst absent")
    backup = source.parent / LISTS[1]
    return catalog.import_files(source, backup if backup.is_file() else None)
