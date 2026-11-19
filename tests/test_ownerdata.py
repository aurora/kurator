import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.db import connect
from kurator.ownerdata import KINDS, export_all, export_decisions, import_all, import_decisions

A, B, C = "a" * 64, "b" * 64, "c" * 64


class DataCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.conn = self.catalog("one")
        self.fresh = self.catalog("two")

    def catalog(self, name):
        conn = connect(self.root / name)
        self.addCleanup(conn.close)
        return conn

    def fill(self, conn):
        conn.execute("INSERT INTO decision VALUES (?,?,?,?)", (A, "own", "my note", "2026-11-01T10:00:00"))
        conn.execute("INSERT INTO version_date VALUES (?,?)", (A, "1995-03-02T00:00:00"))
        conn.execute("INSERT INTO lineage_pin VALUES (?,?)", (B, "merge-1"))
        conn.execute("INSERT INTO placement VALUES (?,?,?,?,?)", (A, "System/FreeDOS", "BIN/A.EXE", "path rule FDOS/**", "2026-11-02T10:00:00"))
        conn.execute("INSERT INTO tidy_name VALUES (?,?,?)", ("package", "s:T/P.RAR", "My Game"))
        conn.execute("INSERT INTO tidy_name VALUES (?,?,?)", ("library", "GRIDLIB", "Graphics core"))
        conn.execute("INSERT INTO tidy_publisher VALUES (?,?)", ("Acme", "Acme Corp"))
        conn.execute("INSERT INTO tidy_exception VALUES (?,?)", ("FDOS/**", B))
        conn.execute("INSERT INTO package_exception VALUES (?,?)", (A, C))
        conn.execute("INSERT INTO note_rule(id, pattern, meaning, created_at) VALUES (7, ?, ?, ?)", ("(c) <n> Acme Corp", "origin", "2026-11-03T10:00:00"))
        conn.execute("INSERT INTO rule_exception VALUES (7, ?)", (C,))
        conn.commit()

    def tables(self, conn):
        queries = {
            "decision": "SELECT * FROM decision", "version_date": "SELECT * FROM version_date", "lineage_pin": "SELECT * FROM lineage_pin",
            "placement": "SELECT * FROM placement", "tidy_name": "SELECT * FROM tidy_name", "tidy_publisher": "SELECT * FROM tidy_publisher",
            "tidy_exception": "SELECT * FROM tidy_exception", "package_exception": "SELECT * FROM package_exception",
            "note_rule": "SELECT pattern, meaning, created_at FROM note_rule",
            "rule_exception": "SELECT r.pattern, r.meaning, e.hash FROM rule_exception e JOIN note_rule r ON r.id=e.rule_id",
        }
        return {name: sorted(tuple(row) for row in conn.execute(sql)) for name, sql in queries.items()}

    def roundtrip(self, data=None):
        data = json.loads(json.dumps(data if data is not None else export_all(self.conn)))
        return import_all(self.fresh, data, self.root / "none")


class RoundTrip(DataCase):
    def test_every_kind_of_the_owners_input_is_exported(self):
        self.assertEqual(set(export_all(self.conn)), set(KINDS))
        self.assertTrue(all(rows == [] for rows in export_all(self.conn).values()))

    def test_what_is_exported_comes_back_exactly_in_a_new_catalog(self):
        self.fill(self.conn)
        report = self.roundtrip()
        self.assertEqual(self.tables(self.fresh), self.tables(self.conn))
        self.assertEqual(sum(report.skipped.values()), 0)
        self.assertEqual(sum(report.taken.values()), 11)

    def test_importing_twice_changes_nothing(self):
        self.fill(self.conn)
        self.roundtrip()
        before = self.tables(self.fresh)
        self.roundtrip()
        self.assertEqual(self.tables(self.fresh), before)

    def test_a_rule_exception_finds_its_rule_although_the_ids_differ(self):
        self.fill(self.conn)
        self.fresh.execute("INSERT INTO note_rule(id, pattern, meaning, created_at) VALUES (1, ?, ?, ?)", ("other pattern here", "owner", "x"))
        self.roundtrip()
        row = self.fresh.execute(
            "SELECT r.pattern FROM rule_exception e JOIN note_rule r ON r.id=e.rule_id WHERE e.hash=?", (C,)
        ).fetchone()
        self.assertEqual(row["pattern"], "(c) <n> Acme Corp")

    def test_the_file_holds_paths_and_names_but_no_archive_content(self):
        self.fill(self.conn)
        text = json.dumps(export_all(self.conn))
        self.assertIn("System/FreeDOS", text)
        self.assertIn("My Game", text)


class Hostile(DataCase):
    def valid(self):
        self.fill(self.conn)
        return export_all(self.conn)

    def test_invalid_rows_are_skipped_and_counted_and_the_valid_ones_still_come_in(self):
        data = self.valid()
        data["authorship"] += [
            {"hash": "zz", "authorship": "own", "decided_at": "x"}, {"hash": B, "authorship": "boss", "decided_at": "x"},
            {"hash": B.upper(), "authorship": "own", "decided_at": "x"}, "not a row", {"authorship": "own"},
        ]
        data["version_dates"] += [{"hash": B, "date": "yesterday"}, {"hash": B, "date": "1995-03-02"}]
        data["placements"] += [
            {"hash": B, "folder": "../out", "rel": "x", "basis": "b", "placed_at": "x"},
            {"hash": B, "folder": "Cat", "rel": "a/../b", "basis": "b", "placed_at": "x"},
            {"hash": B, "folder": "/abs", "rel": "x", "basis": "b", "placed_at": "x"},
            {"hash": B, "folder": "", "rel": "x", "basis": "b", "placed_at": "x"},
        ]
        data["tidy_names"] += [
            {"kind": "folder", "key": "k", "name": "n"}, {"kind": "package", "key": "k", "name": "a/b"},
            {"kind": "package", "key": "", "name": "n"},
        ]
        data["tidy_publishers"] += [{"name": "Acme", "spelling": "x"}, {"name": "", "spelling": "Acme Corp"}]
        data["note_rules"] += [{"pattern": "ab", "meaning": "origin", "created_at": "x"}, {"pattern": "long enough text", "meaning": "colour", "created_at": "x"}]
        data["rule_exceptions"] += [{"pattern": "no such rule here", "meaning": "origin", "hash": B}]
        data["tidy_exceptions"] += [{"rule": "x", "hash": "short"}]
        data["package_exceptions"] += [{"doc_hash": A, "hash": 5}]
        report = self.roundtrip(data)
        self.assertEqual(self.tables(self.fresh), self.tables(self.conn))
        self.assertEqual(report.skipped["authorship"], 5)
        self.assertEqual(report.skipped["version_dates"], 2)
        self.assertEqual(report.skipped["placements"], 4)
        self.assertEqual(report.skipped["tidy_names"], 3)
        self.assertEqual(report.skipped["tidy_publishers"], 2)
        self.assertEqual(report.skipped["note_rules"], 2)
        self.assertEqual(report.skipped["rule_exceptions"], 1)
        self.assertEqual(report.skipped["tidy_exceptions"], 1)
        self.assertEqual(report.skipped["package_exceptions"], 1)

    def test_a_part_that_is_not_a_list_is_skipped_as_a_whole(self):
        data = self.valid()
        data["placements"] = {"hash": A}
        self.roundtrip(data)
        self.assertEqual(self.fresh.execute("SELECT COUNT(*) FROM placement").fetchone()[0], 0)

    def test_a_file_that_is_not_an_object_is_an_error(self):
        for bad in ([], "text", 5, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                import_all(self.fresh, bad, self.root)

    def test_parts_nobody_knows_are_ignored_and_named(self):
        data = self.valid()
        data["something_new"] = [1]
        report = self.roundtrip(data)
        self.assertEqual(report.ignored, ["something_new"])
        self.assertEqual(self.tables(self.fresh), self.tables(self.conn))

    def test_an_old_file_without_the_new_parts_still_imports(self):
        old = {"authorship": [{"hash": A, "authorship": "own", "note": None, "decided_at": "x"}], "version_dates": [], "lineage_pins": []}
        report = self.roundtrip(old)
        self.assertEqual(sum(report.taken.values()), 1)

    def test_long_text_is_refused(self):
        data = self.valid()
        data["tidy_names"].append({"kind": "package", "key": "k" * 501, "name": "n"})
        data["placements"].append({"hash": B, "folder": "Cat", "rel": "x" * 5000, "basis": "b", "placed_at": "x"})
        report = self.roundtrip(data)
        self.assertEqual((report.skipped["tidy_names"], report.skipped["placements"]), (1, 1))


class CommandLine(DataCase):
    def run_cli(self, *args):
        import contextlib
        import io

        from kurator.cli import main

        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = main(["--workspace", str(self.root / "two"), "--config", str(self.root / "none.toml"), "decisions", *args])
        return code, out.getvalue()

    def test_an_import_says_what_it_took_and_names_only_real_problems(self):
        self.fill(self.conn)
        target = self.root / "owner.json"
        export_decisions(self.conn, target)
        code, text = self.run_cli("import", str(target))
        self.assertEqual(code, 0)
        self.assertIn("11 entries taken over", text)
        self.assertIn("placements: 1", text)
        self.assertNotIn("skipped", text)

    def test_skipped_entries_are_named_by_kind(self):
        target = self.root / "owner.json"
        target.write_text(json.dumps({"placements": [{"hash": "bad"}], "something_new": []}), encoding="utf-8")
        code, text = self.run_cli("import", str(target))
        self.assertEqual(code, 0)
        self.assertIn("1 entries of placements skipped", text)
        self.assertIn("something_new", text)

    def test_a_file_that_is_not_an_export_gives_a_message_and_a_failure(self):
        target = self.root / "owner.json"
        target.write_text("[1, 2]", encoding="utf-8")
        code, text = self.run_cli("import", str(target))
        self.assertEqual(code, 1)
        self.assertIn("not an export", text)


class Files(DataCase):
    def test_a_file_round_trips_through_export_and_import(self):
        self.fill(self.conn)
        target = self.root / "decisions.json"
        self.assertEqual(export_decisions(self.conn, target), 11)
        report = import_decisions(self.fresh, target, self.root / "none")
        self.assertEqual((sum(report.taken.values()), sum(report.skipped.values())), (11, 0))
        self.assertEqual(self.tables(self.fresh), self.tables(self.conn))

    def test_a_file_that_is_not_json_is_an_error_that_names_the_file(self):
        target = self.root / "broken.json"
        target.write_text("{ not json", encoding="utf-8")
        with self.assertRaises(ValueError) as caught:
            import_decisions(self.fresh, target, self.root)
        self.assertIn("broken.json", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
