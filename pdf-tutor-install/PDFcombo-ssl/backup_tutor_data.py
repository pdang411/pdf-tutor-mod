"""Back up the existing tutor data before migrating to separate services."""

import argparse
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path


DATABASE_NAME = "flashcard_tutor.sqlite3"


def backup_data(source: Path, destination: Path) -> None:
    source = source.resolve(strict=True)
    destination = destination.resolve()
    if not source.is_dir():
        raise ValueError("Source must be a directory.")
    if destination == source or source in destination.parents:
        raise ValueError("Backup destination must be outside the source directory.")
    database = source / DATABASE_NAME
    if database.is_symlink() or not database.is_file():
        raise ValueError(f"Source must contain a regular {DATABASE_NAME}.")

    destination.mkdir(parents=True, exist_ok=False)
    for path in source.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"Symbolic links are not supported: {path}")
        relative = path.relative_to(source)
        if relative.as_posix() in {
            DATABASE_NAME,
            DATABASE_NAME + "-wal",
            DATABASE_NAME + "-shm",
        }:
            continue
        target = destination / relative
        if path.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif path.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
        else:
            raise ValueError(f"Unsupported data entry: {path}")

    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as original:
        with closing(sqlite3.connect(destination / DATABASE_NAME)) as snapshot:
            original.backup(snapshot)
            result = snapshot.execute("PRAGMA integrity_check").fetchone()[0]
            if result != "ok":
                raise RuntimeError(f"Backup database integrity check failed: {result}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Existing tutor data directory")
    parser.add_argument("destination", type=Path, help="New backup directory")
    args = parser.parse_args()
    backup_data(args.source, args.destination)
    print(f"Backup completed: {args.destination.resolve()}")
    print("Pause writes during backup for a consistent PDF and database snapshot.")


if __name__ == "__main__":
    main()
