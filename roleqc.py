"""Streaming parser for the Québec property-assessment roll open format (MEFQ).

The dataset (donneesouvertes.affmunqc.net / Données Québec) ships as a ZIP of
per-municipality XML files following the MEFQ "format ouvert" schema (verified
against a real 2026 file, RL.xsd VERSION 2.9). Owners' names, postal addresses
and cadastre are redacted in this open release — no personal data here.

Real structure (confirmed):
  <RL>
    <VERSION>2.9</VERSION>
    <RLM01A>NR971</RLM01A>          municipality code (root, once)
    <RLM02A>2025</RLM02A>           roll reference year (root, once)
    <RLUEx>                         one évaluation unit (repeated)
      <RL0101><RL0101x><RL0101Gx>street name</RL0101Gx>...
      <RL0104><RL0104A/><RL0104B/><RL0104C/></RL0104>   matricule parts
      <RL0402A>terrain</RL0402A>
      <RL0403A>bâtiment</RL0403A>
      <RL0404A>immeuble</RL0404A>   (= terrain + bâtiment)
      <RL0405A>immeuble au rôle antérieur</RL0405A>
      ...
    </RLUEx>
  </RL>

Each unit is flattened to {local_tag: text} over all leaf tags and stored
verbatim as JSONB, so nothing is lost. A few tags are additionally lifted into
typed columns for convenience.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

UNIT_TAG = "RLUEx"
# Root-level header leaf tags, captured once per file.
ROOT_HEADER_TAGS = {"RLM01A", "RLM02A", "VERSION"}

# Matricule is split across these leaf tags inside the RL0104 group.
MATRICULE_PARTS = ["RL0104A", "RL0104B", "RL0104C"]

# leaf tag -> typed column (verified against the real schema).
KNOWN_TAGS = {
    "nom_rue": "RL0101Gx",
    "valeur_terrain": "RL0402A",
    "valeur_batiment": "RL0403A",
    "valeur_immeuble": "RL0404A",
    "valeur_immeuble_anterieure": "RL0405A",
}
NUMERIC_COLUMNS = {
    "valeur_terrain", "valeur_batiment", "valeur_immeuble", "valeur_immeuble_anterieure",
}

_NUM_RE = re.compile(r"-?\d+(?:[.,]\d+)?")


def _local(tag: str) -> str:
    """Strip any XML namespace: '{ns}RL0104A' -> 'RL0104A'."""
    return tag.rsplit("}", 1)[-1]


def _leaves(elem: ET.Element) -> dict:
    """All leaf descendants of elem as {local_tag: text} (first wins on dup)."""
    out: dict[str, str] = {}
    for child in elem.iter():
        if len(child) == 0:  # leaf node
            text = (child.text or "").strip()
            if text:
                out.setdefault(_local(child.tag), text)
    return out


def parse_number(raw):
    if raw is None:
        return None
    m = _NUM_RE.search(str(raw).replace(" ", "").replace(" ", ""))
    if not m:
        return None
    num = m.group(0).replace(",", ".")
    try:
        f = float(num)
        return int(f) if f.is_integer() else f
    except ValueError:
        return None


def iter_units(source, unit_tag: str = UNIT_TAG):
    """Yield (header_dict, unit_leaves_dict) for each unit, streaming.

    `source` is a file path or a binary file object (e.g. zipfile.open()).
    Memory stays flat: each unit is cleared after it is yielded.
    """
    header: dict = {}
    context = ET.iterparse(source, events=("start", "end"))
    _, root = next(context)  # the real root element <RL>
    seen = 0
    for event, elem in context:
        if event != "end":
            continue
        lt = _local(elem.tag)
        if lt in ROOT_HEADER_TAGS:
            header[lt] = (elem.text or "").strip()
        elif lt == unit_tag:
            yield header, _leaves(elem)
            elem.clear()
            seen += 1
            if seen % 500 == 0:
                root.clear()  # header already captured; free processed units


def unit_to_row(header: dict, leaves: dict) -> dict:
    """Map one unit to a DB row: typed convenience columns + full JSONB."""
    matricule = "".join(leaves.get(p, "") for p in MATRICULE_PARTS) or None
    row = {
        "municipalite": header.get("RLM01A"),
        "annee_role": header.get("RLM02A"),
        "matricule": matricule,
        "data": leaves,
    }
    for col, tag in KNOWN_TAGS.items():
        val = leaves.get(tag)
        row[col] = parse_number(val) if col in NUMERIC_COLUMNS else val
    return row
