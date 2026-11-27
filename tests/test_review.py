import hashlib
import http.client
import json
import os
import re
import struct
import sys
import tempfile
import threading
import unittest
import zlib
from dataclasses import replace
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.classify import classify
from kurator.config import Config, load_config
from kurator.db import connect
from kurator.aisettings import AiSettings, Provider
from kurator.annotations import add_annotation, annotations_of
from kurator.ownerdata import export_decisions, import_decisions
from kurator.preview import ansi_mode, decode_text, pcx_to_png, render_ansi, render_textmode
from kurator.review import create_server
from kurator.salvage import process_all
from kurator.scan import blob_path, scan_source

CONFIG = Config(names=["Jane Doe"], sensitive_patterns=["/LETTERS/"])
QUIET = lambda *_: None


def source(unit: str, marker: str, extra: str = "") -> str:
    body = "".join(f"FUNCTION {unit}F{i}:Byte;\r\n" for i in range(12))
    return f"{{ {marker} }}\r\nUNIT {unit};\r\nINTERFACE\r\n{body}{extra}IMPLEMENTATION\r\nEND.\r\n"


class ReviewCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        src = self.tmp / "src"
        (src / "A").mkdir(parents=True)
        (src / "B").mkdir()
        (src / "C").mkdir()
        (src / "A" / "LIB.PAS").write_text(source("LIB", "(c) 1995 by Jane Doe"))
        (src / "B" / "LIB.PAS").write_text(source("LIB", "(c) 1995 by Jane Doe", "CONST X=1;\r\n"))
        (src / "A" / "HELPER.PAS").write_text(source("HELPER", "no hint here"))
        (src / "C" / "FOREIGN.PAS").write_text(source("FOREIGN", "(c) 1990 by Borland"))
        (src / "D").mkdir()
        (src / "D" / "NOHINT.PAS").write_text("PROGRAM NOHINT;\r\nBEGIN\r\nEND.\r\n")
        (src / "C" / "XSS.PAS").write_bytes(
            b"PROGRAM XSS;\r\n{ <script>alert(1)</script> (c) 1991 by <img src=x onerror=alert(2)> }\r\nBEGIN\r\nEND.\r\n"
        )
        (src / "C" / "<b>EVIL<b>.TXT").write_text("<script>alert(3)</script>")
        (src / "C" / "PAGE.HTM").write_text("<html><script>alert(4)</script></html>")
        (src / "C" / "CODES.PAS").write_bytes(b"PROGRAM CODES;\r\nCONST Red='\x1b[31m';\r\nBEGIN\r\nEND.\r\n")
        (src / "C" / "ART.ANS").write_bytes(b"\x1b[31mred art\x1b[0m\r\n")
        (src / "C" / "SAUCE.ANS").write_bytes(b"\x1b[31mred art\x1b[0m\x1aSAUCE00" + bytes(121))
        screen = (b"A\x4f" + bytes([0xdb, 0x07])) * 1000
        (src / "C" / "A-SCREEN.BIN").write_bytes(screen)
        (src / "C" / "Z-SCREEN.ANS").write_bytes(screen)
        (src / "C" / "NOTE.TXT").write_bytes(b"\x1b[31mcolored note\x1b[0m\r\n")
        self.ws = self.tmp / "ws"
        conn = connect(self.ws)
        scan_source(conn, self.ws, "t", src, log=QUIET)
        process_all(conn, self.ws, CONFIG, log=QUIET)
        classify(conn, self.ws, CONFIG, log=QUIET)
        conn.close()
        self.config = replace(CONFIG, require_evidence=False)  # the tests of ADR-0013 switch it on
        self.server = create_server(self.ws, self.config, 0)
        self.port = self.server.server_address[1]
        thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def request(self, method, path, form=None, host=None, origin="auto", fetch_site=None):
        client = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        host = host or f"127.0.0.1:{self.port}"
        headers = {"Host": host}
        if fetch_site:
            headers["Sec-Fetch-Site"] = fetch_site
        body = None
        if form is not None:
            body = urlencode(form, doseq=True)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            if origin == "auto":
                headers["Origin"] = f"http://{host}"
            elif origin:
                headers["Origin"] = origin
        client.request(method, path, body=body, headers=headers)
        response = client.getresponse()
        data = response.read()
        client.close()
        return response, data

    def get(self, path):
        response, data = self.request("GET", path)
        self.assertEqual(response.status, 200, data[:400])
        return data.decode("utf-8")

    def hash_of(self, name):
        conn = connect(self.ws)
        try:
            return conn.execute("SELECT hash FROM location WHERE logical_path=?", (name,)).fetchone()["hash"]
        finally:
            conn.close()

    def authorship(self, digest):
        conn = connect(self.ws)
        try:
            return conn.execute("SELECT authorship, proposal FROM blob WHERE hash=?", (digest,)).fetchone()
        finally:
            conn.close()

    def test_all_pages_render(self):
        digest = self.hash_of("A/LIB.PAS")
        other = self.hash_of("B/LIB.PAS")
        for path in ("/", "/?tab=all", "/?tab=decided", f"/family?h={digest}", f"/blob?h={digest}",
                     f"/diff?a={digest}&b={other}", "/browse?q=LIB", "/browse?kind=source", "/damaged"):
            self.get(path)

    def test_line_without_any_proposal_is_listed_as_unknown(self):
        self.assertIn("NOHINT", self.get("/?tab=unknown"))
        self.get(f"/family?h={self.hash_of('D/NOHINT.PAS')}")

    def test_decision_survives_recalculation_and_can_be_undone(self):
        digest = self.hash_of("A/HELPER.PAS")
        self.assertEqual(self.authorship(digest)["authorship"], "likely_own")
        response, _ = self.request("POST", "/decide", {"h": digest, "scope": "family", "value": "third_party", "note": "n", "back": "/"})
        self.assertEqual(response.status, 303)
        self.assertEqual(self.authorship(digest)["authorship"], "third_party")

        conn = connect(self.ws)
        classify(conn, self.ws, CONFIG, log=QUIET)
        conn.close()
        row = self.authorship(digest)
        self.assertEqual((row["authorship"], row["proposal"]), ("third_party", "likely_own"))

        response, _ = self.request("POST", "/decide", {"h": digest, "scope": "family", "value": "clear", "back": "/"})
        self.assertEqual(self.authorship(digest)["authorship"], "likely_own")
        self.assertEqual(response.getheader("Location"), f"/family?h={digest}")

    def test_decisions_without_evidence_are_listed_until_evidence_is_marked(self):
        from kurator.decisions import unproven_decisions
        digest = self.hash_of("A/HELPER.PAS")
        self.assertNotIn("HELPER", self.get("/unproven"))
        self.request("POST", "/decide", {"h": digest, "scope": "family", "value": "third_party", "note": "bought", "back": "/"})
        page = self.get("/unproven")
        self.assertIn("HELPER", page)
        self.assertIn("bought", page)
        self.assertIn("/unproven", self.get("/"))
        conn = connect(self.ws)
        try:
            self.assertEqual([d["hash"] for d in unproven_decisions(conn)], [digest])
            text = blob_path(self.ws, digest).read_bytes().decode("cp437")
            add_annotation(conn, digest, text, 0, 5, "owner")
            conn.commit()
            self.assertEqual(unproven_decisions(conn), [])
        finally:
            conn.close()
        self.assertNotIn("HELPER", self.get("/unproven"))

    def test_the_lineage_shows_what_the_owner_marked_and_browse_lists_marked_files(self):
        digest = self.hash_of("A/HELPER.PAS")
        family = self.get(f"/family?h={digest}")
        self.assertIn("Nothing marked in these versions.", family)
        self.assertNotIn("HELPER", self.get("/browse?marked=1"))
        conn = connect(self.ws)
        try:
            text = blob_path(self.ws, digest).read_bytes().decode("cp437")
            add_annotation(conn, digest, text, 0, 5, "author")
            conn.commit()
        finally:
            conn.close()
        family = self.get(f"/family?h={digest}")
        self.assertIn("Marked by you", family)
        self.assertIn(">author<", family)
        self.assertIn(f'/blob?h={digest}">', family)
        self.assertIn("HELPER", self.get("/browse?marked=1"))
        self.assertIn("LIB", self.get("/browse?q=LIB"))
        self.assertNotIn("A/HELPER", self.get("/browse?marked=1&q=LIB"))

    def test_a_decision_that_agrees_with_the_proposal_is_not_listed(self):
        digest = self.hash_of("A/HELPER.PAS")
        self.request("POST", "/decide", {"h": digest, "scope": "family", "value": "own", "back": "/"})
        self.assertNotIn("HELPER", self.get("/unproven"))

    def test_family_decision_covers_all_versions(self):
        first, second = self.hash_of("A/LIB.PAS"), self.hash_of("B/LIB.PAS")
        self.request("POST", "/decide", {"h": first, "scope": "family", "value": "group", "back": "/"})
        self.assertEqual(self.authorship(first)["authorship"], "group")
        self.assertEqual(self.authorship(second)["authorship"], "group")
        self.assertIn("Decided: Shared", self.get("/?tab=decided"))

    def lib_row(self, tab):
        rows = [r for r in self.get(f"/?tab={tab}").split("<tr") if ">LIB</a>" in r]
        self.assertEqual(len(rows), 1)
        return rows[0]

    def current(self, html):
        """The values of the decision buttons that are marked as the current decision."""
        return [m.group(1) for m in re.finditer(r'<button class="(\w+)[^"]*"[^>]*aria-current="true"', html)]

    def decide_one(self, name, scope, value):
        self.request("POST", "/decide", {"h": self.hash_of(name), "scope": scope, "value": value, "back": "/"})

    def test_the_queue_shows_how_a_lineage_was_decided_and_marks_that_button(self):
        self.assertEqual(self.current(self.lib_row("all")), [])
        self.decide_one("A/LIB.PAS", "family", "group")
        row = self.lib_row("decided")
        self.assertIn('<span class="chip decided group">Decided: Shared</span>', row)
        self.assertEqual(self.current(row), ["group"])
        self.decide_one("A/LIB.PAS", "family", "third_party")  # it can still be changed
        self.assertEqual(self.current(self.lib_row("decided")), ["third_party"])

    def test_versions_decided_differently_are_mixed_and_no_button_is_marked(self):
        self.decide_one("A/LIB.PAS", "version", "own")
        self.decide_one("B/LIB.PAS", "version", "third_party")
        row = self.lib_row("decided")
        self.assertIn("Decided: mixed", row)
        self.assertEqual(self.current(row), [])

    def test_a_lineage_decided_in_part_says_how_far_and_as_what(self):
        self.decide_one("A/LIB.PAS", "version", "group")
        row = self.lib_row("all")
        self.assertIn("1 of 2 decided (Shared)", row)
        self.assertEqual(self.current(row), [])

    def test_the_lineage_page_marks_the_decision_of_the_lineage_and_of_each_version(self):
        url = f"/family?h={self.hash_of('A/LIB.PAS')}"
        self.assertEqual(self.current(self.get(url)), [])
        self.decide_one("A/LIB.PAS", "version", "group")
        page = self.get(url)
        self.assertEqual(self.current(page), ["group"])  # that one version only
        self.assertIn("1 of 2 decided (Shared)", page)
        self.decide_one("B/LIB.PAS", "version", "group")
        page = self.get(url)
        self.assertEqual(self.current(page), ["group", "group", "group"])  # the lineage and both versions
        self.assertIn("Decided: Shared", page)

    def project(self, what, name="", path="D/NOHINT.PAS"):
        return self.request("POST", "/project", {"h": self.hash_of(path), "what": what, "name": name})

    def test_a_program_lineage_can_be_named_excluded_and_taken_back(self):
        url = f"/family?h={self.hash_of('D/NOHINT.PAS')}"
        page = self.get(url)
        self.assertIn('action="/project"', page)
        self.assertIn("Exported under its lineage name", page)
        self.assertNotIn('value="clear">Take back', page)

        response, _ = self.project("name", "My <b>Tool")
        self.assertEqual((response.status, response.getheader("Location")), (303, url))
        page = self.get(url)
        self.assertIn("Named by you", page)
        self.assertIn("My &lt;b&gt;Tool", page)
        self.assertNotIn("<b>Tool", page)
        self.assertIn('value="clear">Take back', page)

        self.project("exclude")
        self.assertIn("Not exported as a project", self.get(url))
        self.project("clear")
        self.assertIn("Exported under its lineage name", self.get(url))

    def test_a_lineage_of_a_unit_has_no_project_card_and_bad_input_is_refused(self):
        self.assertNotIn('action="/project"', self.get(f"/family?h={self.hash_of('A/LIB.PAS')}"))
        self.assertEqual(self.project("name", "X", path="A/LIB.PAS")[0].status, 400)
        self.assertEqual(self.project("name", "a/b")[0].status, 400)
        self.assertEqual(self.project("delete")[0].status, 400)

    def test_different_choices_are_shown_on_the_page(self):
        digest = self.hash_of("D/NOHINT.PAS")
        self.project("name", "One")
        conn = connect(self.ws)
        try:
            conn.execute("INSERT INTO family_member(family_id, hash, seq, best_date, date_ok, date_source) "
                         "SELECT family_id, ?, 2, NULL, 0, 'none' FROM family_member WHERE hash=?", ("f" * 64, digest))
            conn.execute("INSERT INTO blob(hash, size, depth, kind) VALUES (?, 1, 0, 'source')", ("f" * 64,))
            conn.execute("INSERT INTO pascal_module(hash, decl_kind, decl_name, uses) VALUES (?, 'program', 'NOHINT', '[]')", ("f" * 64,))
            conn.execute("INSERT INTO project_choice VALUES (?, 'Two', 0, 'now')", ("f" * 64,))
            conn.commit()
        finally:
            conn.close()
        page = self.get(f"/family?h={digest}")
        self.assertIn("different choices", page)
        self.assertIn("One", page)
        self.assertIn("Two", page)

    def test_split_and_merge_and_persist(self):
        first, second = self.hash_of("A/LIB.PAS"), self.hash_of("B/LIB.PAS")

        def lineages():
            conn = connect(self.ws)
            try:
                return conn.execute("SELECT COUNT(*) FROM family WHERE name='LIB'").fetchone()[0]
            finally:
                conn.close()

        self.assertEqual(lineages(), 1)
        self.request("POST", "/split", {"h": second})
        self.assertEqual(lineages(), 2)
        conn = connect(self.ws)
        classify(conn, self.ws, CONFIG, log=QUIET)
        conn.close()
        self.assertEqual(lineages(), 2)
        self.request("POST", "/merge", {"a": first, "b": second})
        self.assertEqual(lineages(), 1)

    def test_date_decision_changes_order(self):
        first, second = self.hash_of("A/LIB.PAS"), self.hash_of("B/LIB.PAS")
        self.request("POST", "/date", {"h": second, "date": "1990-01-01"})
        self.request("POST", "/date", {"h": first, "date": "1995-06-01"})
        conn = connect(self.ws)
        try:
            order = [r["hash"] for r in conn.execute("SELECT hash FROM family_member ORDER BY seq")
                     if r["hash"] in (first, second)]
        finally:
            conn.close()
        self.assertEqual(order, [second, first])
        response, _ = self.request("POST", "/date", {"h": first, "date": "kaputt"})
        self.assertEqual(response.status, 400)

    def test_archive_content_is_escaped(self):
        digest = self.hash_of("C/XSS.PAS")
        for path in (f"/blob?h={digest}", f"/family?h={digest}", "/browse?q=EVIL", "/?tab=all"):
            page = self.get(path)
            self.assertNotIn("<script>alert", page)
            self.assertNotIn("<img src=x", page)
            self.assertNotIn("<b>EVIL", page)
        page = self.get(f"/blob?h={digest}")
        self.assertIn("&lt;script&gt;alert(1)", page)

    def test_source_with_escape_codes_is_shown_as_text(self):
        page = self.get(f"/blob?h={self.hash_of('C/CODES.PAS')}")
        self.assertIn('<pre class="file" data-hash=', page)
        self.assertNotIn('<pre class="ansi">', page)
        self.assertIn("PROGRAM CODES;", page)

    def test_ansi_art_and_colored_text_stay_ansi(self):
        for name in ("C/ART.ANS", "C/NOTE.TXT"):
            self.assertIn('<pre class="ansi">', self.get(f"/blob?h={self.hash_of(name)}"), name)

    def test_ansi_with_sauce_record_shows_as_art_in_the_ui(self):
        page = self.get(f"/blob?h={self.hash_of('C/SAUCE.ANS')}")
        self.assertIn('<pre class="ansi">', page)
        self.assertNotIn("No preview", page)

    def test_any_location_name_can_reveal_the_format(self):
        page = self.get(f"/blob?h={self.hash_of('C/A-SCREEN.BIN')}")
        self.assertIn('<pre class="ansi">', page)
        self.assertIn("<h1>A-SCREEN.BIN", page)

    def set_mtime(self, rel, year):
        """Only for tests: changes a source file's date and rebuilds the catalog from it."""
        stamp = datetime(year, 6, 15, 12, 0).timestamp()
        os.utime(self.tmp / "src" / rel, (stamp, stamp))

    def rescan(self):
        conn = connect(self.ws)
        scan_source(conn, self.ws, "t", self.tmp / "src", log=QUIET)
        process_all(conn, self.ws, CONFIG, log=QUIET)
        classify(conn, self.ws, CONFIG, log=QUIET)
        conn.close()

    def member_date(self, name):
        conn = connect(self.ws)
        try:
            return conn.execute(
                """SELECT m.best_date, m.date_ok, m.date_source FROM family_member m JOIN location l ON l.hash=m.hash
                   WHERE l.logical_path=?""",
                (name,),
            ).fetchone()
        finally:
            conn.close()

    def test_notice_year_is_a_marked_fallback_without_timestamp(self):
        self.set_mtime("C/FOREIGN.PAS", 1980)
        self.rescan()
        row = self.member_date("C/FOREIGN.PAS")
        self.assertEqual((row["best_date"][:4], row["date_ok"], row["date_source"]), ("1990", 1, "notice"))
        page = self.get(f"/family?h={self.hash_of('C/FOREIGN.PAS')}")
        self.assertIn("~1990", page)
        self.assertIn("from notice", page)

    def test_timestamp_wins_over_notice_year(self):
        self.set_mtime("C/FOREIGN.PAS", 1995)
        self.rescan()
        row = self.member_date("C/FOREIGN.PAS")
        self.assertEqual((row["best_date"][:4], row["date_source"]), ("1995", "file"))

    def test_manual_date_wins_over_everything(self):
        self.set_mtime("C/FOREIGN.PAS", 1980)
        self.rescan()
        digest = self.hash_of("C/FOREIGN.PAS")
        self.request("POST", "/date", {"h": digest, "date": "1993-02-01"})
        row = self.member_date("C/FOREIGN.PAS")
        self.assertEqual((row["best_date"][:4], row["date_source"]), ("1993", "manual"))

    def test_without_any_hint_a_version_stays_undated(self):
        self.set_mtime("D/NOHINT.PAS", 1980)
        self.rescan()
        row = self.member_date("D/NOHINT.PAS")
        self.assertEqual((row["date_ok"], row["date_source"]), (0, "none"))
        self.assertIn("NOHINT", self.get("/?tab=all&when=undated"))

    def test_estimated_version_sorts_after_exact_dates_of_its_year(self):
        exact = "\r\n".join(["PROGRAM SAMEYEAR;", "{ line a }", "{ line b }", "{ line c }", "BEGIN", "END."])
        noted = "\r\n".join(["PROGRAM SAMEYEAR;", "{ (c) 1995 by Jane Doe }", "{ line a }", "{ line b }", "{ line c }", "BEGIN", "END."])
        (self.tmp / "src" / "C" / "E1.PAS").write_text(noted)
        (self.tmp / "src" / "C" / "E2.PAS").write_text(exact)
        self.set_mtime("C/E1.PAS", 1980)
        self.set_mtime("C/E2.PAS", 1995)
        self.rescan()
        conn = connect(self.ws)
        try:
            order = [r["date_source"] for r in conn.execute(
                """SELECT m.date_source FROM family f JOIN family_member m ON m.family_id=f.id
                   WHERE f.name='SAMEYEAR' ORDER BY m.seq"""
            )]
        finally:
            conn.close()
        self.assertEqual(order, ["file", "notice"])

    def test_review_list_filters_by_year_and_keeps_the_filter(self):
        self.set_mtime("C/FOREIGN.PAS", 1991)
        self.rescan()
        page = self.get("/?tab=all&from=1991&to=1991")
        self.assertIn("FOREIGN", page)
        self.assertNotIn(">LIB<", page)
        self.assertIn("from=1991", page.split('class="tabs"')[1].split("</div>")[0])
        self.assertIn('class="year', page)

    def test_review_list_filters_several_years(self):
        self.set_mtime("A/LIB.PAS", 1994)
        self.set_mtime("B/LIB.PAS", 1996)
        self.rescan()
        page = self.get("/?tab=all&when=several")
        self.assertIn(">LIB<", page)
        self.assertIn("1994–96", page)
        self.assertNotIn("FOREIGN", page)

    def test_files_can_be_filtered_by_year(self):
        self.set_mtime("C/PAGE.HTM", 1992)
        self.rescan()
        page = self.get("/browse?from=1992&to=1992")
        self.assertIn("PAGE.HTM", page)
        self.assertNotIn("LIB.PAS", page)
        self.assertIn('class="year', self.get("/browse"))

    def test_nonsense_year_filter_is_ignored(self):
        self.assertIn("LIB", self.get("/?tab=all&from=<script>&when=evil"))
        self.assertNotIn("<script>", self.get("/?tab=all&from=<script>&when=evil").split("</head>")[1])

    def test_lists_offer_a_preview_pane(self):
        digest = self.hash_of("A/LIB.PAS")
        for path in ("/?tab=all", "/browse?q=LIB", f"/family?h={digest}"):
            page = self.get(path)
            self.assertIn('id="preview-pane"', page, path)
            self.assertIn("data-preview=", page, path)

    def test_preview_fragment_shows_file_without_page_shell(self):
        digest = self.hash_of("C/XSS.PAS")
        fragment = self.get(f"/preview?h={digest}")
        self.assertNotIn("<html", fragment)
        self.assertIn("XSS.PAS", fragment)
        self.assertIn(f"/blob?h={digest}", fragment)
        self.assertNotIn("<script>alert", fragment)
        self.assertIn("&lt;script&gt;alert(1)", fragment)

    def test_preview_fragment_rejects_bad_hash(self):
        self.assertEqual(self.request("GET", "/preview?h=nonsense")[0].status, 400)

    def test_queue_previews_the_newest_version(self):
        conn = connect(self.ws)
        try:
            newest = conn.execute(
                """SELECT m.hash FROM family f JOIN family_member m ON m.family_id=f.id
                   WHERE f.name='LIB' ORDER BY m.seq DESC LIMIT 1"""
            ).fetchone()["hash"]
        finally:
            conn.close()
        self.assertIn(f'data-preview="{newest}"', self.get("/?tab=all&q=LIB"))

    def test_csp_allows_only_same_origin_fetch(self):
        response, _ = self.request("GET", "/")
        self.assertIn("connect-src 'self'", response.getheader("Content-Security-Policy"))

    def test_raw_never_serves_html(self):
        digest = self.hash_of("C/PAGE.HTM")
        response, data = self.request("GET", f"/raw?h={digest}")
        self.assertEqual(response.status, 415)
        self.assertNotIn(b"alert(4)", data)

    def test_security_headers(self):
        response, _ = self.request("GET", "/")
        csp = response.getheader("Content-Security-Policy")
        self.assertIn("default-src 'none'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")

    def test_foreign_host_is_rejected(self):
        response, _ = self.request("GET", "/", host="evil.example")
        self.assertEqual(response.status, 403)

    def test_cross_site_post_changes_nothing(self):
        digest = self.hash_of("A/HELPER.PAS")
        form = {"h": digest, "scope": "version", "value": "own", "back": "/"}
        for origin in ("http://evil.example", None):
            response, _ = self.request("POST", "/decide", form, origin=origin)
            self.assertEqual(response.status, 403)
        self.assertEqual(self.authorship(digest)["authorship"], "likely_own")

    def test_browser_form_post_is_accepted(self):
        """This is how a real browser submits a form, even with Origin: null."""
        digest = self.hash_of("A/HELPER.PAS")
        form = {"h": digest, "scope": "version", "value": "own", "back": "/"}
        response, _ = self.request("POST", "/decide", form, origin="null", fetch_site="same-origin")
        self.assertEqual(response.status, 303)
        self.assertEqual(self.authorship(digest)["authorship"], "own")

    def test_cross_site_browser_post_is_rejected_even_with_matching_origin(self):
        digest = self.hash_of("A/HELPER.PAS")
        form = {"h": digest, "scope": "version", "value": "own", "back": "/"}
        for site in ("cross-site", "same-site", "none"):
            response, _ = self.request("POST", "/decide", form, fetch_site=site)
            self.assertEqual(response.status, 403)
        self.assertEqual(self.authorship(digest)["authorship"], "likely_own")

    def test_referrer_policy_keeps_origin_header_working(self):
        response, _ = self.request("GET", "/")
        self.assertEqual(response.getheader("Referrer-Policy"), "same-origin")

    def test_redirect_stays_local(self):
        digest = self.hash_of("A/HELPER.PAS")
        for target in ("https://evil.example/", "//evil.example/", "/\\evil.example"):
            response, _ = self.request("POST", "/decide", {"h": digest, "scope": "version", "value": "own", "back": target})
            self.assertEqual(response.status, 303)
            self.assertTrue(response.getheader("Location").startswith("/?"), response.getheader("Location"))

    def test_bad_input_gives_400(self):
        self.assertEqual(self.request("GET", "/blob?h=../../etc/passwd")[0].status, 400)
        self.assertEqual(self.request("GET", "/raw?h=zzz")[0].status, 400)
        digest = self.hash_of("A/HELPER.PAS")
        self.assertEqual(self.request("POST", "/decide", {"h": digest, "value": "boss", "back": "/"})[0].status, 400)

    def test_export_import_roundtrip_into_new_catalog(self):
        digest = self.hash_of("A/HELPER.PAS")
        self.request("POST", "/decide", {"h": digest, "scope": "family", "value": "group", "note": "Mitautor", "back": "/"})
        target = self.tmp / "decisions.json"
        conn = connect(self.ws)
        self.assertEqual(export_decisions(conn, target), 1)
        conn.close()
        self.assertNotIn("FUNCTION", target.read_text(encoding="utf-8"))

        fresh = self.tmp / "ws2"
        conn = connect(fresh)
        scan_source(conn, fresh, "t", self.tmp / "src", log=QUIET)
        process_all(conn, fresh, CONFIG, log=QUIET)
        import_decisions(conn, target, fresh)
        classify(conn, fresh, CONFIG, log=QUIET)
        row = conn.execute("SELECT authorship, proposal FROM blob WHERE hash=?", (digest,)).fetchone()
        conn.close()
        self.assertEqual((row["authorship"], row["proposal"]), ("group", "likely_own"))


    # ---- Annotations (ADR-0011) ----

    def text_of(self, digest):
        from kurator.preview import decode_text
        from kurator.scan import blob_path

        return decode_text(blob_path(self.ws, digest).read_bytes())

    def annotate(self, digest, phrase, meaning="owner", **extra):
        text = self.text_of(digest)
        start = text.index(phrase)
        form = {"h": digest, "start": start, "end": start + len(phrase), "meaning": meaning, "back": "/"}
        return self.request("POST", "/annotate", {**form, **extra})

    def stored_annotations(self, digest):
        conn = connect(self.ws)
        try:
            return [dict(r) for r in annotations_of(conn, digest)]
        finally:
            conn.close()

    def test_text_preview_offers_marking(self):
        digest = self.hash_of("A/LIB.PAS")
        for page in (self.get(f"/blob?h={digest}"), self.get(f"/preview?h={digest}")):
            self.assertIn(f'<pre class="file" data-hash="{digest}">', page)
            self.assertIn('action="/annotate"', page)
            # The form comes first, so it stays in reach however long the text is.
            self.assertLess(page.index('action="/annotate"'), page.index('<pre class="file"'))
            for meaning in ("owner", "author", "year", "licence", "origin"):
                self.assertIn(f'<option value="{meaning}">', page)

    def test_formats_without_plain_text_offer_no_marking(self):
        for name in ("C/ART.ANS", "C/A-SCREEN.BIN"):
            self.assertNotIn("/annotate", self.get(f"/preview?h={self.hash_of(name)}"), name)

    def test_marking_is_stored_and_highlighted(self):
        digest = self.hash_of("A/LIB.PAS")
        response, _ = self.annotate(digest, "Jane Doe", "author")
        self.assertEqual(response.status, 303)
        (row,) = self.stored_annotations(digest)
        self.assertEqual((row["text"], row["meaning"]), ("Jane Doe", "author"))
        page = self.get(f"/blob?h={digest}")
        self.assertIn("Jane Doe</mark>", page)
        self.assertIn('class="note note-author"', page)
        self.assertIn(f'action="/unannotate"', page)
        # Form and list share one bar above the text, so both stay in view.
        self.assertLess(page.index('class="mark-tools"'), page.index('action="/unannotate"'))
        self.assertLess(page.index('action="/unannotate"'), page.index('<pre class="file"'))

    def test_highlighting_keeps_the_text_intact_with_overlaps(self):
        import re
        from html import unescape

        digest = self.hash_of("A/LIB.PAS")
        self.annotate(digest, "(c) 1995 by Jane Doe", "origin")
        self.annotate(digest, "1995", "year")
        self.annotate(digest, "by Jane", "author")
        page = self.get(f"/preview?h={digest}")
        body = re.search(r'<pre class="file"[^>]*>(.*?)</pre>', page, re.S).group(1)
        self.assertEqual(unescape(re.sub(r"</?mark[^>]*>", "", body)), self.text_of(digest))

    def test_marking_rejects_bad_input_and_saves_nothing(self):
        digest = self.hash_of("A/LIB.PAS")
        size = len(self.text_of(digest))
        for form in (
            {"start": 5, "end": 5}, {"start": 8, "end": 4}, {"start": -1, "end": 3}, {"start": 0, "end": size + 1},
            {"start": "x", "end": 3}, {"start": 0, "end": 3, "meaning": "colour"},
        ):
            base = {"h": digest, "start": 0, "end": 3, "meaning": "owner", "back": "/"}
            response, _ = self.request("POST", "/annotate", {**base, **form})
            self.assertEqual(response.status, 400, form)
        self.assertEqual(self.stored_annotations(digest), [])

    def test_marking_needs_same_origin(self):
        digest = self.hash_of("A/LIB.PAS")
        form = {"h": digest, "start": 0, "end": 3, "meaning": "owner", "back": "/"}
        self.assertEqual(self.request("POST", "/annotate", form, origin="http://evil.example")[0].status, 403)
        self.assertEqual(self.request("POST", "/annotate", form, fetch_site="cross-site")[0].status, 403)
        self.assertEqual(self.stored_annotations(digest), [])

    def test_marked_text_is_escaped(self):
        digest = self.hash_of("C/XSS.PAS")
        self.annotate(digest, "<script>alert(1)</script>", "origin")
        self.annotate(digest, "<img src=x onerror=alert(2)>", "author")
        for page in (self.get(f"/blob?h={digest}"), self.get(f"/preview?h={digest}")):
            self.assertNotIn("<script>alert", page)
            self.assertNotIn("<img src=x", page)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)

    def test_marking_can_be_removed_but_only_for_its_own_content(self):
        digest, other = self.hash_of("A/LIB.PAS"), self.hash_of("A/HELPER.PAS")
        self.annotate(digest, "Jane Doe", "author")
        (row,) = self.stored_annotations(digest)
        self.request("POST", "/unannotate", {"h": other, "id": row["id"], "back": "/"})
        self.assertEqual(len(self.stored_annotations(digest)), 1)
        response, _ = self.request("POST", "/unannotate", {"h": digest, "id": row["id"], "back": "/"})
        self.assertEqual(response.status, 303)
        self.assertEqual(self.stored_annotations(digest), [])

    def test_markings_travel_through_export_and_import_without_their_text(self):
        digest = self.hash_of("A/LIB.PAS")
        self.annotate(digest, "(c) 1995", "author")
        self.annotate(digest, "1995", "year")
        target = self.tmp / "decisions.json"
        conn = connect(self.ws)
        export_decisions(conn, target)
        conn.close()
        self.assertNotIn("(c) 1995", target.read_text(encoding="utf-8"))

        fresh = self.tmp / "ws2"
        conn = connect(fresh)
        scan_source(conn, fresh, "t", self.tmp / "src", log=QUIET)
        process_all(conn, fresh, CONFIG, log=QUIET)
        report = import_decisions(conn, target, fresh)
        self.assertEqual((sum(report.taken.values()), sum(report.skipped.values())), (2, 0))
        classify(conn, fresh, CONFIG, log=QUIET)
        proposal = conn.execute("SELECT proposal FROM blob WHERE hash=?", (digest,)).fetchone()["proposal"]
        source = conn.execute("SELECT date_source FROM family_member WHERE hash=?", (digest,)).fetchone()["date_source"]
        conn.close()
        self.assertEqual((proposal, source), ("third_party", "marked"))

    def test_import_before_scanning_reports_what_it_skipped(self):
        digest = self.hash_of("A/LIB.PAS")
        self.annotate(digest, "1995", "year")
        target = self.tmp / "decisions.json"
        conn = connect(self.ws)
        export_decisions(conn, target)
        conn.close()
        empty = self.tmp / "ws3"
        conn = connect(empty)
        report = import_decisions(conn, target, empty)
        self.assertEqual((sum(report.taken.values()), report.skipped["annotations"]), (0, 1))
        conn.close()

    def test_markings_survive_recalculation(self):
        digest = self.hash_of("A/LIB.PAS")
        self.annotate(digest, "Jane Doe", "author")
        conn = connect(self.ws)
        classify(conn, self.ws, CONFIG, log=QUIET)
        conn.close()
        self.assertEqual(len(self.stored_annotations(digest)), 1)

    def test_author_marking_proposes_authorship_and_beats_the_heuristic(self):
        digest = self.hash_of("A/LIB.PAS")
        self.assertEqual(self.authorship(digest)["proposal"], "own")
        self.annotate(digest, "(c) 1995", "author")
        self.assertEqual(self.authorship(digest)["proposal"], "third_party")
        conn = connect(self.ws)
        classify(conn, self.ws, CONFIG, log=QUIET)
        conn.close()
        self.assertEqual(self.authorship(digest)["proposal"], "third_party")
        (row,) = self.stored_annotations(digest)
        self.request("POST", "/unannotate", {"h": digest, "id": row["id"], "back": "/"})
        self.assertEqual(self.authorship(digest)["proposal"], "own")

    def test_owner_marking_in_a_file_without_notice_proposes_authorship(self):
        digest = self.hash_of("A/HELPER.PAS")
        self.assertEqual(self.authorship(digest)["proposal"], "likely_own")
        self.annotate(digest, "no hint here", "owner")
        self.assertEqual(self.authorship(digest)["proposal"], "third_party")
        (row,) = self.stored_annotations(digest)
        self.request("POST", "/unannotate", {"h": digest, "id": row["id"], "back": "/"})
        self.assertEqual(self.authorship(digest)["proposal"], "likely_own")

    def test_marking_never_overrides_a_human_decision(self):
        digest = self.hash_of("A/LIB.PAS")
        self.request("POST", "/decide", {"h": digest, "scope": "one", "value": "group", "back": "/"})
        self.annotate(digest, "(c) 1995", "author")
        row = self.authorship(digest)
        self.assertEqual((row["authorship"], row["proposal"]), ("group", "third_party"))

    def test_origin_marking_does_not_change_authorship(self):
        digest = self.hash_of("A/LIB.PAS")
        self.annotate(digest, "(c) 1995", "origin")
        self.assertEqual(self.authorship(digest)["proposal"], "own")

    def family_date(self, digest):
        conn = connect(self.ws)
        try:
            row = conn.execute("SELECT best_date, date_source FROM family_member WHERE hash=?", (digest,)).fetchone()
            return row["best_date"][:4], row["date_source"]
        finally:
            conn.close()

    def test_year_marking_dates_the_version(self):
        digest = self.hash_of("A/LIB.PAS")
        self.assertEqual(self.family_date(digest)[1], "file")
        self.annotate(digest, "1995", "year")
        self.assertEqual(self.family_date(digest), ("1995", "marked"))
        self.assertIn("~1995 marked", self.get(f"/family?h={digest}"))
        conn = connect(self.ws)
        classify(conn, self.ws, CONFIG, log=QUIET)
        conn.close()
        self.assertEqual(self.family_date(digest), ("1995", "marked"))
        (row,) = self.stored_annotations(digest)
        self.request("POST", "/unannotate", {"h": digest, "id": row["id"], "back": "/"})
        self.assertEqual(self.family_date(digest)[1], "file")

    def test_year_marking_loses_against_a_date_set_by_hand(self):
        digest = self.hash_of("A/LIB.PAS")
        self.request("POST", "/date", {"h": digest, "date": "1996-03-04"})
        self.annotate(digest, "1995", "year")
        self.assertEqual(self.family_date(digest), ("1996", "manual"))

    def test_year_marking_without_a_year_is_rejected(self):
        digest = self.hash_of("A/LIB.PAS")
        self.assertEqual(self.annotate(digest, "Jane Doe", "year")[0].status, 400)
        self.assertEqual(self.stored_annotations(digest), [])

    # ---- Rules from markings (ADR-0012) ----

    def make_rule(self, pattern="(c) <n> by", meaning="licence"):
        response, _ = self.request("POST", "/rule-create", {"pattern": pattern, "meaning": meaning})
        self.assertEqual(response.status, 303)
        return int(response.getheader("Location").split("id=")[1])

    def rule_hit_hashes(self, rule_id):
        import re

        return re.findall(r'name="h" value="([0-9a-f]{64})"', self.get(f"/rule?id={rule_id}"))

    def test_rule_dialog_derives_a_pattern_and_counts_hits(self):
        self.annotate(self.hash_of("C/FOREIGN.PAS"), "(c) 1990 by", "licence")
        (note,) = self.stored_annotations(self.hash_of("C/FOREIGN.PAS"))
        page = self.get(f"/rule-new?a={note['id']}&n=1")
        self.assertIn('value="(c) &lt;n&gt; by"', page)
        self.assertIn('<span class="mono">&lt;n&gt;</span> matches any number', page)
        self.assertIn("3 contents", page)
        self.assertIn("A/LIB.PAS", page)
        self.assertIn('value="(c) 1990 by"', self.get(f"/rule-new?a={note['id']}"))
        self.assertEqual(self.request("GET", "/rule-new?a=99999")[0].status, 400)

    def test_rule_dialog_previews_an_edited_pattern(self):
        self.annotate(self.hash_of("C/FOREIGN.PAS"), "(c) 1990 by", "licence")
        (note,) = self.stored_annotations(self.hash_of("C/FOREIGN.PAS"))
        page = self.get(f"/rule-new?a={note['id']}&pattern=Jane+Doe&meaning=author")
        self.assertIn("2 contents", page)
        self.assertIn("at least", self.get(f"/rule-new?a={note['id']}&pattern=ab"))

    def test_rule_lists_pending_hits_escaped(self):
        rule_id = self.make_rule()
        page = self.get(f"/rule?id={rule_id}")
        self.assertIn("LIB.PAS", page)
        self.assertIn("&lt;img src=x onerror=alert(2)&gt;", page)
        self.assertNotIn("<img src=x", page)
        self.assertEqual(len(self.rule_hit_hashes(rule_id)), 4)
        self.assertIn("(c) &lt;n&gt; by", self.get("/rules"))

    def test_confirming_creates_markings_for_the_chosen_contents_only(self):
        rule_id = self.make_rule()
        first, second = self.hash_of("A/LIB.PAS"), self.hash_of("C/FOREIGN.PAS")
        response, _ = self.request("POST", "/rule-confirm", [("id", rule_id), ("h", first), ("h", second)])
        self.assertEqual(response.status, 303)
        self.assertEqual([n["text"] for n in self.stored_annotations(first)], ["(c) 1995 by"])
        self.assertEqual([n["text"] for n in self.stored_annotations(second)], ["(c) 1990 by"])
        self.assertEqual(self.stored_annotations(self.hash_of("B/LIB.PAS")), [])
        self.assertEqual(len(self.rule_hit_hashes(rule_id)), 2)

    def test_rejecting_hides_a_hit_until_restored(self):
        rule_id = self.make_rule()
        digest = self.hash_of("A/LIB.PAS")
        self.request("POST", "/rule-reject", [("id", rule_id), ("h", digest)])
        self.assertNotIn(digest, self.rule_hit_hashes(rule_id))
        self.assertEqual(self.stored_annotations(digest), [])
        self.request("POST", "/rule-restore", {"id": rule_id})
        self.assertIn(digest, self.rule_hit_hashes(rule_id))

    def test_deleting_a_rule(self):
        rule_id = self.make_rule()
        self.request("POST", "/rule-delete", {"id": rule_id})
        self.assertEqual(self.request("GET", f"/rule?id={rule_id}")[0].status, 400)

    def test_confirmed_author_markings_feed_authorship(self):
        rule_id = self.make_rule("(c) <n> by", "author")
        digest = self.hash_of("A/LIB.PAS")
        self.assertEqual(self.authorship(digest)["proposal"], "own")
        self.request("POST", "/rule-confirm", [("id", rule_id), ("h", digest)])
        self.assertEqual(self.authorship(digest)["proposal"], "third_party")

    def test_confirmed_year_markings_date_the_versions(self):
        rule_id = self.make_rule("(c) <n> by", "year")
        first, second = self.hash_of("A/LIB.PAS"), self.hash_of("B/LIB.PAS")
        self.request("POST", "/rule-confirm", [("id", rule_id), ("h", first), ("h", second)])
        self.assertEqual(self.family_date(first), ("1995", "marked"))
        self.assertEqual(self.family_date(second), ("1995", "marked"))

    def test_conflicting_rules_are_listed_apart(self):
        self.make_rule("(c) <n> by Jane Doe", "author")
        self.make_rule("(c) <n> by", "owner")
        page = self.get("/rules")
        self.assertIn("Conflicts", page)
        self.assertIn("LIB.PAS", page.split("Conflicts")[1])

    def test_rule_input_is_checked(self):
        self.assertEqual(self.request("POST", "/rule-create", {"pattern": "ab", "meaning": "owner"})[0].status, 400)
        self.assertEqual(self.request("POST", "/rule-create", {"pattern": "Borland", "meaning": "colour"})[0].status, 400)
        rule_id = self.make_rule()
        self.assertEqual(self.request("POST", "/rule-confirm", [("id", 9999), ("h", "a" * 64)])[0].status, 400)
        self.assertEqual(self.request("POST", "/rule-confirm", [("id", rule_id), ("h", "nonsense")])[0].status, 400)
        self.assertEqual(self.request("POST", "/rule-confirm", [("id", "x"), ("h", "a" * 64)])[0].status, 400)

    def test_rule_actions_need_same_origin(self):
        rule_id = self.make_rule()
        digest = self.hash_of("A/LIB.PAS")
        form = [("id", rule_id), ("h", digest)]
        self.assertEqual(self.request("POST", "/rule-confirm", form, origin="http://evil.example")[0].status, 403)
        self.assertEqual(self.request("POST", "/rule-delete", {"id": rule_id}, fetch_site="cross-site")[0].status, 403)
        self.assertEqual(self.stored_annotations(digest), [])

    def test_markings_offer_a_rule(self):
        digest = self.hash_of("A/LIB.PAS")
        self.annotate(digest, "(c) 1995", "licence")
        (note,) = self.stored_annotations(digest)
        self.assertIn(f"/rule-new?a={note['id']}", self.get(f"/blob?h={digest}"))
        self.assertIn('href="/rules"', self.get("/"))

    def test_rules_survive_recalculation(self):
        rule_id = self.make_rule()
        conn = connect(self.ws)
        classify(conn, self.ws, CONFIG, log=QUIET)
        conn.close()
        self.assertEqual(len(self.rule_hit_hashes(rule_id)), 4)


class EvidencePrompt(unittest.TestCase):
    """ADR-0013: a decision against the proposal asks for evidence first."""

    request, get, hash_of, authorship = ReviewCase.request, ReviewCase.get, ReviewCase.hash_of, ReviewCase.authorship

    def setUp(self):
        ReviewCase.setUp(self)
        self.config.require_evidence = True
        self.helper = self.hash_of("A/HELPER.PAS")  # proposal: likely_own

    def decide(self, digest, value, **extra):
        form = {"h": digest, "scope": "family", "value": value, "back": "/", **extra}
        response, _ = self.request("POST", "/decide", form)
        return response

    def effective(self, digest):
        return self.authorship(digest)["authorship"]

    def mark(self, digest, meaning):
        conn = connect(self.ws)
        text = decode_text(blob_path(self.ws, digest).read_bytes())
        add_annotation(conn, digest, text, 0, 5, meaning)
        conn.commit()
        conn.close()

    def test_a_decision_against_the_proposal_is_not_saved_but_asked_about(self):
        response = self.decide(self.helper, "third_party", note="mine")
        self.assertEqual(response.status, 303)
        self.assertTrue(response.getheader("Location").startswith("/decide-check?"))
        self.assertEqual(self.effective(self.helper), "likely_own")

    def test_the_question_names_the_proposal_and_offers_three_ways(self):
        location = self.decide(self.helper, "third_party", note="mine").getheader("Location")
        page = self.get(location)
        self.assertIn("Probably own", page)
        self.assertIn("Third-party", page)
        self.assertIn(f'href="/blob?h={self.helper}"', page)
        self.assertIn('name="confirmed" value="1"', page)
        self.assertIn('name="note" value="mine"', page)
        self.assertIn("Decide without evidence", page)
        self.assertIn('href="/"', page)

    def test_deciding_without_evidence_saves_the_decision(self):
        self.decide(self.helper, "third_party", confirmed="1")
        self.assertEqual(self.effective(self.helper), "third_party")

    def test_agreeing_decisions_need_no_question(self):
        self.decide(self.helper, "own")
        self.assertEqual(self.effective(self.helper), "own")

    def test_probably_own_is_not_agreed_with_by_group(self):
        self.assertTrue(self.decide(self.helper, "group").getheader("Location").startswith("/decide-check?"))

    def test_content_without_proposal_needs_no_question(self):
        digest = self.hash_of("D/NOHINT.PAS")
        self.assertIsNone(self.authorship(digest)["proposal"])
        self.decide(digest, "third_party")
        self.assertEqual(self.effective(digest), "third_party")

    def test_existing_evidence_makes_the_question_unnecessary(self):
        self.mark(self.helper, "owner")
        self.decide(self.helper, "third_party")
        self.assertEqual(self.effective(self.helper), "third_party")

    def test_a_year_marking_is_no_evidence_for_authorship(self):
        lib = self.hash_of("A/LIB.PAS")
        conn = connect(self.ws)
        text = decode_text(blob_path(self.ws, lib).read_bytes())
        start = text.index("1995")
        add_annotation(conn, lib, text, start, start + 4, "year")
        conn.commit()
        conn.close()
        self.assertTrue(self.decide(lib, "group").getheader("Location").startswith("/decide-check?"))

    def test_a_family_decision_asks_if_any_member_differs(self):
        first = self.hash_of("A/LIB.PAS")
        self.assertEqual(self.authorship(first)["proposal"], "own")
        self.assertEqual(self.authorship(self.hash_of("B/LIB.PAS"))["proposal"], "own")
        self.assertTrue(self.decide(first, "group").getheader("Location").startswith("/decide-check?"))

    def test_switched_off_decisions_are_saved_at_once(self):
        self.config.require_evidence = False
        self.decide(self.helper, "third_party")
        self.assertEqual(self.effective(self.helper), "third_party")

    def test_clearing_never_asks(self):
        self.decide(self.helper, "third_party", confirmed="1")
        self.decide(self.helper, "clear")
        self.assertEqual(self.effective(self.helper), "likely_own")

    def test_check_page_rejects_bad_input_and_foreign_back_addresses(self):
        for query in (f"h={self.helper}&value=boss&scope=family", "h=zz&value=own&scope=family"):
            response, _ = self.request("GET", f"/decide-check?{query}")
            self.assertEqual(response.status, 400, query)
        page = self.get(f"/decide-check?h={self.helper}&value=third_party&scope=family&back=//evil.example")
        self.assertNotIn("evil.example", page)

    def test_the_setting_is_on_unless_the_file_says_otherwise(self):
        self.assertTrue(Config().require_evidence)
        path = self.tmp / "kurator.toml"
        path.write_text("[review]\nrequire_evidence = false\n", encoding="utf-8")
        self.assertFalse(load_config(path).require_evidence)
        self.assertTrue(load_config(None).require_evidence)


class AiSuggestionPages(unittest.TestCase):
    """ADR-0015, ADR-0016: an open suggestion is shown beside the text, and the owner accepts or dismisses it."""

    request, get, hash_of, authorship = ReviewCase.request, ReviewCase.get, ReviewCase.hash_of, ReviewCase.authorship
    stored_annotations = ReviewCase.stored_annotations

    def setUp(self):
        ReviewCase.setUp(self)
        self.helper = self.hash_of("A/HELPER.PAS")  # "{ no hint here }" and no proposal of its own
        self.suggest(self.helper, "no hint here", reason="credit line")

    def suggest(self, digest, phrase, reason="r", status="open", model="m1"):
        text = decode_text(blob_path(self.ws, digest).read_bytes())
        start = text.index(phrase)
        quotes = [{"start": start, "end": start + len(phrase), "text": phrase}]
        conn = connect(self.ws)
        conn.execute(
            "INSERT OR REPLACE INTO ai_suggestion(hash, model, prompt_version, status, reason, quotes, created_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (digest, model, 1, status, reason, json.dumps(quotes), "2026-11-07T10:00:00"),
        )
        conn.commit()
        conn.close()

    def status(self, digest):
        conn = connect(self.ws)
        try:
            return conn.execute("SELECT status FROM ai_suggestion WHERE hash=?", (digest,)).fetchone()["status"]
        finally:
            conn.close()

    def post(self, path, **extra):
        form = {"h": self.helper, "model": "m1", "version": "1", "back": "/", **extra}
        return self.request("POST", path, form)

    def test_the_card_shows_value_reason_quote_and_both_buttons(self):
        for page in (self.get(f"/blob?h={self.helper}"), self.get(f"/preview?h={self.helper}")):
            self.assertIn("AI suggestion", page)
            self.assertIn('class="chip third_party">Third-party', page)
            self.assertIn("credit line", page)
            self.assertIn('action="/ai-accept"', page)
            self.assertIn('action="/ai-dismiss"', page)
            self.assertIn("note-ai", page)
            self.assertLess(page.index("AI suggestion"), page.index('<pre class="file"'))

    def test_the_value_follows_the_names_in_the_configuration(self):
        self.suggest(self.helper, "no hint here")
        self.config.names = [*self.config.names, "no hint here"]  # a new list: CONFIG itself stays as it is
        self.assertIn('class="chip own">Own', self.get(f"/blob?h={self.helper}"))

    def test_no_card_without_an_open_suggestion(self):
        other = self.hash_of("A/LIB.PAS")
        self.assertNotIn("AI suggestion", self.get(f"/blob?h={other}"))
        for status in ("dismissed", "accepted", "none", "unverified"):
            self.suggest(self.helper, "no hint here", status=status)
            self.assertNotIn("AI suggestion", self.get(f"/blob?h={self.helper}"), status)

    def test_accepting_makes_author_markings_and_updates_the_proposal(self):
        response, _ = self.post("/ai-accept")
        self.assertEqual(response.status, 303)
        (note,) = self.stored_annotations(self.helper)
        self.assertEqual((note["meaning"], note["text"]), ("author", "no hint here"))
        self.assertEqual(self.status(self.helper), "accepted")
        self.assertEqual(self.authorship(self.helper)["proposal"], "third_party")
        page = self.get(f"/blob?h={self.helper}")
        self.assertNotIn("AI suggestion", page)
        self.assertIn('class="note note-author"', page)

    def test_accepting_decides_nothing(self):
        self.post("/ai-accept")
        conn = connect(self.ws)
        try:
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM decision WHERE hash=?", (self.helper,)).fetchone()[0], 0)
        finally:
            conn.close()

    def test_dismissing_marks_nothing(self):
        self.post("/ai-dismiss")
        self.assertEqual(self.status(self.helper), "dismissed")
        self.assertEqual(self.stored_annotations(self.helper), [])
        self.assertNotIn("AI suggestion", self.get(f"/blob?h={self.helper}"))

    def test_a_suggestion_cannot_be_used_twice_and_bad_input_is_refused(self):
        self.assertEqual(self.post("/ai-accept")[0].status, 303)
        self.assertEqual(self.post("/ai-accept")[0].status, 400)
        self.assertEqual(self.post("/ai-dismiss")[0].status, 400)
        self.assertEqual(self.post("/ai-accept", h="zz")[0].status, 400)
        self.assertEqual(self.post("/ai-accept", version="x")[0].status, 400)

    def test_foreign_back_addresses_are_not_followed(self):
        self.suggest(self.helper, "no hint here")
        response, _ = self.post("/ai-dismiss", back="//evil.example/")
        self.assertNotIn("evil.example", response.getheader("Location"))

    def test_everything_from_the_model_and_the_archive_is_escaped(self):
        xss = self.hash_of("C/XSS.PAS")
        self.suggest(xss, "<script>alert(1)</script>", reason="<b>bold</b>")
        for page in (self.get(f"/blob?h={xss}"), self.get("/ai")):
            self.assertNotIn("<b>bold</b>", page)
            self.assertNotIn("<script>alert(1)</script>", page)
            self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)

    def test_the_list_page_shows_open_suggestions_and_counts(self):
        self.suggest(self.hash_of("A/LIB.PAS"), "Jane Doe", status="dismissed")
        page = self.get("/ai")
        self.assertIn(f'href="/blob?h={self.helper}"', page)
        self.assertIn("no hint here", page)
        self.assertIn("Third-party", page)
        self.assertIn("1 open", page)
        self.assertIn("1 dismissed", page)
        self.assertIn('href="/ai"', self.get("/"))

    def test_an_empty_list_says_so(self):
        self.post("/ai-dismiss")
        self.assertIn("No open suggestions", self.get("/ai"))


class AiAskCase(unittest.TestCase):
    """The button beside a file: ask the AI about this one file (ADR-0015)."""

    request, get, hash_of, authorship = ReviewCase.request, ReviewCase.get, ReviewCase.hash_of, ReviewCase.authorship

    def setUp(self):
        ReviewCase.setUp(self)
        self.helper = self.hash_of("A/HELPER.PAS")  # "{ no hint here }"
        self.seen = []
        stub = self

        class Provider(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                stub.seen.append(body)
                answer = json.dumps({"quotes": ["no hint here"], "reason": "stub"})
                data = json.dumps({"choices": [{"message": {"content": answer}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.stub = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        threading.Thread(target=self.stub.serve_forever, daemon=True).start()
        self.addCleanup(self.stub.server_close)
        self.addCleanup(self.stub.shutdown)
        self.port_of_stub = self.stub.server_address[1]

    def use_provider(self, **changes):
        values = dict(
            name="local", protocol="openai", base_url=f"http://127.0.0.1:{self.port_of_stub}/v1", model="m1",
            api_key_env=None, json_mode=True,
        )
        provider = Provider(**{**values, **changes})
        self.config.ai = AiSettings(provider="local", providers={"local": provider})

    def ask(self):
        return self.request("POST", "/ai-ask", {"h": self.helper})

    def stored(self):
        conn = connect(self.ws)
        try:
            return conn.execute("SELECT status FROM ai_suggestion WHERE hash=?", (self.helper,)).fetchall()
        finally:
            conn.close()

    def test_without_a_provider_there_is_no_button_and_asking_is_refused(self):
        self.assertNotIn("/ai-ask", self.get(f"/blob?h={self.helper}"))
        self.assertEqual(self.ask()[0].status, 400)
        self.assertEqual(self.seen, [])

    def test_the_button_says_what_is_sent_and_where(self):
        self.use_provider()
        for page in (self.get(f"/blob?h={self.helper}"), self.get(f"/preview?h={self.helper}")):
            self.assertIn("Ask AI about this file", page)
            self.assertIn('action="/ai-ask"', page)
            self.assertIn("data-ask", page)
            self.assertIn("characters of this file to 127.0.0.1", page)
            self.assertLess(page.index("Ask AI about this file"), page.index('<pre class="file"'))

    def test_asking_stores_a_suggestion_and_the_page_then_shows_the_card(self):
        self.use_provider()
        response, _ = self.ask()
        self.assertEqual(response.status, 303)
        location = response.getheader("Location")
        self.assertIn("aimsg=Suggestion+ready", location)
        self.assertEqual([r["status"] for r in self.stored()], ["open"])
        self.assertEqual(len(self.seen), 1)
        page = self.get(location)
        self.assertIn("Suggestion ready: 1 quote", page)
        self.assertIn("AI suggestion", page)
        self.assertNotIn("Ask AI about this file", page)

    def test_the_same_file_is_not_asked_twice(self):
        self.use_provider()
        self.ask()
        response, _ = self.ask()
        self.assertIn("Already+asked", response.getheader("Location"))
        self.assertEqual(len(self.seen), 1)

    def test_a_missing_key_is_a_message_and_nothing_is_sent(self):
        self.use_provider(api_key_env="KURATOR_TEST_KEY_NOT_SET")
        response, _ = self.ask()
        self.assertIn("KURATOR_TEST_KEY_NOT_SET", self.get(response.getheader("Location")))
        self.assertEqual((self.seen, self.stored()), ([], []))

    def test_a_finished_question_leaves_a_line_and_no_button(self):
        self.use_provider()
        conn = connect(self.ws)
        conn.execute(
            "INSERT INTO ai_suggestion(hash, model, prompt_version, status, reason, quotes, created_at) VALUES (?,?,?,?,?,?,?)",
            (self.helper, "m1", 1, "none", "", "[]", "2026-11-08T10:00:00"),
        )
        conn.commit()
        conn.close()
        page = self.get(f"/blob?h={self.helper}")
        self.assertIn("found no credit", page)
        self.assertNotIn("Ask AI about this file", page)

    def test_the_message_in_the_address_is_escaped(self):
        page = self.get(f"/blob?h={self.helper}&aimsg=%3Cscript%3Ealert(1)%3C/script%3E")
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", page)


class TidyPagesCase(unittest.TestCase):
    """ADR-0020: path rules propose a category folder, and the owner confirms the list."""

    request, get, hash_of, authorship = ReviewCase.request, ReviewCase.get, ReviewCase.hash_of, ReviewCase.authorship
    PATTERN = "C/**"

    def setUp(self):
        ReviewCase.setUp(self)
        self.config.tidy_rules = [{"pattern": self.PATTERN, "category": "System/C"}]
        self.foreign = self.hash_of("C/FOREIGN.PAS")
        self.note = self.hash_of("C/NOTE.TXT")
        self.evil = self.hash_of("C/<b>EVIL<b>.TXT")
        self.outside = self.hash_of("A/LIB.PAS")

    def post(self, path, hashes=(), **extra):
        form = {"n": "1", "pattern": self.PATTERN, "h": list(hashes), **extra}
        return self.request("POST", path, form)

    def placement(self, digest):
        conn = connect(self.ws)
        try:
            return conn.execute("SELECT folder, rel, basis FROM placement WHERE hash=?", (digest,)).fetchone()
        finally:
            conn.close()

    def test_the_list_page_shows_the_rules_with_their_numbers(self):
        page = self.get("/tidy")
        self.assertIn("C/**", page)
        self.assertIn("System/C", page)
        self.assertIn('href="/tidy-rule?n=1"', page)
        self.assertIn('href="/tidy"', self.get("/"))

    def test_without_rules_the_page_says_how_to_start(self):
        self.config.tidy_rules = []
        self.assertIn("No rules yet", self.get("/tidy"))

    def test_the_rule_page_groups_the_hits_by_kind_and_escapes_everything(self):
        page = self.get("/tidy-rule?n=1")
        self.assertIn(f'name="h" value="{self.foreign}"', page)
        self.assertNotIn(f'name="h" value="{self.outside}"', page)
        self.assertIn('action="/tidy-confirm"', page)
        self.assertIn('action="/tidy-reject"', page)
        self.assertIn("<h2>source", page)
        self.assertNotIn("<b>EVIL<b>", page)
        self.assertIn("&lt;b&gt;EVIL&lt;b&gt;", page)
        self.assertIn("System/C/FOREIGN.PAS", page)

    def test_the_pattern_and_category_are_escaped(self):
        self.config.tidy_rules = [{"pattern": "C/**", "category": "<i>x</i>"}]
        for page in (self.get("/tidy"), self.get("/tidy-rule?n=1")):
            self.assertNotIn("<i>x</i>", page)
            self.assertIn("&lt;i&gt;x&lt;/i&gt;", page)

    def test_confirming_places_the_checked_contents_and_says_how_many(self):
        response, _ = self.post("/tidy-confirm", [self.foreign, self.note])
        self.assertEqual(response.status, 303)
        for digest, rel in ((self.foreign, "FOREIGN.PAS"), (self.note, "NOTE.TXT")):
            row = self.placement(digest)
            self.assertEqual((row["folder"], row["rel"]), ("System/C", rel))
            self.assertIn("path rule C/**", row["basis"])
        self.assertIsNone(self.placement(self.evil))
        page = self.get(response.getheader("Location"))
        self.assertIn("2 placed", page)
        self.assertNotIn(f'name="h" value="{self.foreign}"', page)

    def test_contents_outside_the_list_are_skipped_and_said_so(self):
        response, _ = self.post("/tidy-confirm", [self.note, self.outside])
        self.assertIsNone(self.placement(self.outside))
        self.assertIn("1 skipped", self.get(response.getheader("Location")))

    def test_removing_hides_a_content_and_it_can_be_restored(self):
        self.post("/tidy-reject", [self.note])
        page = self.get("/tidy-rule?n=1")
        self.assertNotIn(f'name="h" value="{self.note}"', page)
        self.assertIn("Restore 1 removed", page)
        self.post("/tidy-restore")
        self.assertIn(f'name="h" value="{self.note}"', self.get("/tidy-rule?n=1"))

    def test_undo_takes_back_what_the_rule_placed(self):
        self.post("/tidy-confirm", [self.note])
        self.assertIn("Take back 1", self.get("/tidy-rule?n=1"))
        response, _ = self.post("/tidy-undo")
        self.assertIsNone(self.placement(self.note))
        self.assertIn("Took back 1 placements", self.get(response.getheader("Location")))

    def test_the_list_page_counts_open_placed_and_removed(self):
        self.post("/tidy-confirm", [self.note])
        self.post("/tidy-reject", [self.evil])
        page = self.get("/tidy")
        self.assertRegex(page, r"<td class=\"num\">1</td><td class=\"num\">1</td>")  # placed, removed

    def test_bad_input_is_refused(self):
        self.assertEqual(self.post("/tidy-confirm", [])[0].status, 400)
        self.assertEqual(self.post("/tidy-confirm", ["zz"])[0].status, 400)
        self.assertEqual(self.post("/tidy-confirm", [self.note], n="9")[0].status, 400)
        self.assertEqual(self.post("/tidy-confirm", [self.note], n="x")[0].status, 400)
        self.assertEqual(self.post("/tidy-confirm", [self.note], pattern="B/**")[0].status, 400)
        self.assertEqual(self.request("GET", "/tidy-rule?n=0")[0].status, 400)
        self.assertEqual(self.request("GET", "/tidy-rule")[0].status, 400)
        self.assertIsNone(self.placement(self.note))

    def test_a_rule_with_nothing_left_says_so(self):
        everything = [self.hash_of(p) for p in ("C/FOREIGN.PAS", "C/NOTE.TXT", "C/<b>EVIL<b>.TXT")]
        conn = connect(self.ws)
        rows = conn.execute("SELECT DISTINCT hash FROM location WHERE logical_path LIKE 'C/%'").fetchall()
        conn.close()
        self.post("/tidy-confirm", [r["hash"] for r in rows])
        self.assertIn("No open hits", self.get("/tidy-rule?n=1"))


class TidyPackagePagesCase(unittest.TestCase):
    """ADR-0020: a package proposes a folder from what it holds, and the owner confirms the list."""

    request, get, hash_of, authorship = ReviewCase.request, ReviewCase.get, ReviewCase.hash_of, ReviewCase.authorship

    def setUp(self):
        ReviewCase.setUp(self)
        self.lib = self.hash_of("A/LIB.PAS")
        self.helper = self.hash_of("A/HELPER.PAS")
        self.other = self.hash_of("B/LIB.PAS")

    PACKAGE = "/tidy-package?s=t&p=A%2F"

    def post(self, path, hashes=(), **extra):
        form = {"s": "t", "p": "A/", "h": list(hashes), **extra}
        return self.request("POST", path, form)

    def placement(self, digest):
        conn = connect(self.ws)
        try:
            return conn.execute("SELECT folder, rel, basis FROM placement WHERE hash=?", (digest,)).fetchone()
        finally:
            conn.close()

    def test_the_list_shows_packages_with_their_proposed_folder(self):
        page = self.get("/tidy-packages")
        self.assertIn('href="/tidy-package?s=t&amp;p=A%2F"', page)
        self.assertIn("Own/Projects/A", page)
        self.assertIn("Proposals by package", self.get("/tidy"))

    def test_the_package_page_lists_its_contents_with_the_path_they_would_get(self):
        page = self.get(self.PACKAGE)
        self.assertIn(f'name="h" value="{self.lib}"', page)
        self.assertIn(f'name="h" value="{self.helper}"', page)
        self.assertNotIn(f'name="h" value="{self.other}"', page)
        self.assertIn("Own/Projects/A/LIB.PAS", page)
        self.assertIn('action="/tidy-pkg-confirm"', page)

    def test_confirming_places_the_checked_contents_and_says_so(self):
        response, _ = self.post("/tidy-pkg-confirm", [self.lib])
        self.assertEqual(response.status, 303)
        row = self.placement(self.lib)
        self.assertEqual((row["folder"], row["rel"]), ("Own/Projects/A", "LIB.PAS"))
        self.assertIsNone(self.placement(self.helper))
        page = self.get(response.getheader("Location"))
        self.assertIn("1 placed", page)
        self.assertNotIn(f'name="h" value="{self.lib}"', page)

    def test_contents_of_other_packages_are_skipped(self):
        response, _ = self.post("/tidy-pkg-confirm", [self.helper, self.other])
        self.assertIsNone(self.placement(self.other))
        self.assertIn("1 skipped", self.get(response.getheader("Location")))

    def test_removing_restoring_and_taking_back(self):
        self.post("/tidy-pkg-reject", [self.helper])
        self.assertNotIn(f'name="h" value="{self.helper}"', self.get(self.PACKAGE))
        self.assertIn("Restore 1 removed", self.get(self.PACKAGE))
        self.post("/tidy-pkg-restore")
        self.assertIn(f'name="h" value="{self.helper}"', self.get(self.PACKAGE))
        self.post("/tidy-pkg-confirm", [self.lib])
        self.assertIn("Take back 1", self.get(self.PACKAGE))
        response, _ = self.post("/tidy-pkg-undo")
        self.assertIsNone(self.placement(self.lib))
        self.assertIn("Took back 1 placements", self.get(response.getheader("Location")))

    def test_a_package_without_a_proposal_shows_its_contents_but_cannot_be_confirmed(self):
        page = self.get("/tidy-package?s=t&p=D%2F")
        self.assertIn("No proposal", page)
        self.assertNotIn('action="/tidy-pkg-confirm"', page)
        nohint = self.hash_of("D/NOHINT.PAS")
        self.assertEqual(self.request("POST", "/tidy-pkg-confirm", {"s": "t", "p": "D/", "h": [nohint]})[0].status, 400)

    def test_an_unknown_or_finished_package_is_a_page_not_an_error(self):
        self.assertIn("Nothing left", self.get("/tidy-package?s=t&p=NOPE%2F"))

    def test_bad_input_is_refused(self):
        self.assertEqual(self.post("/tidy-pkg-confirm", [])[0].status, 400)
        self.assertEqual(self.post("/tidy-pkg-confirm", ["zz"])[0].status, 400)
        self.assertEqual(self.post("/tidy-pkg-confirm", [self.lib], p="NOPE/")[0].status, 400)
        self.assertEqual(self.request("POST", "/tidy-pkg-confirm", {"h": [self.lib]})[0].status, 400)
        self.assertEqual(self.request("GET", "/tidy-package")[0].status, 400)
        self.assertIsNone(self.placement(self.lib))

    def test_the_names_of_packages_are_escaped(self):
        conn = connect(self.ws)
        digest = hashlib.sha256(b"markup").hexdigest()
        conn.execute("INSERT INTO blob(hash, size, depth, kind, authorship) VALUES (?,?,?,?,?)", (digest, 6, 0, "source", "own"))
        conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, "t", "<i>x</i>/M.PAS", "M.PAS", None, 0, 0),
        )
        conn.commit()
        conn.close()
        for page in (self.get("/tidy-packages"), self.get("/tidy-package?s=t&p=%3Ci%3Ex%3C%2Fi%3E%2F")):
            self.assertNotIn("<i>x</i>", page)
            self.assertIn("&lt;i&gt;x&lt;/i&gt;", page)


class TidyLibraryPagesCase(unittest.TestCase):
    """ADR-0020: an own unit that several programs use is kept apart from the projects."""

    request, get, hash_of, authorship = ReviewCase.request, ReviewCase.get, ReviewCase.hash_of, ReviewCase.authorship

    def setUp(self):
        ReviewCase.setUp(self)
        self.a = self.hash_of("A/LIB.PAS")
        self.b = self.hash_of("B/LIB.PAS")
        for number in (1, 2):
            self.program(f"P/APP{number}.PAS", ["LIB", "<B>"])
        conn = connect(self.ws)
        seq = {r["hash"]: r["seq"] for r in conn.execute("SELECT hash, seq FROM family_member")}
        conn.close()
        self.first, self.second = sorted((self.a, self.b), key=lambda digest: seq[digest])  # the order of the lineage

    def program(self, path, uses):
        digest = hashlib.sha256(path.encode()).hexdigest()
        conn = connect(self.ws)
        conn.execute("INSERT INTO blob(hash, size, depth, kind, authorship) VALUES (?,?,?,?,?)", (digest, 5, 0, "source", "own"))
        conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, "t", path, path.rsplit("/", 1)[-1], None, 0, 0),
        )
        conn.execute("INSERT INTO pascal_module(hash, decl_kind, decl_name, uses) VALUES (?,?,?,?)", (digest, "program", path, json.dumps(uses)))
        conn.commit()
        conn.close()

    LIBRARY = "/tidy-library?n=LIB"

    def post(self, path, hashes=(), **extra):
        return self.request("POST", path, {"n": "LIB", "h": list(hashes), **extra})

    def placement(self, digest):
        conn = connect(self.ws)
        try:
            return conn.execute("SELECT folder, rel, basis FROM placement WHERE hash=?", (digest,)).fetchone()
        finally:
            conn.close()

    def test_the_list_shows_the_library_with_its_users_and_versions(self):
        page = self.get("/tidy-libraries")
        self.assertIn('href="/tidy-library?n=LIB"', page)
        self.assertIn("Own/Libraries/LIB", page)
        self.assertIn("Libraries", self.get("/tidy"))
        self.assertRegex(page, r'<td class="num">2</td><td class="num">2</td>')

    def test_the_library_page_lists_the_versions_in_numbered_folders(self):
        page = self.get(self.LIBRARY)
        for digest in (self.a, self.b):
            self.assertIn(f'name="h" value="{digest}"', page)
        self.assertIn("Own/Libraries/LIB/01/LIB.PAS", page)
        self.assertIn("Own/Libraries/LIB/02/LIB.PAS", page)
        self.assertLess(page.index(self.first), page.index(self.second))
        self.assertIn('action="/tidy-lib-confirm"', page)

    def test_confirming_places_the_checked_versions_and_says_so(self):
        response, _ = self.post("/tidy-lib-confirm", [self.second])
        self.assertEqual(response.status, 303)
        row = self.placement(self.second)
        self.assertEqual((row["folder"], row["rel"]), ("Own/Libraries/LIB", "02/LIB.PAS"))
        self.assertIsNone(self.placement(self.first))
        page = self.get(response.getheader("Location"))
        self.assertIn("1 placed", page)
        self.assertNotIn(f'name="h" value="{self.second}"', page)

    def test_the_number_of_a_version_does_not_change_when_another_is_placed(self):
        self.post("/tidy-lib-confirm", [self.first])
        self.assertIn("Own/Libraries/LIB/02/LIB.PAS", self.get(self.LIBRARY))

    def test_contents_that_are_not_versions_are_skipped(self):
        outside = self.hash_of("D/NOHINT.PAS")
        response, _ = self.post("/tidy-lib-confirm", [self.a, outside])
        self.assertIsNone(self.placement(outside))
        self.assertIn("1 skipped", self.get(response.getheader("Location")))

    def test_removing_restoring_and_taking_back(self):
        self.post("/tidy-lib-reject", [self.a])
        self.assertNotIn(f'name="h" value="{self.a}"', self.get(self.LIBRARY))
        self.assertIn("Restore 1 removed", self.get(self.LIBRARY))
        self.post("/tidy-lib-restore")
        self.assertIn(f'name="h" value="{self.a}"', self.get(self.LIBRARY))
        self.post("/tidy-lib-confirm", [self.b])
        self.assertIn("Take back 1", self.get(self.LIBRARY))
        response, _ = self.post("/tidy-lib-undo")
        self.assertIsNone(self.placement(self.b))
        self.assertIn("Took back 1 placements", self.get(response.getheader("Location")))

    def test_a_library_can_be_renamed_and_the_name_reset(self):
        self.assertEqual(self.post("/tidy-lib-rename", name="Core units")[0].status, 303)
        page = self.get(self.LIBRARY)
        self.assertIn("Own/Libraries/Core units/01/LIB.PAS", page)
        self.assertIn("Use the unit name", page)
        self.post("/tidy-lib-name-reset")
        self.assertIn("Own/Libraries/LIB/01/LIB.PAS", self.get(self.LIBRARY))

    def test_a_bad_library_name_is_refused(self):
        self.assertEqual(self.post("/tidy-lib-rename", name="a/b")[0].status, 400)
        self.assertEqual(self.post("/tidy-lib-rename", name="")[0].status, 400)

    def test_a_version_that_a_library_takes_is_no_longer_offered_with_its_project(self):
        page = self.get("/tidy-packages")
        self.assertNotIn(f'href="/tidy-package?s=t&amp;p=B%2F"', page)

    def test_an_unknown_or_finished_library_is_a_page_not_an_error(self):
        self.assertIn("Nothing left", self.get("/tidy-library?n=NOPE"))
        self.post("/tidy-lib-confirm", [self.a, self.b])
        self.assertIn("Nothing left", self.get(self.LIBRARY))

    def test_bad_input_is_refused(self):
        self.assertEqual(self.post("/tidy-lib-confirm", [])[0].status, 400)
        self.assertEqual(self.post("/tidy-lib-confirm", ["zz"])[0].status, 400)
        self.assertEqual(self.post("/tidy-lib-confirm", [self.a], n="NOPE")[0].status, 400)
        self.assertEqual(self.request("POST", "/tidy-lib-confirm", {"h": [self.a]})[0].status, 400)
        self.assertEqual(self.request("GET", "/tidy-library")[0].status, 400)
        self.assertIsNone(self.placement(self.a))

    def test_names_from_the_catalog_are_escaped(self):
        conn = connect(self.ws)
        digest = hashlib.sha256(b"markup unit").hexdigest()
        conn.execute("INSERT INTO blob(hash, size, depth, kind, authorship) VALUES (?,?,?,?,?)", (digest, 11, 0, "source", "own"))
        conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, "t", "U/<B>.PAS", "<B>.PAS", None, 0, 0),
        )
        conn.commit()
        conn.close()
        for page in (self.get("/tidy-libraries"), self.get("/tidy-library?n=%3CB%3E")):
            self.assertNotIn("<B>", page)
            self.assertIn("&lt;B&gt;", page)


class TidyNamesPagesCase(unittest.TestCase):
    """ADR-0021: names and publishers chosen in the review."""

    request, get, hash_of, authorship = ReviewCase.request, ReviewCase.get, ReviewCase.hash_of, ReviewCase.authorship
    PACKAGE = "/tidy-package?s=t&p=A%2F"

    def setUp(self):
        ReviewCase.setUp(self)
        self.config.publishers = {"Borland": ["Borland International"]}

    def post(self, path, **form):
        return self.request("POST", path, form)

    def add_content(self, path, authorship="third_party", note=None, meaning="origin"):
        digest = hashlib.sha256(path.encode()).hexdigest()
        conn = connect(self.ws)
        conn.execute("INSERT INTO blob(hash, size, depth, kind, authorship) VALUES (?,?,?,?,?)", (digest, 5, 0, "source", authorship))
        conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, "t", path, path.rsplit("/", 1)[-1], None, 0, 0),
        )
        if note:
            add_annotation(conn, digest, note, 0, len(note), meaning)
        conn.commit()
        conn.close()
        return digest

    def test_a_package_can_be_renamed_and_the_name_reset(self):
        self.assertIn("Own/Projects/A", self.get(self.PACKAGE))
        response, _ = self.post("/tidy-pkg-rename", s="t", p="A/", name="My Project")
        self.assertEqual(response.status, 303)
        page = self.get(self.PACKAGE)
        self.assertIn("Own/Projects/My Project/LIB.PAS", page)
        self.assertIn("Use the name from the path", page)
        self.assertIn("My Project", self.get("/tidy-packages"))
        self.post("/tidy-pkg-name-reset", s="t", p="A/")
        self.assertIn("Own/Projects/A/LIB.PAS", self.get(self.PACKAGE))

    def test_a_bad_name_is_refused_and_changes_nothing(self):
        for name in ("", "a/b", "x" * 81):
            self.assertEqual(self.post("/tidy-pkg-rename", s="t", p="A/", name=name)[0].status, 400, name)
        self.assertEqual(self.post("/tidy-pkg-rename", s="t", name="x")[0].status, 400)
        self.assertIn("Own/Projects/A/", self.get(self.PACKAGE))

    def test_the_name_in_the_form_is_escaped(self):
        self.assertEqual(self.post("/tidy-pkg-rename", s="t", p="A/", name="<i>x<i>")[0].status, 303)
        page = self.get(self.PACKAGE)
        self.assertNotIn("<i>x<i>", page)
        self.assertIn("&lt;i&gt;x&lt;i&gt;", page)

    def test_the_publisher_of_a_third_party_package_can_be_set_and_reset(self):
        self.add_content("X/Z.PAS")
        url = "/tidy-package?s=t&p=X%2F"
        self.assertIn("Third-party/_unknown/X", self.get(url))
        self.post("/tidy-pkg-publisher", s="t", p="X/", name="Acme")
        page = self.get(url)
        self.assertIn("Third-party/Acme/X", page)
        self.assertIn("Use the markings", page)
        self.post("/tidy-pkg-publisher-reset", s="t", p="X/")
        self.assertIn("Third-party/_unknown/X", self.get(url))

    def test_an_own_package_has_no_publisher_form(self):
        self.assertNotIn("Set publisher", self.get(self.PACKAGE))

    def test_the_publishers_page_lists_the_configuration_without_a_way_to_change_it(self):
        page = self.get("/tidy-publishers")
        self.assertIn("Borland International", page)
        self.assertIn("configuration", page)
        self.assertNotIn("Remove publisher", page)
        self.assertIn('href="/tidy-publishers"', self.get("/tidy"))

    def test_candidates_come_from_the_markings_and_can_become_a_publisher(self):
        self.add_content("X/Z.PAS", note="(c) 1995 Acme Corp")
        page = self.get("/tidy-publishers")
        self.assertIn("Acme Corp", page)
        self.assertIn("(c) 1995 Acme Corp", page)
        self.assertEqual(self.post("/tidy-pub-add", name="Acme", spelling="Acme Corp")[0].status, 303)
        page = self.get("/tidy-publishers")
        self.assertIn("catalog", page)
        self.assertIn("Remove publisher", page)
        self.assertNotIn("<td class=\"mono\">Acme Corp</td><td class=\"num\">", page)  # no longer a candidate
        self.assertIn("Third-party/Acme/X", self.get("/tidy-package?s=t&p=X%2F"))

    def test_a_candidate_can_be_added_as_a_spelling_of_an_existing_publisher(self):
        self.add_content("X/Z.PAS", note="Borland Intl")
        self.post("/tidy-pub-add", name="Borland", spelling="Borland Intl")
        self.assertIn("Third-party/Borland/X", self.get("/tidy-package?s=t&p=X%2F"))

    def test_spellings_and_publishers_from_the_catalog_can_be_removed(self):
        self.post("/tidy-pub-add", name="Acme", spelling="Acme Corp")
        self.post("/tidy-pub-add", name="Acme", spelling="ACME")
        self.post("/tidy-pub-remove", name="Acme", spelling="ACME")
        page = self.get("/tidy-publishers")
        self.assertIn("Acme Corp", page)
        self.post("/tidy-pub-remove", name="Acme")
        self.assertNotIn("Acme Corp", self.get("/tidy-publishers"))

    def test_bad_publisher_input_is_refused(self):
        for name, spelling in (("", "Acme"), ("a/b", "Acme"), ("Acme", "x")):
            self.assertEqual(self.post("/tidy-pub-add", name=name, spelling=spelling)[0].status, 400, (name, spelling))

    def test_texts_from_the_catalog_are_escaped(self):
        self.add_content("X/Z.PAS", note="<b>Bold</b> Corp")
        page = self.get("/tidy-publishers")
        self.assertNotIn("<b>Bold</b>", page)
        self.assertIn("&lt;b&gt;Bold&lt;/b&gt;", page)


class PackagePagesCase(unittest.TestCase):
    """ADR-0017: a marked credit document offers the files around it, and the owner confirms the list."""

    request, get, hash_of, authorship = ReviewCase.request, ReviewCase.get, ReviewCase.hash_of, ReviewCase.authorship

    def setUp(self):
        ReviewCase.setUp(self)
        self.doc = self.document("C/FILE_ID.DIZ", "by Somebody Else")  # the files in C/ are loose, so it covers them
        self.foreign = self.hash_of("C/FOREIGN.PAS")
        self.note = self.hash_of("C/NOTE.TXT")
        self.evil = self.hash_of("C/<b>EVIL<b>.TXT")
        self.outside = self.hash_of("A/LIB.PAS")

    def document(self, path, text):
        digest = hashlib.sha256(path.encode()).hexdigest()
        conn = connect(self.ws)
        conn.execute("INSERT INTO blob(hash, size, depth, kind) VALUES (?,?,?,?)", (digest, len(text), 0, "document"))
        conn.execute(
            "INSERT INTO location(hash, source, logical_path, name, mtime, date_ok, depth) VALUES (?,?,?,?,?,?,?)",
            (digest, "t", path, path.rsplit("/", 1)[-1], None, 0, 0),
        )
        if text:
            add_annotation(conn, digest, text, 0, len(text), "author")
        conn.commit()
        conn.close()
        return digest

    def decision(self, digest):
        conn = connect(self.ws)
        try:
            return conn.execute("SELECT authorship, note FROM decision WHERE hash=?", (digest,)).fetchone()
        finally:
            conn.close()

    def post(self, path, hashes=(), **extra):
        form = {"doc": self.doc, "h": list(hashes), **extra}
        return self.request("POST", path, form)

    def test_the_list_page_shows_the_document_its_value_and_how_many_it_covers(self):
        page = self.get("/packages")
        self.assertIn("FILE_ID.DIZ", page)
        self.assertIn("by Somebody Else", page)
        self.assertIn('class="chip third_party">Third-party', page)
        self.assertIn(f'href="/package?h={self.doc}"', page)
        self.assertIn('href="/packages"', self.get("/"))

    def test_the_document_page_groups_by_kind_and_escapes_everything(self):
        page = self.get(f"/package?h={self.doc}")
        self.assertIn("by Somebody Else", page)
        self.assertIn(f'name="h" value="{self.foreign}"', page)
        self.assertNotIn(f'name="h" value="{self.outside}"', page)
        self.assertIn('action="/package-confirm"', page)
        self.assertIn('action="/package-reject"', page)
        self.assertNotIn("<b>EVIL<b>", page)
        self.assertIn("&lt;b&gt;EVIL&lt;b&gt;", page)
        self.assertIn("<h2>source", page)

    def test_confirming_decides_the_checked_contents_and_names_the_document(self):
        response, _ = self.post("/package-confirm", [self.foreign, self.note])
        self.assertEqual(response.status, 303)
        for digest in (self.foreign, self.note):
            row = self.decision(digest)
            self.assertEqual(row["authorship"], "third_party")
            self.assertIn("FILE_ID.DIZ", row["note"])
        self.assertIsNone(self.decision(self.evil))
        page = self.get(response.getheader("Location"))
        self.assertIn("2 decided", page)
        self.assertNotIn(f'name="h" value="{self.foreign}"', page)

    def test_contents_outside_the_list_are_skipped_and_said_so(self):
        response, _ = self.post("/package-confirm", [self.note, self.outside])
        self.assertIsNone(self.decision(self.outside))
        self.assertIn("1 skipped", self.get(response.getheader("Location")))

    def test_removing_hides_a_content_and_it_can_be_restored(self):
        self.post("/package-reject", [self.note])
        page = self.get(f"/package?h={self.doc}")
        self.assertNotIn(f'name="h" value="{self.note}"', page)
        self.assertIn("Restore 1", page)
        self.assertIsNone(self.decision(self.note))
        self.post("/package-restore")
        self.assertIn(f'name="h" value="{self.note}"', self.get(f"/package?h={self.doc}"))

    def test_bad_input_is_refused(self):
        self.assertEqual(self.post("/package-confirm", [])[0].status, 400)
        self.assertEqual(self.post("/package-confirm", ["zz"])[0].status, 400)
        self.assertEqual(self.request("POST", "/package-confirm", {"doc": "zz", "h": [self.note]})[0].status, 400)
        self.assertEqual(self.request("GET", "/package?h=zz")[0].status, 400)
        other = self.hash_of("B/LIB.PAS")
        self.assertEqual(self.request("POST", "/package-confirm", {"doc": other, "h": [self.note]})[0].status, 400)

    def test_nothing_left_is_a_page_not_an_error(self):
        page = self.get(f"/package?h={self.hash_of('A/LIB.PAS')}")
        self.assertIn("Nothing left", page)

    def test_conflicting_documents_are_listed_and_offer_nothing(self):
        self.document("C/GAME.NFO", "Music by Jane Doe!")
        page = self.get("/packages")
        self.assertIn("Conflicts", page)
        self.assertIn("suggests", page)
        self.assertNotIn(f'href="/package?h={self.doc}"', page)

    def test_without_a_marked_document_the_page_says_how_to_start(self):
        conn = connect(self.ws)
        conn.execute("DELETE FROM annotation")
        conn.commit()
        conn.close()
        self.assertIn("No credit document with a marking", self.get("/packages"))


class EncodingPagesCase(unittest.TestCase):
    """ADR-0022: the card beside a text, the check before a change, and the change with its markings."""

    request, get, hash_of, stored_annotations = ReviewCase.request, ReviewCase.get, ReviewCase.hash_of, ReviewCase.stored_annotations

    def setUp(self):
        ReviewCase.setUp(self)
        extra = self.tmp / "extra"
        extra.mkdir()
        (extra / "NAME.PAS").write_bytes(b"PROGRAM NAME;\r\n{ (c) 1995 by Bj\x9brn }\r\n{ Bj\x9brn }\r\n{ Bj\x9brn }\r\nBEGIN\r\nEND.\r\n")
        conn = connect(self.ws)
        scan_source(conn, self.ws, "u", extra, log=QUIET)
        classify(conn, self.ws, CONFIG, log=QUIET)
        conn.close()
        self.digest = self.hash_of("NAME.PAS")

    def blob(self):
        return self.get(f"/blob?h={self.digest}")

    def row(self):
        conn = connect(self.ws)
        try:
            return conn.execute("SELECT encoding, encoding_basis FROM blob WHERE hash=?", (self.digest,)).fetchone()[:]
        finally:
            conn.close()

    def set_encoding(self, encoding="cp850", back="/"):
        return self.request("POST", "/encoding-set", {"h": self.digest, "encoding": encoding, "back": back})

    def test_the_card_names_the_encoding_and_why(self):
        page = self.blob()
        self.assertIn("Read as cp437", page)
        self.assertIn("by the default", page)
        self.assertIn('action="/encoding"', page)
        self.assertNotIn("Use the rules", page)
        self.assertLess(page.index("Read as cp437"), page.index('<pre class="file"'))

    def test_rules_that_disagree_about_other_places_are_named_on_the_card(self):
        extra = self.tmp / "second"
        extra.mkdir()
        (extra / "COPY.PAS").write_bytes(b"PROGRAM NAME;\r\n{ (c) 1995 by Bj\x9brn }\r\n{ Bj\x9brn }\r\n{ Bj\x9brn }\r\nBEGIN\r\nEND.\r\n")
        conn = connect(self.ws)
        scan_source(conn, self.ws, "v", extra, log=QUIET)
        conn.close()
        self.config.encoding_rules = [  # a new list: CONFIG itself stays as it is
            {"pattern": "NAME.PAS", "encoding": "cp850", "source": "u"}, {"pattern": "COPY.PAS", "encoding": "cp1252"},
        ]
        conn = connect(self.ws)
        classify(conn, self.ws, self.config, log=QUIET)
        conn.close()
        page = self.blob()
        self.assertIn("Read as cp850", page)
        self.assertIn("Rules give cp1252 for other places of this file", page)

    def test_the_check_shows_both_readings_and_changes_nothing(self):
        page = self.get(f"/encoding?h={self.digest}&encoding=cp850&back=/")
        self.assertIn("Bj¢rn", page)
        self.assertIn("Bjørn", page)
        self.assertIn('action="/encoding-set"', page)
        self.assertEqual(self.row(), ("cp437", "default"))

    def test_a_bad_name_or_hash_is_refused_and_not_repeated(self):
        for query in (f"h={self.digest}&encoding=%3Cscript%3E", f"h={self.digest}&encoding=rot13", "h=zz&encoding=cp850", f"h={self.digest}"):
            response, data = self.request("GET", f"/encoding?{query}")
            self.assertEqual(response.status, 400, query)
            self.assertNotIn(b"<script>", data)

    def test_choosing_changes_the_reading_the_page_and_the_origin_shown(self):
        response, _ = self.set_encoding("cp850", back=f"/blob?h={self.digest}")
        self.assertEqual(response.status, 303)
        self.assertEqual(self.row(), ("cp850", "choice"))
        page = self.blob()
        self.assertIn("Read as cp850", page)
        self.assertIn("by your choice", page)
        self.assertIn("Bjørn", page)
        self.assertIn("Use the rules", page)

    def test_using_the_rules_again_removes_the_choice(self):
        self.set_encoding("cp850")
        response, _ = self.request("POST", "/encoding-reset", {"h": self.digest, "back": "/"})
        self.assertEqual(response.status, 303)
        self.assertEqual(self.row(), ("cp437", "default"))

    def test_a_marking_follows_the_choice(self):
        text = decode_text(blob_path(self.ws, self.digest).read_bytes())
        start = text.index("Bj¢rn")
        self.request("POST", "/annotate", {"h": self.digest, "start": start, "end": start + 5, "meaning": "author", "back": "/"})
        self.assertIn("1 marking(s) would be found again", self.get(f"/encoding?h={self.digest}&encoding=cp850"))
        self.set_encoding("cp850")
        (note,) = self.stored_annotations(self.digest)
        self.assertEqual((note["text"], note["encoding"]), ("Bjørn", "cp850"))

    def test_a_marking_that_is_lost_is_shown_and_can_be_removed(self):
        text = decode_text(blob_path(self.ws, self.digest).read_bytes())
        start = text.index("Bj¢rn", text.index("Bj¢rn") + 1)  # the same words and context twice: not found exactly once
        self.request("POST", "/annotate", {"h": self.digest, "start": start, "end": start + 5, "meaning": "author", "back": "/"})
        page = self.get(f"/encoding?h={self.digest}&encoding=cp850")
        self.assertIn("would be detached", page)
        self.set_encoding("cp850")
        page = self.blob()
        self.assertIn("not found again", page)
        self.assertIn("Bj¢rn", page)
        conn = connect(self.ws)
        detached_id = conn.execute("SELECT id FROM annotation_detached WHERE hash=?", (self.digest,)).fetchone()["id"]
        conn.close()
        response, _ = self.request("POST", "/unannotate-detached", {"h": self.digest, "id": detached_id, "back": "/"})
        self.assertEqual(response.status, 303)
        self.assertNotIn("not found again", self.blob())

    def test_changing_the_encoding_needs_a_post_from_this_page(self):
        response, _ = self.request("POST", "/encoding-set", {"h": self.digest, "encoding": "cp850"}, origin="http://evil.example")
        self.assertEqual(response.status, 403)
        self.assertEqual(self.row(), ("cp437", "default"))
        response, _ = self.request("GET", f"/encoding-set?h={self.digest}&encoding=cp850")
        self.assertNotEqual(response.status, 200)
        self.assertEqual(self.row(), ("cp437", "default"))


class PreviewFormats(unittest.TestCase):
    def pcx(self, bits=8, planes=1, width=2, height=2, palette=True):
        header = bytearray(128)
        header[:3] = bytes([10, 5, 1])
        header[3] = bits
        header[8:10] = (width - 1).to_bytes(2, "little")
        header[10:12] = (height - 1).to_bytes(2, "little")
        header[65] = planes
        header[66:68] = width.to_bytes(2, "little")
        raster = bytes([1, 2, 1, 2])
        tail = b"\x0c" + bytes(3) + bytes([255, 0, 0]) + bytes([0, 255, 0]) + bytes(759) if palette else b""
        return bytes(header) + raster + tail

    def test_pcx_8bit_decodes_to_png(self):
        png = pcx_to_png(self.pcx())
        self.assertTrue(png.startswith(b"\x89PNG"))

    def test_pcx_with_absurd_size_is_refused(self):
        self.assertIsNone(pcx_to_png(self.pcx(width=60000, height=60000)))

    def test_truncated_pcx_does_not_crash(self):
        self.assertTrue(pcx_to_png(self.pcx()[:129] + b"\0" * 0 + b"\0").startswith(b"\x89PNG"))

    def test_ansi_colors_and_escaping(self):
        out = render_ansi(b"\x1b[1;31m<x>\x1b[0m\x1b[5Cy")
        self.assertIn("f12", out)
        self.assertIn("&lt;x&gt;", out)
        self.assertNotIn("<x>", out)
        self.assertIn("y", out)

    def test_ansi_with_sauce_record_is_recognised(self):
        data = b"\x1b[31mart\x1b[0m\x1a" + b"SAUCE00" + b"\0" * 121
        self.assertEqual(ansi_mode(data, "ART.ANS"), "ansi")
        self.assertIn(">art<", render_ansi(data).replace("</span>", "<"))

    def test_nul_in_ansi_body_is_shown_as_blank(self):
        data = b"\x1b[31ma\0b\x1b[0m"
        self.assertEqual(ansi_mode(data, "ART.ANS"), "ansi")
        self.assertIn("a b", render_ansi(data))

    def test_low_cp437_codes_show_their_glyphs(self):
        self.assertIn("♥", render_ansi(b"\x1b[31m\x03\x1b[0m"))

    def test_raw_screen_memory_is_recognised_and_rendered(self):
        data = (b"A\x4f" + bytes([0xdb, 0x07])) * 1000
        self.assertEqual(ansi_mode(data, "SCR1.ANS"), "textmode")
        out = render_textmode(data)
        self.assertEqual(len(out.split("\n")), 25)
        self.assertIn("f15 b4", out)
        self.assertIn("█", out)

    def test_raw_screen_memory_keeps_grid_with_control_codes(self):
        data = bytes([10, 0x07, 13, 0x07, 9, 0x07, 27, 0x07]) * 20 * 25  # 4 cells * 20 = 80 columns
        self.assertEqual(len(render_textmode(data).split("\n")), 25)

    def test_raw_screen_memory_escapes_markup(self):
        data = (b"<\x07" + b"&\x07") * 80
        out = render_textmode(data)
        self.assertIn("&lt;&amp;", out)
        self.assertNotIn("<&", out)

    def test_bin_with_screen_pattern_is_recognised(self):
        data = (bytes(c for ch in b"Hello World " for c in (ch, 0x1f)) * 167)[:4000]
        self.assertEqual(ansi_mode(data, "LOGO.BIN"), "textmode")

    def test_bin_with_other_content_is_not_a_screen(self):
        noise = bytes((i * 197 + (i >> 3)) % 256 for i in range(4000))
        self.assertIsNone(ansi_mode(noise, "ROM.BIN"), "no dominant attribute")
        self.assertIsNone(ansi_mode(bytes(4000), "EMPTY.BIN"), "only zeros")
        self.assertIsNone(ansi_mode(bytes([1, 0x07]) * 2000, "LOW.BIN"), "characters not printable")
        self.assertIsNone(ansi_mode(b"A\x07" * 1999, "SHORT.BIN"), "not whole rows")
        self.assertIsNone(ansi_mode(b"A\x07" * 2000, "OTHER.DAT"), "name gives no hint")

    def test_ansi_mode_ignores_other_files(self):
        self.assertIsNone(ansi_mode(b"MZ\0\0" + bytes(4000), "PROGRAM.EXE"))
        self.assertIsNone(ansi_mode(b"plain text", "NOTES.TXT"))
        self.assertEqual(ansi_mode(b"\x1b[31mcolored", "NOTES.TXT"), "ansi")
        self.assertIsNone(ansi_mode(bytes(1000), "BROKEN.ANS"), "wrong size and no codes")

    def test_ansi_huge_cursor_jump_is_bounded(self):
        out = render_ansi(b"\x1b[99999999;99999999Hx" + b"\x1b[99999999By")
        self.assertLess(len(out), 200_000)


def raw_zip(names: list[bytes]) -> bytes:
    """A ZIP written byte by byte, so that its names are exactly the given bytes (no UTF-8 flag)."""
    data = b"hello\n"
    local, central = b"", b""
    for name in names:
        crc = zlib.crc32(data)
        central += struct.pack(
            "<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0, 0, 0, 0x21, crc, len(data), len(data), len(name), 0, 0, 0, 0, 0, len(local)
        ) + name
        local += struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, 0, 0x21, crc, len(data), len(data), len(name), 0) + name + data
    return local + central + struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(names), len(names), len(central), len(local), 0)


class NamePagesCase(unittest.TestCase):
    """ADR-0023: the card on an archive, the check before a change, and the change."""

    request, get, hash_of = ReviewCase.request, ReviewCase.get, ReviewCase.hash_of

    def setUp(self):
        ReviewCase.setUp(self)
        extra = self.tmp / "extra"
        extra.mkdir()
        (extra / "W.ZIP").write_bytes(raw_zip([b"B\xf6RSE.JPG", b"<b>\xf6.TXT"]))
        conn = connect(self.ws)
        scan_source(conn, self.ws, "u", extra, log=QUIET)
        process_all(conn, self.ws, CONFIG, log=QUIET)
        classify(conn, self.ws, CONFIG, log=QUIET)
        conn.close()
        self.digest = self.hash_of("W.ZIP")

    def names(self):
        conn = connect(self.ws)
        try:
            return sorted(r["logical_path"] for r in conn.execute("SELECT logical_path FROM location WHERE logical_path LIKE 'W.ZIP!/%'"))
        finally:
            conn.close()

    def test_the_card_is_on_an_archive_with_names_stored_as_bytes_and_on_nothing_else(self):
        page = self.get(f"/blob?h={self.digest}")
        self.assertIn("Names read as auto", page)
        self.assertIn("by the default", page)
        self.assertIn("2 name(s) stored as bytes", page)
        self.assertNotIn("Names read as", self.get(f"/blob?h={self.hash_of('A/LIB.PAS')}"))

    def test_the_check_shows_both_readings_and_escapes_them(self):
        page = self.get(f"/names?h={self.digest}&encoding=cp1252")
        self.assertIn("Read names as cp1252?", page)
        self.assertIn("BöRSE.JPG", page)
        self.assertIn("B÷RSE.JPG", page)
        self.assertIn("&lt;b&gt;ö.TXT", page)
        self.assertNotIn("<b>ö", page)

    def test_a_wrong_encoding_is_refused(self):
        response, _ = self.request("GET", f"/names?h={self.digest}&encoding=nonsense")
        self.assertEqual(response.status, 400)

    def test_setting_changes_the_names_and_resetting_takes_it_back(self):
        self.assertEqual(self.names(), ["W.ZIP!/<b>÷.TXT", "W.ZIP!/B÷RSE.JPG"])
        response, _ = self.request("POST", "/names-set", {"h": self.digest, "encoding": "cp1252", "back": "/"})
        self.assertEqual(response.status, 303)
        self.assertEqual(self.names(), ["W.ZIP!/<b>ö.TXT", "W.ZIP!/BöRSE.JPG"])
        page = self.get(f"/blob?h={self.digest}")
        self.assertIn("Names read as cp1252", page)
        self.assertIn("by your choice", page)
        response, _ = self.request("POST", "/names-reset", {"h": self.digest, "back": "/"})
        self.assertEqual(response.status, 303)
        self.assertEqual(self.names(), ["W.ZIP!/<b>÷.TXT", "W.ZIP!/B÷RSE.JPG"])

    def test_a_foreign_origin_cannot_change_names(self):
        response, _ = self.request("POST", "/names-set", {"h": self.digest, "encoding": "cp1252", "back": "/"}, origin="http://evil.example")
        self.assertEqual(response.status, 403)
        self.assertEqual(self.names(), ["W.ZIP!/<b>÷.TXT", "W.ZIP!/B÷RSE.JPG"])


class Composition(unittest.TestCase):
    """The review server is put together from mixins that share one namespace."""

    def test_every_route_names_a_method_of_the_app(self):
        from kurator.review import ACTIONS, PAGES, App

        for table in (PAGES, ACTIONS):
            for path, name in table.items():
                self.assertTrue(path.startswith("/"), path)
                self.assertTrue(callable(getattr(App, name, None)), f"{path} -> {name}")
        self.assertFalse(set(PAGES) & set(ACTIONS), "an address is either a page or an action")

    def test_no_two_mixins_define_the_same_name(self):
        from kurator.review import App

        seen = {}
        for base in App.__mro__[1:-1]:
            for name in vars(base):
                if name.startswith("__"):
                    continue
                self.assertNotIn(name, seen, f"{name} is defined in {seen.get(name)} and in {base.__name__}")
                seen[name] = base.__name__

    def test_the_pages_never_import_the_server_that_assembles_them(self):
        import importlib

        for name in ("lineage", "blob", "browse", "decisions", "parts", "queries", "tidy", "tidy_packages", "tidy_libraries", "tidy_publishers"):
            source = Path(importlib.import_module(f"kurator.review_{name}").__file__).read_text(encoding="utf-8")
            self.assertNotIn("from .review import", source, name)
            self.assertNotIn("from .review_server import", source, name)


class StdinWatch(unittest.TestCase):
    """The server must end when the pipe from the launcher closes (it is not a child of the launcher in the box)."""

    CODE = (
        "import sys, threading, time; sys.path.insert(0, sys.argv[1]);"
        "from http.server import HTTPServer, BaseHTTPRequestHandler;"
        "from kurator.review_server import stop_when_stdin_closes;"
        "s = HTTPServer(('127.0.0.1', 0), BaseHTTPRequestHandler);"
        "print(stop_when_stdin_closes(s), flush=True); s.serve_forever(); print('ended', flush=True)"
    )

    def _start(self, stdin):
        import subprocess
        src = str(Path(__file__).resolve().parent.parent / "src")
        return subprocess.Popen([sys.executable, "-I", "-c", self.CODE, src], stdin=stdin,
                                stdout=subprocess.PIPE, text=True)

    def test_ends_when_the_pipe_closes(self):
        import subprocess
        proc = self._start(subprocess.PIPE)
        self.assertEqual(proc.stdout.readline().strip(), "True")
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=10), 0)

    def test_keeps_running_without_a_pipe(self):
        import subprocess
        proc = self._start(subprocess.DEVNULL)
        try:
            self.assertEqual(proc.stdout.readline().strip(), "False")
            with self.assertRaises(subprocess.TimeoutExpired):
                proc.wait(timeout=1)
        finally:
            proc.kill()
            proc.wait()
            proc.stdout.close()


if __name__ == "__main__":
    unittest.main()
