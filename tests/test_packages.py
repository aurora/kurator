import hashlib
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.aigate import Candidate
from kurator.annotations import add_annotation
from kurator.config import Config, load_config
from kurator.db import connect
from kurator.decisions import decide
from kurator.packages import (
    clear_exceptions, confirm_offer, credit_first, find_offers, is_credit_name, reject_contents,
)

CONFIG = Config(names=["Jane Doe"], groups=["Example Crew"])
DIZ_OWN = "Music by Jane Doe!"
DIZ_GROUP = "an Example Crew production"
DIZ_OTHER = "by Somebody Else"


def digest_of(path):
    return hashlib.sha256(path.encode()).hexdigest()


class PackageCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.conn = connect(Path(self._tmp.name))
        self.addCleanup(self.conn.close)

    def add(self, path, kind="music", source="s", digest=None):
        digest = digest or digest_of(path)
        self.conn.execute(
            "INSERT OR IGNORE INTO blob(hash, size, depth, kind) VALUES (?,?,?,?)", (digest, 10, 0, kind)
        )
        self.conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, source, path, path.rsplit("!", 1)[-1].rsplit("/", 1)[-1], None, 0, 0),
        )
        return digest

    def credit(self, path, text=DIZ_OWN, meaning="author", source="s", digest=None):
        doc = self.add(path, kind="document", source=source, digest=digest)
        if text:
            add_annotation(self.conn, doc, text, 0, len(text), meaning)
        return doc

    def offers(self, config=CONFIG):
        return find_offers(self.conn, config)

    def covered(self, doc):
        found = [o for o in self.offers().offers if o.doc_hash == doc]
        return {item.hash for o in found for item in o.items}


class CreditNames(unittest.TestCase):
    def test_default_names_match_regardless_of_case_and_folder(self):
        patterns = Config().credit_files
        for name in ("FILE_ID.DIZ", "file_id.diz", "GAME.NFO", "Readme.txt", "read.me", "desc.sdi"):
            self.assertTrue(is_credit_name(name, patterns), name)
        for name in ("README.PAS", "MAIN.PAS", "DIZ.EXE", "INFORMATION.DOC"):
            self.assertFalse(is_credit_name(name, patterns), name)

    def test_the_list_comes_from_the_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kurator.toml"
            path.write_text('[packages]\ncredit_files = ["CREDITS.TXT"]\n', encoding="utf-8")
            self.assertEqual(load_config(path).credit_files, ["CREDITS.TXT"])
            path.write_text("[packages]\ncredit_files = [1]\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(path)


class Scope(PackageCase):
    def test_a_document_in_an_archive_covers_the_whole_archive(self):
        doc = self.credit("T/PACK.RAR!/FILE_ID.DIZ")
        top = self.add("T/PACK.RAR!/SONG.MOD")
        deep = self.add("T/PACK.RAR!/sub/deeper/SONG2.XM")
        other = self.add("T/OTHER.RAR!/SONG.MOD", digest=digest_of("other song"))
        self.assertEqual(self.covered(doc), {top, deep})
        self.assertNotIn(other, self.covered(doc))

    def test_a_document_in_an_archive_folder_covers_that_folder_and_below(self):
        doc = self.credit("T/PACK.RAR!/game/README")
        inside = self.add("T/PACK.RAR!/game/lib/UNIT.TPU", kind="compiled")
        outside = self.add("T/PACK.RAR!/other/UNIT.TPU", kind="compiled")
        self.assertEqual(self.covered(doc), {inside})
        self.assertNotIn(outside, self.covered(doc))

    def test_a_document_in_a_loose_folder_covers_only_the_files_directly_in_it(self):
        doc = self.credit("T/dir/README")
        near = self.add("T/dir/A.MOD")
        far = self.add("T/dir/sub/B.MOD")
        self.assertEqual(self.covered(doc), {near})
        self.assertNotIn(far, self.covered(doc))

    def test_a_nested_archive_is_covered_by_the_outer_document(self):
        doc = self.credit("T/PACK.RAR!/FILE_ID.DIZ")
        inner = self.add("T/PACK.RAR!/INNER.ZIP!/SONG.MOD")
        self.assertIn(inner, self.covered(doc))

    def test_the_nearest_document_wins_even_without_evidence(self):
        outer = self.credit("T/PACK.RAR!/FILE_ID.DIZ")
        self.credit("T/PACK.RAR!/INNER.ZIP!/FILE_ID.DIZ", text=None)  # no marking: but it shadows the outer one
        inner = self.add("T/PACK.RAR!/INNER.ZIP!/SONG.MOD")
        outside = self.add("T/PACK.RAR!/SONG.MOD")
        self.assertEqual(self.covered(outer), {outside})
        self.assertNotIn(inner, self.covered(outer))

    def test_a_different_source_is_never_covered(self):
        doc = self.credit("T/PACK.RAR!/FILE_ID.DIZ", source="s")
        self.add("T/PACK.RAR!/SONG.MOD", source="other", digest=digest_of("elsewhere"))
        self.assertEqual(self.covered(doc), set())


class Bangs(PackageCase):
    def test_a_folder_or_file_name_with_a_bang_is_not_an_archive(self):
        doc = self.credit("T/!dir/README")
        near = self.add("T/!dir/SONG.MOD")
        far = self.add("T/!dir/sub/SONG2.MOD")
        self.assertEqual(self.covered(doc), {near})
        self.assertNotIn(far, self.covered(doc))

    def test_an_archive_called_with_a_bang_still_covers_its_members(self):
        doc = self.credit("T/!PACK.RAR!/FILE_ID.DIZ")
        song = self.add("T/!PACK.RAR!/SONG.MOD")
        self.assertEqual(self.covered(doc), {song})


class Evidence(PackageCase):
    def value(self, text, meaning="author"):
        self.credit("T/PACK.RAR!/FILE_ID.DIZ", text=text, meaning=meaning)
        self.add("T/PACK.RAR!/SONG.MOD")
        found = self.offers().offers
        return found[0].value if found else None

    def test_the_value_is_derived_from_the_owners_names(self):
        self.assertEqual(self.value(DIZ_OWN), "own")

    def test_group_and_third_party(self):
        self.assertEqual(self.value(DIZ_GROUP), "group")

    def test_a_credit_to_someone_else_is_third_party(self):
        self.assertEqual(self.value(DIZ_OTHER), "third_party")

    def test_the_value_follows_a_changed_name_list(self):
        self.credit("T/PACK.RAR!/FILE_ID.DIZ", text=DIZ_OTHER)
        self.add("T/PACK.RAR!/SONG.MOD")
        mine = Config(names=["Somebody Else"])
        self.assertEqual(self.offers(mine).offers[0].value, "own")

    def test_a_document_without_a_marking_offers_nothing(self):
        self.credit("T/PACK.RAR!/FILE_ID.DIZ", text=None)
        self.add("T/PACK.RAR!/SONG.MOD")
        self.assertEqual(self.offers().offers, [])

    def test_a_year_marking_is_no_evidence(self):
        self.assertIsNone(self.value("Released 1995", meaning="year"))

    def test_the_owner_may_use_owner_or_author_markings(self):
        self.assertEqual(self.value(DIZ_OWN, meaning="owner"), "own")


class Exclusions(PackageCase):
    def setUp(self):
        super().setUp()
        self.doc = self.credit("T/PACK.RAR!/FILE_ID.DIZ")

    def test_decided_contents_are_left_out(self):
        song = self.add("T/PACK.RAR!/SONG.MOD")
        decide(self.conn, [song], "third_party")
        self.assertEqual(self.covered(self.doc), set())

    def test_contents_with_their_own_authorship_marking_are_left_out(self):
        song = self.add("T/PACK.RAR!/MAIN.PAS", kind="source")
        add_annotation(self.conn, song, "by Somebody Else", 0, 16, "owner")
        self.assertEqual(self.covered(self.doc), set())

    def test_credit_documents_and_damaged_contents_are_left_out(self):
        self.credit("T/PACK.RAR!/SECOND.NFO", text=None)
        self.add("T/PACK.RAR!/BAD.MOD", kind="damaged")
        self.assertEqual(self.covered(self.doc), set())

    def test_contents_in_the_list_carry_kind_and_name(self):
        self.add("T/PACK.RAR!/SONG.MOD", kind="music")
        (offer,) = self.offers().offers
        (item,) = offer.items
        self.assertEqual((item.kind, item.name), ("music", "SONG.MOD"))
        self.assertEqual(offer.name, "FILE_ID.DIZ")


class Conflicts(PackageCase):
    def test_two_documents_in_one_scope_that_disagree_offer_nothing(self):
        self.credit("T/PACK.RAR!/FILE_ID.DIZ", text=DIZ_OWN)
        self.credit("T/PACK.RAR!/GAME.NFO", text=DIZ_OTHER)
        song = self.add("T/PACK.RAR!/SONG.MOD")
        result = self.offers()
        self.assertEqual(result.offers, [])
        (conflict,) = result.conflicts
        self.assertEqual(conflict.hash, song)
        self.assertEqual(sorted(v for _, _, v in conflict.entries), ["own", "third_party"])

    def test_two_documents_in_one_scope_that_agree_both_list_it(self):
        self.credit("T/PACK.RAR!/FILE_ID.DIZ", text=DIZ_OWN)
        self.credit("T/PACK.RAR!/GAME.NFO", text=DIZ_OWN)
        song = self.add("T/PACK.RAR!/SONG.MOD")
        result = self.offers()
        self.assertEqual(result.conflicts, [])
        self.assertEqual(sum(1 for o in result.offers for i in o.items if i.hash == song), 2)

    def test_one_content_in_two_archives_with_different_credits_is_a_conflict(self):
        self.credit("T/ONE.RAR!/FILE_ID.DIZ", text=DIZ_OWN)
        self.credit("T/TWO.RAR!/FILE_ID.DIZ", text=DIZ_OTHER)
        shared = digest_of("shared song")
        self.add("T/ONE.RAR!/SONG.MOD", digest=shared)
        self.add("T/TWO.RAR!/SONG.MOD", digest=shared)
        result = self.offers()
        self.assertEqual([c.hash for c in result.conflicts], [shared])
        self.assertEqual(result.offers, [])


class Confirm(PackageCase):
    def setUp(self):
        super().setUp()
        self.doc = self.credit("T/PACK.RAR!/FILE_ID.DIZ")
        self.song = self.add("T/PACK.RAR!/SONG.MOD", kind="music")
        self.tool = self.add("T/PACK.RAR!/TOOL.EXE", kind="executable")

    def decision(self, digest):
        return self.conn.execute("SELECT authorship, note FROM decision WHERE hash=?", (digest,)).fetchone()

    def test_confirming_decides_the_chosen_contents_with_a_note(self):
        self.assertEqual(confirm_offer(self.conn, CONFIG, self.doc, [self.song]), (1, 0))
        row = self.decision(self.song)
        self.assertEqual(row["authorship"], "own")
        self.assertIn("FILE_ID.DIZ", row["note"])
        self.assertIsNone(self.decision(self.tool))
        self.assertEqual(self.conn.execute("SELECT authorship FROM blob WHERE hash=?", (self.song,)).fetchone()[0], "own")

    def test_contents_that_are_not_in_the_list_are_skipped(self):
        other = self.add("T/OTHER.RAR!/SONG.MOD", digest=digest_of("elsewhere"))
        self.assertEqual(confirm_offer(self.conn, CONFIG, self.doc, [self.song, other]), (1, 1))
        self.assertIsNone(self.decision(other))

    def test_a_confirmed_content_leaves_the_list(self):
        confirm_offer(self.conn, CONFIG, self.doc, [self.song, self.tool])
        self.assertEqual(self.offers().offers, [])

    def test_an_unknown_document_is_an_error(self):
        with self.assertRaises(ValueError):
            confirm_offer(self.conn, CONFIG, "f" * 64, [self.song])


class Exceptions(PackageCase):
    def setUp(self):
        super().setUp()
        self.doc = self.credit("T/PACK.RAR!/FILE_ID.DIZ")
        self.song = self.add("T/PACK.RAR!/SONG.MOD")
        self.tool = self.add("T/PACK.RAR!/TOOL.EXE", kind="executable")

    def test_a_rejected_content_does_not_come_back(self):
        reject_contents(self.conn, self.doc, [self.tool])
        self.assertEqual(self.covered(self.doc), {self.song})

    def test_exceptions_can_be_cleared(self):
        reject_contents(self.conn, self.doc, [self.tool])
        clear_exceptions(self.conn, self.doc)
        self.assertEqual(self.covered(self.doc), {self.song, self.tool})

    def test_exceptions_are_not_derived_data(self):
        from kurator.db import DERIVED_TABLES

        self.assertNotIn("package_exception", DERIVED_TABLES)


class CreditFirst(PackageCase):
    def test_credit_documents_are_asked_before_other_files_and_the_order_is_kept(self):
        plain = self.add("T/dir/A.PAS", kind="source")
        diz = self.add("T/PACK.RAR!/FILE_ID.DIZ", kind="document")
        other = self.add("T/dir/B.PAS", kind="source")
        nfo = self.add("T/dir/RELEASE.NFO", kind="document")
        ordered = credit_first(self.conn, [Candidate(d, "") for d in (plain, diz, other, nfo)], Config().credit_files)
        self.assertEqual([c.digest for c in ordered], [diz, nfo, plain, other])


if __name__ == "__main__":
    unittest.main()
