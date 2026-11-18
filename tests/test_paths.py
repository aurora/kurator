import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.paths import containers_of, folder_of, split_place


class Paths(unittest.TestCase):
    def test_only_a_bang_and_a_slash_opens_an_archive(self):
        self.assertEqual(split_place("T/!FONTS.RAR"), (None, "T/!FONTS.RAR"))
        self.assertEqual(split_place("T/dir/A.PAS"), (None, "T/dir/A.PAS"))
        self.assertEqual(split_place("T/!FONTS.RAR!/DIR/F.FNT"), ("T/!FONTS.RAR", "DIR/F.FNT"))

    def test_the_innermost_archive_is_the_container_of_a_nested_path(self):
        self.assertEqual(split_place("A.RAR!/B.ZIP!/x/y.PAS"), ("A.RAR!/B.ZIP", "x/y.PAS"))

    def test_every_archive_that_holds_a_place_is_listed_outermost_first(self):
        self.assertEqual(containers_of("A.RAR!/B.ZIP!/x/y.PAS"), ["A.RAR", "A.RAR!/B.ZIP"])
        self.assertEqual(containers_of("T/!A.RAR!/x"), ["T/!A.RAR"])
        self.assertEqual(containers_of("T/!A.RAR"), [])

    def test_the_folder_of_an_inner_path(self):
        self.assertEqual((folder_of("x/y/z.PAS"), folder_of("z.PAS"), folder_of("")), ("x/y", "", ""))


if __name__ == "__main__":
    unittest.main()
