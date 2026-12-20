"""Match IISG place authorities to Wikidata and write the static/places snapshot.

Run by hand, not by the nightly pipeline (which only reads the snapshot):

    python -m authorities_etl.place_match            # all places, from LDMAX
    python -m authorities_etl.place_match --sample 50

Steps:
1. Fetch every place authority with its heading from LDMAX (queries/ldmax-places.rq).
2. Look up each heading name as an exact Wikidata label or alias in the matcher languages
   (queries/wikidata-lookup.rq), keep candidates in the heading's countries, and give each
   place a state: exact (one candidate), dominant (one with >= 2x the sitelinks of the next)
   or unclear (ambiguous, none, or only in another country).
3. Fetch the names of the linked items in their place languages, nl and en
   (queries/wikidata-names.rq) and apply the naming rules.
4. Write wikidata-match.csv and wikidata-names.csv. Rows of wikidata-match.csv with
   source=iisg are hand corrections and are kept as they are.

Lookups are cached in a JSON file after every batch, so an interrupted run resumes.
"""

from __future__ import annotations

import argparse
import csv
import json
import random
import re
import sys
import time
from pathlib import Path

import requests

from ..place_names import DEFAULT_DIR, bare_name
from .qualifiers import parse
from .translit import source_language

QUERIES = Path(__file__).resolve().parent / "queries"
WDQS = "https://query.wikidata.org/sparql"
LDMAX = "https://sparql.ldmax.nl/iisg"
UA = "authorities-etl-place-match/0.2 (IISG; python-requests)"
MATCH_LANGS = ["mul", "en", "nl", "de", "fr", "es", "it", "pt", "pl", "cs", "sk", "hu", "ro", "sv",
               "da", "nb", "fi", "tr", "id", "hr", "sl", "sr", "bg", "lt", "lv", "et"]
AUDIENCE = ["nl", "en"]
USSR_QUALIFIER = "Russia"  # "(Russia)" in IISG headings means the USSR: always try ru.
PLACE_PREFIX = "https://iisg.amsterdam/authority/place/"
MATCH_FIELDS = ["place_id", "state", "qid", "heading_lang", "source", "note"]
NAMES_FIELDS = ["qid", "property", "lang", "value"]
_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2066-\u2069\ufeff]")  # zero-width and bidi controls
# Wikidata aliases include codes and symbols; they aren't names. Dropped: upper-case codes
# ("DE-NI", "NI"), lower-case codes of 1-3 letters ("ke", "nl", "aze"), flag emoji ("🇰🇪"),
# phone codes ("+256") and labelled codes ("003 (UN M.49 code)"). Short names in mixed case
# ("Aix", "Bug", "Asd") and names with digits ("10e arrondissement") are kept.
_CODE = re.compile(r"^[A-Z0-9][A-Z0-9.-]{0,5}$|^[a-z]{1,3}$|^\+|code\)$|[\U0001F1E6-\U0001F1FF]")


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def query(name: str) -> str:
    return (QUERIES / name).read_text(encoding="utf-8")


def sparql(endpoint: str, text: str, tries: int = 6) -> list[dict]:
    for i in range(tries):
        try:
            r = requests.post(endpoint, data={"query": text},
                              headers={"User-Agent": UA, "Accept": "application/sparql-results+json"},
                              timeout=120)
        except requests.RequestException as e:  # timeouts, dropped connections
            wait = 30 * (i + 1)
            log(f"  {type(e).__name__}, retrying in {wait}s")
            time.sleep(wait)
            continue
        if r.status_code == 200:
            return r.json()["results"]["bindings"]
        wait = int(r.headers.get("Retry-After", 10 * (i + 1)))
        log(f"  HTTP {r.status_code}, retrying in {wait}s")
        time.sleep(wait)
    raise RuntimeError(f"SPARQL query to {endpoint} failed after {tries} tries")


def lit(text: str, lang: str) -> str:
    return json.dumps(text, ensure_ascii=False) + "@" + lang


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", _INVISIBLE.sub("", text)).strip()


# --- step 1: places ---------------------------------------------------------------------------

def fetch_places() -> list[tuple[str, str]]:
    rows = sparql(LDMAX, query("ldmax-places.rq"))
    return sorted((b["place"]["value"][len(PLACE_PREFIX):], b["name"]["value"]) for b in rows)


# --- step 2: match -----------------------------------------------------------------------------

def lookup(names: list[str]) -> dict:
    values = " ".join(lit(n, lang) for n in names for lang in MATCH_LANGS)
    out: dict = {}
    for b in sparql(WDQS, query("wikidata-lookup.rq").replace("#NAMES#", values)):
        qid = b["item"]["value"].rsplit("/", 1)[1]
        c = out.setdefault(b["label"]["value"], {}).setdefault(
            qid, {"langs": set(), "iso": set(), "sitelinks": 0})
        c["langs"].add(b["label"].get("xml:lang"))
        if "iso" in b:
            c["iso"].add(b["iso"]["value"])
        c["sitelinks"] = max(c["sitelinks"], int(b.get("sitelinks", {}).get("value", 0)))
    return out


def lookup_all(names: list[str], cache_path: Path, batch: int) -> dict:
    hits, done = {}, set()
    if cache_path.exists():
        c = json.loads(cache_path.read_text(encoding="utf-8"))
        done = set(c["done"])
        hits = {n: {q: {**v, "langs": set(v["langs"]), "iso": set(v["iso"])} for q, v in qs.items()}
                for n, qs in c["hits"].items()}
    todo = [n for n in names if n not in done]
    log(f"lookup: {len(names) - len(todo)} of {len(names)} names cached")
    for i in range(0, len(todo), batch):
        part = todo[i:i + batch]
        hits.update(lookup(part))
        done.update(part)
        cache_path.write_text(json.dumps({"done": sorted(done), "hits": {
            n: {q: {**v, "langs": sorted(v["langs"]), "iso": sorted(v["iso"])} for q, v in qs.items()}
            for n, qs in hits.items()}}, ensure_ascii=False), encoding="utf-8")
        log(f"lookup {len(names) - len(todo) + i + len(part)}/{len(names)}")
        time.sleep(1)
    return hits


def _tails(name: str) -> list[str]:
    """'Berlin Grunewald' -> ['Grunewald']: city + district headings fall back to the district."""
    t = name.split(" ")
    return [" ".join(t[k:]) for k in (1, 2) if len(t) > k]


def decide(name: str, countries: set | None, hits: dict) -> tuple[str, str, dict, str]:
    """(state, qid, candidate, note) for one heading."""
    cands = hits.get(name, {})
    if not cands or (countries and not any(c["iso"] & countries for c in cands.values())):
        for t in _tails(name):
            tc = hits.get(t, {})
            if tc and (not countries or any(c["iso"] & countries for c in tc.values())):
                cands = tc
                break
    inc = {q: c for q, c in cands.items() if c["iso"] & countries} if countries else cands
    ranked = sorted(inc.items(), key=lambda kv: -kv[1]["sitelinks"])
    if not cands:
        return "unclear", "", {}, "no match"
    if not inc:
        return "unclear", "", {}, "only in another country: " + " ".join(q for q in cands)
    if len(inc) == 1:
        return "exact", ranked[0][0], ranked[0][1], ""
    top, second = ranked[0][1], ranked[1][1]
    if top["sitelinks"] >= 5 and top["sitelinks"] >= 2 * second["sitelinks"]:
        return "dominant", ranked[0][0], top, ""
    return "unclear", "", {}, "ambiguous: " + " ".join(q for q, _ in ranked[:3])


# --- step 3: names -----------------------------------------------------------------------------

def load_country_languages(path: Path) -> dict[str, list[str]]:
    with path.open(encoding="utf-8", newline="") as f:
        lines = [line for line in f if not line.startswith("#")]
    return {r["iso"]: r["languages"].split() for r in csv.DictReader(lines)}


def fetch_names(pairs: list[tuple[str, str]], batch: int = 150, cache_path: Path | None = None) -> dict:
    """{qid: [(lang, kind, value, rank, ended)]} for (qid, lang) pairs.

    With cache_path, fetched pairs are kept after every batch: a rerun (say, after a change to
    the naming rules) only fetches pairs it hasn't seen. Delete the file to refresh the names."""
    done: set = set()
    out: dict = {}
    if cache_path and cache_path.exists():
        c = json.loads(cache_path.read_text(encoding="utf-8"))
        done = {tuple(p) for p in c["done"]}
        out = {q: [tuple(r) for r in rs] for q, rs in c["found"].items()}
    todo = [p for p in pairs if p not in done]
    log(f"names: {len(pairs) - len(todo)} of {len(pairs)} item-language pairs cached")
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        values = " ".join(f'(wd:{q} "{lang.lower()}")' for q, lang in chunk)
        for b in sparql(WDQS, query("wikidata-names.rq").replace("#PAIRS#", values)):
            qid = b["item"]["value"].rsplit("/", 1)[1]
            out.setdefault(qid, []).append((
                b["lang"]["value"], b["kind"]["value"], clean(b["value"]["value"]),
                b.get("rank", {}).get("value", "").rsplit("#", 1)[-1],
                b.get("ended", {}).get("value") == "true"))
        done.update(chunk)
        if cache_path:
            cache_path.write_text(json.dumps({"done": sorted(done), "found": out}, ensure_ascii=False),
                                  encoding="utf-8")
        log(f"names {min(i + batch, len(todo))}/{len(todo)}")
        time.sleep(1)
    wanted = {q for q, _ in pairs}
    return {q: rs for q, rs in out.items() if q in wanted}


_RANK = {"PreferredRank": 0, "NormalRank": 1}


def name_rows(qid: str, place_langs: list[str], found: list[tuple]) -> list[tuple[str, str, str, str]]:
    """Apply the naming rules to one item: name-native, name-audience and alternateName rows."""
    def values(lang, kind, current_only=False):
        rows = [r for r in found if r[0] == lang.lower() and r[1] == kind and r[2]
                and r[3] != "DeprecatedRank" and not (current_only and r[4])]
        return [r[2] for r in sorted(rows, key=lambda r: (_RANK.get(r[3], 1), r[4]))]

    rows, used = [], set()
    # Step 2: native label > Wikidata label > current official name. The label comes before the
    # official name because for countries and states P1448 is the long form ("Republic of Kenya").
    for lang in place_langs:
        for kind, current in (("native", False), ("label", False), ("official", True)):
            v = values(lang, kind, current)
            if v:
                # Wikidata often stores the long form as the native label too ("Republic of
                # Kenya", "City of Manila"): when it contains the label, the label is the name.
                label = values(lang, "label")
                if kind == "native" and label and len(label[0]) < len(v[0]) \
                        and label[0].casefold() in v[0].casefold():
                    v = label
                rows.append((qid, "name-native", lang, v[0]))
                used.add((lang.lower(), v[0]))
                break
    for lang in AUDIENCE:  # step 3
        if lang in {l.lower() for l in place_langs}:
            continue
        v = values(lang, "label")
        if v:
            rows.append((qid, "name-audience", lang, v[0]))
            used.add((lang, v[0]))
    tags = {l.lower(): l for l in place_langs + AUDIENCE}
    for lang_l, lang in tags.items():  # step 4c/4d: everything else in these languages
        for kind in ("label", "alias", "native", "official"):
            for v in values(lang_l, kind):
                if (lang_l, v) not in used and not _CODE.search(v):
                    rows.append((qid, "alternateName", lang, v))
                    used.add((lang_l, v))
    return rows


# --- step 4: write -----------------------------------------------------------------------------

def read_existing(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as f:
        return {r["place_id"]: r for r in csv.DictReader(f)}


def write_csv(path: Path, fields: list[str], rows) -> None:
    with path.open("w", encoding="utf-8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(fields)
        w.writerows(rows)


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out-dir", type=Path, default=DEFAULT_DIR)
    ap.add_argument("--places", type=Path, help="N-Triples file of headings instead of LDMAX")
    ap.add_argument("--cache", type=Path, help="lookup cache (default: derived/place-match-cache.json, gitignored)")
    ap.add_argument("--names-cache", type=Path,
                    help="cache of fetched names (default: derived/place-names-cache.json, gitignored)")
    ap.add_argument("--sample", type=int)
    ap.add_argument("--seed", type=int, default=20261219)
    ap.add_argument("--batch", type=int, default=40)
    a = ap.parse_args(argv)

    if a.places:
        rx = re.compile(r'^<' + re.escape(PLACE_PREFIX) + r'(\d+)> <https://schema\.org/name> (".*")(@\S+)? \.$')
        places = sorted((m.group(1), json.loads(m.group(2)))
                        for line in a.places.open(encoding="utf-8") if (m := rx.match(line.strip())))
    else:
        places = fetch_places()
    if a.sample:
        places = sorted(random.Random(a.seed).sample(places, a.sample))
    log(f"{len(places)} places")

    parsed = [(pid, heading, *parse(heading)) for pid, heading in places]
    names = sorted({p[2] for p in parsed} | {t for p in parsed for t in _tails(p[2])})
    cache = a.cache or DEFAULT_DIR.parent.parent / "derived" / "place-match-cache.json"
    cache.parent.mkdir(parents=True, exist_ok=True)
    hits = lookup_all(names, cache, a.batch)

    existing = read_existing(a.out_dir / "wikidata-match.csv")
    table = load_country_languages(a.out_dir / "country-languages.csv")
    decided = {}
    for pid, heading, name, quals, feature, countries, cq in parsed:
        old = existing.get(pid)
        if old and old.get("source") == "iisg":
            decided[pid] = (old["state"], old["qid"], set(), old.get("note", ""), cq, True)
        else:
            state, qid, cand, note = decide(name, countries, hits)
            decided[pid] = (state, qid, cand.get("iso", set()), note, cq, False)

    # Place languages per linked item, from the country -> language table.
    langs_of: dict[str, list[str]] = {}
    for state, qid, iso, *_ in decided.values():
        if qid:
            langs = langs_of.setdefault(qid, [])
            for code in sorted(iso):
                langs += [l for l in table.get(code, []) if l not in langs]
    # Hand-corrected rows carry no country: take it from the lookup cache if the item is there.
    for qid, langs in langs_of.items():
        if not langs:
            iso = {c for qs in hits.values() for q, v in qs.items() if q == qid for c in v["iso"]}
            for code in sorted(iso):
                langs += [l for l in table.get(code, []) if l not in langs]
    ussr = {qid for (_, qid, _, _, cq, _) in decided.values() if qid and cq == USSR_QUALIFIER}
    pairs = sorted({(q, l) for q, ls in langs_of.items() for l in ls + AUDIENCE}
                   | {(q, "ru") for q in ussr})
    found = fetch_names(pairs, cache_path=a.names_cache or cache.with_name("place-names-cache.json"))

    match_rows, names_out = [], {}
    for pid, heading, *_ in parsed:
        state, qid, _, note, cq, hand = decided[pid]
        heading_lang = ""
        if hand:
            heading_lang = existing[pid].get("heading_lang", "")
        elif qid:
            src_langs = langs_of.get(qid, []) + (["ru"] if cq == USSR_QUALIFIER else [])
            cyr = [(r[0], r[2]) for r in found.get(qid, []) if r[0] in {l.lower() for l in src_langs}]
            lang = source_language(bare_name(heading), cyr)
            heading_lang = f"{lang}-Latn" if lang else ""
        if qid and qid not in names_out:
            names_out[qid] = name_rows(qid, langs_of.get(qid, []), found.get(qid, []))
        match_rows.append((pid, state, qid, heading_lang, "iisg" if hand else "matcher", note))

    a.out_dir.mkdir(parents=True, exist_ok=True)
    write_csv(a.out_dir / "wikidata-match.csv", MATCH_FIELDS, match_rows)
    write_csv(a.out_dir / "wikidata-names.csv", NAMES_FIELDS,
              [r for q in sorted(names_out) for r in names_out[q]])
    counts: dict[str, int] = {}
    for r in match_rows:
        counts[r[1]] = counts.get(r[1], 0) + 1
    log(f"states: {counts}; {sum(1 for r in match_rows if r[3])} headings tagged as transliterations")
