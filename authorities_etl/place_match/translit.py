"""Forward transliteration: which language does a Latin-script heading come from?

IISG headings for places in Cyrillic-script countries are transliterated, often with
Dutch or German conventions ("Pjatigorsk", "Berditjsjev"). Converting such a heading
back to Cyrillic is unreliable, so this goes the other way: the Cyrillic names of the
matched place are transliterated with four conventions, and a result that equals the
heading's bare name identifies its source language. The heading then gets the tag
``<language>-Latn`` (``"Pjatigorsk"@ru-Latn``), following the Getty Vocabularies'
practice for transliterated terms.

Only names in Cyrillic script are used: a Latin-script name in another language
("Fiume" as a Croatian alias of Rijeka) is not a transliteration source.
"""

from __future__ import annotations

import re
import unicodedata

_COMMON = dict(а="a", б="b", в="v", г="g", д="d", е="e", ё="e", з="z", и="i", к="k", л="l",
               м="m", н="n", о="o", п="p", р="r", с="s", т="t", ф="f", ы="y", э="e", ъ="",
               ь="", і="i")
SCHEMES = {
    "scholarly": dict(ж="ž", й="j", у="u", х="ch", ц="c", ч="č", ш="š", щ="šč", ю="ju", я="ja",
                      ь="'", є="je", ї="ji"),
    "nl": dict(ж="zj", й="j", у="oe", х="ch", ц="ts", ч="tsj", ш="sj", щ="sjtsj", ю="joe", я="ja",
               є="je", ї="ji"),
    "de": dict(ж="sch", з="s", й="j", у="u", х="ch", ц="z", ч="tsch", ш="sch", щ="schtsch",
               ю="ju", я="ja", є="je", ї="ji"),
    "en": dict(ж="zh", й="y", у="u", х="kh", ц="ts", ч="ch", ш="sh", щ="shch", ю="yu", я="ya",
               є="ye", ї="yi"),
}
_LANG_OVERRIDES = {"bg": dict(ъ="a", щ="sht"), "uk": dict(г="h", и="y")}
_CYRILLIC = re.compile(r"[Ѐ-ӿ]")


def transliterate(text: str, scheme: str, lang: str) -> str:
    table = dict(_COMMON)
    table.update(SCHEMES[scheme])
    table.update(_LANG_OVERRIDES.get(lang.split("-")[0], {}))
    out = []
    for ch in text:
        low = ch.lower()
        t = table.get(low, ch)
        out.append(t.capitalize() if ch != low and t else t)
    return "".join(out)


def _norm(text: str, loose: bool) -> str:
    text = re.sub(r"['ʹ’]", "", text.lower())
    if loose:
        text = "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", text).strip()


def source_language(bare: str, names: list[tuple[str, str]]) -> str | None:
    """The language of the first Cyrillic (lang, name) whose transliteration equals ``bare``.

    Exact comparison (ignoring case and apostrophes) is tried before a loose one that
    also ignores diacritics.
    """
    candidates = [(lang, name) for lang, name in names if _CYRILLIC.search(name)]
    for loose in (False, True):
        target = _norm(bare, loose)
        for lang, name in candidates:
            for scheme in SCHEMES:
                if _norm(transliterate(name, scheme, lang), loose) == target:
                    return lang
    return None
