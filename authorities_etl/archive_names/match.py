"""Step 2: match archive headings, and write the suggestions for ArchivesSpace.

Reads ``headings.csv``, ``occurrences.csv`` and ``drafts.csv``, and the
places snapshot (``static/places/wikidata-match.csv``). Writes
``matches.csv`` (the curated file: rows with ``source=iisg`` are kept as
they are) and ``suggestions.csv`` (generated, for ArchivesSpace staff).

This first batch matches:

- names with a VIAF id (also VIAF-like numbers filed under ``ingest``):
  Wikidata by P214;
- persons and organisations: the IISG authority of the same kind with exactly
  the same heading (one only; several = ambiguous, not linked), its VIAF link
  from MARC 035, and Wikidata by that VIAF id;
- ``NL-AmISG`` ids: the IISG authority with that number;
- places: through the IISG place authority with the same heading and that
  place's Wikidata match; ISO 3166 codes (P297) as a fallback and a check;
- genre/form terms: AAT, drafted by hand in ``drafts.csv`` (state ``proposed``);
- topics: IISG's own compound categories ("Strikes/Labour conflicts"), so no
  single target. They get a Wikidata label-search candidate per part, for
  review only (state ``unclear``).

Names without an id and without an IISG authority of the same heading stay unmatched.
"""

from __future__ import annotations

import collections
import csv
import json
import re
import sys
import time
from pathlib import Path

import requests

from ..place_match.run import LDMAX, PLACE_PREFIX, WDQS, sparql
from ..prefixes import AUTHORITY, VIAF
from .extract import now, record_step, write_csv
from .keys import ASPACE_TYPES

PLACES_MATCH = Path(__file__).resolve().parent.parent.parent / "static" / "places" / "wikidata-match.csv"
CACHE = Path(__file__).resolve().parent.parent.parent / "derived" / "archive-names-cache.json"
UA = "authorities-etl-archive-names/0.1 (IISG; python-requests)"
WD = "http://www.wikidata.org/entity/"

MATCH_FIELDS = ["key", "tag", "heading", "state", "target", "method", "evidence", "iisg_authority",
                "candidates", "source", "note"]
SUGGESTION_FIELDS = ["suggestion_id", "action", "aspace_type", "heading", "current_source",
                     "current_authority_id", "proposed_source", "proposed_authority_id", "proposed_uri",
                     "confidence", "method", "occurrences", "archives", "example_archives", "note",
                     "aspace_uri"]
LINKED_STATES = {"exact", "dominant"}
AGENT_TAGS = {"persname", "corpname", "famname", "name"}
_VIAF_LIKE = re.compile(r"^\d{5,10}$")
_ISO = re.compile(r"^[A-Z]{2}$")
AUTHORITY_KIND = {"persname": "person", "corpname": "organization", "famname": "person"}  # NL-AmISG ids
HEADING_KIND = {"persname": "person", "corpname": "organization"}  # heading match: same kind only


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


# --- lookups (cached) ---------------------------------------------------------------------------

class Lookups:
    def __init__(self, cache_path: Path | None = CACHE):
        self.path = cache_path
        self.data = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path and cache_path.exists() else {}

    def save(self) -> None:
        if self.path:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=0), encoding="utf-8")

    def _by_property(self, prop: str, values: list[str]) -> dict[str, list[str]]:
        store = self.data.setdefault(prop, {})
        todo = sorted(set(values) - set(store))
        for i in range(0, len(todo), 200):
            chunk = todo[i:i + 200]
            vals = " ".join(json.dumps(v) for v in chunk)
            rows = sparql(WDQS, f"SELECT ?v ?item WHERE {{ VALUES ?v {{ {vals} }} ?item wdt:{prop} ?v . }}")
            found = collections.defaultdict(list)
            for b in rows:
                found[b["v"]["value"]].append(b["item"]["value"][len(WD):])
            for v in chunk:
                store[v] = sorted(found.get(v, []))
            self.save()
        return {v: store[v] for v in values}

    def viaf(self, ids: list[str]) -> dict[str, list[str]]:
        return self._by_property("P214", ids)

    def iso(self, codes: list[str]) -> dict[str, list[str]]:
        return self._by_property("P297", codes)

    def places(self) -> dict[str, list[str]]:
        """IISG place heading -> place authority ids (from LDMAX)."""
        if "places" not in self.data:
            rows = sparql(LDMAX, "PREFIX schema: <https://schema.org/> SELECT ?place ?name WHERE { "
                                 "?place schema:name ?name . FILTER(STRSTARTS(STR(?place), "
                                 f'"{PLACE_PREFIX}")) }}')
            by_name = collections.defaultdict(set)
            for b in rows:
                by_name[b["name"]["value"]].add(b["place"]["value"][len(PLACE_PREFIX):])
            self.data["places"] = {k: sorted(v) for k, v in by_name.items()}
            self.save()
        return self.data["places"]

    def authorities(self, headings: list[str]) -> dict[str, dict[str, list[list]]]:
        """Heading -> {"person"|"organization": [[authority id, [sameAs IRIs]], ...]} (from LDMAX)."""
        store = self.data.setdefault("authorities", {})
        todo = sorted(set(headings) - set(store))
        for i in range(0, len(todo), 100):
            chunk = todo[i:i + 100]
            vals = " ".join(f"{json.dumps(h, ensure_ascii=False)} {json.dumps(h, ensure_ascii=False)}@und"
                            for h in chunk)
            rows = sparql(LDMAX, "PREFIX schema: <https://schema.org/> SELECT ?a ?n ?same WHERE { "
                                 f"VALUES ?n {{ {vals} }} ?a schema:name ?n . "
                                 f'FILTER(STRSTARTS(STR(?a), "{AUTHORITY}person/") || '
                                 f'STRSTARTS(STR(?a), "{AUTHORITY}organization/")) '
                                 "OPTIONAL { ?a schema:sameAs ?same } }")
            # heading -> kind -> authority id -> sameAs IRIs
            found: dict = collections.defaultdict(lambda: collections.defaultdict(lambda: collections.defaultdict(set)))
            for r in rows:
                kind, ident = r["a"]["value"][len(AUTHORITY):].split("/", 1)
                links = found[r["n"]["value"]][kind][ident]
                if "same" in r:
                    links.add(r["same"]["value"])
            for h in chunk:
                store[h] = {kind: [[ident, sorted(s)] for ident, s in sorted(ids.items())]
                            for kind, ids in found.get(h, {}).items()}
            if i % 2000 == 0:
                log(f"  authorities: {i + len(chunk)} of {len(todo)} headings")
                self.save()
        self.save()
        return {h: store[h] for h in headings}

    def search(self, text: str) -> list[tuple[str, str, str]]:
        store = self.data.setdefault("search", {})
        if text not in store:
            for attempt in range(8):
                r = requests.get("https://www.wikidata.org/w/api.php", headers={"User-Agent": UA}, timeout=60,
                                 params={"action": "wbsearchentities", "search": text, "language": "en",
                                         "type": "item", "limit": 1, "format": "json", "maxlag": 5})
                if r.status_code != 429 and "maxlag" not in r.text[:200]:
                    break
                wait = int(r.headers.get("Retry-After", 0) or 0) or 15 * (attempt + 1)
                log(f"  Wikidata search: HTTP {r.status_code}, waiting {wait}s")
                time.sleep(wait)
            r.raise_for_status()
            store[text] = [(s["id"], s.get("label", ""), s.get("description", ""))
                           for s in r.json().get("search", [])]
            self.save()
            time.sleep(1)
        return [tuple(x) for x in store[text]]


# --- decisions ----------------------------------------------------------------------------------

def parse_ids(value: str) -> list[tuple[str, str]]:
    return [tuple(p.split(":", 1)) for p in value.split(";") if ":" in p]


def place_route(heading: str, places: dict, place_qids: dict) -> tuple[str, str, str, str]:
    """-> (state, qid, iisg_authority, note) via IISG place authorities with this heading."""
    ids = places.get(heading, [])
    if not ids:
        return "", "", "", "no IISG place authority with this heading"
    linked = {place_qids[i][1] for i in ids if place_qids.get(i, ("", ""))[0] in LINKED_STATES}
    states = {place_qids[i][0] for i in ids if place_qids.get(i, ("", ""))[0] in LINKED_STATES}
    auth = " ".join(f"{PLACE_PREFIX}{i}" for i in ids)
    if len(linked) == 1:
        state = "exact" if states == {"exact"} else "dominant"
        return state, linked.pop(), auth, ""
    if len(linked) > 1:
        return "", "", auth, "IISG place authorities with this heading link to different items: " + \
            " ".join(sorted(linked))
    return "", "", auth, "IISG place authority not linked to Wikidata"


def _viaf_ids(iris) -> list[str]:
    return [i.rsplit("/", 1)[1] for i in iris if i.startswith(str(VIAF))]


def _decide_agent(row: dict, viaf: list[str], amisg: list[str], lk: Lookups, found: dict) -> dict | None:
    """Catalogue ids first (VIAF, NL-AmISG), then the IISG authority with the same heading."""
    tag = row["tag"]
    kind = HEADING_KIND.get(tag)
    cands = found.get(kind, []) if kind else []
    methods, notes = [], []
    authority_viaf: list[str] = []

    if amisg and tag in AUTHORITY_KIND:
        row["iisg_authority"] = " ".join(f"{AUTHORITY}{AUTHORITY_KIND[tag]}/{v}" for v in amisg)
        methods.append("iisg-authority-id")
    elif len(cands) == 1:
        ident, same = cands[0]
        row["iisg_authority"] = f"{AUTHORITY}{kind}/{ident}"
        methods.append("iisg-authority-heading")
        authority_viaf = _viaf_ids(same)
    elif len(cands) > 1:
        notes.append(f"{len(cands)} IISG {kind} authorities have this heading: " +
                     " ".join(c[0] for c in cands[:10]))

    if viaf and authority_viaf and set(viaf) != set(authority_viaf):
        notes.append(f"catalogue VIAF {' '.join(viaf)} differs from the authority's VIAF "
                     f"{' '.join(authority_viaf)}")
    all_viaf = list(dict.fromkeys(viaf + authority_viaf))
    if all_viaf:
        found_q = lk.viaf(all_viaf)
        qids = sorted({q for v in all_viaf for q in found_q[v]})
        if len(qids) == 1:
            row["target"] = WD + qids[0]
            row["evidence"] = " ".join(str(VIAF[v]) for v in all_viaf if found_q[v])
            methods.append("viaf-p214")
        elif qids:
            notes.append("VIAF id is on several Wikidata items: " + " ".join(qids))
        else:
            notes.append(f"VIAF {' '.join(all_viaf)} is not on any Wikidata item (P214)")

    if not (methods or notes or viaf):
        return None  # no id and no IISG authority with this heading
    if methods:
        row["state"] = "exact"
    row["method"] = " ".join(methods)
    row["note"] = "; ".join(notes)
    return row


def decide(h: dict, lk: Lookups, places: dict, place_qids: dict, drafts: dict,
           authorities: dict | None = None) -> dict | None:
    tag, heading = h["tag"], h["heading"]
    ids = parse_ids(h["authority_ids"])
    row = {"key": h["key"], "tag": tag, "heading": heading, "state": "unclear", "target": "",
           "method": "", "evidence": "", "iisg_authority": "", "candidates": "", "source": "matcher", "note": ""}

    viaf = [v for s, v in ids if s == "VIAF" or (s == "ingest" and tag in AGENT_TAGS and _VIAF_LIKE.match(v))]
    amisg = [v for s, v in ids if s == "NL-AmISG"]
    iso = [v for s, v in ids if _ISO.match(v) and tag == "geogname"]

    if tag in AGENT_TAGS:
        return _decide_agent(row, viaf, amisg, lk, (authorities or {}).get(heading, {}))

    if tag == "geogname":
        state, qid, auth, note = place_route(heading, places, place_qids)
        row["iisg_authority"] = auth
        iso_qids = sorted({q for c in iso for q in lk.iso([c])[c]})
        if qid:
            row.update(state=state, target=WD + qid, method="iisg-place-authority", evidence=auth)
            if iso_qids and iso_qids != [qid]:
                note = f"ISO 3166 code {'/'.join(iso)} gives {' '.join(iso_qids)} (P297)"
        elif len(iso_qids) == 1:
            row.update(state="exact", target=WD + iso_qids[0], method="iso3166-p297")
        row["note"] = note
        return row

    draft = drafts.get((tag, heading))
    if draft:
        row.update(state="proposed", target=draft["target"], method="draft",
                   note="; ".join(x for x in (draft["label"], draft["note"]) if x))
        return row

    if tag == "subject":
        parts = [p.strip() for p in heading.split("/") if p.strip()]
        cands = []
        for p in parts:
            hit = lk.search(p)
            cands.append(f"{p} = {hit[0][0]} {hit[0][1]}" if hit else f"{p} = ?")
        row.update(method="label-search", candidates=" | ".join(cands),
                   note="IISG thematic category; candidates per part, for review")
        return row
    return row


def cross_type(headings: list[dict]) -> dict[str, list[str]]:
    """key -> notes about the same heading under another element."""
    by_text = collections.defaultdict(list)
    for h in headings:
        by_text[h["heading"]].append(h)
    out = {}
    for hs in by_text.values():
        if len({h["tag"] for h in hs}) < 2:
            continue
        for h in hs:
            others = [f"{o['tag']} ({o['occurrences']}x)" for o in hs if o["tag"] != h["tag"]]
            out[h["key"]] = others
    return out


def suggestions(headings: list[dict], matches: dict[str, dict], examples: dict[str, list[str]]) -> list[dict]:
    rows = []
    mixed = cross_type(headings)
    for h in headings:
        key, tag = h["key"], h["tag"]
        m = matches.get(key)
        base = {"aspace_type": ASPACE_TYPES[tag], "heading": h["heading"], "current_source": h["sources"],
                "current_authority_id": ";".join(v for _, v in parse_ids(h["authority_ids"])),
                "occurrences": h["occurrences"], "archives": h["archives"],
                "example_archives": " ".join(examples.get(key, [])[:5]), "aspace_uri": ""}
        ids = parse_ids(h["authority_ids"])

        for s, v in ids:  # catalogue ids filed under the wrong source
            right = ("VIAF" if tag in AGENT_TAGS and _VIAF_LIKE.match(v) else
                     "iso-3166" if tag == "geogname" and _ISO.match(v) else None)
            if s == "ingest" and right:
                rows.append({**base, "suggestion_id": f"{key}:fix-source", "action": "fix-source",
                             "proposed_source": right, "proposed_authority_id": v, "proposed_uri": "",
                             "confidence": "exact", "method": "id-pattern",
                             "note": f"authority id {v} is filed under source 'ingest'"})
                break

        has_id = bool(ids)
        if m and m["state"] in LINKED_STATES | {"proposed"} and not has_id:
            target, note = m["target"], m["note"]
            if "iisg-authority-heading" in m["method"].split():
                # IISG's own authority: links the record to the library catalogue as well.
                uri = m["iisg_authority"]
                src, ident = "NL-AmISG", uri.rsplit("/", 1)[1]
                if target:
                    note = "; ".join(x for x in (f"its VIAF gives {target}", note) if x)
                target = uri
            elif target.startswith(WD):
                src, ident = "wikidata", target[len(WD):]
            elif "vocab.getty.edu/aat/" in target:
                src, ident = "aat", target.rsplit("/", 1)[1]
            else:
                src, ident = "", target
            if target:
                rows.append({**base, "suggestion_id": f"{key}:add-id", "action": "add-id",
                             "proposed_source": src, "proposed_authority_id": ident, "proposed_uri": target,
                             "confidence": m["state"], "method": m["method"], "note": note})

        if key in mixed:
            rows.append({**base, "suggestion_id": f"{key}:check-type", "action": "check-type",
                         "proposed_source": "", "proposed_authority_id": "", "proposed_uri": "",
                         "confidence": "", "method": "same-heading",
                         "note": "same heading also used as " + ", ".join(mixed[key])})
    return rows


def run(out_dir: Path, lookups: Lookups | None = None) -> None:
    started = now()
    headings = read_csv(out_dir / "headings.csv")
    if not headings:
        raise SystemExit(f"no {out_dir / 'headings.csv'}: run the extract step first")
    lk = lookups or Lookups()
    drafts = {(d["tag"], d["heading"]): d for d in read_csv(out_dir / "drafts.csv")}
    kept = {r["key"]: r for r in read_csv(out_dir / "matches.csv") if r["source"] == "iisg"}
    place_qids = {r["place_id"]: (r["state"], r["qid"]) for r in read_csv(PLACES_MATCH)}
    places = lk.places() if any(h["tag"] == "geogname" for h in headings) else {}
    authorities = lk.authorities([h["heading"] for h in headings if h["tag"] in HEADING_KIND])

    matches = {}
    for h in headings:
        if h["key"] in kept:
            matches[h["key"]] = kept[h["key"]]
            continue
        row = decide(h, lk, places, place_qids, drafts, authorities)
        if row:
            matches[row["key"]] = row
    known = {h["key"] for h in headings}
    for key, r in kept.items():  # hand rows whose heading left the archives stay, marked
        if key not in known:
            matches[key] = {**r, "note": (r["note"] + "; " if r["note"] else "") + "heading no longer in the archives"}

    examples = collections.defaultdict(list)
    for o in read_csv(out_dir / "occurrences.csv"):
        if o["archive"] not in examples[o["key"]]:
            examples[o["key"]].append(o["archive"])
    for v in examples.values():
        v.sort()

    match_rows = sorted(matches.values(), key=lambda r: (r["tag"], r["heading"]))
    write_csv(out_dir / "matches.csv", MATCH_FIELDS, match_rows)
    sugg = suggestions(headings, matches, examples)
    write_csv(out_dir / "suggestions.csv", SUGGESTION_FIELDS, sugg)
    record_step(out_dir, "match", started=started, ended=now())
    states = collections.Counter((r["tag"], r["state"]) for r in match_rows)
    log("matches: " + ", ".join(f"{t} {s} {n}" for (t, s), n in sorted(states.items())))
    log("suggestions: " + ", ".join(f"{a} {n}" for a, n in collections.Counter(r["action"] for r in sugg).items()))
