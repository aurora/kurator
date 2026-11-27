"""What the review pages read from the catalog: lineages with their state, and the members of one. No HTML.
"""

import json
import sqlite3
from collections import Counter

from .timeline import year_of


def family_rows(conn: sqlite3.Connection, usage: Counter) -> list[dict]:
    rows = conn.execute(
        """SELECT f.id, f.name, f.lineage, f.language, COUNT(*) AS versions,
                  (SELECT n.hash FROM family_member n WHERE n.family_id=f.id ORDER BY n.seq DESC LIMIT 1) AS rep,
                  MIN(CASE WHEN m.date_ok THEN m.best_date END) AS first_date,
                  MAX(CASE WHEN m.date_ok THEN m.best_date END) AS last_date,
                  SUM(m.date_ok=0) AS undated,
                  SUM(m.date_source IN ('notice','marked')) AS estimated,
                  SUM(d.hash IS NOT NULL) AS decided,
                  SUM(d.hash IS NULL AND b.proposal IS 'own') AS own,
                  SUM(d.hash IS NULL AND b.proposal IS 'likely_own') AS likely,
                  SUM(d.hash IS NULL AND b.proposal IS 'group') AS grp,
                  SUM(d.hash IS NULL AND b.proposal IS 'third_party') AS third,
                  SUM(d.hash IS NULL AND b.proposal IS 'mixed') AS mixed,
                  GROUP_CONCAT(DISTINCT d.authorship) AS decisions
           FROM family f JOIN family_member m ON m.family_id=f.id JOIN blob b ON b.hash=m.hash
           LEFT JOIN decision d ON d.hash=m.hash
           GROUP BY f.id"""
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["state"] = family_state(item)
        item["verdict"], item["decided_as"] = family_verdict(item)
        item["first_year"] = year_of(item["first_date"])
        item["last_year"] = year_of(item["last_date"])
        item["users"] = usage.get(item["name"], 0)
        # USES names only the unit, so its uses count for the largest lineage alone.
        users = item["users"] if item["lineage"] == 1 else 0
        item["importance"] = users * 3 + item["versions"] * 2
        result.append(item)
    result.sort(key=lambda r: (r["state"] != "conflict", -r["importance"], r["name"], r["lineage"]))
    return result


def family_state(row: dict) -> str:
    if row["decided"] == row["versions"]:
        return "decided"
    mine = row["own"] + row["likely"] + row["grp"]
    if row["mixed"] or (row["third"] and mine):
        return "conflict"
    if row["own"]:
        return "own"
    if row["likely"]:
        return "likely"
    if row["grp"]:
        return "group"
    if row["third"]:
        return "third"
    return "unknown"


def family_verdict(row: dict) -> tuple[str | None, tuple[str, ...]]:
    """(how the lineage as a whole was decided, the values decided so far). The first is a value if every version
    was decided alike, "mixed" if every version was decided but not alike, and None while a version is open."""
    values = tuple(sorted(row["decisions"].split(","))) if row["decisions"] else ()
    if row["decided"] < row["versions"]:
        return None, values
    return (values[0] if len(values) == 1 else "mixed"), values


def unit_usage(conn: sqlite3.Connection) -> Counter:
    usage = Counter()
    for row in conn.execute("SELECT uses FROM pascal_module"):
        usage.update(json.loads(row["uses"]))
    return usage


def family_of(conn: sqlite3.Connection, digest: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT f.* FROM family f JOIN family_member m ON m.family_id=f.id WHERE m.hash=?", (digest,)
    ).fetchone()


def members_of(conn: sqlite3.Connection, family_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        """SELECT m.hash, m.seq, m.best_date, m.date_ok, m.date_source, b.size, b.proposal, b.authorship,
                  d.authorship AS decision, d.note, v.date AS fixed_date, COALESCE((SELECT a.text FROM annotation a WHERE a.hash=m.hash AND a.meaning='year' ORDER BY a.start LIMIT 1),
                           t.evidence) AS date_evidence,
                  (SELECT COUNT(*) FROM location l WHERE l.hash=m.hash) AS locations
           FROM family_member m JOIN blob b ON b.hash=m.hash
           LEFT JOIN decision d ON d.hash=m.hash LEFT JOIN version_date v ON v.hash=m.hash
           LEFT JOIN text_year t ON t.hash=m.hash
           WHERE m.family_id=? ORDER BY m.seq""",
        (family_id,),
    ).fetchall()
