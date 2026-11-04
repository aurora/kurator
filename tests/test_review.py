import http.client
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from urllib.parse import urlencode

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.classify import classify
from kurator.config import Config
from kurator.db import connect
from kurator.decisions import export_decisions, import_decisions
from kurator.preview import ansi_mode, pcx_to_png, render_ansi, render_textmode
from kurator.review import create_server
from kurator.salvage import process_all
from kurator.scan import scan_source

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
        self.server = create_server(self.ws, CONFIG, 0)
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
            body = urlencode(form)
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

    def test_family_decision_covers_all_versions(self):
        first, second = self.hash_of("A/LIB.PAS"), self.hash_of("B/LIB.PAS")
        self.request("POST", "/decide", {"h": first, "scope": "family", "value": "group", "back": "/"})
        self.assertEqual(self.authorship(first)["authorship"], "group")
        self.assertEqual(self.authorship(second)["authorship"], "group")
        self.assertIn('class="chip decided">Decided', self.get("/?tab=decided"))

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
        self.assertIn('<pre class="file">', page)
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
        import_decisions(conn, target)
        classify(conn, fresh, CONFIG, log=QUIET)
        row = conn.execute("SELECT authorship, proposal FROM blob WHERE hash=?", (digest,)).fetchone()
        conn.close()
        self.assertEqual((row["authorship"], row["proposal"]), ("group", "likely_own"))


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


if __name__ == "__main__":
    unittest.main()
