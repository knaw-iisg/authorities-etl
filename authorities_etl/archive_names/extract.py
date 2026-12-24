"""Step 1: harvest IISG's EAD and list the archives' linked names.

Only names directly under ``<origination>`` or ``<controlaccess>`` count:
those are ArchivesSpace agent and subject records. Names tagged inside
titles and notes (``unittitle``, ``p``, ...) are markup in text with no record
behind them, so nothing can be suggested for them in ArchivesSpace.

Writes two files:

``headings.csv``: one row per key,
    ``key,tag,heading,sources,authority_ids,occurrences,archives``.
    ``sources`` lists every ``@source`` seen with the key; ``authority_ids``
    every ``source:authfilenumber`` pair.
``occurrences.csv``: one row per key and archive and place,
    ``key,archive,context,role,source,authfilenumber,count``.
"""

from __future__ import annotations

import collections
import csv
import json
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import requests

from .keys import TAGS, heading_key, normalize

ENDPOINT = "https://api.socialhistoryservices.org/solr/all/oai"
SET = "iish.archieven"
OAI = "{http://www.openarchives.org/OAI/2.0/}"
EAD = "{urn:isbn:1-931666-22-9}"
CONTEXTS = {"origination", "controlaccess"}
UA = "authorities-etl-archive-names/0.1 (IISG; python-requests)"

HEADING_FIELDS = ["key", "tag", "heading", "sources", "authority_ids", "occurrences", "archives"]
OCCURRENCE_FIELDS = ["key", "archive", "context", "role", "source", "authfilenumber", "count"]


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _get(params: dict, tries: int = 6) -> ET.Element:
    for i in range(tries):
        try:
            r = requests.get(ENDPOINT, params=params, headers={"User-Agent": UA}, timeout=180)
            if r.status_code == 200:
                return ET.fromstring(r.content)
            log(f"  HTTP {r.status_code}")
        except (requests.RequestException, ET.ParseError) as e:
            log(f"  {type(e).__name__}: {e}")
        time.sleep(10 * (i + 1))
    raise RuntimeError(f"OAI request failed after {tries} tries: {params}")


def harvest(set_spec: str = SET):
    """Yield ``(archive_id, <ead> element)``; fail unless the whole set was served."""
    params = {"verb": "ListRecords", "metadataPrefix": "ead", "set": set_spec}
    served, expected, pages = 0, None, 0
    while True:
        root = _get(params)
        lr = root.find(f"{OAI}ListRecords")
        if lr is None:
            raise RuntimeError(f"no ListRecords after {served} records")
        for rec in lr.findall(f"{OAI}record"):
            served += 1
            ident = rec.findtext(f"{OAI}header/{OAI}identifier") or ""
            ead = rec.find(f"{OAI}metadata/{EAD}ead")
            if ead is not None:
                yield ident.rsplit("/", 1)[-1], ead
        tok = lr.find(f"{OAI}resumptionToken")
        if tok is not None and tok.get("completeListSize"):
            expected = int(tok.get("completeListSize"))
        token = (tok.text or "").strip() if tok is not None else ""
        if not token:
            break
        params = {"verb": "ListRecords", "resumptionToken": token}
        pages += 1
        if pages % 20 == 0:
            log(f"... {served} records")
    if expected is not None and served != expected:
        raise RuntimeError(f"served {served} records but completeListSize is {expected}")
    log(f"harvested {served} records")


def linked_names(ead: ET.Element):
    """Yield ``(tag, heading, context, role, source, authfilenumber)``."""
    for parent in ead.iter():
        ctx = parent.tag[len(EAD):] if isinstance(parent.tag, str) and parent.tag.startswith(EAD) else None
        if ctx not in CONTEXTS:
            continue
        for el in parent:
            tag = el.tag[len(EAD):] if el.tag.startswith(EAD) else None
            if tag not in TAGS:
                continue
            heading = normalize("".join(el.itertext()))
            if heading:
                yield (tag, heading, ctx, el.get("role", ""), el.get("source", ""),
                       el.get("authfilenumber", ""))


def collect(records) -> tuple[list[dict], list[dict]]:
    occ = collections.Counter()
    headings: dict[str, dict] = {}
    for archive, ead in records:
        for tag, heading, ctx, role, source, afn in linked_names(ead):
            key = heading_key(tag, heading)
            h = headings.setdefault(key, {"key": key, "tag": tag, "heading": heading, "sources": set(),
                                          "authority_ids": set(), "occurrences": 0, "archives": set()})
            if source:
                h["sources"].add(source)
            if afn:
                h["authority_ids"].add(f"{source}:{afn}")
            h["occurrences"] += 1
            h["archives"].add(archive)
            occ[(key, archive, ctx, role, source, afn)] += 1
    heading_rows = [
        {**h, "sources": ";".join(sorted(h["sources"])), "authority_ids": ";".join(sorted(h["authority_ids"])),
         "archives": len(h["archives"])}
        for h in sorted(headings.values(), key=lambda h: (h["tag"], h["heading"], h["key"]))
    ]
    occurrence_rows = [dict(zip(OCCURRENCE_FIELDS, k + (n,))) for k, n in sorted(occ.items())]
    return heading_rows, occurrence_rows


def write_csv(path: Path, fields: list[str], rows) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def record_step(out_dir: Path, step: str, **info) -> None:
    """Note when a step ran (``snapshot.json``), for the provenance in the RDF."""
    path = out_dir / "snapshot.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    data[step] = info
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def run(out_dir: Path) -> None:
    started, counted = now(), []

    def counting(records):
        for r in records:
            counted.append(r[0])
            yield r

    heading_rows, occurrence_rows = collect(counting(harvest()))
    out_dir.mkdir(parents=True, exist_ok=True)
    record_step(out_dir, "extract", started=started, ended=now(), endpoint=ENDPOINT, set=SET,
                metadataPrefix="ead", records=len(counted))
    write_csv(out_dir / "headings.csv", HEADING_FIELDS, heading_rows)
    write_csv(out_dir / "occurrences.csv", OCCURRENCE_FIELDS, occurrence_rows)
    log(f"wrote {len(heading_rows)} headings and {len(occurrence_rows)} occurrence rows to {out_dir}")
