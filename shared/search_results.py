# -*- coding: utf-8 -*-
"""Rozpoznání dotazu a slučování výsledků podle ověřitelných shod."""
import re
from functools import lru_cache

import nameparser


@lru_cache(maxsize=16384)
def normalize(text):
    """``nameparser.normalize`` s pamětí – při hledání se stejné názvy porovnávají opakovaně."""
    return nameparser.normalize(text)

EPISODE_SUFFIX = re.compile(r"(?:[\s._-]+)(?:s(\d{1,2})[ ._-]*e(\d{1,3})|(\d{1,2})x(\d{1,3}))\s*$", re.I)
YEAR_SUFFIX = re.compile(r"[\s._-]+\(?((?:18|19|20)\d{2})\)?\s*$")
EXTRAS = {"trailer", "teaser", "ukazka", "upoutavka"}
DECADE_SUFFIX = re.compile(r"(?:^| )(?:z )?((?:18|19|20)?[0-9]0) (?:let|leta|letech)$")
GENRES = {
    "28": (30545, {"akcni"}), "12": (30546, {"dobrodruzny", "dobrodruzne"}),
    "16": (30547, {"animovany", "animovane", "animaky"}),
    "35": (30548, {"komedie", "komedii", "komedialni"}),
    "80": (30549, {"krimi", "kriminalni"}), "99": (30550, {"dokument", "dokumenty", "dokumentarni"}),
    "18": (30551, {"drama", "dramata", "dramaticke"}), "27": (30552, {"horor", "horory", "hororove"}),
    "10749": (30553, {"romanticke", "romanticky", "romantika"}),
    "878": (30554, {"sci fi", "vedeckofantasticke"}), "53": (30555, {"thriller", "thrillery"}),
    "10751": (30556, {"rodinne"}), "10752": (30557, {"valecne", "valecny"}),
    "14": (30558, {"fantasy"}), "36": (30559, {"historicke", "historicky"}),
    "9648": (30560, {"mysteriozni"}), "10402": (30561, {"hudebni", "muzikaly", "muzikal"}),
    "37": (30562, {"western", "westerny"}), "10770": (30563, {"televizni"}),
}


def is_preview(filename, titles=()):
    words = set(normalize(filename).split())
    known = set(normalize(" ".join(title for title in titles if title)).split())
    return bool(EXTRAS & (words - known))


def format_query(title, year=0, position=None):
    if year:
        title += " %d" % year
    if position:
        title += " S%02dE%02d" % position
    return title


def period(value):
    if re.fullmatch(r"(?:18|19|20)\d{2}", value):
        return int(value), int(value)
    if re.fullmatch(r"(?:18|19|20)\d0s", value):
        start = int(value[:-1])
        return start, start + 9
    return None, None


def aliases(*names):
    return set(filter(None, map(normalize, names)))


def filename_matches(parsed, names, year=0, position=None, kind=None, *, require_year=False):
    if normalize(parsed["title"]) not in names or (kind and parsed["kind"] != kind):
        return False
    if year and (parsed["year"] != year and (parsed["year"] or require_year)):
        return False
    return not position or (parsed["season"], parsed["episode"]) == position

