"""Select the profile database before loading hardware driver constants."""
import argparse
import sqlite3
import sys
from pathlib import Path

from .catalog import default_database
from .profile_store import select_database


def start(argv, gui):
    options = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    options.add_argument('--db', type=Path, default=default_database())
    args, _ = options.parse_known_args(argv)
    try:
        select_database(args.db)
        if gui:
            from .gui import main as run
        else:
            from .cli import main as run
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"TOP2048: {error}", file=sys.stderr)
        return 1
    return run(argv)


def main(argv=None):
    return start(argv, False)


def gui_main(argv=None):
    return start(argv, True)


if __name__ == "__main__":
    raise SystemExit(main())
