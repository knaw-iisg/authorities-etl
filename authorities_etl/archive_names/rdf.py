"""Archive headings -> RDF links with PROV-O provenance, from ``static/archive-names/``.

Each heading that has a link becomes ``archive-name:<key>`` (see
``keys.heading_key``) with its type, its heading as ``sdo:name "…"@und``, and
``sdo:sameAs`` to:

- the VIAF id or IISG authority the catalogue itself gives (``@authfilenumber``
  with source ``VIAF`` or ``NL-AmISG``; also VIAF-like numbers filed under
  ``ingest``);
- the Wikidata item, AAT concept or IISG authority in ``matches.csv``, when
  its state is ``exact`` or ``dominant``. ``proposed`` and ``unclear`` rows are
  not linked.

**Provenance.** Every ``sdo:sameAs`` triple is also described as an
``rdf:Statement`` (``archive-name:<key>/sameAs/<hash>``) that is a
``prov:Entity`` with

- ``prov:wasGeneratedBy`` the activity of the method that produced it, one
  activity per method (``activity/archive-names/<method>``). Each activity has
  its times (from ``snapshot.json``), the sources it ``prov:used``, and a
  ``prov:qualifiedAssociation`` with the software agent and the method as
  ``prov:Plan``. Match activities were ``prov:wasInformedBy`` the extraction;
- ``prov:wasDerivedFrom`` the IRIs the link was derived from (the VIAF id
  behind a Wikidata item, the IISG place authorities behind a place);
- ``sdo:description``: the match state, where there is one.

Without the snapshot files this does nothing.
"""

from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

from rdflib import RDF, RDFS, Graph, Literal, Namespace, URIRef
from rdflib.namespace import XSD

from ..prefixes import AUTHORITY, DATASET, ID, PROV, SDO, VIAF
from .keys import ARCHIVE_NAME

DEFAULT_DIR = Path(__file__).resolve().parent.parent.parent / "static" / "archive-names"
ACTIVITY = Namespace(ID + "activity/archive-names/")
PLAN = Namespace(ID + "plan/archive-names/")
SOFTWARE = URIRef(ID + "software/authorities-etl")
REPOSITORY = "https://github.com/knaw-iisg/authorities-etl"
DOC_URL = REPOSITORY + "/blob/main/static/archive-names/README.md"
WIKIDATA = URIRef("https://www.wikidata.org/")

LINKED_STATES = {"exact", "dominant"}
AGENT_TAGS = {"persname", "corpname", "famname", "name"}
AUTHORITY_KIND = {"persname": "person", "corpname": "organization", "famname": "person"}
TYPES = {"persname": SDO.Person, "corpname": SDO.Organization, "famname": SDO.Organization,
         "geogname": SDO.Place}
AUTHORITY_METHODS = ("iisg-authority-id", "iisg-authority-heading", "iisg-place-authority")
TARGET_METHODS = ("viaf-p214", "iisg-place-authority", "iso3166-p297")

# method -> (label, description, sources used, step whose times apply)
METHODS = {
    "catalogue-id": (
        "Id from the catalogue",
        "The id is in ArchivesSpace: @authfilenumber with source VIAF or NL-AmISG in IISG's EAD export.",
        [DATASET["archive"]], "extract"),
    "iisg-authority-id": (
        "IISG authority number",
        "The NL-AmISG id in the catalogue is the number of an IISG authority.",
        [DATASET["authorities"]], "match"),
    "iisg-authority-heading": (
        "Same heading in IISG's authority file",
        "The only IISG authority of the same kind (person or organisation) with exactly this heading.",
        [DATASET["authorities"]], "match"),
    "viaf-p214": (
        "VIAF id to Wikidata",
        "The one Wikidata item that has this VIAF id (property P214).",
        [WIKIDATA], "match"),
    "iisg-place-authority": (
        "Through IISG's place authorities",
        "The IISG place authorities with exactly this heading, and their Wikidata match.",
        [DATASET["authorities"], WIKIDATA], "match"),
    "iso3166-p297": (
        "ISO 3166 code to Wikidata",
        "The Wikidata item with this ISO 3166-1 code (property P297).",
        [WIKIDATA], "match"),
    "iisg-review": (
        "Checked by IISG",
        "Set or corrected by hand in matches.csv (source=iisg).",
        [], None),
}
STATE_TEXT = {
    "exact": "exact: one candidate",
    "dominant": "dominant: the clearest of several candidates",
}


def _read(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def links_for(h: dict, m: dict | None) -> list[tuple[URIRef, str, list[URIRef], str]]:
    """-> [(link, method, derived from, state)], first one per link wins."""
    tag = h["tag"]
    out = []
    for pair in filter(None, h["authority_ids"].split(";")):
        source, value = pair.split(":", 1)
        if tag in AGENT_TAGS and value.isdigit() and (source == "VIAF" or (source == "ingest" and len(value) >= 5)):
            out.append((VIAF[value], "catalogue-id", [], ""))
        elif source == "NL-AmISG" and tag in AUTHORITY_KIND and value.isdigit():
            out.append((URIRef(f"{AUTHORITY}{AUTHORITY_KIND[tag]}/{value}"), "catalogue-id", [], ""))
    if m and m["state"] in LINKED_STATES:
        methods = m["method"].split()
        hand = m.get("source") == "iisg"
        evidence = [URIRef(e) for e in m.get("evidence", "").split()]
        if m["target"]:
            method = "iisg-review" if hand else next((x for x in TARGET_METHODS if x in methods), "iisg-review")
            out.append((URIRef(m["target"]), method, evidence, m["state"]))
        auth_method = next((x for x in AUTHORITY_METHODS if x in methods), None)
        if auth_method:
            for a in m["iisg_authority"].split():
                out.append((URIRef(a), "iisg-review" if hand else auth_method, [], m["state"]))
    seen, unique = set(), []
    for link in out:
        if link[0] not in seen:
            seen.add(link[0])
            unique.append(link)
    return unique


def _statement_iri(key: str, link: URIRef) -> URIRef:
    return ARCHIVE_NAME[f"{key}/sameAs/{hashlib.sha1(str(link).encode()).hexdigest()[:12]}"]


def _describe_activities(g: Graph, methods: set[str], times: dict) -> None:
    g.add((SOFTWARE, RDF.type, PROV.SoftwareAgent))
    g.add((SOFTWARE, SDO.name, Literal("authorities-etl")))
    g.add((SOFTWARE, SDO.codeRepository, URIRef(REPOSITORY)))
    for method in sorted(methods):
        label, description, used, step = METHODS[method]
        act, plan, assoc = ACTIVITY[method], PLAN[method], ACTIVITY[f"{method}/association"]
        g.add((act, RDF.type, PROV.Activity))
        g.add((act, RDFS.label, Literal(f"Archive headings: {label}", lang="en")))
        g.add((act, PROV.wasAssociatedWith, SOFTWARE))
        g.add((act, PROV.qualifiedAssociation, assoc))
        g.add((assoc, RDF.type, PROV.Association))
        g.add((assoc, PROV.agent, SOFTWARE))
        g.add((assoc, PROV.hadPlan, plan))
        g.add((plan, RDF.type, PROV.Plan))
        g.add((plan, RDFS.label, Literal(label, lang="en")))
        g.add((plan, SDO.description, Literal(description, lang="en")))
        g.add((plan, SDO.url, URIRef(DOC_URL)))
        for source in used:
            g.add((act, PROV.used, source))
        when = times.get(step, {}) if step else {}
        for field, prop in (("started", PROV.startedAtTime), ("ended", PROV.endedAtTime)):
            if when.get(field):
                g.add((act, prop, Literal(when[field], datatype=XSD.dateTime)))
        if step == "match":
            g.add((act, PROV.wasInformedBy, ACTIVITY["catalogue-id"]))
    if any(METHODS[m][3] == "match" for m in methods) and "catalogue-id" not in methods:
        _describe_activities(g, {"catalogue-id"}, times)


def apply(g: Graph, snapshot_dir: Path = DEFAULT_DIR) -> int:
    """Add the links and their provenance to ``g``; return how many headings got a link."""
    matches = {r["key"]: r for r in _read(snapshot_dir / "matches.csv")}
    snapshot = snapshot_dir / "snapshot.json"
    times = json.loads(snapshot.read_text(encoding="utf-8")) if snapshot.exists() else {}
    used_methods: set[str] = set()
    n = 0
    for h in _read(snapshot_dir / "headings.csv"):
        links = links_for(h, matches.get(h["key"]))
        if not links:
            continue
        s = ARCHIVE_NAME[h["key"]]
        g.add((s, RDF.type, TYPES.get(h["tag"], SDO.DefinedTerm)))
        g.add((s, SDO.name, Literal(h["heading"], lang="und")))
        for link, method, derived, state in links:
            g.add((s, SDO.sameAs, link))
            st = _statement_iri(h["key"], link)
            g.add((st, RDF.type, RDF.Statement))
            g.add((st, RDF.type, PROV.Entity))
            g.add((st, RDF.subject, s))
            g.add((st, RDF.predicate, SDO.sameAs))
            g.add((st, RDF.object, link))
            g.add((st, PROV.wasGeneratedBy, ACTIVITY[method]))
            for d in derived:
                g.add((st, PROV.wasDerivedFrom, d))
            if state in STATE_TEXT:
                g.add((st, SDO.description, Literal(STATE_TEXT[state], lang="en")))
            used_methods.add(method)
        n += 1
    if used_methods:
        _describe_activities(g, used_methods, times)
    return n
