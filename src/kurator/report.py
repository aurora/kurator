"""Writes the Markdown report about the catalogued archive."""

import re
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path

from .config import Config


def _table(headers: list[str], rows: list[list]) -> str:
    def cell(value):
        return str(value if value is not None else "–").replace("|", "\\|").replace("\n", " ")

    lines = ["| " + " | ".join(headers) + " |", "|" + "---|" * len(headers)]
    lines += ["| " + " | ".join(cell(v) for v in row) + " |" for row in rows]
    return "\n".join(lines)


def _mb(size: int | None) -> str:
    return f"{(size or 0) / 1_000_000:,.1f}".replace(",", ".") if size and size < 10**9 else f"{(size or 0) / 1_000_000:,.0f}".replace(",", ".")


def _group_of(logical: str) -> str:
    """Top-level area of a location, for example VOL2/1 or DRIVE-A/BACKUP."""
    outer = logical.split("!/", 1)[0]
    parts = outer.split("/")
    return "/".join(parts[:2]) if len(parts) > 2 else parts[0]


def _year(mtime: str | None) -> str:
    return mtime[:7] if mtime else "–"


def _section_summary(conn: sqlite3.Connection) -> list[str]:
    one = lambda sql: conn.execute(sql).fetchone()[0]
    locations = one("SELECT COUNT(*) FROM location")
    direct = one("SELECT COUNT(*) FROM occurrence")
    blobs = one("SELECT COUNT(*) FROM blob")
    size = one("SELECT SUM(size) FROM blob")
    undated = one("SELECT COUNT(*) FROM location WHERE date_ok=0")
    return [
        "## Überblick",
        "",
        _table(["Kennzahl", "Wert"], [
            ["Dateien direkt in den Quellen", direct],
            ["Fundorte inklusive Archivinhalten", locations],
            ["Verschiedene Inhalte", blobs],
            ["Größe aller verschiedenen Inhalte (MB)", _mb(size)],
            ["Fundorte mit unplausiblem Datum", undated],
        ]),
        "",
    ]


def _section_archives(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT format, status, COUNT(*) AS n, SUM(member_count) AS m FROM archive GROUP BY format, status ORDER BY format, status"
    ).fetchall()
    out = [
        "## Archive",
        "",
        "`not_archive` heißt: Eine EXE enthält zwar eine Archiv-Signatur, ist aber nicht entpackbar. "
        "Das ist meist ein normales Programm und kein Fehler.",
        "",
        _table(["Format", "Status", "Anzahl", "Dateien darin"], [[r["format"], r["status"], r["n"], r["m"]] for r in rows]),
        "",
    ]
    problems = conn.execute(
        """SELECT a.hash, a.format, a.status, a.message, MIN(l.logical_path) AS path, COUNT(l.hash) AS n
           FROM archive a LEFT JOIN location l ON l.hash=a.hash
           WHERE a.status IN ('failed','partial','encrypted','too_deep')
           GROUP BY a.hash ORDER BY a.status, path"""
    ).fetchall()
    if problems:
        out += ["### Nicht vollständig entpackt", ""]
        out.append(_table(
            ["Status", "Format", "Fundort (erster)", "Fundorte"],
            [[r["status"], r["format"], f"`{r['path']}`", r["n"]] for r in problems[:150]],
        ))
        if len(problems) > 150:
            out += ["", f"… und {len(problems) - 150} weitere."]
        out.append("")
    return out


def _section_damage(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        """SELECT d.path, d.damage, d.expected_size, d.recovered_size, d.tool,
                  (SELECT MIN(l.logical_path) FROM location l WHERE l.hash=d.container) AS archive
           FROM damaged_member d ORDER BY archive, d.path"""
    ).fetchall()
    if not rows:
        return []

    def share(row):
        if not row["expected_size"]:
            return None
        return f"{min(100, row['recovered_size'] * 100 // row['expected_size'])} %"

    return [
        "## Beschädigte Dateien",
        "",
        "Diese Dateien zählen nicht als Versionen. Die Spalte `Gerettet` nennt, wie viele Bytes vorliegen, "
        "nicht wie viele davon korrekt sind: Bei RAR lässt sich die Schadstelle nicht bestimmen, "
        "dahinter kann der Inhalt falsch sein.",
        "",
        "- `checksum`: volle Länge, aber der Inhalt ist irgendwo falsch.",
        "- `fragment`: Der Anfang ist gerettet, der Inhalt danach ist unsicher oder fehlt.",
        "- `missing`: Die Datei ist im Inhaltsverzeichnis bekannt, aber es ist nichts rettbar.",
        "",
        _table(
            ["Archiv", "Datei", "Schaden", "Soll (Bytes)", "Gerettet (Bytes)", "Anteil", "Werkzeug"],
            [[f"`{r['archive']}`", f"`{r['path']}`", r["damage"], r["expected_size"], r["recovered_size"], share(r), r["tool"]]
             for r in rows],
        ),
        "",
    ]


def _section_kinds(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT COALESCE(kind,'?') AS kind, COUNT(*) AS n, SUM(size) AS s FROM blob GROUP BY kind ORDER BY n DESC"
    ).fetchall()
    languages = conn.execute(
        "SELECT language, COUNT(*) AS n, SUM(size) AS s FROM blob WHERE kind='source' GROUP BY language ORDER BY n DESC"
    ).fetchall()
    return [
        "## Dateiarten (verschiedene Inhalte)",
        "",
        _table(["Art", "Inhalte", "MB"], [[r["kind"], r["n"], _mb(r["s"])] for r in rows]),
        "",
        "### Quelltext nach Sprache",
        "",
        _table(["Sprache", "Inhalte", "MB"], [[r["language"], r["n"], _mb(r["s"])] for r in languages]),
        "",
    ]


def _section_authorship(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT COALESCE(authorship,'unknown') AS a, COUNT(*) AS n FROM blob WHERE kind='source' GROUP BY a ORDER BY n DESC"
    ).fetchall()
    decided = conn.execute(
        "SELECT COUNT(*) FROM decision d JOIN blob b ON b.hash=d.hash WHERE b.kind='source'"
    ).fetchone()[0]
    return [
        "## Autorschaft des Quelltexts (Vorschlag)",
        "",
        f"Von Hand entschieden: {decided} Inhalte.",
        "",
        "- `own`: Eine eigene Kennung steht im Copyright oder im Dateikopf.",
        "- `group`: Dort steht nur eine Gruppenkennung.",
        "- `likely_own`: Keine Angabe, aber die Datei liegt neben eigenem Code oder gehört zu dessen Versionsfamilie.",
        "- `third_party`: Es gibt eine Urheberangabe ohne eigene Kennung.",
        "- `unknown`: Es gibt keinen Hinweis.",
        "",
        _table(["Einstufung", "Inhalte"], [[r["a"], r["n"]] for r in rows]),
        "",
    ]


def _section_families(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        """SELECT f.id, f.name, f.lineage, f.language, COUNT(*) AS versions,
                  MIN(CASE WHEN m.date_ok THEN m.best_date END) AS first,
                  MAX(CASE WHEN m.date_ok THEN m.best_date END) AS last,
                  SUM(CASE WHEN b.authorship='own' THEN 1 ELSE 0 END) AS own,
                  SUM(CASE WHEN b.authorship='likely_own' THEN 1 ELSE 0 END) AS likely,
                  SUM(m.date_ok=0) AS undated
           FROM family f JOIN family_member m ON m.family_id=f.id JOIN blob b ON b.hash=m.hash
           GROUP BY f.id"""
    ).fetchall()
    own_multi = [r for r in rows if (r["own"] or r["likely"]) and r["versions"] > 1]
    own_multi.sort(key=lambda r: r["versions"], reverse=True)
    name_lineages = Counter(r["name"] for r in rows)
    split = sorted(((n, c) for n, c in name_lineages.items() if c > 1), key=lambda x: -x[1])
    out = [
        "## Versionsfamilien",
        "",
        f"{len(rows)} Linien insgesamt, {sum(1 for r in rows if r['versions'] > 1)} davon mit mehreren Versionen. "
        f"{len(split)} Namen stehen für inhaltlich getrennte Linien, also gleicher Name, anderer Code.",
        "",
        "### Eigener Code mit den meisten Versionen",
        "",
        _table(
            ["Name", "Linie", "Sprache", "Versionen", "Von", "Bis", "ohne Datum"],
            [[r["name"], r["lineage"], r["language"], r["versions"], _year(r["first"]), _year(r["last"]), r["undated"]]
             for r in own_multi[:60]],
        ),
        "",
        "### Gleicher Name, anderer Inhalt",
        "",
        _table(["Name", "Linien"], [[n, c] for n, c in split[:40]]),
        "",
    ]
    return out


def _section_dependencies(conn: sqlite3.Connection) -> list[str]:
    declared = {}
    for row in conn.execute(
        "SELECT p.decl_name, b.authorship FROM pascal_module p JOIN blob b ON b.hash=p.hash WHERE p.decl_kind='unit'"
    ):
        declared.setdefault(row["decl_name"], set()).add(row["authorship"])
    users = Counter()
    for row in conn.execute("SELECT p.uses FROM pascal_module p"):
        for unit in re.findall(r'"(\w+)"', row["uses"]):
            users[unit] += 1
    stock = {"CRT", "DOS", "GRAPH", "SYSTEM", "OVERLAY", "PRINTER", "OBJECTS", "DRIVERS", "VIEWS", "MENUS", "APP", "STRINGS", "WINDOS", "MEMORY", "DIALOGS", "STDDLG", "MSGBOX", "HISTLIST", "TEXTVIEW", "VALIDATE", "EDITORS", "COLORSEL", "TURBO3", "GRAPH3"}
    missing = [(u, n) for u, n in users.most_common() if u not in declared and u not in stock]
    top = users.most_common(30)
    return [
        "## Pascal-Abhängigkeiten",
        "",
        "### Meistgenutzte Units",
        "",
        _table(["Unit", "Nutzungen", "Quelltext vorhanden"], [[u, n, "ja" if u in declared else ("Standard" if u in stock else "nein")] for u, n in top]),
        "",
        "### Genutzt, aber ohne gefundenen Quelltext",
        "",
        _table(["Unit", "Nutzungen"], [[u, n] for u, n in missing[:30]]),
        "",
    ]


def _section_groups(conn: sqlite3.Connection) -> list[str]:
    """Evidence for the order of the areas: date range and share of exclusive content."""
    per_group = defaultdict(set)
    dates = defaultdict(list)
    per_hash = defaultdict(set)
    for row in conn.execute(
        """SELECT l.hash, l.source, l.logical_path, l.mtime, l.date_ok FROM location l JOIN blob b ON b.hash=l.hash
           WHERE b.kind='source'"""
    ):
        group = f"{row['source']}:{_group_of(row['logical_path'])}"
        per_group[group].add(row["hash"])
        per_hash[row["hash"]].add(group)
        if row["date_ok"]:
            dates[group].append(row["mtime"])
    rows = []
    for group, hashes in per_group.items():
        values = sorted(dates[group])
        exclusive = sum(1 for h in hashes if len(per_hash[h]) == 1)
        if not values:
            continue
        rows.append([
            group, len(hashes), exclusive, _year(values[0]),
            _year(values[len(values) // 2]), _year(values[int(len(values) * 0.95)]), _year(values[-1]),
        ])
    rows.sort(key=lambda r: r[5])
    return [
        "## Reihenfolge der Bereiche (nur Quelltext)",
        "",
        "Sortiert nach dem 95-%-Datum, das einzelne Ausreißer besser ignoriert als das Maximum. "
        "Das ist nur ein Hinweis auf den Sicherungszeitpunkt, keine Gewissheit. "
        "`Exklusiv` zählt Inhalte, die nur in diesem Bereich vorkommen.",
        "",
        _table(["Bereich", "Inhalte", "Exklusiv", "Ältestes", "Median", "95 %", "Neuestes"], rows),
        "",
    ]


def _section_sensitive(conn: sqlite3.Connection, config: Config) -> list[str]:
    regexes = config.sensitive_regexes()
    if not regexes:
        return []
    counts = {regex.pattern: set() for regex in regexes}
    for row in conn.execute("SELECT hash, logical_path FROM location"):
        for regex in regexes:
            if regex.search(row["logical_path"]):
                counts[regex.pattern].add(row["hash"])
    return [
        "## Sensible Bereiche",
        "",
        "Diese Inhalte gehen später nicht an eine KI und werden nicht veröffentlicht.",
        "",
        _table(["Muster", "Inhalte"], [[f"`{p}`", len(h)] for p, h in counts.items()]),
        "",
    ]


def write_report(conn: sqlite3.Connection, config: Config, target: Path) -> Path:
    sources = conn.execute("SELECT name, root, scanned_at FROM source ORDER BY name").fetchall()
    lines = ["# Kurator-Bericht", ""]
    lines += [f"- Quelle `{s['name']}`: `{s['root']}`, erfasst {s['scanned_at']}" for s in sources]
    lines.append("")
    for section in (
        _section_summary(conn), _section_archives(conn), _section_damage(conn), _section_kinds(conn), _section_authorship(conn),
        _section_families(conn), _section_dependencies(conn), _section_groups(conn), _section_sensitive(conn, config),
    ):
        lines += section
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(lines), encoding="utf-8")
    return target
