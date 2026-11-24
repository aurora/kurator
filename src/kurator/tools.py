"""The external tools that Kurator calls, and a clear message when one is missing.

`scripts/install-tools.sh` installs them and is the list that counts. This module only knows what each tool is
for, so that a missing one is named together with what stops working and how to fix it.
"""

import shutil
import subprocess
from dataclasses import dataclass

FIX = (
    "Run Kurator through bin/kurator, which uses the Distrobox made by scripts/setup-distrobox.sh, "
    "or install the tools on Fedora with scripts/install-tools.sh."
)


@dataclass(frozen=True)
class Tool:
    name: str
    purpose: str


TOOLS = {
    tool.name: tool
    for tool in (
        Tool("unar", "unpacking most archive formats"),
        Tool("lsar", "listing archives: the raw bytes of names and password protection"),
        Tool("unrar", "RAR archives (the non-free RARLAB version)"),
        Tool("7z", "ZIP, 7z, ARJ and LHA archives that other tools cannot read"),
        Tool("arj", "ARJ archives"),
        Tool("lha", "LHA archives"),
        Tool("bsdtar", "TAR and CAB archives"),
        Tool("file", "file type detection"),
        Tool("git", "the git export"),
    )
}

# What a command needs: (without these it cannot run, without these it runs and some archives fail).
NEEDS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "scan": (("unar",), ("lsar", "unrar", "7z", "arj", "lha", "bsdtar")),
    "salvage": (("unar",), ("lsar", "unrar", "7z", "arj", "lha", "bsdtar")),
    "classify": (("file",), ()),
    "export-git": (("git",), ()),
}


def missing(names) -> list[Tool]:
    return [TOOLS[name] for name in names if shutil.which(name) is None]


def is_rarlab_unrar() -> bool:
    """Fedora's own `unrar` is unrar-free, which does not read old RAR archives reliably. RARLAB's names itself."""
    try:
        done = subprocess.run(["unrar"], capture_output=True, text=True, errors="replace", timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False
    return "Alexander Roshal" in done.stdout + done.stderr


def _lines(tools: list[Tool]) -> list[str]:
    return [f"  {tool.name}: needed for {tool.purpose}" for tool in tools]


def check_command(command: str, out) -> int:
    """Checks the tools a command needs. Returns an exit code when it cannot run, otherwise 0 after a warning for
    the tools that only some archives need."""
    hard, soft = NEEDS.get(command, ((), ()))
    absent = missing(hard)
    if absent:
        print(f"Cannot run `{command}`: a required tool is missing.", file=out)
        print("\n".join(_lines(absent)), file=out)
        print(FIX, file=out)
        return 2
    lacking = missing(soft)
    if shutil.which("unrar") and "unrar" in soft and not is_rarlab_unrar():
        lacking.append(Tool("unrar", "RAR archives: this is not the RARLAB version, so old RAR archives may fail"))
    if lacking:
        print(f"Warning: tools are missing. `{command}` runs, but the archives that need them may fail or stay partial.", file=out)
        print("\n".join(_lines(lacking)), file=out)
        print(FIX, file=out)
    return 0


def report(out) -> int:
    """Every tool with its place, or what is missing. Returns 1 if any is missing."""
    bad = 0
    for tool in TOOLS.values():
        place = shutil.which(tool.name)
        if place is None:
            bad += 1
            print(f"  MISSING  {tool.name:<8} {tool.purpose}", file=out)
        elif tool.name == "unrar" and not is_rarlab_unrar():
            bad += 1
            print(f"  WRONG    {tool.name:<8} {place} is not the RARLAB version", file=out)
        else:
            print(f"  ok       {tool.name:<8} {place}", file=out)
    print("All tools are there." if not bad else f"{bad} tool(s) need attention. {FIX}", file=out)
    return 1 if bad else 0
