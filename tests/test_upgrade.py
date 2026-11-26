"""Opening a catalog of an earlier version: nothing is removed, and the user is told to classify again."""

import contextlib
import io
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.classify import classify
from kurator.cli import main
from kurator.config import Config
from kurator.db import connect, needs_classify
from kurator.review import App

# The derived tables as they were before the columns of ADR-0022, ADR-0023 and the date source.
OLD_SCHEMA = """
CREATE TABLE location (
    hash TEXT NOT NULL, source TEXT NOT NULL, logical_path TEXT NOT NULL, name TEXT NOT NULL, mtime TEXT,
    date_ok INTEGER NOT NULL, depth INTEGER NOT NULL, damage TEXT
);
CREATE TABLE family (id INTEGER PRIMARY KEY, name TEXT NOT NULL, lineage INTEGER NOT NULL, language TEXT);
CREATE TABLE family_member (
    family_id INTEGER NOT NULL REFERENCES family(id), hash TEXT NOT NULL, seq INTEGER NOT NULL, best_date TEXT,
    date_ok INTEGER NOT NULL
);
INSERT INTO location VALUES ('aa', 's', 'T/A.PAS', 'A.PAS', '1995-01-01T00:00:00', 1, 0, NULL);
INSERT INTO family VALUES (1, 'A', 0, 'pascal');
INSERT INTO family_member VALUES (1, 'aa', 1, '1995-01-01T00:00:00', 1);
"""


def columns(conn, table):
    return [r["name"] for r in conn.execute(f"PRAGMA table_info({table})")]


class Upgrade(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def old_catalog(self):
        ws = self.root / "old"
        ws.mkdir()
        old = sqlite3.connect(ws / "catalog.sqlite")
        old.executescript(OLD_SCHEMA)
        old.close()
        return ws

    def open(self, ws):
        conn = connect(ws)
        self.addCleanup(conn.close)
        return conn

    def test_the_derived_rows_of_an_older_catalog_are_kept(self):
        conn = self.open(self.old_catalog())
        self.assertEqual([tuple(r) for r in conn.execute("SELECT logical_path, default_path, name_raw FROM location")],
                         [("T/A.PAS", None, None)])
        self.assertEqual([tuple(r) for r in conn.execute("SELECT hash, best_date, date_source FROM family_member")],
                         [("aa", "1995-01-01T00:00:00", "none")])
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM family").fetchone()[0], 1)

    def test_the_columns_end_up_in_the_order_of_a_new_catalog(self):
        """classify inserts by position."""
        upgraded, fresh = self.open(self.old_catalog()), self.open(self.root / "new")
        for table in ("location", "family_member"):
            self.assertEqual(columns(upgraded, table), columns(fresh, table), table)

    def test_an_upgraded_catalog_asks_for_classify_until_it_has_run(self):
        ws = self.old_catalog()
        self.assertTrue(needs_classify(self.open(ws)))
        conn = self.open(ws)  # a second opening changes nothing and still says so
        self.assertTrue(needs_classify(conn))
        classify(conn, ws, Config(), log=lambda *_: None)
        self.assertFalse(needs_classify(conn))
        self.assertFalse(needs_classify(self.open(ws)))

    def test_a_new_catalog_does_not_ask(self):
        ws = self.root / "new"
        self.open(ws)
        self.assertFalse(needs_classify(self.open(ws)))

    def run_command(self, ws, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = main(["--workspace", str(ws), "--config", str(self.root / "none.toml"), *args])
        return status, out.getvalue(), err.getvalue()

    def test_every_command_says_so_on_the_error_stream(self):
        status, out, err = self.run_command(self.old_catalog(), "where", "NOSUCHFILE")
        self.assertIn("kurator classify", err)
        self.assertNotIn("kurator classify", out)

    def test_nothing_is_said_for_a_new_catalog(self):
        self.assertNotIn("kurator classify", self.run_command(self.root / "new", "where", "NOSUCHFILE")[2])

    def test_the_review_pages_say_so(self):
        old, new = self.old_catalog(), self.root / "new"
        self.assertIn("kurator classify", App(old, Config()).layout("T", "<p>x</p>"))
        self.assertNotIn("kurator classify", App(new, Config()).layout("T", "<p>x</p>"))


if __name__ == "__main__":
    unittest.main()
