"""Streaming parser for the Québec property-assessment roll open format (MEFQ).

The dataset (donneesouvertes.affmunqc.net / Données Québec) ships as a ZIP of
~1,140 XML files, one per municipality, following the MEFQ "format ouvert"
schema. Owners' names, postal addresses and cadastre are redacted in this open
release, so there is no personal data here.

Design principle — robust to the exact schema:
  Each évaluation unit is flattened to a dict of {local_tag_name: text} covering
  every leaf tag inside it. That dict is stored verbatim as JSONB, so the load
  is correct even where the "friendly" column guesses below are wrong. A small
  set of KNOWN_* tags is additionally lifted into typed columns for convenience;
  those tag names are BEST-EFFORT and must be confirmed against a real file and
  the official guide (see README). Getting them wrong loses nothing — the value
  is still in the JSONB.

Parsing is streamed with iterparse and clears each unit after yielding it, so a
multi-GB municipality file uses flat memory.
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET

# Tag whose closing marks one évaluation unit. VERIFY against a real file.
UNIT_TAG = "RLUEx"
# Header block emitted once per municipality file. VERIFY.
HEADER_TAG = "RLMH"

# BEST-EFFORT tag -> typed column. VERIFY against the MEFQ guide; the JSONB
# `data` column always holds the full set regardless of these.
MATRICULE_TAG = "RL0104A"
KNOWN_VALUE_TAGS = {
    "valeur_terrain": "RL0402A",
    "valeur_batiment": "RL0402B",
    "valeur_immeuble": "RL0404A",
}
# Best-effort municipality code within the header block. VERIFY.
HEADER_MUNI_TAGS = ["RLMHMUNIC", "RL0201Gx", "RLMHNOMDG"]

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


def parse_number(raw: str | None):
    if raw is None:
        return None
    m = _NUM_RE.search(raw.replace(" ", "").replace(" ", ""))
    if not m:
        return None
    num = m.group(0).replace(",", ".")
    try:
        f = float(num)
        return int(f) if f.is_integer() else f
    except ValueError:
        return None


def iter_units(source, unit_tag: str = UNIT_TAG, header_tag: str = HEADER_TAG):
    """Yield (header_dict, unit_leaves_dict) for each unit, streaming.

    `source` is a file path or a binary file object (e.g. zipfile.open()).
    """
    header: dict = {}
    context = ET.iterparse(source, events=("end",))
    root = None
    seen = 0
    for _, elem in context:
        if root is None:
            root = elem  # first end-event element is deepest; root cleared below
        lt = _local(elem.tag)
        if lt == header_tag and not header:
            header = _leaves(elem)
            elem.clear()
        elif lt == unit_tag:
            yield header, _leaves(elem)
            elem.clear()
            seen += 1
            if seen % 1000 == 0 and root is not None:
                root.clear()


def unit_to_row(header: dict, leaves: dict) -> dict:
    """Map one unit to a DB row: typed best-effort columns + full JSONB."""
    muni = next((header[t] for t in HEADER_MUNI_TAGS if t in header), None)
    row = {
        "municipalite": muni,
        "matricule": leaves.get(MATRICULE_TAG),
        "data": leaves,
    }
    for col, tag in KNOWN_VALUE_TAGS.items():
        row[col] = parse_number(leaves.get(tag))
    return row
