import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from backup_tutor_data import backup_data


class BackupTests(unittest.TestCase):
    def test_backup_copies_files_and_online_sqlite_snapshot(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "data"
            source.mkdir()
            (source / "library").mkdir()
            (source / "library" / "book.pdf").write_bytes(b"pdf")
            with closing(sqlite3.connect(source / "flashcard_tutor.sqlite3")) as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("CREATE TABLE cards (front TEXT)")
                db.execute("INSERT INTO cards VALUES ('question')")
                db.commit()
                backup_data(source, root / "backup")
            self.assertEqual((root / "backup" / "library" / "book.pdf").read_bytes(), b"pdf")
            with closing(sqlite3.connect(root / "backup" / "flashcard_tutor.sqlite3")) as snapshot:
                self.assertEqual(snapshot.execute("SELECT front FROM cards").fetchone()[0], "question")
                self.assertEqual(snapshot.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_rejects_destination_inside_source_or_existing_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "data"
            source.mkdir()
            sqlite3.connect(source / "flashcard_tutor.sqlite3").close()
            with self.assertRaises(ValueError):
                backup_data(source, source / "backup")
            with self.assertRaises(FileExistsError):
                backup_data(source, root)


if __name__ == "__main__":
    unittest.main()
