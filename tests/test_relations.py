"""Related lineages (ADR-0032): proposals across names, and the owner's choice."""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from kurator.classify import classify
from kurator.config import Config
from kurator.db import DERIVED_TABLES, connect
from kurator.ownerdata import export_all, import_all
from kurator.relationchoices import choices, choose, clear, open_candidates, suggested_fork
from kurator.relations import candidates, find_candidates
from kurator.scan import scan_source
from test_projecthistory import ProjectCase

QUIET = lambda *_: None


def routines(prefix, first, last):
    return "".join(f"procedure {prefix}_routine_{i};\r\n" for i in range(first, last))


class RelationCase(ProjectCase):
    def source(self, name, body, dates=("1995-01-01",), decl="unit", folder=None, language="pascal"):
        """A lineage called `name`, one version per date. Each later version has one more line."""
        hashes = []
        for index, date in enumerate(dates):
            text = f"{decl} {name.lower()};\r\n{body}{routines(name + '_v', 0, index)}"
            path = f"T/{folder or name}.RAR!/{name}{index}/{name}.PAS"
            hashes.append(self.content(path, text, decl=decl))
        self.lineage(name, hashes, [f"{d}T00:00:00" if d else None for d in dates])
        if not all(dates):
            self.conn.execute("UPDATE family_member SET date_ok=0 WHERE best_date IS NULL")
        return hashes

    def used_by_a_program(self, unit):
        name = f"USE{unit}"
        self.content(f"T/P.RAR!/{name}.PAS", f"program {name.lower()}; uses {unit};\r\n", decl="program", uses=[unit])

    def found(self):
        find_candidates(self.conn, self.ws)
        return candidates(self.conn)

    def only(self):
        found = self.found()
        self.assertEqual(len(found), 1, found)
        return found[0]


class Proposals(RelationCase):
    def test_a_renamed_copy(self):
        a = self.source("CONTROLS", routines("c", 0, 40), ("1995-01-01",))
        b = self.source("PANELS", routines("c", 0, 40), ("1995-06-01",))
        candidate = self.only()
        self.assertEqual((candidate.first, candidate.second, candidate.kind), (a[0], b[0], "copy"))
        self.assertEqual((candidate.similarity, candidate.containment, candidate.shared), (1.0, 1.0, 40))

    def test_a_successor_comes_after_and_replaces(self):
        self.source("CONTROLS", routines("c", 0, 40), ("1995-01-01", "1995-02-01"))
        self.source("CONTROLS2", routines("c", 0, 32) + routines("n", 0, 12), ("1995-06-01",))
        self.assertEqual(self.only().kind, "successor")

    def test_both_names_in_use_make_a_branch(self):
        self.source("CONTROLS", routines("c", 0, 40), ("1995-01-01",))
        self.source("CONTROLS2", routines("c", 0, 32) + routines("n", 0, 12), ("1995-06-01",))
        self.used_by_a_program("CONTROLS")
        self.used_by_a_program("CONTROLS2")
        candidate = self.only()
        self.assertEqual((candidate.kind, candidate.users_first, candidate.users_second), ("branch", 1, 1))

    def test_versions_over_the_same_time_make_a_branch(self):
        self.source("CONTROLS", routines("c", 0, 40), ("1995-01-01", "1995-12-01"))
        self.source("CONTROLS2", routines("c", 0, 32) + routines("n", 0, 12), ("1995-06-01",))
        self.assertEqual(self.only().kind, "branch")

    def test_little_of_the_smaller_file_or_no_dates_claim_only_shared_code(self):
        self.source("CONTROLS", routines("c", 0, 40), ("1995-01-01",))
        self.source("OTHER", routines("c", 0, 22) + routines("o", 0, 18), ("1995-06-01",))
        self.assertEqual(self.only().kind, "shared")
        self.source("LATER", routines("c", 0, 40) + routines("l", 0, 10), (None,))
        kinds = {c.kind for c in self.found() if "LATER" in (c.first_name, c.second_name)}
        self.assertEqual(kinds, {"shared"})

    def test_two_programs_share_code_unless_their_names_form_a_series(self):
        self.source("QUILL", routines("c", 0, 40), ("1995-01-01",), decl="program")
        self.source("THIMBLE", routines("c", 0, 34) + routines("o", 0, 8), ("1995-06-01",), decl="program")
        self.assertEqual(self.only().kind, "shared")
        self.source("QUILL2", routines("c", 0, 34) + routines("h", 0, 8), ("1995-07-01",), decl="program")
        pair = next(c for c in self.found() if {c.first_name, c.second_name} == {"QUILL", "QUILL2"})
        self.assertEqual(pair.kind, "successor")

    def test_what_is_not_proposed(self):
        self.source("ONE", routines("c", 0, 40))
        self.source("FEW", routines("c", 0, 15) + routines("f", 0, 5))  # fewer than twenty shared lines
        self.source("FAR", routines("c", 0, 21) + routines("x", 0, 80))  # neither similar nor mostly contained
        same = self.content("T/Z.RAR!/ONE.PAS", "unit one;\r\n" + routines("c", 0, 40) + "{ x }\r\n", decl="unit")
        self.lineage("ONE", [same], ["1995-01-01T00:00:00"])  # same name: ADR-0005 and merge by hand cover it
        asm = self.content("T/Y.RAR!/ASM.ASM", routines("c", 0, 40))
        self.lineage("ASMCOPY", [asm], ["1995-01-01T00:00:00"])
        self.conn.execute("UPDATE family SET language='asm' WHERE name='ASMCOPY'")
        names = {frozenset((c.first_name, c.second_name)) for c in self.found()}
        self.assertEqual(names, set())

    def test_lines_that_many_files_share_say_nothing(self):
        for index in range(65):
            self.source(f"F{index}", routines("common", 0, 25) + routines(f"own{index}", 0, 2))
        self.assertEqual(self.found(), [])

    def test_one_proposal_per_pair_from_the_most_alike_versions_older_lineage_first(self):
        late = self.source("LATE", routines("c", 0, 40), ("1996-01-01", "1996-02-01"))
        early = self.source("EARLY", routines("c", 0, 40), ("1994-01-01",))
        candidate = self.only()
        self.assertEqual((candidate.first, candidate.second), (early[0], late[0]))


class FromScan(unittest.TestCase):
    def test_classify_proposes(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            for name in ("CONTROLS", "PANELS"):
                (src / f"{name}.PAS").write_text(f"unit {name.lower()};\r\ninterface\r\n{routines('c', 0, 40)}implementation\r\nend.\r\n", newline="")
            ws = Path(tmp) / "ws"
            conn = connect(ws)
            try:
                scan_source(conn, ws, "t", src, log=QUIET)
                classify(conn, ws, Config(), log=QUIET)
                self.assertEqual([c.kind for c in candidates(conn)], ["copy"])
                classify(conn, ws, Config(), log=QUIET)
                self.assertEqual(len(candidates(conn)), 1)  # built again, not added up
            finally:
                conn.close()
        self.assertIn("relation_candidate", DERIVED_TABLES)
        self.assertNotIn("lineage_relation", DERIVED_TABLES)


class Choices(RelationCase):
    def setUp(self):
        super().setUp()
        self.a = self.source("CONTROLS", routines("c", 0, 40), ("1995-01-01", "1995-02-01"))
        self.b = self.source("CONTROLS2", routines("c", 0, 40) + routines("n", 0, 12), ("1995-06-01",))
        self.c = self.source("CONTROLS3", routines("c", 0, 40) + routines("n", 0, 12) + routines("m", 0, 12), ("1995-09-01",))
        find_candidates(self.conn, self.ws)

    def pairs(self):
        return {frozenset((c.first_name, c.second_name)) for c in open_candidates(self.conn)}

    def family(self, name):
        return self.conn.execute("SELECT id FROM family WHERE name=?", (name,)).fetchone()[0]

    def test_a_choice_closes_the_proposal_and_can_be_taken_back(self):
        before = self.pairs()
        pair = frozenset(("CONTROLS", "CONTROLS2"))
        for kind in ("unrelated", "same"):
            choose(self.conn, self.ws, self.b[0], self.a[1], kind)
            self.assertEqual(self.pairs(), before - {pair})
            (choice,) = choices(self.conn)
            self.assertEqual(choice.kind, kind)
        clear(self.conn, self.a[0], self.b[0])  # any version of each side names the pair
        self.assertEqual((self.pairs(), choices(self.conn)), (before, []))

    def test_a_branch_remembers_the_parent_and_the_version_it_forked_from(self):
        self.assertEqual(suggested_fork(self.conn, self.ws, self.a[0], self.b[0]), self.a[0])  # without the line of v2
        choose(self.conn, self.ws, self.a[1], self.b[0], "branch", parent=self.a[1])
        (choice,) = choices(self.conn)
        self.assertEqual((choice.first, choice.second, choice.first_name, choice.second_name), (self.a[0], self.b[0], "CONTROLS", "CONTROLS2"))
        choose(self.conn, self.ws, self.a[0], self.b[0], "branch", parent=self.a[0], fork=self.a[1])
        self.assertEqual([(c.first, c.second) for c in choices(self.conn)], [(self.a[1], self.b[0])])

    def test_the_other_side_can_be_the_parent(self):
        choose(self.conn, self.ws, self.a[0], self.b[0], "branch", parent=self.b[0])
        (choice,) = choices(self.conn)
        self.assertEqual((choice.first_name, choice.second_name), ("CONTROLS2", "CONTROLS"))

    def test_a_lineage_has_one_parent_and_no_circle(self):
        choose(self.conn, self.ws, self.a[0], self.b[0], "branch", parent=self.a[0])
        choose(self.conn, self.ws, self.b[0], self.c[0], "branch", parent=self.b[0])
        with self.assertRaisesRegex(ValueError, "already"):
            choose(self.conn, self.ws, self.a[0], self.c[0], "branch", parent=self.a[0])
        with self.assertRaisesRegex(ValueError, "circle"):
            choose(self.conn, self.ws, self.c[0], self.a[0], "branch", parent=self.c[0])
        choose(self.conn, self.ws, self.b[0], self.c[0], "branch", parent=self.b[0])  # saying it again is fine

    def test_what_cannot_be_chosen(self):
        unit = self.unit("T/Q.RAR!/LONE.PAS", "unit lone;\r\n")
        for a, b, kind, extra in (
            (self.a[0], self.a[1], "same", {}),  # one lineage
            (self.a[0], unit, "same", {}),  # in no lineage
            (self.a[0], "0" * 64, "same", {}),
            (self.a[0], self.b[0], "cousin", {}),
            (self.a[0], self.b[0], "branch", {}),  # no parent
            (self.a[0], self.b[0], "branch", {"parent": self.c[0]}),
            (self.a[0], self.b[0], "branch", {"parent": self.a[0], "fork": self.b[0]}),
        ):
            with self.assertRaises(ValueError, msg=(kind, extra)):
                choose(self.conn, self.ws, a, b, kind, **extra)
        self.conn.execute("UPDATE family SET language='asm' WHERE name='CONTROLS2'")
        with self.assertRaises(ValueError):
            choose(self.conn, self.ws, self.a[0], self.b[0], "same")

    def test_a_choice_follows_its_versions_into_new_lineages(self):
        choose(self.conn, self.ws, self.a[0], self.b[0], "unrelated")
        families = [tuple(r) for r in self.conn.execute("SELECT id, name, lineage, language FROM family")]
        members = [tuple(r) for r in self.conn.execute("SELECT * FROM family_member")]
        self.conn.execute("DELETE FROM family_member")
        self.conn.execute("DELETE FROM family")
        self.conn.executemany("INSERT INTO family VALUES (?,?,?,?)", [(f[0] + 100, *f[1:]) for f in families])
        self.conn.executemany("INSERT INTO family_member VALUES (?,?,?,?,?,?)", [(m[0] + 100, *m[1:]) for m in members])
        (choice,) = choices(self.conn)
        self.assertEqual((choice.first_family, choice.second_family), (self.family("CONTROLS"), self.family("CONTROLS2")))
        self.assertNotIn(frozenset(("CONTROLS", "CONTROLS2")), self.pairs())

    def test_choices_go_out_and_come_back_and_bad_rows_are_skipped(self):
        choose(self.conn, self.ws, self.a[0], self.b[0], "branch", parent=self.a[0])
        choose(self.conn, self.ws, self.b[0], self.c[0], "unrelated")
        good = export_all(self.conn)["lineage_relations"]
        self.assertEqual(len(good), 2)
        bad = [
            {"first": "x", "second": "a" * 64, "kind": "same", "chosen_at": "now"},
            {"first": "a" * 64, "second": "a" * 64, "kind": "same", "chosen_at": "now"},
            {"first": "a" * 64, "second": "b" * 64, "kind": "cousin", "chosen_at": "now"},
            {"first": "a" * 64, "second": "b" * 64, "kind": "same"},
        ]
        other = connect(Path(self._tmp.name) / "other")
        self.addCleanup(other.close)
        report = import_all(other, {"lineage_relations": good + bad}, Path(self._tmp.name) / "other")
        self.assertEqual((report.taken["lineage_relations"], report.skipped["lineage_relations"]), (2, 4))


class Pages(RelationCase):
    def setUp(self):
        super().setUp()
        from kurator.review import ACTIONS, PAGES, App
        self.assertIn("/relations", PAGES)
        self.assertIn("/relate", ACTIONS)
        self.a = self.source("CONTROLS", routines("c", 0, 40), ("1995-01-01", "1995-02-01"))
        self.b = self.source("PANELS", routines("c", 0, 40), ("1995-06-01",))
        find_candidates(self.conn, self.ws)
        self.conn.commit()
        self.app = App(self.ws, Config())

    def page(self, **query):
        return self.app.page_relations(self.conn, query)

    def card(self, digest):
        return self.app.page_family(self.conn, {"h": digest})

    def test_the_list_shows_the_evidence_and_the_choices(self):
        page = self.page()
        for part in ("CONTROLS", "PANELS", "renamed copy", "100%", "40 lines", "1995-01-01", f"/diff?a={self.a[0]}&amp;b={self.b[0]}",
                     'value="same"', 'value="branch"', 'value="unrelated"', "do not yet change"):
            self.assertIn(part, page)

    def test_a_choice_leaves_the_list_and_shows_up_among_the_decided_ones(self):
        target = self.app.action_relate(self.conn, {"a": self.a[0], "b": self.b[0], "kind": "unrelated", "back": "/relations"})
        self.assertEqual(target, "/relations")
        self.assertNotIn(">PANELS<", self.page())
        decided = self.page(show="decided")
        self.assertIn(">PANELS<", decided)
        self.assertIn("unrelated", decided)
        self.app.action_relate_clear(self.conn, {"a": self.a[0], "b": self.b[0], "back": "/relations"})
        self.assertIn(">PANELS<", self.page())

    def test_the_lineage_page_shows_its_relations_and_the_fork_can_be_chosen(self):
        card = self.card(self.b[0])
        self.assertIn("Related lineages", card)
        self.assertIn(">CONTROLS<", card)
        self.app.action_relate(self.conn, {"a": self.a[0], "b": self.b[0], "kind": "branch", "parent": self.a[0], "back": "/"})
        card = self.card(self.b[0])
        self.assertIn("branched from", card)
        self.assertIn("<select name=\"fork\"", card)
        self.assertIn(f'value="{self.a[1]}"', card)
        self.assertIn("branched off", self.card(self.a[0]))

    def test_another_lineage_can_be_found_by_name(self):
        self.source("LONELY", routines("z", 0, 30))
        self.assertIn('name="name"', self.card(self.a[0]))
        found = self.page(**{"with": self.a[0], "name": "lonely"})
        self.assertIn(">LONELY<", found)
        self.assertIn('value="same"', found)
        self.assertIn("No lineage is called", self.page(**{"with": self.a[0], "name": "<b>nope"}))
        self.assertNotIn("<b>nope", self.page(**{"with": self.a[0], "name": "<b>nope"}))

    def test_the_difference_of_a_proposal_can_be_shown_beside_the_list(self):
        from kurator.review import PAGES
        url = f'data-preview-url="/diff-preview?a={self.a[0]}&amp;b={self.b[0]}"'
        for page in (self.page(), self.card(self.a[0]), self.page(**{"with": self.a[0], "name": "PANELS"})):
            self.assertIn("data-preview-url=", page)
        self.assertIn(url, self.page())
        self.assertIn('id="preview-pane"', self.page())
        self.assertIn("/diff-preview", PAGES)

    def test_the_fragment_names_both_sides_and_escapes_the_lines(self):
        c = self.source("MARKUP", routines("c", 0, 40) + "{ <b>bold</b> }\r\n", ("1995-09-01",))
        fragment = self.app.page_diff_preview(self.conn, {"a": self.a[0], "b": c[0]})
        self.assertNotIn("<html", fragment)
        self.assertIn("&lt;b&gt;bold&lt;/b&gt;", fragment)
        self.assertNotIn("<b>bold", fragment)
        for part in ("only in CONTROLS", "only in MARKUP", 'class="add"', "Open full page", f"/diff?a={self.a[0]}&amp;b={c[0]}"):
            self.assertIn(part, fragment)
        same = self.app.page_diff_preview(self.conn, {"a": self.a[0], "b": self.a[0]})
        self.assertIn("No differences", same)

    def test_a_choice_returns_to_the_same_address_of_the_list(self):
        """The list remembers the selected proposal by its address, so the way back must not change it."""
        import html, re
        for query, expected in (({}, "/relations"), ({"kind": "copy"}, "/relations?kind=copy"),
                                ({"kind": "copy", "page": "1"}, "/relations?kind=copy")):
            backs = set(re.findall(r'name="back" value="([^"]*)"', self.page(**query)))
            self.assertEqual({html.unescape(b) for b in backs}, {expected}, query)

    def test_each_proposal_says_in_words_what_differs(self):
        for page in (self.page(), self.card(self.a[0])):  # the most alike versions
            self.assertIn("Only the name differs", page)
        search = self.page(**{"with": self.a[0], "name": "PANELS"})  # the newest versions: one line apart
        self.assertIn("1 line only in CONTROLS, 0 lines only in PANELS.", search)
        body = routines("c", 0, 40) + "procedure <i>;\r\nbegin\r\n  x:=1;\r\nend;\r\n"
        self.source("EXTRA", body, ("1995-09-01",))
        find_candidates(self.conn, self.ws)
        page = self.page()
        self.assertIn("only in EXTRA", page)
        self.assertNotIn("<i>", page)

    def test_bad_input_is_refused(self):
        from kurator.webbase import BadRequest
        for form in ({"a": "x", "b": self.b[0], "kind": "same"}, {"a": self.a[0], "b": self.a[1], "kind": "same"},
                     {"a": self.a[0], "b": self.b[0], "kind": "boss"}):
            with self.assertRaises(BadRequest):
                self.app.action_relate(self.conn, form)


if __name__ == "__main__":
    unittest.main()
