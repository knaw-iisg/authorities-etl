"""IISG place headings -> name, qualifiers and the present-day countries they imply.

"Hagen (Westfalen) (Germany)" -> name "Hagen", qualifiers ["Westfalen", "Germany"], countries {"DE"}.
Historical states map to their present-day successors, because Wikidata's truthy P17 gives
the current country: "(Russia)" in IISG headings means the USSR, so it maps to all 15 former
Soviet republics.
"""

from __future__ import annotations

import re

EX_USSR = {"RU", "UA", "BY", "MD", "LT", "LV", "EE", "GE", "AM", "AZ", "KZ", "KG", "TJ", "TM", "UZ"}
YU = {"SI", "HR", "BA", "RS", "ME", "MK", "XK"}
Q = {  # qualifier -> ISO alpha-2 set; None = region, no country filter
    "Netherlands": {"NL"}, "Ned": {"NL"}, "ned": {"NL"}, "Friesland": {"NL"}, "Vierhouten": {"NL"},
    "Lb": {"NL"},
    "Germany": {"DE"}, "Federal Republic of Germany": {"DE"}, "Federal Repbulic of Germany": {"DE"},
    "German Democratic Republic": {"DE"}, "Berlin": {"DE"}, "Westfalen": {"DE"},
    "Spain": {"ES"}, "España": {"ES"}, "Espana": {"ES"}, "Madrid": {"ES"}, "Barcelona": {"ES"},
    "France": {"FR"}, "Fra": {"FR"}, "Paris": {"FR"}, "Montreuil": {"FR"},
    "United Kingdom": {"GB"}, "England": {"GB"}, "Northern Ireland": {"GB"}, "London": {"GB"},
    "Greater Manchester": {"GB"},
    "Russia": EX_USSR, "Czechoslovakia": {"CZ", "SK"}, "Czech Republic": {"CZ"}, "Slovakia": {"SK"},
    "Belgium": {"BE"}, "Italy": {"IT"}, "USA": {"US"}, "United States of America": {"US"},
    "Wisconsin": {"US"}, "Puerto Rico": {"PR", "US"},
    "Poland": {"PL"}, "China": {"CN"}, "Tibet": {"CN"}, "Portugal": {"PT"}, "Austria": {"AT"},
    "Turkey": {"TR"}, "Dutch East Indies": {"ID"}, "Indonesia": {"ID"}, "Switzerland": {"CH"},
    "Switserland": {"CH"}, "saint Bernard": {"CH", "IT"},
    "India": {"IN"}, "British India": {"IN", "PK", "BD", "MM"}, "South Africa": {"ZA"},
    "South-Africa": {"ZA"}, "Denmark": {"DK"}, "Danmark": {"DK"}, "Sweden": {"SE"},
    "Romania": {"RO"}, "Hungary": {"HU"}, "Yugoslavia": YU, "Ireland": {"IE"}, "Mexico": {"MX"},
    "Brazil": {"BR"}, "Brasil": {"BR"}, "Norway": {"NO"}, "Bulgaria": {"BG"}, "Peru": {"PE"},
    "Philippines": {"PH"}, "Japan": {"JP"}, "Mozambique": {"MZ"}, "Greece": {"GR"},
    "Finland": {"FI"}, "Israel": {"IL"}, "Palestine": {"PS", "IL"}, "Nicaragua": {"NI"},
    "CAN": {"CA"}, "Canada": {"CA"}, "Ontario Canada": {"CA"}, "Labrador Canada": {"CA"},
    "Bangladesh": {"BD"}, "Luxembourg": {"LU"}, "luxembourg": {"LU"}, "Luxemburg": {"LU"},
    "Morocco": {"MA"}, "Congo Leopoldville": {"CD"}, "Congo": {"CD", "CG"},
    "Congo Brazzaville": {"CG"}, "Vietnam": {"VN"}, "South Vietnam": {"VN"}, "North Vietnam": {"VN"},
    "Colombia": {"CO"}, "Australia": {"AU"}, "Tunisia": {"TN"}, "Croatia": {"HR"}, "Iraq": {"IQ"},
    "Angola": {"AO"}, "Algeria": {"DZ"}, "Pakistan": {"PK"}, "Nigeria": {"NG"},
    "Netherlands Antilles": {"CW", "BQ", "SX", "AW"}, "Chile": {"CL"}, "Argentina": {"AR"},
    "Egypt": {"EG"}, "Burma": {"MM"}, "Persia": {"IR"}, "Iran": {"IR"}, "Macedonia": {"MK", "GR"},
    "Kenya": {"KE"}, "Jamaica": {"JM"}, "Cyprus": {"CY"}, "Thailand": {"TH"}, "Rhodesia": {"ZW", "ZM"},
    "Zimbabwe": {"ZW"}, "Zambia": {"ZM"}, "Paraguay": {"PY"}, "Malaysia": {"MY"},
    "Guatemala": {"GT"}, "Ghana": {"GH"}, "Cameroon": {"CM"}, "Venezuela": {"VE"},
    "Tanzania": {"TZ"}, "Tanganyika": {"TZ"}, "Surinam": {"SR"}, "Suriname": {"SR"}, "Sudan": {"SD", "SS"},
    "South Korea": {"KR"}, "North Korea": {"KP"}, "Korea": {"KR", "KP"}, "Serbia": {"RS"},
    "Nepal": {"NP"}, "Namibia": {"NA"}, "South West Africa": {"NA"}, "Malta": {"MT"}, "Libya": {"LY"},
    "Lebanon": {"LB"}, "Latvia": {"LV"}, "Kosovo": {"XK"}, "Guinea-Bissau": {"GW"},
    "Ethiopia": {"ET"}, "Abyssinia": {"ET"}, "Ecuador": {"EC"}, "Cuba": {"CU"}, "Cape Verde": {"CV"},
    "Cambodia": {"KH"}, "Bolivia": {"BO"}, "Afghanistan": {"AF"}, "Uganda": {"UG"}, "Taiwan": {"TW"},
    "Syria": {"SY"}, "Senegal": {"SN"}, "Saudi Arabia": {"SA"}, "New Zealand": {"NZ"},
    "Mongolia": {"MN"}, "Mali": {"ML"}, "Laos": {"LA"}, "Jordan": {"JO"}, "Honduras": {"HN"},
    "El Salvador": {"SV"}, "Dominican Republic": {"DO"}, "Costa Rica": {"CR"}, "Ceylon": {"LK"},
    "Sri Lanka": {"LK"}, "Albania": {"AL"}, "Vatican": {"VA"}, "Uruguay": {"UY"}, "Ukraine": {"UA"},
    "Swaziland": {"SZ"}, "South Yemen": {"YE"}, "Somalia": {"SO"}, "Sierra Leone": {"SL"},
    "Rwanda": {"RW"}, "Panama": {"PA"}, "Oman": {"OM"}, "Niger": {"NE"}, "Monaco": {"MC"},
    "Mauritania": {"MR"}, "Madagascar": {"MG"}, "Lithuania": {"LT"}, "Liberia": {"LR"},
    "Ivory Coast": {"CI"}, "Iceland": {"IS"}, "Haiti": {"HT"}, "Guinea": {"GN"}, "Georgia": {"GE"},
    "Gabon": {"GA"}, "French Guiana": {"GF", "FR"}, "Fiji": {"FJ"}, "Dutch New Guinea": {"ID"},
    "Dahomey": {"BJ"}, "Botswana": {"BW"}, "Bosnia-Herzegovina": {"BA"},
    "Bosnia and Herzegovina": {"BA"},
}
FEATURES = {"river", "sea", "lake", "canal", "mountain", "mountains", "island", "region"}


def parse(heading):
    quals = []
    name = re.sub(r"\)\.$", ")", heading.strip())  # 'Oirschot (Netherlands).'
    while True:
        m = re.match(r"^(.*\S)\s*\(([^()]*)\)$", name)
        if not m:
            break
        name, q = m.group(1), m.group(2)
        quals.insert(0, q.strip())
    feature, countries, country_q = None, None, None
    for q in reversed(quals):  # outermost qualifier first
        for part in reversed([p.strip() for p in q.split(",")]):
            if part.lower() in FEATURES and feature is None:
                feature = part.lower()
            elif countries is None and part in Q:
                countries, country_q = Q[part], part
    return name, quals, feature, countries, country_q
