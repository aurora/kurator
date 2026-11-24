import io
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from kurator import tools
from kurator.archive import run_tool
from kurator.cli import main

ROOT = Path(__file__).resolve().parents[1]


def without(*names):
    """shutil.which as if these tools were not installed."""
    return lambda name: None if name in names else f"/usr/bin/{name}"


class Messages(unittest.TestCase):
    def check(self, command, *absent, rarlab=True):
        out = io.StringIO()
        with mock.patch("kurator.tools.shutil.which", without(*absent)), mock.patch("kurator.tools.is_rarlab_unrar", return_value=rarlab):
            code = tools.check_command(command, out)
        return code, out.getvalue()

    def test_a_missing_required_tool_stops_the_command_and_says_what_to_do(self):
        code, text = self.check("scan", "unar")
        self.assertEqual(code, 2)
        self.assertIn("Cannot run `scan`", text)
        self.assertIn("unar: needed for unpacking", text)
        self.assertIn("scripts/install-tools.sh", text)
        self.assertIn("bin/kurator", text)

    def test_a_missing_optional_tool_only_warns(self):
        code, text = self.check("scan", "unrar", "arj")
        self.assertEqual(code, 0)
        self.assertIn("Warning", text)
        self.assertIn("unrar: needed for RAR", text)
        self.assertIn("arj: needed for ARJ", text)
        self.assertNotIn("lha", text)

    def test_an_unrar_that_is_not_rarlab_is_named(self):
        code, text = self.check("salvage", rarlab=False)
        self.assertEqual(code, 0)
        self.assertIn("not the RARLAB version", text)

    def test_nothing_is_said_when_everything_is_there(self):
        self.assertEqual(self.check("scan"), (0, ""))

    def test_each_command_asks_for_its_own_tools(self):
        self.assertEqual(self.check("classify", "file")[0], 2)
        self.assertEqual(self.check("classify", "unar")[0], 0)
        self.assertEqual(self.check("export-git", "git")[0], 2)
        self.assertEqual(self.check("review", "unar", "file", "git"), (0, ""))

    def test_the_report_lists_every_tool_and_fails_if_one_is_missing(self):
        out = io.StringIO()
        with mock.patch("kurator.tools.shutil.which", without("lha")), mock.patch("kurator.tools.is_rarlab_unrar", return_value=True):
            code = tools.report(out)
        self.assertEqual(code, 1)
        self.assertIn("MISSING  lha", out.getvalue())
        self.assertIn("ok       unar", out.getvalue())
        out = io.StringIO()
        with mock.patch("kurator.tools.shutil.which", without()), mock.patch("kurator.tools.is_rarlab_unrar", return_value=True):
            self.assertEqual(tools.report(out), 0)
        self.assertIn("All tools are there.", out.getvalue())


class Command(unittest.TestCase):
    def test_scan_without_unar_stops_before_it_touches_the_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "ws"
            err = io.StringIO()
            with mock.patch("kurator.tools.shutil.which", without("unar")), mock.patch("sys.stderr", err):
                code = main(["--workspace", str(workspace), "scan"])
            self.assertEqual(code, 2)
            self.assertIn("unar", err.getvalue())
            self.assertFalse(workspace.exists())

    def test_check_needs_no_workspace_and_no_configuration(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace = Path(tmp) / "ws"
            out = io.StringIO()
            with mock.patch("kurator.tools.shutil.which", without()), mock.patch("kurator.tools.is_rarlab_unrar", return_value=True), mock.patch("sys.stdout", out):
                code = main(["--workspace", str(workspace), "check"])
            self.assertEqual(code, 0)
            self.assertFalse(workspace.exists())

    def test_a_tool_that_vanishes_during_a_run_is_reported_in_english(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, text = run_tool(["no-such-tool-for-kurator"], Path(tmp), Path(tmp), 5, 1000)
        self.assertEqual((code, text), (127, "Tool not found: no-such-tool-for-kurator"))


class TheList(unittest.TestCase):
    """install-tools.sh is the list that counts. This module must not know a tool that the script does not check."""

    def test_every_tool_is_installed_and_verified_by_the_script(self):
        script = (ROOT / "scripts" / "install-tools.sh").read_text(encoding="utf-8")
        verified = set(re.search(r"for tool in ([^;]+);", script).group(1).split())
        self.assertLessEqual(set(tools.TOOLS), verified)

    def test_every_command_names_only_known_tools(self):
        for command, (hard, soft) in tools.NEEDS.items():
            self.assertLessEqual(set(hard) | set(soft), set(tools.TOOLS), command)

    def test_the_workflow_installs_the_tools_and_runs_every_test(self):
        workflow = (ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        self.assertIn("scripts/install-tools.sh", workflow)
        self.assertIn("scripts/run-tests.sh", workflow)


if __name__ == "__main__":
    unittest.main()
