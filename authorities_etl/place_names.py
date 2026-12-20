"""Place authorities -> Wikidata links and language-tagged names.

IISG's place headings (MARC 151) carry no language, so the pipeline writes
them as ``sdo:name "…"@und``. For places matched to Wikidata, this module
replaces that with real names, following the naming rules documented at
``DOC_URL``:

- ``sdo:name``: the native name(s) in the place's own official language(s),
  plus the Dutch and English names;
- ``sdo:alternateName``: the IISG heading (``@und``), its bare name tagged
  with its source language where known (``"Pjatigorsk"@ru-Latn``), and the
  Wikidata aliases and historical names in the same languages;
- ``sdo:sameAs``: the Wikidata item;
- ``sdo:description``: the match state (exact / dominant / unclear) with a
  link to the documentation.

The pipeline never queries Wikidata itself. It reads two files under
``static/places/`` that a separate match script writes:

``wikidata-match.csv`` (curated; one row per place)
    ``place_id,state,qid,heading_lang,source,note``. ``state`` is
    ``exact``, ``dominant`` or ``unclear``. Rows with ``source=iisg`` are
    hand corrections, which the match script never overwrites.

``wikidata-names.csv`` (generated; one row per name)
    ``qid,property,lang,value``. ``property`` is ``name-native`` (a native
    name in a place language), ``name-audience`` (the nl/en name) or
    ``alternateName``.

If a matched place has no ``name-native`` row, its native name is unknown,
so the heading stays its ``sdo:name`` (``@und``) next to the nl/en names.

Without the two files the module does nothing, so the pipeline's output is
unchanged until the snapshot exists.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

from rdflib import Graph, Literal, URIRef

from .prefixes import PLACE, SDO, WD

DOC_URL = "https://knaw-iisg.github.io/iisg-docs-metadata/reference/place-names/"
DEFAULT_DIR = Path(__file__).resolve().parent.parent / "static" / "places"
NAME_LANG = "und"

LINKED_STATES = {"exact", "dominant"}

DESCRIPTIONS = {
    "exact": {
        "nl": f"Gekoppeld aan Wikidata (exact): één kandidaat met dezelfde naam. Zie {DOC_URL}",
        "en": f"Linked to Wikidata (exact): one candidate with the same name. See {DOC_URL}",
    },
    "dominant": {
        "nl": "Gekoppeld aan Wikidata (dominant): de duidelijkste van meerdere kandidaten "
              f"met dezelfde naam. Zie {DOC_URL}",
        "en": "Linked to Wikidata (dominant): the clearest of several candidates with the "
              f"same name. See {DOC_URL}",
    },
    "unclear": {
        "nl": "Niet gekoppeld aan Wikidata (onduidelijk): geen duidelijke overeenkomst, dus de "
              f"naam in het oorspronkelijke schrift is onbekend. Zie {DOC_URL}",
        "en": "Not linked to Wikidata (unclear): no clear match, so the name in the original "
              f"script is unknown. See {DOC_URL}",
    },
}

_QUALIFIER = re.compile(r"\s*\([^()]*\)\s*$")


@dataclass
class Snapshot:
    match: dict[str, dict] = field(default_factory=dict)  # place_id -> row
    names: dict[str, list[tuple[str, str, str]]] = field(default_factory=dict)  # qid -> rows

    @property
    def active(self) -> bool:
        return bool(self.match)


def load(directory: Path = DEFAULT_DIR) -> Snapshot:
    """Read the two snapshot files; an empty Snapshot if either is missing."""
    match_path, names_path = directory / "wikidata-match.csv", directory / "wikidata-names.csv"
    if not (match_path.exists() and names_path.exists()):
        return Snapshot()
    snap = Snapshot()
    with match_path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            snap.match[row["place_id"].strip()] = row
    with names_path.open(encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            snap.names.setdefault(row["qid"].strip(), []).append(
                (row["property"].strip(), row["lang"].strip(), row["value"]))
    return snap


_default: Snapshot | None = None


def default_snapshot() -> Snapshot:
    global _default
    if _default is None:
        _default = load()
    return _default


def bare_name(heading: str) -> str:
    """'Frunze (Kirgizija) (Russia)' -> 'Frunze'; a trailing full stop is dropped."""
    name = re.sub(r"\)\.$", ")", heading.strip())
    while True:
        stripped = _QUALIFIER.sub("", name)
        if stripped == name or not stripped:
            return name
        name = stripped


def _describe(g: Graph, subject: URIRef, state: str) -> None:
    for lang, text in DESCRIPTIONS[state].items():
        g.add((subject, SDO.description, Literal(text, lang=lang)))


def apply(subject: URIRef, heading: str | None, g: Graph, snapshot: Snapshot | None = None) -> None:
    """Add Wikidata names, sameAs and the match state to a place in ``g``."""
    snap = default_snapshot() if snapshot is None else snapshot
    if not snap.active or not str(subject).startswith(str(PLACE)):
        return
    row = snap.match.get(str(subject)[len(str(PLACE)):])
    state = (row or {}).get("state", "").strip()
    qid = (row or {}).get("qid", "").strip()
    if state not in LINKED_STATES or not qid:
        _describe(g, subject, "unclear")
        return

    rows = snap.names.get(qid, [])
    # NDE allows one sdo:name per language tag (case-insensitive): a native name wins over
    # the nl/en name in the same language, and the first row wins otherwise. A losing
    # value is kept as an alternateName.
    chosen: dict[str, tuple[str, str]] = {}
    for wanted in ("name-native", "name-audience"):
        for prop, lang, value in rows:
            if prop == wanted and lang.lower() not in chosen:
                chosen[lang.lower()] = (lang, value)
    names = set(chosen.values())
    rows = rows + [("alternateName", lang, value) for prop, lang, value in rows
                   if prop.startswith("name-") and (lang, value) not in names]
    native_known = any(prop == "name-native" for prop, _, _ in rows)

    if heading and native_known:
        heading_lit = Literal(heading, lang=NAME_LANG)
        g.remove((subject, SDO.name, heading_lit))
        g.add((subject, SDO.alternateName, heading_lit))
    for lang, value in names:
        g.add((subject, SDO.name, Literal(value, lang=lang)))
    for prop, lang, value in rows:
        if prop == "alternateName" and (lang, value) not in names:
            g.add((subject, SDO.alternateName, Literal(value, lang=lang)))
    if heading:
        bare = bare_name(heading)
        lang = (row.get("heading_lang") or "").strip() or NAME_LANG
        # An untagged bare name that equals one of the names adds nothing ("Den Haag"@und
        # next to "Den Haag"@nl); a tagged one does ("Shanghai"@zh-Latn-pinyin).
        redundant = (lang, bare) in names or (lang == NAME_LANG and bare in {v for _, v in names})
        if bare and bare != heading and not redundant:
            g.add((subject, SDO.alternateName, Literal(bare, lang=lang)))

    g.add((subject, SDO.sameAs, WD[qid]))
    _describe(g, subject, state)
