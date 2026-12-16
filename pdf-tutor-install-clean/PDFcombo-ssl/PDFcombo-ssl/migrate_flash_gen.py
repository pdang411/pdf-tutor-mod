"""Copy a verified pre-split backup into a new flash-gen data directory."""

import argparse
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path


def migrate(source: Path, destination: Path):
    source = source.resolve(strict=True)
    destination = destination.resolve()
    if source == destination or source in destination.parents:
        raise ValueError("Destination must be outside the backup.")
    database = source / "flashcard_tutor.sqlite3"
    if database.is_symlink() or not database.is_file():
        raise ValueError("Backup database is missing or is a symbolic link.")
    library = source / "library"
    if library.exists() and any(path.is_symlink() for path in library.rglob("*")):
        raise ValueError("Backup library contains a symbolic link.")
    if library.is_symlink():
        raise ValueError("Backup library cannot be a symbolic link.")
    destination.mkdir(parents=True, exist_ok=False)
    if library.exists():
        shutil.copytree(library, destination / "library")
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as old:
        with closing(sqlite3.connect(destination / "flash_gen.sqlite3")) as new:
            old.backup(new)
            if new.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("Migrated database integrity check failed.")
            if new.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise RuntimeError("Unsupported source database schema.")
    print(f"Flash-gen data prepared: {destination}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("backup", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    migrate(args.backup, args.destination)
