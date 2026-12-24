"""The key of an archive heading: ``(element, heading)``.

ArchivesSpace's EAD exporter writes a linked agent or subject as an element
whose name follows the record type and whose text is the record's heading:

- agents: ``persname`` (agent_person), ``corpname`` (agent_corporate_entity),
  ``famname`` (agent_family), ``name`` (agent_software); the text is the
  display name's ``sort_name``;
- subjects: ``subject`` (topical), ``geogname`` (geographic, cultural_context),
  ``genreform`` (genre_form, style_period), ``occupation``, ``function``,
  ``title`` (uniform_title); the text is the subject's terms joined by " -- ".

The export carries no ArchivesSpace record number, so the element and the
exact heading are what identify the record. A list exported from
ArchivesSpace later (record URI, type, heading) gives the same key with
``heading_key``, so it can be joined to everything written now without fuzzy
matching. ``@source`` is deliberately not part of the key: accepting a
suggestion changes it (``ingest`` -> ``wikidata``), and the key must survive that.

The RDF names these headings ``archive-name:<key>``. For those links to reach
the archives, archive-etl has to mint the same IRIs for its names (it still
writes blank nodes). Any copy of this function must give the same keys:
``tests/test_archive_names.py`` pins test vectors.
"""

from __future__ import annotations

import hashlib
import unicodedata

from ..prefixes import ARCHIVE_NAME  # noqa: F401  (re-exported)

# EAD element -> ArchivesSpace record type, as the exporter maps them.
ASPACE_TYPES = {
    "persname": "agent_person",
    "corpname": "agent_corporate_entity",
    "famname": "agent_family",
    "name": "agent_software",
    "subject": "subject",
    "geogname": "subject",
    "genreform": "subject",
    "occupation": "subject",
    "function": "subject",
    "title": "subject",
}
TAGS = frozenset(ASPACE_TYPES)


def normalize(heading: str) -> str:
    """NFC, and runs of whitespace as one space. Nothing else: case,
    punctuation and diacritics are part of the heading."""
    return " ".join(unicodedata.normalize("NFC", heading).split())


def heading_key(tag: str, heading: str) -> str:
    """``persname-<16 hex>``: the element plus a SHA-1 of element and heading."""
    if tag not in TAGS:
        raise ValueError(f"not an ArchivesSpace heading element: {tag}")
    digest = hashlib.sha1(f"{tag}\t{normalize(heading)}".encode("utf-8")).hexdigest()[:16]
    return f"{tag}-{digest}"
