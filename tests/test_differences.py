"""What differs between two files, told by rules: only the name, only comments, or which routines."""

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator.differences import compare, sentence
from kurator.pascal import routines

BASE = """unit quill;
interface
procedure Draw(X:Integer);
function Count:Integer;
implementation
{ draws one knob }
procedure Draw(X:Integer);
begin
  if X>0 then begin
    WriteLn('knob', X);
  end;
end;
function Count:Integer;
var N:Integer;
  procedure Add;
  begin
    N:=N+1;
  end;
begin
  N:=0; Add;
  case N of
    1: Count:=1;
  end;
end;
procedure Fast; assembler;
asm
  mov ax,1
end;
end.
"""


def other(text):
    return text.replace("unit quill;", "unit thimble;")


def told(first, second, language="pascal", names=("QUILL", "THIMBLE")):
    return compare(first, second, language, names)


class Kinds(unittest.TestCase):
    def test_only_the_name_blanks_and_case(self):
        second = other(BASE).replace("  mov ax,1", "    MOV   AX,1").replace("\n", "\r\n")
        self.assertEqual(told(BASE, second).kind, "name")
        self.assertEqual(sentence(told(BASE, second), "QUILL", "THIMBLE"), "Only the name differs, apart from blanks and case.")

    def test_only_comments(self):
        second = other(BASE).replace("{ draws one knob }", "(* draws a knob,\n   and says so *)")
        self.assertEqual(told(BASE, second).kind, "comments")
        self.assertEqual(sentence(told(BASE, second), "QUILL", "THIMBLE"), "Only comments differ.")

    def test_only_comments_and_quoted_texts(self):
        second = other(BASE).replace("'knob'", "'button'").replace("{ draws one knob }", "")
        self.assertEqual(told(BASE, second).kind, "texts")
        self.assertIn("quoted texts", sentence(told(BASE, second), "QUILL", "THIMBLE"))

    def test_a_compiler_directive_is_no_comment(self):
        first = BASE.replace("implementation", "implementation\n{$L ONE.OBJ}")
        second = other(first).replace("ONE.OBJ", "TWO.OBJ")
        self.assertEqual(told(first, second).kind, "lines")

    def test_a_brace_inside_a_quoted_text_starts_no_comment(self):
        first = BASE.replace("'knob'", "'{'")
        second = other(first).replace("N:=N+1;", "N:=N+2;")
        self.assertEqual(told(first, second).kind, "lines")

    def test_another_language_has_no_comments_or_routines(self):
        found = told("mov ax,1\n; a\n", "mov ax,1\n; b\n", language="asm")
        self.assertEqual((found.kind, found.removed, found.added, found.changed), ("lines", 1, 1, []))


class Routines(unittest.TestCase):
    def test_bodies_are_found_with_nested_assembler_and_declared_routines(self):
        text = BASE.replace("implementation", "implementation\nprocedure Link; external;\nprocedure Later; forward;")
        found, rest = routines(text)
        self.assertEqual(sorted(found), ["ADD", "COUNT", "DRAW", "FAST"])
        self.assertIn("N:=N+1;", " ".join(found["ADD"]))
        self.assertNotIn("N:=N+1;", " ".join(found["COUNT"]))
        self.assertIn("COUNT:=1;", " ".join(found["COUNT"]).upper())
        self.assertIn("MOV AX,1", " ".join(found["FAST"]).upper())
        self.assertTrue(any("EXTERNAL" in line.upper() for line in rest))

    def test_a_program_has_its_main_block_outside_the_routines(self):
        text = "program p;\nprocedure A;\nbegin\n  x:=1;\nend;\nbegin\n  A; y:=2;\nend.\n"
        found, rest = routines(text)
        self.assertEqual(list(found), ["A"])
        self.assertIn("y:=2;", " ".join(rest))

    def test_a_directive_before_the_unit_header_leaves_the_interface_out(self):
        found, rest = routines("{$O+,F+}\n" + BASE)
        self.assertEqual(sorted(found), ["ADD", "COUNT", "DRAW", "FAST"])
        self.assertNotIn("implementation", " ".join(found["COUNT"]))

    def test_an_inline_routine_ends_with_its_machine_code(self):
        text = "program p;\nprocedure Reset;\nInline($B8/>$40/\n  $07);\nprocedure B;\nbegin\n  Reset;\nend;\nbegin\n  B;\nend.\n"
        found, rest = routines(text)
        self.assertEqual(sorted(found), ["B", "RESET"])
        self.assertEqual(len(found["RESET"]), 3)
        self.assertIn("end.", " ".join(rest))

    def test_a_header_behind_a_directive_on_its_line_is_seen(self):
        text = "program p;\n{$F+} function One:Integer; begin One:=1; end; {$F-}\nbegin\nend.\n"
        self.assertEqual(list(routines(text)[0]), ["ONE"])

    def test_methods_keep_their_object(self):
        text = "program p;\ntype T=object\n  procedure Go;\nend;\nprocedure T.Go;\nbegin\n  z:=3;\nend;\nbegin\nend.\n"
        self.assertEqual(list(routines(text)[0]), ["T.GO"])


class Summary(unittest.TestCase):
    def test_changed_new_and_gone_routines_are_named(self):
        second = other(BASE).replace("N:=N+1;", "N:=N+2;").replace(
            "procedure Fast; assembler;\nasm\n  mov ax,1\nend;", "procedure Slow;\nbegin\n  Delay(1);\nend;"
        )
        found = told(BASE, second)
        self.assertEqual((found.kind, found.changed, found.new, found.gone), ("lines", ["ADD"], ["SLOW"], ["FAST"]))
        self.assertFalse(found.outside)
        text = sentence(found, "QUILL", "THIMBLE")
        for part in ("only in QUILL", "only in THIMBLE", "Changed: ADD.", "Only in THIMBLE: SLOW.", "Only in QUILL: FAST."):
            self.assertIn(part, text)

    def test_a_change_outside_the_routines_is_said(self):
        second = other(BASE).replace("function Count:Integer;\nimplementation", "function Count:Integer;\nvar Z:Byte;\nimplementation")
        found = told(BASE, second)
        self.assertEqual((found.changed, found.outside, found.added, found.removed), ([], True, 1, 0))
        # the counts leave blanks and case aside, unlike the shown difference, so the sentence says so
        self.assertTrue(sentence(found, "QUILL", "THIMBLE").startswith("Apart from blanks and case: 0 lines only in QUILL, 1 line only in THIMBLE."))
        self.assertIn("outside routines", sentence(found, "QUILL", "THIMBLE"))

    def test_long_lists_are_cut(self):
        first = "program p;\n" + "".join(f"procedure R{i};\nbegin\n  a:={i};\nend;\n" for i in range(9)) + "begin\nend.\n"
        found = told(first, first.replace(":=", ":=1+"))
        self.assertEqual(len(found.changed), 9)
        self.assertIn("and 3 more", sentence(found, "P", "P2"))


if __name__ == "__main__":
    unittest.main()
