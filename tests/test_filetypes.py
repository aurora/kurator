import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.classify import classify
from kurator.config import Config, load_config
from kurator.db import connect
from kurator.filetypes import FileTypes, extension_of, normalise_extension
from kurator.salvage import process_all
from kurator.scan import scan_source

QUIET = lambda *_: None


class Defaults(unittest.TestCase):
    def test_built_in_tables(self):
        types = FileTypes()
        self.assertEqual(types.of("PAS"), ("source", "pascal"))
        self.assertEqual(types.of("PCX"), ("image", None))
        self.assertEqual(types.of("NOPE"), (None, None))
        self.assertEqual(types.of(""), (None, None))

    def test_extension_of_a_name(self):
        self.assertEqual(extension_of("A/b/Unit1.pas"), "PAS")
        self.assertEqual(extension_of("pack.tar.z"), "Z")
        self.assertEqual(extension_of("README"), "")
        self.assertEqual(extension_of("dir.d/README"), "")

    def test_normalise_extension(self):
        self.assertEqual([normalise_extension(x) for x in (".mak", "Mak", "MAK", ".", "")], ["MAK", "MAK", "MAK", "", ""])


class Overrides(unittest.TestCase):
    def test_configured_kind_and_language(self):
        types = FileTypes.build({".mak": "config"}, {"S": "asm"})
        self.assertEqual(types.of("MAK"), ("config", None))
        self.assertEqual(types.of("S"), ("source", "asm"))

    def test_configured_kind_beats_a_built_in_language(self):
        self.assertEqual(FileTypes.build({"INC": "config"}, {}).of("INC"), (("config", None)))

    def test_configured_language_beats_a_built_in_kind(self):
        self.assertEqual(FileTypes.build({}, {"BAK": "pascal"}).of("BAK"), ("source", "pascal"))

    def test_other_extensions_keep_their_defaults(self):
        self.assertEqual(FileTypes.build({"MAK": "config"}, {}).of("PAS"), ("source", "pascal"))

    def test_unknown_kind_is_an_error(self):
        with self.assertRaises(ValueError):
            FileTypes.build({"MAK": "makefile"}, {})

    def test_extension_in_both_tables_is_an_error(self):
        with self.assertRaises(ValueError):
            FileTypes.build({"X": "config"}, {"x": "asm"})

    def test_blank_language_is_an_error(self):
        with self.assertRaises(ValueError):
            FileTypes.build({}, {"S": " "})


class FromConfigFile(unittest.TestCase):
    def test_sections_are_read_and_checked_when_loading(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "kurator.toml"
            path.write_text('[kinds]\n".MAK" = "config"\n[languages]\nS = "asm"\n', encoding="utf-8")
            config = load_config(path)
            self.assertEqual(config.types.of("MAK"), ("config", None))
            self.assertEqual(config.types.of("S"), ("source", "asm"))
            path.write_text('[kinds]\nMAK = "nonsense"\n', encoding="utf-8")
            with self.assertRaises(ValueError):
                load_config(path)

    def test_default_config_uses_the_built_in_tables(self):
        self.assertEqual(Config().types.of("PAS"), ("source", "pascal"))
        self.assertEqual(load_config(None).types.of("PAS"), ("source", "pascal"))


class Classification(unittest.TestCase):
    def run_classify(self, config):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        src = root / "src"
        src.mkdir()
        (src / "BUILD.MAK").write_text("all:\n\techo hello\n")
        (src / "START.S").write_text("start:\n\tmov r0, r1\n")
        ws = root / "ws"
        conn = connect(ws)
        self.addCleanup(conn.close)
        scan_source(conn, ws, "t", src, log=QUIET)
        process_all(conn, ws, config, log=QUIET)
        classify(conn, ws, config, log=QUIET)
        rows = conn.execute(
            "SELECT l.name, b.kind, b.language FROM blob b JOIN location l ON l.hash=b.hash ORDER BY l.name"
        ).fetchall()
        return {r["name"]: (r["kind"], r["language"]) for r in rows}

    def test_without_configuration_both_are_plain_text(self):
        found = self.run_classify(Config())
        self.assertEqual(found["BUILD.MAK"], ("text", None))
        self.assertEqual(found["START.S"], ("text", None))

    def test_configured_types_decide_kind_and_language(self):
        config = Config(types=FileTypes.build({"MAK": "config"}, {"S": "asm"}))
        found = self.run_classify(config)
        self.assertEqual(found["BUILD.MAK"], ("config", None))
        self.assertEqual(found["START.S"], ("source", "asm"))


if __name__ == "__main__":
    unittest.main()
