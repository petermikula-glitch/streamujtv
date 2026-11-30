# -*- coding: utf-8 -*-
"""Objevuj a Oblíbené – část rozhraní aplikace (akce se registrují v app_api.ACTIONS).

Přehraj.to nemá katalog podle roku ani žánru, jen hledání podle názvu souboru. Seznamy titulů proto
dodává TMDB (podle roku, žánru, země původu) a teprve u vybraného titulu se na Přehraj.to hledají
jeho verze. Oblíbené jsou jen v aplikaci (favorites.json): položka katalogu, nebo titul z TMDB.
"""
import json
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import csfd
import ivysilani
import nameparser
import provider
import search_results
from tmdb import IMG, TmdbError

import app_api as api

FAVORITES = "favorites.json"
CZECHOSLOVAK = "CZ|SK|XC"        # Česko, Slovensko a někdejší Československo (v TMDB kód XC)
AVAILABLE_PREFIX = "avail:"      # kolik verzí titulu se na Přehraj.to naposledy našlo a zda je v iVysílání
AVAILABLE_RULES = 3              # pravidla, podle kterých se počítá „je k mání“ (2 = štítek HD není „pod Full HD“;
#                                  3 = k mání je i titul jen v nižší kvalitě, než je nastavená – se štítkem)
AVAILABLE_TTL = 14 * 24 * 3600   # nalezený titul: soubory mizí zřídka (a stránka titulu údaj opraví sama)
MISS_TTL = 6 * 3600              # nalezený titul, který se při novém ověření nenašel: zkusit znovu po této době
MISSES_TO_DROP = 3               # po tolika nepovedených ověřeních za sebou (s odstupem) se titul přestane nabízet
TV_MISSING_TTL = 7 * 24 * 3600   # „v iVysílání není“ platí déle: seznam titulů se prochází celý a ČT přidává pomalu
MISSING_TTL = 2 * 24 * 3600      # nenalezený titul se ověří znovu dřív: nové soubory přibývají
# … a tím dřív, čím je titul novější (rok uvedení → za jak dlouho znovu): novinky přibývají ze dne na den
MISSING_FRESH = 12 * 3600        # letošní a loňský titul
MISSING_OLD = 30 * 24 * 3600     # titul starší pěti let (nové soubory k němu přibývají zřídka; dřív 10 dní)
LOCAL_NAMES = 3                  # tolik dalších názvů z TMDB (slovenský, jiný český) se nejvýš zkouší
QUERIES_MAX = 6                  # tolik dotazů nejvýš na jedno hledání, na které někdo čeká
PACE_FASTEST = 0.4               # s mezi dotazy ověřování výpisu, na který se někdo dívá
PACE_SLOWEST = 4.0               # když Přehraj.to dotazy omezuje, zpomalí se až na tolik
GENTLE_PACE = 1.5                # s mezi dotazy, když se seznam plní sám na pozadí (nikdo nečeká)
GENTLE_SLOWEST = 8.0             # … a když je Přehraj.to odmítá, zpomalí se až na tolik
# Přehraj.to odmítlo dotaz (HTTP 429): ověřování na pozadí se na chvíli zastaví úplně, aby zbylo na
# hledání, na které někdo čeká. Když odmítne znovu, čeká se pokaždé dvakrát déle.
LIMIT_WAIT = 90                  # s: první přestávka
LIMIT_WAIT_MAX = 1800            # s: nejdelší přestávka
LIMIT_FORGET = 1800              # s bez odmítnutí, po kterých se zase začíná krátkou přestávkou
LIMIT_DISTRUST = 900             # s po odmítnutí: „nenašlo se“ u titulu, který tam byl, se nepočítá
CHECK_WORKERS = 4                # kolik titulů se ověřuje souběžně
ONLY_ENOUGH = 12                 # (dřívější hranice načtení; výpis teď prochází vždy celý svůj úsek)
ONLY_PAGES = 3                   # výpis „jen dostupné“: jedno načtení = vždy tytéž tři stránky TMDB
SORT_PAGES = 15                  # seřazený výpis: tolik stránek TMDB v původním pořadí se seřadí (stejný výběr)
SORT_WINDOW = 60                 # … a tolik karet z něj na jedno načtení
SORT_VERIFY = 40                 # neověřených titulů seřazeného výpisu se najednou zařadí k ověření nejvýš tolik
PAGE_RETRY = 60                  # s, po které se nenačtená stránka výpisu z TMDB zkusí znovu
_PAGE_FAILED = {}                # {popis stránky: do kdy se nezkouší}
IVYS_PACE = 0.4                  # s mezi dotazy do iVysílání při ověřování (ohleduplnost k ČT)
_IVYS_PACE = {"next": 0.0}
FAR_AFTER = 60                   # tituly výpisu za touto pozicí se ověřují pomaleji (šetří Přehraj.to)
FAR_GAP = 3.0                    # … po každé jejich dávce se tolik sekund počká
NEWEST_PAGES = 3                 # výběr podle země, žánru nebo roku: navíc tolik stránek nejnovějších titulů
SEARCH_RETRY_WAIT = 2.5          # po dočasné chybě hledání se tolik sekund počká a zkusí se to jednou znovu
SEARCH_HOLD = 20                 # tolik sekund po hledání, na které někdo čeká, ověřování na pozadí nezačíná další dávku
CHECK_PAUSE = 120                # služba, která neodpovídá, se tolik sekund nezkouší (výpis na ni nečeká)
CHECK_WAIT = 20                  # déle výpis nečeká, až doběhne jiné ověřování
BACKGROUND = True                # výpis na ověřování nečeká: tituly ukáže hned a ověřuje je na pozadí
VERIFY_QUEUE = 120               # víc titulů na ověření nečeká (starší požadavky propadnou)
RECHECK_REFRESH = 8              # totéž, když se jen potichu přeověřují starší údaje
VERIFY_REFRESH = 2               # po kolika sekundách si má obrazovka říct o čerstvý stav
# Ověřování na pozadí: fronta titulů (naposledy otevřený výpis první), právě ověřované a ty, které se
# ověřit nepodařilo (chvíli se nezkoušejí, aby se výpis neobnovoval donekonečna).
_VERIFY = {"queue": [], "active": set(), "thread": None, "failed": {}, "hold": 0}
_VERIFY_LOCK = threading.Lock()
_PAUSED = {}                     # {"prehrajto" | "ivysilani": do kdy se nezkouší}
_CHECK_LOCK = threading.Lock()   # ověřování běží nejvýš jedno (řady hlavní obrazovky se nepředbíhají)
CHECK_BATCH = 20                 # kolik titulů ověří jedno „Ověřit dostupnost“
FAVORITES_EVERY = 3 * 3600       # hlídání oblíbených nejvýš jednou za tuto dobu
FAVORITES_BATCH = 6              # a nejvýš tolika titulů najednou
SERIES_BATCH = 4                 # tolik oblíbených seriálů se najednou zeptá na nový díl
SEASON_DOWNLOAD_MAX = 40         # nejvýš tolik dílů při stažení celé řady
# seriálové žánry TMDB bez vlastní ilustrace: nejbližší filmová, nebo dlaždice z iVysílání
GENRE_ART = {10759: "genre_28", 10765: "genre_878", 10768: "genre_10752", 10762: "kids", 10763: "news",
             10764: "fun", 10766: "genre_10749", 10767: "society"}   # reality show, telenovela, talk show
TITLE_PREFIX = "title:"          # název a plakát titulu z Objevuj (pro další díl a pokračování)
RECENT_SERIES = "recent_series"  # naposledy sledované seriály z Objevuj
KIND_NAMES = {"movie": "film", "tv": "seriál"}
_LOCK = threading.RLock()


# ---------------------------------------------------------------------------
# Oblíbené
# ---------------------------------------------------------------------------

def load_favorites():
    with _LOCK:
        try:
            with open(api._path(FAVORITES), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return {}
        return {key: entry for key, entry in data.items() if isinstance(entry, dict)} if isinstance(data, dict) else {}


def _save_favorites(items):
    with _LOCK:
        temporary = api._path(FAVORITES + ".tmp")
        with open(temporary, "w", encoding="utf-8") as f:
            json.dump(items, f, ensure_ascii=False)
        os.replace(temporary, api._path(FAVORITES))


def favorite_item(favorites, entry):
    """Položka nabídky karty: přidat do oblíbených, nebo z nich odebrat."""
    present = entry["id"] in favorites
    return {"title": "Odebrat z oblíbených" if present else "Přidat do oblíbených",
            "target": api._target("command", "favorite_toggle", entry)}


def meta_favorite(meta):
    kind = "tv" if str(meta.get("key", "")).startswith("show:") else "movie"
    return {"id": "meta:%s" % meta["key"], "kind": kind, "key": meta["key"], "title": api._display_title(meta),
            "year": api._year(meta), "poster": meta.get("poster") or meta.get("thumb") or ""}


def tmdb_favorite(kind, tmdb_id, title, year, poster, orig=""):
    return {"id": "tmdb:%s:%s" % (kind, tmdb_id), "kind": kind, "tmdb_id": tmdb_id, "title": title, "year": year,
            "poster": poster, "orig": orig}


def favorite_toggle(params):
    fid = str(params.get("id") or "")
    if not fid:
        raise api.ApiError("Chybí položka k označení.")
    with _LOCK:
        items = load_favorites()
        if fid in items:
            del items[fid]
            message = "Odebráno z oblíbených."
        else:
            items[fid] = dict({key: params.get(key) for key in ("id", "kind", "key", "tmdb_id", "title", "year",
                                                                "poster", "orig") if params.get(key) is not None},
                              added=int(time.time()))
            message = "Přidáno do oblíbených: %s" % (params.get("title") or "")
        _save_favorites(items)
    return {"message": message}


def meets_preferences(video, prefs):
    """Je verze v jazyce a kvalitě, které má uživatel v předvolbách?"""
    if api.CAM_RE.search(video.get("raw_title") or ""):
        return False
    if prefs["language"] != "any" and api._language_rank(video.get("lang"), prefs["language"]) != 0:
        return False
    token = provider.quality_token(video.get("quality"))
    wanted = {"best": ("ORIG", "UHD", "FHD", "HD"), "1080": ("ORIG", "UHD", "FHD"),
              "720": ("ORIG", "UHD", "FHD", "HD")}.get(prefs["quality"])
    return wanted is None or token in wanted


def _preferred(versions, prefs):
    """První verze, která odpovídá předvolbám (bez ukázek a nefunkčních), nebo None."""
    return next((version for version in versions if not version["short"] and not version["bad"]
                 and meets_preferences(version["video"], prefs)), None)


def _prefs_mark(prefs):
    return "%s|%s" % (prefs["language"], prefs["quality"])


def _note_favorite(fid, versions, prefs):
    """U oblíbeného titulu si pamatuje, co bylo naposledy na Přehraj.to; otevřením mizí štítek „Nově“.

    ``avail`` je počet verzí, ``match`` říká, jestli mezi nimi byla verze podle předvoleb
    (``match_prefs`` – pro které předvolby to platí).
    """
    good = [version for version in versions if not version["short"]]
    with _LOCK:
        items = load_favorites()
        entry = items.get(fid)
        if entry is None:
            return
        entry.update(avail=len(good), match=int(bool(_preferred(good, prefs))), match_prefs=_prefs_mark(prefs),
                     checked=int(time.time()))
        entry.pop("fresh", None)
        entry.pop("fresh_note", None)
        _save_favorites(items)


def favorites_check(params):
    """Hlídání oblíbených filmů: objevila se na Přehraj.to verze v preferovaném jazyce a kvalitě?

    ``{"found": [{"title", "detail", "target"}], "heading"}`` – tituly, u kterých taková verze minule
    nebyla a teď je, a oblíbené seriály, kterým vyšel nový díl (``_new_episodes``); ``heading`` je nadpis
    oznámení (jen když je co oznámit).
    Aplikace se ptá po startu a pak průběžně; logika hledá nejvýš jednou za FAVORITES_EVERY a jen pár
    titulů najednou (jedno hledání na film). Titul, který se ještě neověřoval, se jen zapamatuje –
    upozornění patří až změně. Nalezený titul má na kartě štítek „Nově“, dokud ho uživatel neotevře.
    """
    now = int(time.time())
    if not params.get("force") and now - int(api._settings().get("favorites_checked") or 0) < FAVORITES_EVERY:
        return {"found": []}
    api._change_settings(lambda settings: settings.update(favorites_checked=now))
    movies = [entry for entry in load_favorites().values()
              if not entry.get("key") and entry.get("kind") == "movie" and entry.get("tmdb_id")]
    with api._library() as lib:
        state = api._state(lib)
        # film může mít jazyk a kvalitu nastavené po svém: hlídá se verze podle nich
        states = {entry["id"]: api._title_state(lib, state, "movie:%s" % entry["tmdb_id"]) for entry in movies}
    # čekají tituly bez verze podle (současných) předvoleb; nejdéle neověřené první
    waiting = sorted((entry for entry in movies
                      if not (entry.get("match") == 1
                              and entry.get("match_prefs") == _prefs_mark(states[entry["id"]]["prefs"]))),
                     key=lambda entry: entry.get("checked") or 0)[:FAVORITES_BATCH]
    found = []
    for entry in waiting:
        own = states[entry["id"]]
        prefs, mark = own["prefs"], _prefs_mark(own["prefs"])
        try:
            versions = _find_versions([entry.get("title") or "", entry.get("orig") or ""],
                                      int(entry.get("year") or 0), None, own, pages=1, thorough=False,
                                      choice="movie:%s" % entry["tmdb_id"])
        except api.ApiError:
            break  # hledání teď nejde; zkusí se příště
        good = [version for version in versions if not version["short"]]
        best = _preferred(good, prefs)
        with _LOCK:
            items = load_favorites()
            current = items.get(entry["id"])
            if current is None:
                continue
            # upozornit jen na změnu: minule (při stejných předvolbách) taková verze nebyla
            appeared = bool(best) and current.get("match") == 0 and current.get("match_prefs") == mark
            current.update(avail=len(good), match=int(bool(best)), match_prefs=mark, checked=now)
            if appeared:
                detail = " · ".join(part for part in (best["video"].get("lang"), best["video"].get("quality")) if part)
                current.update(fresh=True, fresh_note=detail)
                card = _title_card("movie", current.get("tmdb_id") or 0, current.get("title") or "",
                                   current.get("year") or 0, current.get("poster") or "", current.get("orig") or "",
                                   state, favorite=current)
                found.append({"title": current.get("title") or "", "detail": detail, "target": card["target"]})
            _save_favorites(items)
        if "minimum" not in own["own"]:   # seznam dostupných titulů se řídí nastavením aplikace
            count, summary = _available(good, _lower(own))
            _remember_availability("movie", entry["tmdb_id"], count, year=int(entry.get("year") or 0), extra=summary)
    episodes = _new_episodes(state, now)
    if not found and not episodes:
        return {"found": []}
    # nadpis oznámení: film nově na Přehraj.to, nový díl seriálu, nebo obojí
    heading = ("Nový díl oblíbeného seriálu" if len(episodes) == 1 else "Nové díly oblíbených seriálů") \
        if not found else "Novinky u oblíbených" if episodes else \
        "Oblíbený film je nově na Přehraj.to" if len(found) == 1 else "Oblíbené filmy jsou nově na Přehraj.to"
    return {"found": found + episodes, "heading": heading}


def _new_episodes(state, now):
    """Hlídání oblíbených seriálů: vyšel nový díl a už je na Přehraj.to? ``[{"title", "detail", "target"}]``.

    U každého seriálu si aplikace pamatuje díl, o kterém už ví (``ep_known``, poprvé ten právě nejnovější
    – staré díly se neohlašují). Když TMDB uvede novější, hledá ho na Přehraj.to (jedno hledání), dokud
    ho nenajde; pak ho ohlásí, kartě v Oblíbených dá štítek „Nově“ a seriál, který už uživatel sledoval,
    vrátí do Rozkoukaných (pokračuje se dalším dílem). Díl, který už uživatel viděl, se neohlašuje."""
    series = sorted((entry for entry in load_favorites().values()
                     if not entry.get("key") and entry.get("kind") == "tv" and entry.get("tmdb_id")),
                    key=lambda entry: entry.get("ep_checked") or 0)[:SERIES_BATCH]
    found = []
    client = api._tmdb()
    if not client.enabled:
        return found
    for entry in series:
        tmdb_id = int(entry["tmdb_id"])
        try:
            latest = client.latest_episode(tmdb_id)
        except TmdbError:
            continue
        update = {"ep_checked": now}
        announce = None
        known = entry.get("ep_known")
        place = [latest["season"], latest["episode"]] if latest else None
        if place and not known:
            update["ep_known"] = place                 # poprvé: odteď se hlídají až novější díly
        elif place and place > list(known):
            with api._library() as lib:
                own = api._title_state(lib, state, "tv:%s" % tmdb_id)
                history = series_history(lib, "tv:%s" % tmdb_id, state)
            seen = history.get(tuple(place)) or {}
            if seen.get("watched") or seen.get("resume"):
                update["ep_known"] = place             # už ho viděl (nebo právě sleduje): není co hlásit
            else:
                choice = "tv:%s:%d:%d" % (tmdb_id, place[0], place[1])
                try:
                    versions = _episode_versions([entry.get("title") or "", entry.get("orig") or ""], tuple(place),
                                                 own, choice, pages=1)
                except api.ApiError:
                    break                              # hledání teď nejde; zkusí se příště
                if versions:
                    update["ep_known"] = place
                    announce = (place, bool(history))
        with _LOCK:
            items = load_favorites()
            current = items.get(entry["id"])
            if current is None:
                continue
            current.update(update)
            if announce:
                label = "%d×%02d" % tuple(announce[0])
                detail = " · ".join(part for part in ("nový díl " + label, latest.get("title") or "") if part)
                current.update(fresh=True, fresh_note="Nový díl " + label)
                card = _title_card("tv", tmdb_id, current.get("title") or "", current.get("year") or 0,
                                   current.get("poster") or "", current.get("orig") or "", state, favorite=current)
                found.append({"title": current.get("title") or "", "detail": detail, "target": card["target"]})
            _save_favorites(items)
        if announce and announce[1]:
            # rozkoukaný (nebo už dokoukaný) seriál: karta v Rozkoukaných nabídne další díl
            with api._library() as lib:
                recent = [item for item in _recent_series(lib) if str(item) != str(tmdb_id)]
                lib.set_kv(RECENT_SERIES, json.dumps(([tmdb_id] + recent)[:10]))
    return found


def favorite_cards(lib, state, limit=None, kind=None):
    """Karty oblíbených: položky katalogu se chovají jako v katalogu, tituly z TMDB vedou na své verze.

    ``kind`` (``movie`` / ``tv``) vybere jen filmy, nebo jen seriály.
    """
    # naposledy přidané první (při stejném čase rozhoduje pořadí přidání)
    entries = sorted(reversed(list(state["favorites"].values())), key=lambda entry: -(entry.get("added") or 0))
    if kind:
        entries = [entry for entry in entries if (entry.get("kind") == "tv") == (kind == "tv")]
    cards = []
    for entry in entries[:limit] if limit else entries:
        meta = lib.get_meta(entry["key"]) if entry.get("key") else None
        versions = lib.videos_grouped([meta["key"]]) if meta else {}
        if meta and entry.get("kind") == "tv":
            listed = lib.shows(keys=[meta["key"]])   # výpis seriálů doplňuje počet dílů
            cards.append(api._show_card(listed[0] if listed else meta, state))
        elif meta and versions.get(meta["key"]):
            cards.append(api._movie_card(meta, state, versions))
        else:  # titul z Objevuj, nebo položka, která už v katalogu není
            card = _title_card(entry.get("kind") or "movie", entry.get("tmdb_id") or 0, entry.get("title") or "",
                               entry.get("year") or 0, entry.get("poster") or "", entry.get("orig") or "",
                               state, favorite=entry)
            cards.append(_quick_play(lib, state, entry, card))
    return cards


def _quick_play(lib, state, entry, card):
    """Oblíbený film z Objevuj se klepnutím rovnou přehraje, bez stránky titulu: stažený na disku ze
    souboru (štítek „Staženo“), jinak nejlepší verze podle nastavení filmu. Oblíbený seriál otevře svou
    stránku se všemi řadami a díly (pokračovat tam, kde se skončilo, jde z nabídky karty – a z karty
    seriálu v Rozkoukaných)."""
    tmdb_id = entry.get("tmdb_id") or 0
    kind = entry.get("kind") or "movie"
    if not tmdb_id:
        return card                                  # bez čísla TMDB se díly ani verze nedají dohledat
    page = card["target"]
    params = dict(page["params"], resume=True)       # rozkoukané pokračuje bez dotazu (od začátku je v nabídce)
    others = [item for item in card.get("menu") or [] if item["title"] not in ("Otevřít", "Přehrát hned")]
    if kind == "tv":
        card["menu"] = [{"title": "Otevřít řady a díly", "target": page},
                        {"title": "Pokračovat ve sledování", "target": api._target(
                            "play", "discover_series_play", params)}] + others
        return card
    card["target"] = api._target("play", "discover_movie_play", params)
    card["menu"] = [{"title": "Přehrát", "target": card["target"]},
                    {"title": "Přehrát od začátku", "target": api._target(
                        "play", "discover_movie_play", dict(page["params"], restart=True))},
                    {"title": "Otevřít stránku filmu", "target": page}] + others
    if _downloaded(lib, state, "movie:%s" % tmdb_id):
        card["badges"] = ["Staženo"] + [badge for badge in card.get("badges") or [] if badge != "Nenalezeno"]
    return card


def _downloaded(lib, state, choice):
    """Stažený soubor titulu (``movie:<id>`` nebo díl ``tv:<id>:<řada>:<díl>``), který je na disku."""
    wrong = wrong_versions(choice, lib)        # co uživatel označil „jiný obsah“, se nepouští ani z disku
    for vid, item in (state.get("downloads") or {}).items():
        if item.get("state") == "done" and os.path.exists(item.get("path") or "") \
                and lib.get_kv(api.ART_PREFIX + vid) == choice and vid not in wrong:
            return vid
    return ""


def discover_series_play(params):
    """Oblíbený seriál klepnutím: díl, na kterém se skončilo (rozkoukaný od místa, kde se přestalo),
    jinak díl po posledním zhlédnutém, jinak první – totéž, co tlačítko na stránce seriálu."""
    tmdb_id = params.get("id") or 0
    if not tmdb_id:
        raise api.ApiError("U tohoto seriálu nejde zjistit díly. Otevřete jeho stránku a zkuste „Hledat ručně“.")
    with api._library() as lib:
        state = api._title_state(lib, api._state(lib), "tv:%s" % tmdb_id)
        last = lib.get_kv("last_season:%s" % tmdb_id)
    _rows, play, _focus = _series_rows(params, state, last)
    if not play:
        raise api.ApiError("Díly tohoto seriálu se nepodařilo zjistit. Zkuste „Otevřít řady a díly“ v nabídce karty.")
    if state.get("series_end") == "unknown":
        # další řadu se nepodařilo načíst: nepouštět potichu první díl
        raise api.ApiError("Další díl se teď nepodařilo zjistit (TMDB neodpovídá). Zkuste to za chvíli, "
                           "nebo zvolte „Otevřít řady a díly“ v nabídce karty.")
    if state.get("series_end") == "done":
        with api._library() as lib:
            _series_done(lib, tmdb_id)
        raise api.ApiError("Tento seriál máte dokoukaný – z Rozkoukaných zmizel.\n\nZnovu ho pustíte ze stránky "
                           "seriálu (Oblíbené, Objevuj nebo Hledat).")
    request = dict(play["target"]["params"])
    for key in ("restart", "fresh", "online"):
        if params.get(key):
            request[key] = params[key]
    vid = state.get("series_vid")
    if vid and not params.get("restart"):
        # Rozkoukaný díl pokračuje v tom souboru, který se sledoval (i když se pustil z hledání a podle
        # předvoleb by teď vyšla jiná verze – ta by začala od začátku).
        choice = "tv:%s:%s:%s" % (tmdb_id, request.get("season"), request.get("episode"))
        try:
            stream = api.play({"vid": vid, "choice": choice, "resume": True})
            stream["choice"] = choice
            return stream
        except api.ApiError:
            pass                    # soubor už není: běžná cesta najde jinou verzi
    return discover_episode_play(request)


def favorites(params):
    kind = params.get("kind") if params.get("kind") in ("movie", "tv") else None
    with api._library() as lib:
        # tituly z Přehraj.to a za nimi oblíbené pořady z iVysílání
        cards = favorite_cards(lib, api._state(lib), kind=kind) + api.ivys_favorite_cards(lib, kind)
    title = {"movie": "Oblíbené filmy", "tv": "Oblíbené seriály"}.get(kind, "Oblíbené")
    return {"title": title, "items": cards, "next": None, "empty_art": "favorites",
            "empty": "Zatím nemáte nic oblíbeného.\n\nPodržte tlačítko OK na filmu nebo seriálu "
                     "a zvolte „Přidat do oblíbených“."}


# ---------------------------------------------------------------------------
# Objevuj: seznamy titulů z TMDB
# ---------------------------------------------------------------------------

def _tmdb():
    client = api._tmdb()
    if not client.enabled:
        raise api.ApiError("Objevování potřebuje klíč TMDB. Vyplňte ho v Nastavení – je zdarma na themoviedb.org.")
    return client


def _title_card(kind, tmdb_id, title, year, poster, orig, state, rating=0, favorite=None):
    entry = favorite or tmdb_favorite(kind, tmdb_id, title, year, poster, orig)
    params = {"kind": kind, "id": tmdb_id, "title": title, "year": year, "poster": poster, "orig": orig}
    if not tmdb_id:  # oblíbená položka bez čísla TMDB: hledat rovnou podle názvu
        params["fid"] = entry["id"]
    target = api._target("title", "discover_title", params, title)
    subtitle = " · ".join(part for part in (str(year) if year else "", "%d %%" % rating if rating else "",
                                           KIND_NAMES.get(kind, "")) if part)
    menu = [{"title": "Otevřít", "target": target}, favorite_item(state.get("favorites", {}), entry)]
    known = state.get("available", {}).get("%s:%s" % (kind, tmdb_id))
    television = state.get("television", {}).get("%s:%s" % (kind, tmdb_id))
    # štítek říká, kde titul je; „Nenalezeno“ jen u ověřeného, který není nikde
    badges = [name for name, there in (("Přehraj.to", known), ("iVysílání", television)) if there] \
        or (["Nenalezeno"] if known == 0 else None)
    dubbed, best = state.get("summary", {}).get("%s:%s" % (kind, tmdb_id)) or ("", 0)
    if known and badges:
        # co o verzích na Přehraj.to víme: je tam český (jinak slovenský) dabing, je tam 4K – nebo je titul
        # jen v nižší kvalitě, než má uživatel nastavenou (pustí se i tak, s upozorněním)
        badges += [code for code in (("CZ" if "cz" in dubbed else "SK" if "sk" in dubbed else ""),
                                     "4K" if best >= 2160 else "",
                                     "nižší kvalita" if "%s:%s" % (kind, tmdb_id) in state.get("lower_only", ()) else "")
                   if code]
    if "%s:%s" % (kind, tmdb_id) in state.get("checking", ()):
        badges = ["Ověřuji…"]   # dostupnost se právě zjišťuje na pozadí
    if favorite and favorite.get("fresh"):
        badges = ["Nově na Přehraj.to"]
        subtitle = " · ".join(part for part in (favorite.get("fresh_note") or "", subtitle) if part)
    if kind == "movie" and tmdb_id:
        # film jde pustit i bez otevření stránky: nejlepší verze podle předvoleb
        menu.insert(1, {"title": "Přehrát hned", "target": api._target("play", "discover_movie_play", params)})
    return api._card(title, target, subtitle, poster, wide=not poster, menu=menu,
                     icon="series" if kind == "tv" else "movies", badges=badges)


def _known(lib, kind, ids):
    """Co aplikace ví o dostupnosti titulů: ``{"movie:11": {"n": verzí na Přehraj.to, "iv": pořad
    v iVysílání | "" | None}}``; ``None`` = iVysílání se u titulu ještě neověřovalo.

    Co se jednou zjistilo, zůstává: záznam, kterému vypršela platnost, se vrací dál, jen s ``stale`` –
    titul nalezený na Přehraj.to se tedy ukazuje, dokud nové ověření neřekne, že tam už není, a jen
    se na pozadí ověří znovu. Dřív se takový titul bral jako neznámý: zmizel z výpisu a čekalo se na
    nové ověření. Platnost: nalezený ``AVAILABLE_TTL`` (po jednom nepovedeném ověření ``MISS_TTL``),
    nenalezený podle stáří titulu (``ttl`` v záznamu)."""
    known, now = {}, time.time()
    for tmdb_id in ids:
        key = "%s:%s" % (kind, tmdb_id)
        try:
            entry = json.loads(lib.get_kv(AVAILABLE_PREFIX + key) or "null")
        except ValueError:
            entry = None
        if not isinstance(entry, dict):
            continue
        count = int(entry.get("n") or 0)
        television = entry.get("iv") if isinstance(entry.get("iv"), str) else None
        # Údaj o iVysílání má vlastní stáří (záznam se přepisuje i tehdy, když se iVysílání neověřovalo).
        # Prošlý údaj platí dál, jen se ověří znovu (``tv_stale``): dřív se zahodil a titul, který je jen
        # v iVysílání, do nového ověření z výpisu zmizel.
        tv_stale = television is not None and \
            now - (entry.get("its") or entry.get("ts") or 0) >= (AVAILABLE_TTL if television else TV_MISSING_TTL)
        if not count and entry.get("r") != AVAILABLE_RULES:
            continue              # „není tam“ podle dřívějších pravidel kvality: jako by se neověřovalo
        if count:
            valid = MISS_TTL if entry.get("miss") else AVAILABLE_TTL
        else:
            valid = AVAILABLE_TTL if television else entry.get("ttl") or MISSING_TTL
        known[key] = {"n": count, "iv": television}
        if count and entry.get("lq"):
            known[key]["lq"] = 1          # jen v nižší kvalitě, než je nastavená nejnižší
        if tv_stale:
            known[key]["tv_stale"] = True
        if "d" in entry:   # souhrn verzí (od verze se seznamem dostupných titulů)
            known[key].update(d=entry.get("d") or "", q=int(entry.get("q") or 0), s=int(entry.get("s") or 0))
        if now - (entry.get("ts") or 0) >= valid or (count and "d" not in entry):
            known[key]["stale"] = True   # ověřit znovu (nebo doplnit souhrn verzí), ale dál platí
    return known


def _rewrite_records(change):
    """Projde všechny záznamy o dostupnosti a uloží ty, které ``change(záznam)`` upravila (vrátila True)."""
    with api._library() as lib, lib.conn:
        rows = lib.conn.execute("SELECT k, v FROM settings_kv WHERE k LIKE ?", (AVAILABLE_PREFIX + "%",)).fetchall()
        for key, value in rows:
            try:
                entry = json.loads(value or "null")
            except ValueError:
                entry = None
            if not isinstance(entry, dict):
                continue
            if isinstance(entry.get("iv"), str) and "its" not in entry:
                entry["its"] = entry.get("ts") or 0      # údaj o iVysílání má dál své stáří
            if change(entry):
                lib.conn.execute("UPDATE settings_kv SET v=? WHERE k=?", (json.dumps(entry), key))


def minimum_changed(before, after):
    """Uživatel změnil nejnižší nabízenou kvalitu (``before`` → ``after``, v řádcích; 0 = bez omezení).

    Na tom, co je „k mání“, se tím nic nemění – titul jen v nižší kvalitě se ukazuje dál, se štítkem
    (``lq`` v záznamu), a pustí se s upozorněním. Mění se jen ten štítek: u titulů, jejichž nejlepší
    kvalita je známá, hned; u ostatních rozhodne nové ověření (na pozadí, titul mezitím nikam nemizí).
    Dřív se při zpřísnění tituly skrývaly a čekalo se na jejich nové ověření."""
    def change(entry):
        if not entry.get("n") or after == before:
            return False                                 # „není tam“ na nejnižší kvalitě nezávisí
        best = int(entry.get("q") or 0)
        if not best:
            entry["ts"] = 0                              # kvalita není známá: rozhodne nové ověření
            entry.pop("miss", None)
            return True
        low = bool(after) and best < after
        if bool(entry.get("lq")) == low:
            return False
        if low:
            entry["lq"] = 1
        else:
            entry.pop("lq", None)
        return True

    _rewrite_records(change)


def reverify_all():
    """Všechno se ověří znovu: nalezené tituly zůstávají vidět a přeověří se na pozadí, „nenašlo se“
    přestává platit (titul je zase neověřený). Volá se jednou po aktualizaci, která ověřování mění –
    dřívější záznamy mohly vzniknout v době, kdy Přehraj.to dotazy odmítalo."""
    def change(entry):
        if entry.get("n") or entry.get("iv"):
            entry["ts"] = 0
            entry.pop("miss", None)
            if not entry.get("n"):
                entry["x"] = 1                           # až se najde, není „nově na Přehraj.to“
        else:
            entry["r"] = 0
        return True

    _rewrite_records(change)


def _fresh(known, key):
    """Je údaj o titulu čerstvý a úplný (není ho třeba ověřovat)?"""
    entry = known.get(key)
    return bool(entry) and not entry.get("stale") and not entry.get("tv_stale") and entry["iv"] is not None


def _availability(lib, kind, ids):
    """Známá dostupnost titulů na Přehraj.to: {"movie:11": počet verzí}."""
    return {key: entry["n"] for key, entry in _known(lib, kind, ids).items()}


def _mark_known(state, known):
    """Doplní do stavu, kde které tituly jsou – karty podle toho dostanou štítky."""
    state.setdefault("available", {}).update({key: entry["n"] for key, entry in known.items()})
    state.setdefault("television", {}).update({key: entry["iv"] for key, entry in known.items() if entry["iv"]})
    state.setdefault("summary", {}).update({key: (entry["d"], entry["q"]) for key, entry in known.items()
                                            if "d" in entry and entry["n"]})
    state.setdefault("subtitled", set()).update(key for key, entry in known.items() if entry.get("s") and entry["n"])
    lower = state.setdefault("lower_only", set())
    for key, entry in known.items():
        (lower.add if entry.get("lq") and entry["n"] else lower.discard)(key)


def _missing_ttl(year):
    """Za jak dlouho se má znovu ověřit titul, který se nenašel: novinka brzy, starý film až za čas."""
    age = time.localtime().tm_year - int(year or 0) if year else 0
    return MISSING_FRESH if age <= 1 else MISSING_OLD if age > 5 else MISSING_TTL


FRESH_RELEASE = 150 * 24 * 3600   # titul uvedený před kratší dobou je při prvním nálezu „nově na Přehraj.to“


def _summary(versions):
    """Souhrn verzí titulu pro štítky, filtr a řazení: ``{"d": "cz,sk" (jaký dabing je k mání), "q":
    nejlepší známé rozlišení v řádcích, "s": 1 když je verze s českými nebo slovenskými titulky}``. Rozlišení jen tam, kde ho soubor říká přesně („1080p“, „4K“) – štítek
    „HD“ z výpisu znamená jen „720p nebo víc“."""
    dubs, best, subtitled = set(), 0, False
    for version in versions:
        if version.get("short"):
            continue
        video = version["video"]
        parts = {part.strip() for part in (video.get("lang") or "").split(",")}
        dubs.update(code.lower() for code in ("CZ", "SK") if code in parts or code + " dabing" in parts)
        token = api._exact_token(video.get("quality"))
        best = max(best, api.TOKEN_LINES.get(token, 0),
                   720 if provider.quality_token(video.get("quality") or "") == "HD" else 0)
        subtitled = subtitled or any("titulky" in part for part in parts)
    return {"d": ",".join(sorted(dubs)), "q": best, "s": int(subtitled)}


def _available(good, lower):
    """Co zapsat o dostupnosti titulu: ``(počet verzí, souhrn)``. Počítají se verze podle předvoleb; když
    žádná není, ty v nižší kvalitě, než je nastavená nejnižší (``lq`` v souhrnu) – titul je k mání i tak,
    výpisy ho ukážou se štítkem „nižší kvalita“ a pustí se s upozorněním."""
    if good or not lower:
        return len(good), _summary(good)
    return len(lower), dict(_summary(lower), lq=1)


def _lower(state):
    """Verze, které ``_find_versions`` vyřadilo jen kvůli nejnižší kvalitě (bez ukázek)."""
    return [version for version in state.get("lower") or [] if not version["short"]]


def _card_fields(item):
    """Co si seznam dostupných titulů pamatuje o titulu, aby z něj šla postavit karta bez dotazu na TMDB."""
    date = item.get("release_date") or item.get("first_air_date") or ""
    fields = {"t": item.get("title") or item.get("name") or "",
              "o": item.get("original_title") or item.get("original_name") or "",
              "y": int(date[:4]) if date[:4].isdigit() else 0, "rd": date[:10],
              "p": item.get("poster_path") or "", "v": int(round((item.get("vote_average") or 0) * 10))}
    if item.get("popularity"):
        fields["pp"] = round(float(item["popularity"]), 1)   # oblíbenost podle TMDB (řazení výpisu Všechny)
    if item.get("_fresh"):
        fields["f"] = int(time.time())   # titul z nabídky samotného Přehraj.to: počítá se jako nově přidaný
    return fields


def _remember_availability(kind, tmdb_id, count, television=None, year=0, extra=None, searched=True,
                           certain=False):
    """Uloží, co se o titulu zjistilo. ``television`` je pořad v iVysílání, ``""`` když tam není,
    ``None`` když se to nezjišťovalo (dřívější údaj pak zůstane). Podle roku uvedení (``year``) se
    určí, za jak dlouho se nenalezený titul ověří znovu. ``extra`` jsou další údaje záznamu: souhrn
    verzí (``_summary``) a údaje pro kartu (``_card_fields``).

    ``f`` v záznamu říká, odkdy je titul na Přehraj.to: nastaví se, když se titul najde poprvé po tom,
    co tam dřív nebyl, nebo když jde o čerstvě uvedený titul. Podle něj je řada „Nově na Přehraj.to“.

    ``searched=False``: na Přehraj.to se teď nehledalo, ``count`` je dřívější údaj a doplňuje se jen
    iVysílání. Stáří údaje o Přehraj.to (``ts``, ``miss``) se pak nemění – jinak by se titul, u kterého
    se jen znovu ověřuje iVysílání, na Přehraj.to už nikdy nehledal.

    ``certain``: že titul nemá žádnou verzi, je jisté (poslední verzi uživatel sám vyřadil jako jiný
    obsah) – nečeká se na další ověření a titul se přestane nabízet hned."""
    if not tmdb_id:
        return
    key = AVAILABLE_PREFIX + "%s:%s" % (kind, tmdb_id)
    now = int(time.time())
    entry = {"n": count, "ts": now, "r": AVAILABLE_RULES, "ttl": _missing_ttl(year)}
    with api._library() as lib:
        try:
            old = json.loads(lib.get_kv(key) or "null")
        except ValueError:
            old = None
        old = old if isinstance(old, dict) else {}
        if not searched and old.get("r") == AVAILABLE_RULES and "n" in old:
            kept = dict(old)
            kept.update({name: value for name, value in (extra or {}).items() if name in ("t", "o", "y", "rd", "p", "v", "pp")})
            if television is not None:
                kept["iv"], kept["its"] = television, now
            lib.set_kv(key, json.dumps(kept))
            return
        # údaje pro kartu a souhrn zůstávají, dokud je nepřepíše čerstvější
        entry.update({name: old[name] for name in ("t", "o", "y", "rd", "p", "v", "pp", "d", "q", "s", "f") if name in old})
        entry.update(extra or {})
        misses = int(old.get("miss") or 0)
        again = bool(misses) and now - int(old.get("ts") or 0) < MISS_TTL / 2
        if not count and not certain and old.get("n") and old.get("r") == AVAILABLE_RULES \
                and (misses + 1 < MISSES_TO_DROP or again):
            # Byl tam a teď se nenašel: jedno hledání se může splést (web zrovna nic nevrátil). Titul
            # zůstává, jen se brzy ověří znovu; přestane se nabízet až po dalším neúspěchu – a ten se
            # počítá, jen když přijde s odstupem (dva neúspěchy krátce po sobě jsou tentýž výpadek).
            count = entry["n"] = int(old["n"])
            entry["miss"] = misses if again else misses + 1
            if again:
                entry["ts"] = int(old.get("ts") or now)
            entry.update({name: old.get(name, default) for name, default in (("d", ""), ("q", 0), ("s", 0))})
            if old.get("lq"):
                entry["lq"] = 1
        if not count:
            entry.pop("f", None)
        elif old.get("n"):
            # už tam byl: „odkdy“ se nemění (ani když ho mezitím nabídlo samo Přehraj.to)
            if "f" in old:
                entry["f"] = old["f"]
            else:
                entry.pop("f", None)
        elif "f" in (extra or {}) or old.get("x"):
            pass   # (``x``: titul skryla změna nejnižší kvality, ne to, že by na Přehraj.to nebyl)
        elif not old.get("n"):
            released = entry.get("rd") or ""
            try:
                fresh = bool(released) and now - time.mktime(time.strptime(released, "%Y-%m-%d")) < FRESH_RELEASE
            except (ValueError, OverflowError):
                fresh = False
            # dřív tam nebyl (ověřeno) a teď je, nebo je to novinka: počítá se jako nově přidaný
            if (old and old.get("r") == AVAILABLE_RULES and "n" in old) or fresh:
                entry["f"] = now
        if television is None:
            if isinstance(old.get("iv"), str):
                entry["iv"], entry["its"] = old["iv"], old.get("its") or old.get("ts") or 0
        else:
            entry["iv"], entry["its"] = television, now
        lib.set_kv(key, json.dumps(entry))


def _ivys_match(kind, names, year):
    """Pořad v iVysílání, který je tímto titulem: jeho číslo, ``""`` když tam není, ``None`` když to
    teď nejde zjistit. Shodovat se musí název, druh (film / pořad s díly) a u filmu i rok."""
    wanted = {search_results.normalize(name) for name in names if name}
    query = next((name for name in names if name), "")
    if not query:
        return ""
    if IVYS_PACE:
        # dotazy do iVysílání mají rozestup, i když se ověřuje víc titulů souběžně
        with _PACE_LOCK:
            now = time.time()
            start = max(now, _IVYS_PACE["next"])
            _IVYS_PACE["next"] = start + IVYS_PACE
        if start > now:
            time.sleep(start - now)
    try:
        client = api._ivys(timeout=5)
        for show in client.search_shows(query, 0, 8)[1]:
            if search_results.normalize(show["title"]) not in wanted:
                continue
            detail = api._cached("ivys:show:" + show["id"], api.TTL["show"], lambda: client.show(show["id"]))
            if (detail.get("type") == "movie") != (kind == "movie"):
                continue
            if kind == "movie" and year and detail.get("year") and abs(detail["year"] - year) > 1:
                continue
            with api._library() as lib:
                api._ivys_remember_kind(lib, show["id"], detail.get("type"))
            return show["id"]
    except ivysilani.IvysilaniError:
        return None
    return ""


def _item_names(item):
    title = item.get("title") or item.get("name") or ""
    date = item.get("release_date") or item.get("first_air_date") or ""
    return [title, item.get("original_title") or item.get("original_name") or ""], \
        int(date[:4]) if date[:4].isdigit() else 0


def _count_versions(kind, tmdb_id, names, year, state, client, gentle=False, was_found=False):
    """Kolik verzí titulu je na Přehraj.to (u seriálu: kolik jeho dílů se našlo) a jejich souhrn
    (``_summary``; verze jen v nižší kvalitě viz ``_available``). Když se pod českým a původním názvem
    nenajde nic, zkusí se ještě slovenský a další názvy z TMDB. ``gentle``: nikdo na výsledek nečeká, dotazy jdou pomalu (viz ``GENTLE_PACE``)."""
    def search(which):
        own = dict(state)    # (ověřuje se souběžně: co vypadlo kvůli kvalitě, si každé hledání nese samo)
        versions = _find_versions(which, year if kind == "movie" else 0, None, own, pages=1, client=client,
                                  queries_max=3, strict=True, thorough=False, series=kind == "tv",
                                  gentle=gentle, choice="%s:%s" % (kind, tmdb_id) if tmdb_id else "")
        return fitting([version for version in versions if not version["short"]]), fitting(_lower(own))

    def fitting(versions):
        # Samé soubory bez roku v názvu: hlásily by „k mání“ u každého filmu stejného jména. Porovnají se
        # proto s délkou filmu podle TMDB (jeden dotaz navíc, jen u takových titulů) a co nesedí, se nepočítá.
        if kind != "movie" or not versions or any(version["video"].get("year") for version in versions):
            return versions
        runtime = _film_minutes(tmdb_id)
        return [version for version in versions if _film_fits(version["video"], runtime)]

    found, lower = search(names)
    # ``was_found``: titul se dřív našel – třeba právě jen pod slovenským názvem. Nové ověření ho proto
    # hledá stejně důkladně; jinak by plnění na pozadí (bez dalších názvů) napočítalo „nenašlo se“
    # a titul by z výpisů zmizel, i když na Přehraj.to pořád je.
    if not found and not lower and (not gentle or was_found):
        # Další názvy (slovenský…) jen u výpisu, na který člověk čeká. Při plnění seznamu na pozadí
        # by u každého nenalezeného titulu zdvojnásobily počet dotazů – a Přehraj.to jich za hodinu
        # snese jen omezeně; stránka titulu je při otevření zkusí sama.
        extra = _local_names(kind, tmdb_id, names)
        if extra:
            found, lower = search(extra)
    return _available(found, lower)


def search_paused():
    """Kolik sekund se ještě Přehraj.to na pozadí nezkouší (neodpovídá, nebo omezuje dotazy); 0 = jde to."""
    return max(0.0, _PAUSED.get("prehrajto", 0) - time.time(), limited())


def _check_available(kind, items, state, gentle=False, patient=False):
    """Ověří tituly, u kterých aplikace dostupnost nezná: hledání na Přehraj.to (u seriálu jeho
    první díl) a jedno v iVysílání, pár titulů souběžně. Výsledek si pamatuje (viz ``_known``);
    co se zjistit nepodařilo, zůstane neznámé a zkusí se příště. Vrací čerstvý stav všech titulů.
    ``gentle``: seznam se plní sám na pozadí, dotazy jdou pomalu. ``patient``: když právě běží jiné
    ověřování a nepustí, vrací ``None`` (volající to zkusí znovu), ne „co se ví“."""
    ids = [item["id"] for item in items]
    if not _CHECK_LOCK.acquire(timeout=CHECK_WAIT):
        if patient:
            return None
        # jiné ověřování běží moc dlouho (opuštěné výpisy): vrátit, co se ví, a nedržet další vlákno
        with api._library() as lib:
            return _known(lib, kind, ids)
    try:
        with api._library() as lib:
            known = _known(lib, kind, ids)
        todo = [item for item in items if not _fresh(known, "%s:%s" % (kind, item["id"]))]
        if not todo:
            return known
        client = _search_client(timeout=5)   # jeden klient pro všechna hledání (jedno přihlášení)
        # Předvolby se berou čerstvé: vlákno na pozadí si jinak nese ty z doby, kdy začalo, a po změně
        # nejnižší kvality by dál ukládalo výsledky podle té původní.
        prefs = api._prefs()
        state = dict(state, prefs=prefs)

        def paused(service):
            return _PAUSED.get(service, 0) > time.time() or (service == "prehrajto" and limited() > 0)

        def check(item):
            # Služba, která neodpovídá, se dál nezkouší: výpis by na ni čekal u každého titulu zvlášť.
            names, year = _item_names(item)
            television = None
            entry = known.get("%s:%s" % (kind, item["id"]))
            # Přehraj.to už ověřené je a údaj platí: chybí jen iVysílání
            count = entry["n"] if entry and not entry.get("stale") else None
            extra = _card_fields(item)
            searched = False               # hledalo se teď na Přehraj.to? (jinak je ``count`` dřívější údaj)
            if count is None and not paused("prehrajto"):
                try:
                    count, summary = _count_versions(kind, item["id"], names, year, state, client, gentle,
                                                     was_found=bool(entry and entry["n"]))
                    extra.update(summary)
                    searched = True
                    if not count and entry and entry["n"] and _distrust():
                        # Byl tam, a krátce po tom, co Přehraj.to odmítalo dotazy, se nenašel:
                        # takovému výsledku se nevěří, titul se ověří později.
                        count = None
                except _Yield:
                    count = None           # plnění seznamu ustoupilo; titul se ověří příště
                except api.ApiError:
                    _PAUSED["prehrajto"] = time.time() + max(CHECK_PAUSE, limited())
            # iVysílání jen tehdy, když se výsledek uloží (údaj o Přehraj.to je): jinak by to byl dotaz nazmar
            if count is not None and not paused("ivysilani"):
                television = _ivys_match(kind, names, year)
                if television is None:
                    _PAUSED["ivysilani"] = time.time() + CHECK_PAUSE
            return item["id"], count, television, year, extra, searched

        with ThreadPoolExecutor(max_workers=CHECK_WORKERS) as pool:
            results = list(pool.map(check, todo))
        if api._prefs()["minimum"] != prefs["minimum"]:
            results = []                   # nejnižší kvalita se mezitím změnila: výsledky patří té původní
        for tmdb_id, count, television, year, extra, searched in results:
            # co se zjistilo, to se uloží; chybějící polovina (služba neodpovídala) se doplní příště
            before = known.get("%s:%s" % (kind, tmdb_id))
            if count is not None and (television is not None or before is None or before.get("stale")):
                _remember_availability(kind, tmdb_id, count, television, year, extra, searched=searched)
        with api._library() as lib:
            return _known(lib, kind, ids)
    finally:
        _CHECK_LOCK.release()


def _verify_later(kind, items, state):
    """Zařadí tituly k ověření na pozadí. Vrací klíče těch, které na ověření čekají (i z dřívějška)."""
    now = time.time()
    with _VERIFY_LOCK:
        waiting = {key for key, _item in _VERIFY["queue"]} | _VERIFY["active"]
        pending, fresh = set(), []
        for item in items:
            key = (kind, item["id"])
            if key in waiting:
                pending.add(key)
            elif _VERIFY["failed"].get(key, 0) <= now:
                fresh.append((key, item))
                pending.add(key)
        _VERIFY["queue"][:0] = fresh   # naposledy otevřený výpis má přednost
        del _VERIFY["queue"][VERIFY_QUEUE:]
        if _VERIFY["queue"] and _VERIFY["thread"] is None:
            thread = threading.Thread(target=_verify_loop, args=(state,), name="overovani")
            thread.daemon = True
            _VERIFY["thread"] = thread
            thread.start()
    return pending


def _verify_loop(state):
    """Vlákno ověřování: bere z fronty po pár titulech stejného druhu, dokud není prázdná."""
    while True:
        # Dokud běží hledání, na které někdo čeká, další dávka nezačne: obojí naráz by si navzájem
        # bralo dotazy, které Přehraj.to v krátké době povolí.
        waited = 0
        while _VERIFY.get("hold", 0) > time.time() and waited < SEARCH_HOLD * 2:
            time.sleep(0.5)
            waited += 0.5
        with _VERIFY_LOCK:
            if not _VERIFY["queue"]:
                _VERIFY["thread"] = None
                return
            kind = _VERIFY["queue"][0][0][0]
            batch = [entry for entry in _VERIFY["queue"] if entry[0][0] == kind][:CHECK_WORKERS]
            _VERIFY["queue"] = [entry for entry in _VERIFY["queue"] if entry not in batch]
            _VERIFY["active"] = {key for key, _item in batch}
        paused_before = search_paused()
        try:
            known = _check_available(kind, [item for _key, item in batch], state, patient=True)
        except Exception:   # vlákno na pozadí nesmí spadnout: neověřené tituly se jen chvíli nezkoušejí
            known = {}
        if known is None:
            # Ověřování zrovna drží plnění seznamu na pozadí (ustupuje, ale dotaz musí doběhnout):
            # tituly, na které se člověk dívá, se kvůli tomu neoznačí za neověřitelné – zkusí se hned znovu.
            with _VERIFY_LOCK:
                _VERIFY["queue"][:0] = batch
                _VERIFY["active"] = set()
            continue
        with _VERIFY_LOCK:
            # Co se ověřit nepodařilo – i titul, o kterém se už něco ví –, se chvíli nezkouší: jinak
            # by ho otevřený výpis řadil do fronty znovu při každém obnovení. Když Přehraj.to dotazy
            # odmítá (nebo se jeho výsledku zatím nevěří), čeká se, až to pomine.
            again = max(CHECK_PAUSE, limited(), _distrust())
            strikes = _VERIFY.setdefault("strikes", {})
            for key, _item in batch:
                if _fresh(known, "%s:%s" % key):
                    strikes.pop(key, None)
                    continue
                if not paused_before:
                    # Služba odpovídala a titul se přesto neověřil: příště se zkusí později a později
                    # (2, 4, 8… minut, nejvýš hodinu). Jeden titul, jehož hledání vždy spadne, tak
                    # nezastavuje ověřování celého výpisu při každém jeho otevření.
                    strikes[key] = min(int(strikes.get(key) or 0) + 1, 6)
                _VERIFY["failed"][key] = time.time() + again * 2 ** max(0, int(strikes.get(key) or 1) - 1)
            far = _VERIFY.setdefault("far", set())
            distant = bool(batch) and all(key in far for key, _item in batch)
            far.difference_update(key for key, _item in batch)
            _VERIFY["active"] = set()
        if distant:
            time.sleep(FAR_GAP)   # tituly z hloubi výpisu, na které se zatím nikdo nedívá: bez spěchu


def _there(known, kind, item):
    """O titulu se ví, že je k mání: na Přehraj.to, nebo v iVysílání."""
    entry = known.get("%s:%s" % (kind, item["id"]))
    return bool(entry) and bool(entry["n"] or entry["iv"])


def _dubbed(known, kind, item):
    """Titul má český nebo slovenský dabing (co je v iVysílání, je česky)."""
    entry = known.get("%s:%s" % (kind, item["id"])) or {}
    return bool(entry.get("d") or entry.get("iv"))


def _collect(params, state, enough=ONLY_ENOUGH, pages_max=ONLY_PAGES):
    """Tituly výpisu od stránky ``page``: ``(tituly, poslední prošlá stránka, stránek celkem)``.

    Běžně jen ty, o kterých se ví, že jsou k mání na Přehraj.to nebo v iVysílání. Jedno načtení
    projde vždy celý úsek ``pages_max`` stránek TMDB (stránky 1–3, 4–6, …), ať se v něm najde titulů
    kolik chce: hranice načtení se tak nikdy neposouvají. Dřív se načítání zastavilo, jakmile bylo
    titulů dost (nebo na stránce, která se ještě ověřovala) – a při obnově výpisu během ověřování pak
    stejný počet načtení pokryl jiný kus seznamu: tituly z konce mizely a zase se objevovaly.
    S ``avail=all`` vrací celou stránku bez ověřování.

    Titul, o kterém se zatím nic neví, se ve výpisu neukáže: ověří se na pozadí (``BACKGROUND``), jeho
    klíč je ve ``state["checking"]`` a obrazovka si za chvíli řekne znovu – výpis se tak plní postupně
    a je v něm jen to, co opravdu je k mání. Další úsek se nenabízí, dokud se tento ověřuje (``discover``).
    Co se ověřit nepodařilo (služba neodpovídá), počítá ``state["unverified"]``.
    """
    kind = _kind(params)
    page = max(1, api._offset({"offset": params.get("page")}))
    everything = params.get("avail") == "all"
    found = []
    checking = state.setdefault("checking", set())
    state.setdefault("unverified", 0)
    for current in range(page, page + (1 if everything else pages_max)):
        items, pages = _list_items(dict(params, page=current))
        items = [item for item in items if isinstance(item, dict) and item.get("id")]
        if everything or BACKGROUND:
            with api._library() as lib:
                known = _known(lib, kind, [item["id"] for item in items])
            if not everything:
                # Na pozadí se ověří tituly, o kterých se neví nic, i ty, jejichž údaj zestárl nebo je
                # neúplný. Na výpis ale čekají jen ty první: co se už jednou zjistilo, platí dál.
                todo = [item for item in items if not _fresh(known, "%s:%s" % (kind, item["id"]))]
                pending = {"%s:%s" % key for key in _verify_later(kind, todo, state)}
                fresh = {key for key in pending if key not in known}
                checking.update(fresh)
                state["rechecking"] = state.get("rechecking", 0) + len(pending - fresh)
                state["unverified"] += len([item for item in todo if "%s:%s" % (kind, item["id"]) not in known
                                            and "%s:%s" % (kind, item["id"]) not in pending])
        else:
            known = _check_available(kind, items, state)
            state["unverified"] += len([item for item in items if "%s:%s" % (kind, item["id"]) not in known])
        _mark_known(state, known)
        found += [item for item in items if everything or (
            _there(known, kind, item) and (not params.get("dub") or _dubbed(known, kind, item)))]
        if current >= pages or not items:
            break
    if not everything:
        found = _preferred_first(found, kind, state)
    return found, current, pages


def _preferred_first(items, kind, state):
    """Tituly v jazyce, kterému dává uživatel přednost, napřed: při předvolbě dabingu nejdřív ty
    s českým nebo slovenským dabingem (a co je v iVysílání), pak originály s titulky, pak ostatní;
    při předvolbě titulků naopak. Jinak zůstává pořadí TMDB (podle oblíbenosti)."""
    prefer = (state.get("prefs") or {}).get("language")
    if prefer not in ("dub", "subs"):
        return items

    def tier(item):
        key = "%s:%s" % (kind, item["id"])
        dubbed = bool((state.get("summary", {}).get(key) or ("", 0))[0]) or bool(state.get("television", {}).get(key))
        subtitled = key in state.get("subtitled", ())
        first, second = (dubbed, subtitled) if prefer == "dub" else (subtitled, dubbed)
        return 0 if first else 1 if second else 2

    return sorted(items, key=tier)   # stabilní: uvnitř skupiny pořadí TMDB


def _checking_note(state):
    """Co obrazovka ukáže a kdy se má zeptat znovu, dokud se část titulů ověřuje."""
    count = len(state.get("checking") or ())
    if count:
        return {"refresh": VERIFY_REFRESH,
                "status": "Hledám, co je k mání na Přehraj.to a v iVysílání – zbývá ověřit %d" % count}
    if state.get("unverified"):
        # nic se neověřuje a přesto něco chybí: služba neodpovídá; neověřené tituly se neukazují
        wait = limited()
        if wait:
            return {"status": "Přehraj.to teď omezuje počet dotazů – zbylé tituly se ověří asi za %s."
                              % _duration_text(wait + 59)}
        return {"status": "Část titulů se teď nepodařilo ověřit (Přehraj.to neodpovídá) – zkuste to za chvíli."}
    if state.get("rechecking"):
        # starší údaje se potichu ověřují znovu: výpis se za chvíli obnoví, kdyby se něco změnilo
        return {"refresh": RECHECK_REFRESH}
    if state.get("partial"):
        return {"status": "Část výpisu se z TMDB nepodařilo načíst – zkuste to za chvíli znovu."}
    return {}


def _item_card(item, kind, state):
    title = item.get("title") or item.get("name") or ""
    date = item.get("release_date") or item.get("first_air_date") or ""
    poster = item.get("poster_path") or ""
    return _title_card(kind, item.get("id") or 0, title, int(date[:4]) if date[:4].isdigit() else 0,
                       IMG + "w342" + poster if poster.startswith("/") else "",
                       item.get("original_title") or item.get("original_name") or "", state,
                       rating=int(round((item.get("vote_average") or 0) * 10)))


def _kind(params):
    return "tv" if params.get("kind") == "tv" else "movie"


def discover(params):
    """Seznam titulů: ``category`` (popular, top_rated, recent) nebo filtry ``year``, ``genre``, ``origin``."""
    kind = _kind(params)
    page = max(1, api._offset({"offset": params.get("page")}))
    everything = params.get("avail") == "all"
    with api._library() as lib:
        state = api._state(lib)
    sort = _explicit_sort(params)
    total = None
    if not everything:
        # Výpis „jen dostupné“: tituly k mání z prvních ``SORT_PAGES`` stránek seznamu v jeho výchozím
        # pořadí – s řazením i bez něj tytéž, jen jinak seřazené, a výpis zná jejich počet (ukazuje ho
        # dlaždice Seřadit). Dřív se řazení posílalo TMDB, a to vrátilo úplně jiný výběr (třeba nejnovější
        # premiéry, které na Přehraj.to ještě nejsou) – z dlouhého výpisu zbyly dva filmy.
        offset = api._offset(params)
        found = _collect_sorted(params, state, sort)
        total = len(found)
        cards = [_item_card(item, kind, state) for item in found[offset:offset + SORT_WINDOW]]
        following = {"call": "discover", "params": dict(params, offset=offset + SORT_WINDOW)} \
            if offset + SORT_WINDOW < len(found) else None
        first = offset == 0
    else:
        items, last, pages = _collect(params, state)
        cards = [_item_card(item, kind, state) for item in items]
        # „jen dostupné“: další úsek se nabízí, i když z tohoto nevyšlo nic – aplikace pak hledá dál sama.
        # Dokud se tento úsek ověřuje, dál se nejde: obrazovka se obnoví a pokračuje, až bude jasno.
        following = {"call": "discover", "params": dict(params, page=last + 1)} \
            if last < pages and (cards or not everything) and not state.get("checking") else None
        first = page == 1
    if everything and kind == "movie" and cards and len(state["available"]) < len(cards):
        # u výpisu všech titulů se dostupnost neověřuje sama, jen na požádání
        cards.insert(0, api._card("Ověřit dostupnost", api._target("command", "discover_check", dict(params, page=page)),
                                  "Které z těchto filmů jsou na Přehraj.to", icon="search"))
    if first:
        # Místo filtru jen řazení (žánr, rok, dabing a země mají vlastní dlaždice): vždy první, i u prázdného výběru
        base = {key: value for key, value in params.items() if key not in ("page", "offset")}
        current = dict(SORTER).get(base.get("sort") or _default_sort(base), "")
        cards.insert(0, api._card("Seřadit", {"type": "filter", "call": "discover_sorts", "params": base},
                                  current, icon="settings:search"))
    # počet titulů ve výpisu: obrazovka ho ukáže v nadpisu („Československé seriály · 142 titulů“)
    counted = {"count": count_text(total, bool(state.get("checking")))} if total is not None else {}
    return dict(_checking_note(state), items=cards, next=following, **counted,
                empty="V tomto výběru TMDB nic nenabízí." if everything else
                "Z tohoto výběru teď není nic na Přehraj.to ani v iVysílání.")


def discover_row(params):
    """Řada titulů na hlavní obrazovce (sekce Objevuj): prvních pár položek seznamu a karta „Zobrazit vše“.

    Aplikace si ji donačítá sama po zobrazení sekce; bez připojení řada prostě chybí.
    """
    kind = _kind(params)
    with api._library() as lib:
        state = api._state(lib)
    items = _collect(params, state, pages_max=2)[0][:api.HOME_ROW]   # jen tituly, které jsou k mání
    cards = [_item_card(item, kind, state) for item in items]
    note = _checking_note(state)
    if cards:
        name = "%s – populární" % _plural(kind)
        cards.append(api._card("Zobrazit vše", api._target("list", "discover", dict(params), name),
                               "A řazení podle hodnocení, roku nebo oblíbenosti", icon="all"))
    return dict(note, items=cards)


FOR_YOU_SEEDS = 6     # z tolika naposledy sledovaných (a oblíbených) titulů se berou doporučení


def _for_you_seeds(lib, state, kind):
    """Tituly, podle kterých se doporučuje: naposledy sledované z Objevuj a oblíbené (čísla TMDB), od
    nejčerstvějšího. Vrací ``(semínka, všechno, co uživatel už zná)`` – to druhé se nedoporučuje."""
    prefix = kind + ":"
    watched = []
    for video in lib.history_videos(limit=120, include_search=True):
        title = api._title_of(lib.get_kv(api.ART_PREFIX + video["id"]) or "")
        if title.startswith(prefix) and int(title[len(prefix):]) not in watched:
            watched.append(int(title[len(prefix):]))
    favourites = [int(entry["tmdb_id"]) for entry in sorted(state.get("favorites", {}).values(),
                                                           key=lambda entry: -(entry.get("added") or 0))
                  if entry.get("tmdb_id") and (entry.get("kind") == "tv") == (kind == "tv")]
    seeds = list(dict.fromkeys(watched + favourites))[:FOR_YOU_SEEDS]
    return seeds, set(watched) | set(favourites)


def discover_for_you(params):
    """Řada „Mohlo by se vám líbit“ v sekci Filmy / Seriály: doporučení TMDB k tomu, co uživatel naposledy
    sledoval a co má v oblíbených – jen tituly, které jsou k mání a které ještě nezná. Napřed ty, které
    se doporučují k víc titulům. Bez historie a oblíbených se řada neukazuje (``hide``)."""
    kind = _kind(params)
    with api._library() as lib:
        state = api._state(lib)
        seeds, known_titles = _for_you_seeds(lib, state, kind)
    if not seeds:
        return {"items": [], "hide": True}
    client = _tmdb()

    def load(seed):
        try:
            return client.recommendations(kind, seed)
        except TmdbError:
            return []
    with ThreadPoolExecutor(max_workers=4) as pool:
        lists = list(pool.map(load, seeds))
    score, items = {}, {}
    for found in lists:
        for place, item in enumerate(found):
            if not isinstance(item, dict) or not item.get("id") or item["id"] in known_titles or not _released(item):
                continue
            items.setdefault(item["id"], dict(item, media_type=kind))
            # doporučení k víc titulům váží víc; při shodě rozhoduje pořadí, v jakém je TMDB nabízí
            score[item["id"]] = score.get(item["id"], 0) + 100 - min(place, 50)
    ranked = sorted(items.values(), key=lambda item: -score[item["id"]])[:SORT_VERIFY]
    known = _person_known([("", item) for item in ranked], state)
    cards = [_item_card(item, kind, state) for item in ranked if _there(known, kind, item)][:api.HOME_ROW]
    note = _checking_note(state)
    if not cards and not note.get("refresh"):
        return {"items": [], "hide": True}
    return dict(note, items=cards)


RATINGS = (("", "Vše"), ("60", "60 % a víc"), ("70", "70 % a víc"), ("80", "80 % a víc"))
SORTS = (("popular", "Nejoblíbenější"), ("rating", "Nejlépe hodnocené"), ("new", "Nejnovější"))
FILTER_KEYS = ("genre", "year", "origin", "rating", "sort")


def _default_sort(params):
    return {"top_rated": "rating"}.get(params.get("category") or "", "popular")


def _periods():
    """Roky a desetiletí nabízené ve filtru (stejné jako dlaždice Podle roku)."""
    year = time.localtime().tm_year
    values = [(str(value), str(value)) for value in range(year, year - 8, -1)]
    values += [("%ds" % start, "%d–%d" % (start, start + 9)) for start in range((year - 8) // 10 * 10, 1920, -10)]
    return values


def discover_filters(params):
    """Filtry seznamu z Objevuj: ``{"filters": [{"title", "value", "options": [{"title", "params", "current"}]}],
    "reset": parametry bez filtrů | None}``. Každá volba nese celé parametry pro nový výpis."""
    kind = _kind(params)
    base = {key: value for key, value in params.items() if key != "page"}

    def options(key, choices, current):
        return [{"title": title, "current": str(value) == str(current),
                 "params": dict({k: v for k, v in base.items() if k != key}, **({key: value} if value else {}))}
                for value, title in choices]

    try:
        genres = [(str(genre["id"]), genre["name"]) for genre in _tmdb().genres(kind)
                  if isinstance(genre, dict) and genre.get("id") and genre.get("name")]
    except TmdbError:
        genres = []
    sort = base.get("sort") or _default_sort(base)
    groups = [("Žánr", "genre", [("", "Vše")] + genres, base.get("genre") or ""),
              ("Období", "year", [("", "Vše")] + _periods(), base.get("year") or ""),
              ("Hodnocení", "rating", list(RATINGS), base.get("rating") or ""),
              ("Země", "origin", [("", "Vše"), (CZECHOSLOVAK, "Česko a Slovensko")], base.get("origin") or ""),
              ("Řazení", "sort", list(SORTS), sort),
              ("Jazyk", "dub", [("", "Vše"), ("1", "Jen s českým nebo slovenským dabingem")], base.get("dub") or ""),
              ("Dostupnost", "avail", [("", "Jen na Přehraj.to a v iVysílání"), ("all", "Všechny tituly")],
               base.get("avail") or "")]
    filters = []
    for title, key, choices, current in groups:
        listed = options(key, choices, current)
        value = next((option["title"] for option in listed if option["current"]), "Vše")
        filters.append({"title": title, "value": value, "options": listed})
    extra = ("avail", "dub")   # filtry, které neřeší TMDB, ale seznam dostupných titulů
    active = any(base.get(key) for key in FILTER_KEYS + extra if key != "sort") or sort != _default_sort(base)
    reset = {key: value for key, value in base.items() if key not in FILTER_KEYS + extra} if active else None
    return {"title": "Filtr", "filters": filters, "reset": reset}


SORTER = (("rating", "Podle hodnocení"), ("new", "Podle roku (nejnovější)"), ("popular", "Podle oblíbenosti"))


def sort_choices(params, sorter, default):
    """Volby dlaždice Seřadit (stejný tvar jako ``discover_filters``): každá nese celé parametry výpisu."""
    base = {key: value for key, value in params.items() if key not in ("page", "offset")}
    current = base.get("sort") or default
    options = [{"title": title, "current": value == current, "params": dict(base, sort=value)}
               for value, title in sorter]
    return {"title": "Seřadit", "filters": [{"title": "Seřadit", "value": dict(sorter).get(current, ""),
                                             "options": options}], "reset": None}


def discover_sorts(params):
    """Řazení výpisu z Objevuj (dlaždice Seřadit místo filtru)."""
    return sort_choices(params, SORTER, _default_sort(params))


def count_text(count, growing=False):
    """„142 titulů“ (česky skloňované); ``growing``: výpis se ještě doplňuje (ověřování)."""
    word = "titul" if count == 1 else "tituly" if 2 <= count <= 4 else "titulů"
    return "%s%d %s" % ("zatím " if growing else "", count, word)


def _explicit_sort(params):
    """Řazení, které si uživatel vybral a které se liší od výchozího pořadí výpisu (jinak ``""``)."""
    sort = str(params.get("sort") or "")
    return sort if sort in dict(SORTER) and sort != _default_sort(params) else ""


def _percent(item):
    """Hodnocení tak, jak ho ukazuje karta (procenta)."""
    return int(round((item.get("vote_average") or 0) * 10))


def sort_items(items, sort):
    """Seřadí tituly z TMDB: podle hodnocení (jak ho ukazuje karta, při shodě víc hlasů napřed),
    podle data uvedení (nejnovější napřed) nebo podle oblíbenosti. Bez data uvedení až na konec."""
    if sort == "rating":
        return sorted(items, key=lambda item: (_percent(item), item.get("vote_count") or 0), reverse=True)
    if sort == "new":
        return sorted(items, key=lambda item: item.get("release_date") or item.get("first_air_date") or "",
                      reverse=True)
    return sorted(items, key=lambda item: item.get("popularity") or 0, reverse=True)


def _collect_sorted(params, state, sort):
    """Seřazený výpis: tituly k mání z prvních ``SORT_PAGES`` stránek výpisu v jeho výchozím pořadí.

    Neověřené tituly se ověřují na pozadí po dávkách (``SORT_VERIFY``), výpis se mezitím obnovuje
    a doplňuje; stav je ve ``state["checking"]`` a ``state["unverified"]`` jako u ``_collect``."""
    kind = _kind(params)
    base = {key: value for key, value in params.items() if key not in ("sort", "page", "offset")}
    items, pages = _list_items(dict(base, page=1))
    requests = [dict(base, page=number) for number in range(2, min(int(pages or 1), SORT_PAGES) + 1)]
    # Výběr podle země, žánru nebo roku (ne žebříček kategorie): nejnovější tituly mají v TMDB zatím
    # malou oblíbenost a mezi prvními stránkami by chyběly – třeba letošní československé seriály,
    # které Přehraj.to už má. Proto se přidá i pár stránek nejnovějších (uvedených do dneška).
    newest = not base.get("category") and _default_sort(base) == "popular"
    requests += [dict(base, sort="new", page=number) for number in range(1, NEWEST_PAGES + 1)] if newest else []
    if requests:
        def load(request):
            # Stránka, která se nenačetla, se chvíli nezkouší: výpis se při ověřování obnovuje každé
            # dvě sekundy a ptal by se na všechny nepovedené stránky pořád dokola.
            key = json.dumps(request, sort_keys=True)
            if _PAGE_FAILED.get(key, 0) > time.time():
                state["partial"] = True
                return []
            try:
                return _list_items(request)[0] or []
            except TmdbError:
                _PAGE_FAILED[key] = time.time() + PAGE_RETRY
                state["partial"] = True
                return []   # chybějící stránka jen zmenší výběr (a výpis to řekne)
        with ThreadPoolExecutor(max_workers=4) as pool:
            for more in pool.map(load, requests):
                items = list(items) + list(more)
    if newest:
        # výchozí pořadí je podle oblíbenosti: nejnovější tituly se zařadí tam, kam podle ní patří
        items = sorted((item for item in items if isinstance(item, dict)),
                       key=lambda item: item.get("popularity") or 0, reverse=True)
    seen, unique = set(), []
    for item in items:
        if isinstance(item, dict) and item.get("id") and item["id"] not in seen:
            seen.add(item["id"])
            unique.append(item)
    with api._library() as lib:
        known = _known(lib, kind, [item["id"] for item in unique])
    checking = state.setdefault("checking", set())
    state.setdefault("unverified", 0)
    now = time.time()
    with _VERIFY_LOCK:
        failed = dict(_VERIFY["failed"])
    todo = [item for item in unique if not _fresh(known, "%s:%s" % (kind, item["id"]))]
    unknown = [item for item in todo if "%s:%s" % (kind, item["id"]) not in known]
    stale = [item for item in todo if "%s:%s" % (kind, item["id"]) in known]
    waiting = [item for item in unknown if failed.get((kind, item["id"]), 0) <= now]
    # i zastaralé údaje jen ty, které se zrovna nemají nechat být (jinak by prvních pár neúspěšných
    # blokovalo přeověření všech dalších)
    stale = [item for item in stale if failed.get((kind, item["id"]), 0) <= now]
    batch = waiting[:SORT_VERIFY] + stale[:SORT_VERIFY]
    if BACKGROUND:
        # co je ve výpisu hluboko (za prvními pár stránkami), se ověřuje pomaleji
        place = {item["id"]: index for index, item in enumerate(unique)}
        with _VERIFY_LOCK:
            _VERIFY.setdefault("far", set()).update(
                (kind, item["id"]) for item in batch if place.get(item["id"], 0) >= FAR_AFTER)
        pending = {"%s:%s" % key for key in _verify_later(kind, batch, state)}
        checking.update(key for key in pending if key not in known)
        checking.update("%s:%s" % (kind, item["id"]) for item in waiting[SORT_VERIFY:])   # přijdou na řadu
        state["rechecking"] = state.get("rechecking", 0) + len([key for key in pending if key in known])
    elif batch:
        known.update(_check_available(kind, batch, state) or {})
    state["unverified"] += len([item for item in unknown if "%s:%s" % (kind, item["id"]) not in checking
                                and "%s:%s" % (kind, item["id"]) not in known])
    _mark_known(state, known)
    found = [item for item in unique if _there(known, kind, item)
             and (not params.get("dub") or _dubbed(known, kind, item))]
    # bez vybraného řazení zůstává pořadí výpisu, jen v jazyce podle předvolby napřed
    return sort_items(found, sort) if sort else _preferred_first(found, kind, state)


def _list_items(params):
    """Tituly jedné stránky seznamu (stejný výběr jako ``discover``)."""
    kind = _kind(params)
    page = max(1, api._offset({"offset": params.get("page")}))
    client = _tmdb()
    category = params.get("category") or ""
    if params.get("sort") and params["sort"] == _default_sort(params):
        # výchozí pořadí vybrané v Seřadit: tentýž výpis jako bez řazení (ne jiný dotaz na TMDB)
        params = {key: value for key, value in params.items() if key != "sort"}
    filtered = any(params.get(key) for key in FILTER_KEYS)
    if category in ("popular", "top_rated") and not filtered:
        return client.browse(kind, category, page)
    if category == "recent" and not filtered and kind == "tv":
        return client.browse(kind, "on_the_air", page)   # novinky u seriálů: právě vysílané
    date = "primary_release_date" if kind == "movie" else "first_air_date"
    filters = {"with_genres": params.get("genre") or "", "with_origin_country": params.get("origin") or "",
               "with_cast": params.get("cast") or ""}
    start, end = search_results.period(str(params.get("year") or ""))
    if start and start == end:
        filters["primary_release_year" if kind == "movie" else "first_air_date_year"] = start
    elif start:
        filters[date + ".gte"], filters[date + ".lte"] = "%d-01-01" % start, "%d-12-31" % end
    rating = str(params.get("rating") or "")
    if rating.isdigit():
        # hodnocení od pár hlasujících nic neříká
        filters["vote_average.gte"], filters["vote_count.gte"] = int(rating) / 10.0, 50
    # Novinky filmů bez dalších filtrů: poslední tři měsíce podle oblíbenosti. Řazení podle data by
    # nabídlo stovky neznámých premiér z celého světa, ze kterých není k mání skoro nic.
    sort = params.get("sort") or (_default_sort(params) if filtered else "popular")
    today = time.strftime("%Y-%m-%d")
    if sort == "rating":
        filters["sort_by"] = "vote_average.desc"
        # česká a slovenská tvorba má v TMDB méně hlasujících: nižší práh, ať v seznamu nechybí
        filters["vote_count.gte"] = 30 if params.get("origin") == CZECHOSLOVAK else 200
    elif sort == "new":
        filters["sort_by"] = date + ".desc"
        filters.setdefault(date + ".lte", today)   # bez titulů ohlášených na příští roky
    if category == "recent" and kind == "movie" and not start:
        filters[date + ".gte"] = time.strftime("%Y-%m-%d", time.localtime(time.time() - 90 * 86400))
        filters.setdefault(date + ".lte", today)
    return client.discover(kind, page, **filters)


def discover_check(params):
    """Ověří, které filmy z jedné stránky seznamu jsou na Přehraj.to (jedno hledání na film)."""
    def work():
        items, _pages = _list_items(params)
        items = [item for item in items if isinstance(item, dict) and item.get("id")]
        with api._library() as lib:
            state = api._state(lib)
            known = _availability(lib, "movie", [item["id"] for item in items])
        todo = [item for item in items if "movie:%s" % item["id"] not in known][:CHECK_BATCH]
        found = 0
        for index, item in enumerate(todo, 1):
            title = item.get("title") or ""
            api._STATE["progress"] = "Ověřuji dostupnost: %d/%d – %s" % (index, len(todo), title)
            date = item.get("release_date") or ""
            try:
                versions = _find_versions([title, item.get("original_title") or ""],
                                          int(date[:4]) if date[:4].isdigit() else 0, None, state, pages=1,
                                          thorough=False, choice="movie:%s" % item["id"])
            except api.ApiError:
                continue  # hledání teď nejde; titul zůstane neověřený
            good = [version for version in versions if not version["short"]]
            count, summary = _available(good, _lower(state))
            _remember_availability("movie", item["id"], count, year=int(date[:4]) if date[:4].isdigit() else 0,
                                   extra=dict(_card_fields(item), **summary))
            found += bool(count)
        return {"message": "Ověřeno %d filmů, na Přehraj.to je %d z nich." % (len(todo), found)}

    return api._exclusive(work)


def discover_years(params):
    """Dlaždice: jednotlivé poslední roky a starší desetiletí."""
    kind = _kind(params)
    extra = {"origin": params["origin"]} if params.get("origin") else {}
    year = time.localtime().tm_year
    cards = []
    for value in range(year, year - 8, -1):
        cards.append(api._card(str(value), api._target("list", "discover", dict(extra, kind=kind, year=str(value)),
                                                       "%s – %d" % (_plural(kind), value)), icon="year"))
    for start in range((year - 8) // 10 * 10, 1920, -10):
        label = "%d–%d" % (start, start + 9)
        cards.append(api._card(label, api._target("list", "discover", dict(extra, kind=kind, year="%ds" % start),
                                                  "%s – %s" % (_plural(kind), label)), icon="year"))
    return {"items": cards, "next": None}


def discover_genres(params):
    kind = _kind(params)
    extra = {"origin": params["origin"]} if params.get("origin") else {}
    tint = "series" if kind == "tv" else "movies"
    # ilustrace žánru (tile_genre_<číslo>); žánr bez ilustrace dostane složku v barvě sekce
    cards = [api._card(genre["name"], api._target("list", "discover", dict(extra, kind=kind, genre=str(genre["id"])),
                                                  "%s – %s" % (_plural(kind), genre["name"])),
                       icon="%s:%s" % (GENRE_ART.get(genre["id"], "genre_%s" % genre["id"]), tint))
             for genre in _tmdb().genres(kind) if isinstance(genre, dict) and genre.get("id") and genre.get("name")]
    return {"items": cards, "next": None}


def _plural(kind):
    return "Seriály" if kind == "tv" else "Filmy"


def home_tiles(kind):
    """Dlaždice sekce Filmy / Seriály: pět způsobů, jak se k titulu dostat – nic se neopakuje.

    Dřív jich bylo devět: Populární, Nejlépe hodnocené a Novinky byly tytéž tituly v jiném pořadí
    (to teď volí Seřadit ve výpisu Všechny; právě populární jsou v řadě pod dlaždicemi), „Nově na
    Přehraj.to“ a „Novinky“ se pletly a Hledat je lupa nahoře na každé obrazovce."""
    name = _plural(kind)
    icon = "series" if kind == "tv" else "movies"
    return [
        api.app_index.catalogue_tile(kind),
        api._card("Nově přidané", api._target("list", "discover_fresh", {"kind": kind},
                                              "%s nově na Přehraj.to" % name), "Co přibylo v posledních týdnech",
                  icon="discover_new:" + icon),
        api._card("Žánry", api._target("list", "discover_genres", {"kind": kind}, "%s podle žánru" % name),
                  icon="discover_genre:" + icon),
        api._card("Roky", api._target("list", "discover_years", {"kind": kind}, "%s podle roku" % name),
                  icon="discover_year:" + icon),
        # česká a slovenská tvorba: rovnou výpis (řazení má dlaždice Seřadit), bez další nabídky
        api._card("České a slovenské", api._target("list", "discover", {"kind": kind, "origin": CZECHOSLOVAK},
                                                   "Československé %s" % name.lower()), "Česko a Slovensko",
                  icon="discover_czechoslovak:" + icon),
    ]


# ---------------------------------------------------------------------------
# Titul: verze na Přehraj.to, u seriálu řady a díly
# ---------------------------------------------------------------------------

def _duration_text(seconds):
    minutes = int(round((seconds or 0) / 60.0))
    if minutes <= 0:
        return ""
    return "%d h %02d min" % divmod(minutes, 60) if minutes >= 60 else "%d min" % minutes


_SEARCH = {"key": None, "client": None, "until": 0}   # společný klient pro hledání
_SEARCH_LOCK = threading.Lock()
ANONYMOUS_FOR = 300              # tolik sekund se po nepovedeném přihlášení hledá bez něj (pak nový pokus)


def _search_client(timeout=8):
    """Klient pro veřejné hledání na Přehraj.to – jeden pro celou aplikaci.

    Dřív si ho každá stránka titulu i každá dávka ověřování na pozadí vytvářela znovu a pokaždé si
    dotazem na profil ověřovala přihlášení: dotaz navíc před každým hledáním, a když zrovna neprošel,
    selhalo s ním celé hledání. Teď se přihlášení ověří jednou a klient se sdílí.

    Hledat jde i bez přihlášení: když přihlášení selže (špatné heslo, výpadek), hledá se nějakou dobu
    bez něj – jinak by každý dotaz zkoušel přihlášení znovu a hledání by vypadalo jako výpadek."""
    settings = api._settings()
    key = (settings.get("username") or "", settings.get("password") or "", api._STATE.get("dir"),
           id(provider.make_client))
    with _SEARCH_LOCK:
        client = _SEARCH["client"] if _SEARCH["key"] == key and _SEARCH["until"] > time.time() else None
        if client is None:
            client, keep = api._client(allow_anonymous=True), 24 * 3600
            if client.has_credentials:
                try:
                    client.login()
                except provider.ProviderError:
                    client, keep = provider.make_client("", ""), ANONYMOUS_FOR
            _SEARCH.update(key=key, client=client, until=time.time() + keep)
    client.request_timeout = timeout
    client.request_retries = 0
    return client


def _good_enough(found, prefs, names):
    """Je mezi nalezenými soubory aspoň jeden, jaký si uživatel přeje – v předvoleném jazyce a kvalitě,
    žádná kino kopie ani ukázka? Kvalita, kterou hledání neuvádí, se bere jako vyhovující."""
    order = provider.QUALITY_ORDER
    limit = {"best": "FHD", "1080": "FHD", "720": "HD"}.get(prefs["quality"])
    for result, parsed in found:
        raw = result["title"]
        if api.CAM_RE.search(raw) or search_results.is_preview(raw, names):
            continue
        if prefs["language"] != "any" and api._language_rank(parsed.get("lang"), prefs["language"]) != 0:
            continue
        token = provider.quality_token(result.get("quality") or parsed.get("quality") or "")
        if limit and token in order and order.index(token) > order.index(limit):
            continue
        return True
    return False


SEARCH_FAILED = ("Hledání na Přehraj.to se teď nezdařilo%s. Neznamená to, že tam titul není – zkuste to "
                 "za chvíli znovu.")


def _failure_reason(text):
    """Proč hledání selhalo, srozumitelně (technický detail je v Diagnostice)."""
    lowered = (text or "").lower()
    if "429" in lowered or "omezuje" in lowered:
        return ": Přehraj.to dočasně omezuje počet dotazů"
    if "timed out" in lowered or "timeout" in lowered or "nedostupné" in lowered or "nelze načíst" in lowered:
        return ": Přehraj.to neodpovídá nebo je pomalé připojení"
    if "http 5" in lowered:
        return ": Přehraj.to má výpadek"
    return ""


_PACE = {"interval": PACE_FASTEST, "next": 0.0, "gentle": GENTLE_PACE}
_PACE_LOCK = threading.Lock()
# Přehraj.to odmítá dotazy: do kdy se na pozadí nehledá, jak dlouhá byla poslední přestávka, kdy
# odmítlo naposledy a kolikrát celkem (podle toho zpomaluje plnění seznamu, viz ``app_index``).
_LIMITED = {"until": 0.0, "wait": 0, "last": 0.0, "hits": 0}


def _pace(gentle=False):
    """Rozestup dotazů ověřování na pozadí: několik vláken dohromady nepošle víc, než kolik Přehraj.to
    snese. Čeká, až na dotaz přijde řada. ``gentle``: delší rozestup pro plnění seznamu na pozadí."""
    with _PACE_LOCK:
        now = time.time()
        start = max(now, _PACE["next"])
        _PACE["next"] = start + (max(_PACE["interval"], _PACE["gentle"]) if gentle else _PACE["interval"])
    if start > now:
        time.sleep(start - now)


def _pace_result(failed):
    """Přizpůsobí tempo: po odmítnutém nebo nepovedeném dotazu se zpomalí, po povedeném pozvolna zrychlí."""
    with _PACE_LOCK:
        _PACE["interval"] = min(PACE_SLOWEST, max(_PACE["interval"], PACE_FASTEST) * 2) if failed \
            else max(PACE_FASTEST, _PACE["interval"] * 0.95)


def _is_limit(error):
    """Odmítlo Přehraj.to dotaz proto, že jich přišlo moc (HTTP 429)?"""
    text = str(error).lower()
    return "429" in text or "omezuje" in text


def _rate_limited():
    """Přehraj.to právě odmítlo dotaz: ověřování na pozadí si dá přestávku (při opakování delší)."""
    with _PACE_LOCK:
        now = time.time()
        if now < _LIMITED["until"]:
            return                         # přestávka už běží (odmítnutí dotazu, na který čekal člověk)
        again = _LIMITED["wait"] and now - _LIMITED["until"] < LIMIT_FORGET   # od konce minulé přestávky
        _LIMITED["wait"] = min(LIMIT_WAIT_MAX, _LIMITED["wait"] * 2) if again else LIMIT_WAIT
        _LIMITED.update(until=now + _LIMITED["wait"], last=now, hits=_LIMITED["hits"] + 1)
        _PACE["gentle"] = min(GENTLE_SLOWEST, _PACE["gentle"] * 1.5)


def limited():
    """Kolik sekund ještě trvá přestávka po odmítnutí dotazů; 0 = žádná."""
    return max(0.0, _LIMITED["until"] - time.time())


def _distrust():
    """Kolik sekund se ještě nevěří výsledku „nenašlo se“ u titulu, který na Přehraj.to byl: po dobu
    přestávky a ``LIMIT_DISTRUST`` po jejím konci."""
    return max(0.0, _LIMITED["until"] + LIMIT_DISTRUST - time.time()) if _LIMITED["until"] else 0.0


class _Yield(Exception):
    """Plnění seznamu na pozadí ustupuje: někdo čeká na výpis nebo na hledání."""


def _someone_waits():
    return bool(_VERIFY["queue"]) or bool(_VERIFY["active"]) or _VERIFY.get("hold", 0) > time.time()


def gentle_pace(value=None, recover=False):
    """Rozestup dotazů při plnění seznamu na pozadí. ``value`` ho nastaví (uložený z minula),
    ``recover`` ho po povedené dávce o kousek zkrátí – pod ``GENTLE_PACE`` nikdy."""
    with _PACE_LOCK:
        if value is not None:
            _PACE["gentle"] = min(GENTLE_SLOWEST, max(GENTLE_PACE, float(value)))
        elif recover:
            _PACE["gentle"] = max(GENTLE_PACE, _PACE["gentle"] * 0.98)
        return _PACE["gentle"]


def _search_page(client, query, page, cursor, retries, paced=False, gentle=False):
    """Stránka hledání. Dočasnou chybu (omezení dotazů, vypršení času) zkusí po chvíli ještě jednou,
    když na výsledek čeká člověk – jinak by stránka titulu hlásila neúspěch kvůli jedinému zaváhání.
    ``retries`` je počitadlo ``[kolik opakování zbývá]`` společné pro celé hledání titulu, aby se
    při výpadku nečekalo u každého dotazu zvlášť. ``paced``: dotaz ověřování na pozadí, drží rozestup
    (``gentle``: delší) a po dobu, kdy Přehraj.to dotazy odmítá, se vůbec neposílá."""
    if paced:
        if limited():
            raise provider.TemporaryError("Přehraj.to dočasně omezuje dotazy (HTTP 429) – ověřování čeká")
        if gentle and _someone_waits():
            raise _Yield()                 # plnění seznamu drží zámek ověřování: ať ho hned pustí
        _pace(gentle)
        if gentle and _someone_waits():
            raise _Yield()
    try:
        found = provider.search_catalog(client, query, page, cursor)
        if paced:
            _pace_result(False)
        return found
    except provider.TemporaryError as error:
        if _is_limit(error):
            _rate_limited()
        if paced:
            _pace_result(True)
        if retries[0] <= 0:
            raise
        retries[0] -= 1
        time.sleep(SEARCH_RETRY_WAIT)
        return provider.search_catalog(client, query, page, cursor)


def _find_versions(names, year, position, state, runtime=0, pages=2, choice="", client=None,
                   queries_max=QUERIES_MAX,
                   strict=False, thorough=True, series=False, gentle=False):
    """Verze titulu (nebo dílu) na Přehraj.to, vyčištěné a seřazené podle předvoleb.

    Vrací ``[{"video", "result", "short", "cam", "bad", "chosen"}]``. Hledá se více variantami názvu;
    soubor výrazně kratší než film (``runtime`` v minutách) je ukázka nebo část a řadí se až na konec,
    stejně jako kino kopie a verze, které se dřív nepodařilo přehrát. Stejné soubory se slučují.

    ``thorough``: nespokojit se s prvním názvem, pod kterým se něco našlo – když mezi nálezy není
    verze podle předvoleb (jazyk, kvalita, žádná kino kopie), zkusí se i další názvy (původní název
    často najde lepší soubor než český). Ověřování dostupnosti to nepotřebuje: tam stačí, že titul je.

    ``series``: hledá se seriál jako celek – vyhoví kterýkoli jeho díl. Tak se ověřuje, jestli seriál
    na Přehraj.to je: dotaz na jeden díl („S01E01“) by minul soubory pojmenované „1x01“ nebo „1. díl“.
    """
    if client is None:
        client = _search_client()
    wanted = search_results.aliases(*names)
    kind = "episode" if position or series else "movie"
    queries = []
    for name in names:
        if not name:
            continue
        for query in (search_results.format_query(name, 0 if position or series else year, position),
                      search_results.format_query(name, 0, position)):
            if query not in queries:
                queries.append(query)
    if position:
        # díl bývá pojmenovaný i „1x05“: zkusí se, když „S01E05“ nic nenajde
        queries += ["%s %dx%02d" % (name, position[0], position[1]) for name in names if name]
    queries = queries[:queries_max]
    prefs, bad = state.get("prefs") or api._prefs(), state.get("bad", ())
    wrong = wrong_versions(choice)       # verze, u kterých uživatel řekl „tohle není ten film“: nenabízejí se
    found, failed, reason = {}, 0, ""
    retries = [0 if strict else 1]
    if not strict:
        # Hledání, na které člověk čeká (stránka titulu, přehrání), má přednost před ověřováním na pozadí.
        _VERIFY["hold"] = time.time() + SEARCH_HOLD
    for query in queries:
        cursor = ""
        for page in range(1, pages + 1):
            try:
                results, cursor = _search_page(client, query, page, cursor, retries, paced=strict, gentle=gentle)
            except provider.ProviderError as error:
                failed += page == 1
                reason = str(error)
                break
            for result in results:
                parsed = nameparser.parse(result["title"])
                if search_results.filename_matches(parsed, wanted, 0 if position else year, position, kind):
                    found.setdefault(result["id"], (result, parsed))
            if not cursor:
                break
        if strict and failed and limited():
            break                          # Přehraj.to odmítá: další názvy by dopadly stejně
        # Ověřování dostupnosti stačí, že titul je – ale jen ve kvalitě, kterou si uživatel přeje vidět.
        usable = [item for item in found.values() if api._meets_minimum(
            dict(item[1], quality=api._known_quality(item[0].get("quality"), item[1].get("quality")),
                 size=item[0].get("size", ""), duration=item[0].get("duration") or 0), prefs)]
        if usable and (not thorough or _good_enough(usable, prefs, names)):
            break
    with api._library() as lib:
        chosen = lib.get_kv(api.CHOICE_PREFIX + choice) if choice else ""
        # co se o souborech ví doopravdy (stránka videa, přehrávání) – má přednost před štítkem z výpisu
        reals = {vid: api._real(lib, vid) for vid in found}
        # Verze stažené na disku patří k titulu, i když už je hledání nevrací (nebo zrovna nejde).
        for vid in state.get("downloads", {}):
            if vid in found or not api._saved(state, vid):
                continue
            video = lib.find_video(vid)
            if video and search_results.filename_matches(nameparser.parse(video["raw_title"]), wanted,
                                                         0 if position else year, position, kind):
                found[vid] = ({"id": vid, "title": video["raw_title"], "thumb": video.get("thumb") or "",
                               "size": video.get("size") or "", "duration": video.get("duration") or 0,
                               "quality": video.get("quality") or ""}, nameparser.parse(video["raw_title"]))
    # Nic se nenašlo a aspoň jeden dotaz se nepovedl: to je „nevím“, ne „není tam“ – jinak by stránka
    # titulu po výpadku napsala, že film na Přehraj.to není, a zapamatovala si to.
    if not found and queries and failed:
        if not strict:
            api._remember_error("hledání na Přehraj.to", reason)   # důvod je vidět v Diagnostice
        raise api.ApiError(SEARCH_FAILED % _failure_reason(reason))
    versions, seen, candidates = [], set(), []
    for result, parsed in found.values():
        video = dict(parsed, id=result["id"], raw_title=result["title"], thumb=result.get("thumb", ""),
                     size=result.get("size", ""), duration=result.get("duration") or 0)
        video["quality"] = api._known_quality(result.get("quality"), video.get("quality"))
        if reals.get(result["id"]):
            video["real"] = reals[result["id"]]
        same = (video["duration"], video["size"], video["quality"], video.get("lang"))
        candidates.append((video, result, same))
    # Verze označená „jiný obsah“ se nenabízí vůbec – ani tentýž soubor nahraný znovu pod jiným číslem.
    seen.update(same for video, _result, same in candidates
                if video["id"] in wrong and video["duration"] and video["size"])
    for video, result, same in candidates:
        if video["id"] in wrong:
            continue
        if video["duration"] and video["size"] and same in seen:
            continue  # tentýž soubor nahraný vícekrát
        seen.add(same)
        is_chosen = bool(chosen) and video["id"] == chosen
        versions.append({"video": video, "result": result,
                         # ukázka nebo část: výrazně kratší než film, nebo se tak soubor sám jmenuje (trailer…)
                         "short": bool(not position and runtime and video["duration"]
                                       and video["duration"] < runtime * 60 * 0.6)
                         or search_results.is_preview(video["raw_title"], names),
                         # díl seriálu s úplně jinou délkou, než má mít (ukázka, sestřih, celá řada v jednom
                         # souboru), a film bez roku v názvu, který je výrazně delší než hledaný film (nejspíš
                         # jiný film téhož jména): pustí se, jen když jiný není; co si uživatel vybral sám, platí
                         "odd": not is_chosen and (_odd_length(video, runtime) if position
                                                   else not _film_fits(video, runtime)),
                         "cam": bool(api.CAM_RE.search(video["raw_title"])), "bad": video["id"] in bad,
                         "chosen": bool(chosen) and video["id"] == chosen, "saved": api._saved(state, video["id"])})
    return _arrange(versions, state)


ODD_SHORTER = 0.6    # díl kratší než tenhle díl délky podle TMDB (nebo delší než ``ODD_LONGER``) nejspíš není ten díl
ODD_LONGER = 3.0
ODD_MINUTES = 5      # kratší údaj o délce dílu se nebere vážně (TMDB ho u některých dílů nemá dobře)


def _odd_length(video, runtime):
    """Má soubor úplně jinou délku, než má díl mít (``runtime`` v minutách podle TMDB)? Soubor se dvěma
    díly („S01E01-E02“) smí být dvakrát delší. Bez údaje o délce se nic netvrdí."""
    duration = video.get("duration") or 0
    if not duration or not runtime or runtime < ODD_MINUTES:
        return False
    parts = max(1, int(video.get("episode_end") or 0) - int(video.get("episode") or 0) + 1)
    expected = runtime * 60.0
    return duration < expected * ODD_SHORTER or duration > expected * parts * ODD_LONGER


FILM_LONGER = 1.6    # film bez roku v názvu delší než tenhle násobek délky podle TMDB nejspíš není ten film


def _film_fits(video, runtime):
    """Může být soubor hledaným filmem? Rozhoduje se jen u souboru bez roku v názvu – ten se jinak
    přiřadí ke každému filmu stejného jména („Otec“, „Matka“…): délka musí zhruba odpovídat délce filmu
    podle TMDB (``runtime`` v minutách). Soubor s rokem v názvu a soubor bez údaje o délce se nezkoumá."""
    duration = video.get("duration") or 0
    if video.get("year") or not duration or not runtime or runtime < ODD_MINUTES:
        return True
    return runtime * 60 * ODD_SHORTER <= duration <= runtime * 60 * FILM_LONGER


def _film_minutes(tmdb_id):
    """Délka filmu podle TMDB v minutách (0, když ji TMDB nezná nebo teď neodpovídá)."""
    try:
        return int((_tmdb().details(int(tmdb_id)) or {}).get("runtime") or 0) if tmdb_id else 0
    except (TmdbError, api.ApiError, ValueError):
        return 0


def _episode_minutes(tmdb_id, season, episode, episodes=None):
    """Délka dílu podle TMDB v minutách (0, když ji TMDB nezná nebo teď neodpovídá)."""
    if episodes is None:
        try:
            episodes = _tmdb().season_episodes(int(tmdb_id), int(season)) if tmdb_id else {}
        except (TmdbError, api.ApiError, ValueError):
            episodes = {}
    return int(((episodes or {}).get(str(episode)) or {}).get("duration") or 0) // 60


def _arrange(versions, state):
    """Verze, které se nabídnou, v pořadí podle předvoleb; ``state["below_minimum"]`` = kolik jich
    vypadlo, protože jsou v nižší kvalitě, než si uživatel přeje vidět (stažená na disku zůstává)."""
    prefs, bad = state.get("prefs") or api._prefs(), state.get("bad", ())
    shown = [version for version in versions if version["saved"] or api._meets_minimum(version["video"], prefs)]
    state["below_minimum"] = len(versions) - len(shown)
    # stažená verze má přednost (hraje z disku, bez čekání a bez internetu), pak naposledy zvolená
    order = lambda version: (version["short"], bool(version.get("odd")), not version["saved"], not version["chosen"]) + \
        api._version_rank(version["video"], prefs, bad)   # noqa: E731
    shown.sort(key=order)
    # co vypadlo kvůli nejnižší kvalitě (od nejlepší): díl seriálu se v nouzi pustí i tak (``_episode_versions``)
    state["lower"] = sorted((dict(version, low=True) for version in versions
                             if not any(version is kept for kept in shown)), key=order)
    return shown


LOWER_NOTICE = "Tento díl je na Přehraj.to jen v nižší kvalitě, než máte nastavenou – pouštím nejlepší, která je."
LOWER_FILM_NOTICE = "Tento film je na Přehraj.to jen v nižší kvalitě, než máte nastavenou – pouštím nejlepší, která je."


def _episode_versions(names, position, state, choice="", pages=2, runtime=0):
    """Verze dílu seriálu, které se dají pustit (bez ukázek): podle předvoleb, a když nejnižší kvalitě
    nevyhoví žádná, tak ty v nižší kvalitě (mají ``low``). Starší seriály bývají jen v horší kvalitě –
    dřív u nich aplikace hlásila, že díl na Přehraj.to není, a nedal se pustit ani stáhnout.

    ``runtime``: délka dílu podle TMDB (minuty). Soubor s úplně jinou délkou (``odd``: ukázka, sestřih,
    celá řada v jednom) se vezme, až když žádný jiný není – údaj TMDB se totiž taky může mýlit."""
    found = [version for version in _find_versions(names, 0, position, state, runtime=runtime, pages=pages,
                                                   choice=choice) if not version["short"]]
    return _playable(found, state)


def _playable(found, state):
    """Z nalezených verzí (bez ukázek) ty, které se mají pustit: podle předvoleb; když nejnižší kvalitě
    nevyhoví žádná, ty v nižší kvalitě (``low``); soubory s jinou délkou (``odd``) až když jiné nejsou."""
    lower = _lower(state)
    for group in (found, lower):
        fitting = [version for version in group if not version.get("odd")]
        if fitting:
            return fitting
    return found or lower


def _movie_versions(names, year, state, choice="", runtime=0, pages=2):
    """Verze filmu, které se dají pustit (viz ``_playable``). Film, který je na Přehraj.to jen v nižší
    kvalitě, než je nastavená nejnižší, se pustí i tak – dřív ho aplikace nenabídla vůbec."""
    found = [version for version in _find_versions(names, year, None, state, runtime=runtime, pages=pages,
                                                   choice=choice) if not version["short"]]
    return _playable(found, state)


VERIFY_VERSIONS = 3   # u tolika verzí nejvýš se stránka titulu podívá, co Přehraj.to opravdu nabízí


def _verify_best(versions, state):
    """Ověří verzi, kterou pustí tlačítko Přehrát: štítek „HD“ ve výpisu Přehraj.to neříká, jestli jde
    o 720p nebo 1080p, to je vidět až na stránce videa. Když se ukáže, že verze je v nižší kvalitě,
    než si uživatel přeje, vypadne a ověří se další. Stojí to jeden dotaz na verzi a výsledek se
    pamatuje; když dotaz selže, zůstane u verze údaj z výpisu."""
    client = None
    for _attempt in range(VERIFY_VERSIONS):
        best = next((version for version in versions if not version["short"]), None)
        if not best or best["saved"] or best["video"].get("real", {}).get("checked"):
            break
        try:
            client = client or _search_client()
            best["video"]["real"] = api.real_fetch(client, best["video"]["id"])
        except (api.ApiError, provider.ProviderError):
            break
        hidden = state.get("below_minimum") or 0
        versions = _arrange(versions, state)
        state["below_minimum"] += hidden
    return versions


def _version_quality(version, state, full=False):
    """Kvalita verze: ta, ve které se opravdu přehraje, když už je známá (stránka videa, přehrávání);
    jinak údaj z výpisu Přehraj.to nebo z názvu souboru. Na kartu jen rozlišení („4K“), na tlačítko
    Přehrát i to, že jde o původní soubor („originál 4K“)."""
    quality = api._shown_quality(version["video"], state.get("prefs") or api._prefs(), version.get("saved"))
    if full:
        return quality
    return quality.replace("originál", "").replace("z disku", "").strip() or quality


def _version_label(version, state, full=False):
    return " · ".join(part for part in (version["video"].get("lang") or "Jazyk neuveden",
                                        _version_quality(version, state, full)) if part)


def _file_line(version):
    """Soubor, který pustí tlačítko Přehrát: název, jak je na Přehraj.to, velikost a délka."""
    video = version["video"]
    return "%s: %s" % ("Soubor na disku" if version.get("saved") else "Soubor", " · ".join(
        part for part in (video["raw_title"], video.get("size"), _duration_text(video.get("duration"))) if part))


def _download_action(version, state, params):
    """Tlačítko na stažení souboru, který pustí tlačítko Přehrát (stažený soubor už tlačítko nepotřebuje)."""
    entry = state.get("downloads", {}).get(version["video"]["id"])
    if not entry or entry.get("state") == "failed":
        return {"title": "Zkusit stáhnout znovu" if entry else "Stáhnout na disk",
                "subtitle": version["video"].get("size") or "", "target": api._target("download", "download_add", params)}
    if entry.get("state") == "done":
        return None
    return {"title": "Stahuje se" if entry.get("state") == "downloading" else "Čeká na stažení", "subtitle": "",
            "target": api._target("list", "downloads", {}, "Stahování")}


def _version_card(version, state, choice=""):
    video, result = version["video"], version["result"]
    quality = _version_quality(version, state)
    title = _version_label(version, state)
    notes = [note for flag, note in (("low", "nižší kvalita, než máte nastavenou"), ("chosen", "naposledy zvolená"),
                                     ("short", "ukázka nebo část"), ("odd", "jiná délka, než má mít"),
                                     ("cam", "kino kopie"),
                                     ("bad", "nešlo přehrát")) if version.get(flag)]
    subtitle = " · ".join(part for part in notes + [video.get("size"), _duration_text(video.get("duration")),
                                                    video["raw_title"]] if part)
    params = {"vid": video["id"], "web_result": result}
    if choice:
        params["choice"] = choice
    point = state["resume"].get(video["id"])
    language = "TIT" if "titulky" in (video.get("lang") or "") and "dabing" not in (video.get("lang") or "") \
        else (video.get("lang") or "").split(" ")[0]
    return api._card(title, api._target("play", "play", params), api._mark(state, video["id"], subtitle),
                     video.get("thumb"), api._percent(point), wide=True, watched=video["id"] in state["watched"],
                     menu=api._video_menu(state, params, point), icon="movies",
                     badges=["Na disku" if version.get("saved") else "", language, quality])


def _extras(kind, tmdb_id):
    """Doplňky k titulu z TMDB (``Tmdb.extras``: další názvy, upoutávka, slogan); bez TMDB nebo při
    výpadku prázdné – nic z toho není pro stránku titulu nezbytné."""
    if not tmdb_id:
        return {}
    try:
        return api._tmdb().extras(kind, tmdb_id)
    except (TmdbError, api.ApiError, ValueError):
        return {}


def _local_names(kind, tmdb_id, known=()):
    """Další názvy titulu z TMDB – slovenský a jiné české (viz ``Tmdb.local_titles``) –, které mezi
    ``known`` ještě nejsou. Bez TMDB nebo při výpadku nic: hledá se pod názvy, které jsou."""
    if not tmdb_id:
        return []
    have = search_results.aliases(*known)
    names = _extras(kind, tmdb_id).get("names") or []
    extra = []
    for name in names:
        if search_results.normalize(name) not in have:
            have.add(search_results.normalize(name))
            extra.append(name)
    return extra[:LOCAL_NAMES]


def _names(params, kind=None):
    """Názvy, pod kterými se titul hledá: český a původní; s ``kind`` i slovenský a další z TMDB."""
    names = [name for name in (params.get("title") or "", params.get("orig") or "") if name]
    if kind and params.get("id"):
        names += _local_names(kind, params["id"], names)
    return names


def _detail(params, kind):
    """Údaje o titulu pro jeho stránku; bez TMDB zůstane to, co nese karta."""
    info = {"title": params.get("title") or "", "year": int(params.get("year") or 0), "rating": 0, "genres": [],
            "plot": "", "poster": params.get("poster") or "", "fanart": "", "runtime": 0, "collection_id": 0,
            "orig_title": params.get("orig") or "", "directors": [], "cast": [], "countries": []}
    if params.get("id"):
        try:
            found = _tmdb().details(int(params["id"]), want_series=kind == "tv")
            info.update({key: found[key] for key in info if found.get(key)})
        except (TmdbError, api.ApiError, ValueError):
            pass  # stránka se zobrazí i bez podrobností
    meta = " · ".join(part for part in (
        str(info["year"]) if info["year"] else "", "%d %%" % info["rating"] if info["rating"] else "",
        _duration_text(info["runtime"] * 60) if kind == "movie" else KIND_NAMES["tv"],
        ", ".join(info["genres"][:3])) if part)
    return info, {"title": info["title"], "meta": meta, "plot": info["plot"], "poster": info["poster"],
                  "backdrop": info["fanart"] or info["poster"]}


YOUTUBE_APPS = ("com.google.android.youtube.tv", "com.google.android.youtube")   # pro televize, pro telefony


def _about(info, detail, extras, kind):
    """Text pro „Více o filmu“: celý popis (na stránce se vejde jen začátek) a údaje, na které tam
    není místo – původní název, režie, obsazení, země."""
    lines = []
    if extras.get("tagline"):
        lines.append("„%s“" % extras["tagline"])
    if detail.get("meta"):
        lines.append(detail["meta"])
    if info.get("plot"):
        lines.append(info["plot"])
    facts = []
    if info.get("orig_title") and search_results.normalize(info["orig_title"]) != search_results.normalize(info["title"]):
        facts.append("Původní název: %s" % info["orig_title"])
    if info.get("directors"):
        facts.append("%s: %s" % ("Tvůrci" if kind == "tv" else "Režie", ", ".join(info["directors"][:4])))
    if info.get("cast"):
        facts.append("Hrají: %s" % ", ".join(info["cast"][:10]))
    if info.get("countries"):
        facts.append("Země: %s" % ", ".join(info["countries"][:4]))
    if info.get("genres"):
        facts.append("Žánr: %s" % ", ".join(info["genres"]))
    if facts:
        lines.append("\n".join(facts))
    return "\n\n".join(lines)


def _extra_actions(params, kind, info, detail):
    """Tlačítka stránky titulu, která nepřehrávají: upoutávka (je-li) a celý popis."""
    extras = _extras(kind, params.get("id"))
    actions = []
    if extras.get("trailer"):
        key = extras["trailer"]
        # Upoutávku přehraje aplikace YouTube v televizi (jinak cokoli, co odkaz umí otevřít). Běžný
        # odkaz youtube.com: zkrácený tvar „vnd.youtube:…“ aplikace YouTube pro televize nesnese.
        actions.append({"title": "Upoutávka", "subtitle": "", "target": {
            "type": "open", "call": "", "title": "", "params": {
                # ``youtube``: aplikace upoutávku přehraje sama ve vloženém přehrávači YouTube a po konci
                # se vrátí na stránku titulu; adresa a aplikace YouTube jsou záloha, kdyby to nešlo
                "youtube": key,
                # náhradní upoutávky: když YouTube první nedovolí přehrát v aplikaci, zkusí se další
                "youtube_more": [other for other in extras.get("trailers") or [] if other != key],
                "url": "https://www.youtube.com/watch?v=" + key, "packages": list(YOUTUBE_APPS),
                "missing": "Upoutávku se nepodařilo otevřít: v televizi chybí aplikace YouTube."}}})
    about = _about(info, detail, extras, kind)
    if about and (info.get("plot") or info.get("directors") or info.get("cast")):   # jen když je co číst
        actions.append({"title": "Více o seriálu" if kind == "tv" else "Více o filmu", "subtitle": "", "target": {
            "type": "info", "call": "", "title": info["title"], "params": {"text": about}}})
    return actions


def _related_rows(kind, params, info, state):
    """Další řady stránky titulu: celá filmová série, podobné tituly a herci. Co TMDB nedodá, chybí."""
    rows = []
    if not params.get("id"):
        return rows
    try:
        client = _tmdb()
    except api.ApiError:
        return rows
    tmdb_id = int(params["id"])
    if kind == "movie" and info.get("collection_id"):
        try:
            parts = client.collection_movies(info["collection_id"])
        except TmdbError:
            parts = []
        if len(parts) > 1:
            cards = []
            for part in parts:
                card = _item_card(part, "movie", state)
                if part["id"] == tmdb_id:
                    card["subtitle"] = " · ".join(text for text in ("Právě otevřený", card["subtitle"]) if text)
                cards.append(card)
            rows.append({"title": "Celá série", "items": cards})
    # režisér a herci před podobnými tituly: klepnutí vede na další filmy režiséra nebo herce
    try:
        people = client.cast(tmdb_id, want_series=kind == "tv")
        directors = client.directors(tmdb_id, want_series=kind == "tv")
    except TmdbError:
        people, directors = [], []
    crew = [api._card(person["name"], api._target(
        "list", "discover_person", {"id": person["id"], "name": person["name"], "dept": "Directing"}, person["name"]),
        person["role"], person["photo"], wide=not person["photo"], icon="movies") for person in directors]
    cast = [api._card(person["name"], api._target(
        "list", "discover_person", {"id": person["id"], "name": person["name"], "dept": "Acting"}, person["name"]),
        person["character"], person["photo"], wide=not person["photo"], icon="movies") for person in people]
    if crew or cast:
        rows.append({"title": "Režie a herci" if crew and cast else "Režie" if crew else "Hrají", "items": crew + cast})
    try:
        similar = client.recommendations(kind, tmdb_id)
    except TmdbError:
        similar = []
    if similar:
        rows.append({"title": "Podobné tituly", "items": [_item_card(item, kind, state) for item in similar[:20]]})
    return rows


def title_csfd(params):
    """Hodnocení ČSFD k titulu (načítá se až po zobrazení stránky): ``{"text": "ČSFD 86 %"}`` nebo prázdné.

    ČSFD dotazy často odmítá; výsledek i neúspěch se proto pamatuje, ať se stránka nezdržuje znovu.
    """
    title, year = params.get("title") or "", int(params.get("year") or 0)
    if not title:
        return {"text": ""}
    key = "csfd:%s:%s:%s" % (_kind(params), search_results.normalize(title), year)
    with api._library() as lib:
        cached = lib.cache_get(key)
    if isinstance(cached, dict):
        return {"text": cached.get("text") or ""}
    text, ttl = "", 24 * 3600
    try:
        found = None
        for name in [title, params.get("orig") or ""]:
            if name and not found:
                found = csfd.find(name, year, want_series=_kind(params) == "tv")
        if found and found.get("rating"):
            text, ttl = "ČSFD %d %%" % found["rating"], 7 * 24 * 3600
    except csfd.CsfdError:
        ttl = 3600   # odmítnuto nebo nedostupné: zkusit až za chvíli
    with api._library() as lib:
        lib.cache_put(key, {"text": text}, ttl)
    return {"text": text}


NOT_FOUND = "Na Přehraj.to jsem tento film nenašel. Zkuste hledat ručně pod jiným názvem."
LOW_QUALITY = "Na Přehraj.to je tento film jen v nižší kvalitě než %s. Tlačítko Přehrát pustí nejlepší verzi, která je."
OWN_PREFS = "Jazyk a kvalita u tohoto %s"   # položka pod „Další“ na stránce titulu


def _title_television(kind, params):
    """Pořad v iVysílání k titulu: zapamatovaný údaj, jinak dotaz (viz ``_ivys_match``)."""
    if params.get("id"):
        with api._library() as lib:
            entry = _known(lib, kind, [params["id"]]).get("%s:%s" % (kind, params["id"]))
        if entry and entry["iv"] is not None:
            return entry["iv"]
    return _ivys_match(kind, _names(params), int(params.get("year") or 0))


def discover_title(params):
    """Stránka titulu: údaje, tlačítka a řady karet.

    ``{"detail": {title, meta, plot, poster, backdrop, file?}, "actions": [{title, subtitle, target}],
    "rows": [{title, items}]}``. U filmu jsou v řadách verze z Přehraj.to a první tlačítko přehraje tu
    nejlepší podle předvoleb; u seriálu jsou v řadě jeho série. Je-li titul i v iVysílání, přibude
    tlačítko, které ho tam přehraje (film) nebo otevře jeho díly.
    """
    kind = _kind(params)
    with ThreadPoolExecutor(max_workers=1) as pool:
        television = pool.submit(_title_television, kind, params)   # souběžně s hledáním na Přehraj.to
        page, playable = _title_page(params, kind)
        show = television.result()
    if not playable:
        # Není co přehrát z Přehraj.to: místa je dost a ruční hledání i předvolby jsou právě to, co je
        # teď potřeba – nabídka „Další“ se rozbalí do samostatných tlačítek.
        page["actions"] = [button for action in page["actions"] for button in (
            [dict(item, subtitle="") for item in action["menu"]] if action.get("menu") else [action])]
    entry = None
    if params.get("id"):
        with api._library() as lib:
            entry = _known(lib, kind, [params["id"]]).get("%s:%s" % (kind, params["id"]))
    if show:
        if kind == "movie":
            action = {"title": "Přehrát v iVysílání", "subtitle": "Česká televize",
                      "target": api._target("play", "ivys_play", {"show": show})}
        else:
            action = {"title": "Díly v iVysílání", "subtitle": "Česká televize",
                      "target": api._target("list", "ivys_show", {"id": show}, params.get("title") or "")}
        # za Přehrát (a Stáhnout) z Přehraj.to; první, když tam titul není (nebo se to neví a nic k přehrání není)
        second = playable and not (entry and not entry["n"])
        if second:
            # vedle tlačítek z Přehraj.to stačí krátký název, ať se všechna vejdou do dvou řádků
            action.update(title="V iVysílání", subtitle="")
            downloads = [index for index, item in enumerate(page["actions"][:2])
                         if item["target"].get("call") in ("download_add", "downloads")]
            page["actions"].insert(downloads[-1] + 1 if downloads else 1, action)
        else:
            page["actions"].insert(0, action)
        if page["detail"].get("plot", "").startswith(NOT_FOUND):
            page["detail"]["plot"] = page["detail"]["plot"].replace(
                NOT_FOUND, "Na Přehraj.to jsem tento film nenašel, je ale v iVysílání České televize.", 1)
    if show is not None and entry and entry["iv"] != show:
        _remember_availability(kind, params["id"], entry["n"], show, int(params.get("year") or 0), searched=False)
    return page


def _title_page(params, kind):
    """Stránka titulu bez iVysílání a zda má tlačítko, které rovnou přehrává."""
    title = params.get("title") or ""
    with api._library() as lib:
        # jazyk a kvalita můžou být u titulu nastavené jinak než v aplikaci (Další → Jazyk a kvalita)
        state = api._title_state(lib, api._state(lib), "%s:%s" % (kind, params.get("id") or 0))
        last = lib.get_kv("last_season:%s" % params.get("id")) if kind == "tv" else None
    favorites_state = state["favorites"]
    entry = favorites_state.get(params.get("fid") or "") or tmdb_favorite(
        kind, params.get("id") or 0, title, int(params.get("year") or 0), params.get("poster") or "",
        params.get("orig") or "")
    toggle = favorite_item(favorites_state, entry)
    info, detail = _detail(params, kind)
    # Tlačítek je víc, než se vejde do dvou řádků: krátký název u oblíbených a méně používané volby
    # (ruční hledání, předvolby) pod „Další“.
    favourite = "Z oblíbených" if toggle["title"].startswith("Odebrat") else "Do oblíbených"
    more = [{"title": "Hledat ručně", "target": api._target("search", "search", {"q": title})}]
    if params.get("id"):
        # jen pro tento titul; nastavení celé aplikace je v Nástrojích
        more.append({"title": OWN_PREFS % ("seriálu" if kind == "tv" else "filmu")
                     + (" (vlastní)" if state.get("own") else ""),
                     "target": api._target("choices", "title_prefs_choices", {"kind": kind, "id": params["id"]})})
    else:
        more.append({"title": "Jazyk a kvalita", "target": api._target("choices", "prefs_choices", {})})
    actions = _extra_actions(params, kind, info, detail) + [
        {"title": favourite, "subtitle": "", "target": toggle["target"]},
        {"title": "Další", "subtitle": "vlastní nastavení" if state.get("own") else "",
         "target": {"type": "menu", "call": "", "title": "", "params": {}}, "menu": more}]
    if kind == "tv" and not params.get("id"):
        # oblíbený seriál, který už v katalogu není a TMDB ho nezná: díly nejdou dohledat po řadách
        detail["plot"] = ("Tento seriál už ve vašem katalogu není. Zkuste „Hledat ručně“.\n\n"
                          + (detail.get("plot") or "")).strip()
        return {"detail": detail, "actions": actions, "rows": []}, False
    if kind == "tv" and params.get("id"):
        rows, play, focus = _series_rows(params, state, last)
        if play:
            actions.insert(0, play)
        page = {"detail": detail, "actions": actions, "rows": rows + _related_rows(kind, params, info, state)}
        if focus:
            # díl, kterým se pokračuje: po návratu z přehrávače na něm aplikace nechá výběr
            page["focus"] = {"row": focus[0], "item": focus[1]}
        return page, bool(play)
    choice = "movie:%s" % params["id"] if params.get("id") else ""
    failed = ""
    try:
        versions = _verify_best(
            _find_versions(_names(params, kind), info["year"], None, state, info["runtime"], choice=choice), state)
    except api.ApiError as error:
        # hledání selhalo: stránka zůstane použitelná – údaje, oblíbené, ruční hledání a nový pokus
        versions, failed = [], str(error)
    usable = [version for version in versions if not version["short"]]
    # soubor s jinou délkou, než má film mít (bez roku v názvu – nejspíš jiný film), jen když jiný není
    good = [version for version in usable if not version.get("odd")] or usable
    lower = [] if good else _playable([], state)     # film jen v nižší kvalitě, než je nastavená nejnižší
    rows = []
    if failed:
        actions.insert(0, {"title": "Zkusit znovu", "subtitle": "", "target": api._target("refresh")})
        detail["plot"] = (failed + "\n\n" + detail["plot"]).strip()
    else:
        if "minimum" not in state["own"]:
            # Seznam dostupných titulů se řídí nastavením aplikace: co je vidět jen díky vlastní
            # nejnižší kvalitě tohoto filmu (nebo kvůli ní vidět není), se do něj nezapisuje.
            # (žádná verze a některé uživatel sám vyřadil jako jiný obsah: to není omyl hledání)
            count, summary = _available(good, lower)
            _remember_availability("movie", params.get("id"), count, year=info["year"], extra=summary,
                                   certain=not count and bool(wrong_versions(choice)))
        _note_favorite(entry["id"], versions, state["prefs"])
    if failed:
        pass
    elif good:
        best = _version_card(good[0], state, choice)
        # tlačítko říká, v jakém jazyce a v jaké kvalitě se film opravdu pustí
        actions.insert(0, {"title": "Přehrát", "subtitle": _version_label(good[0], state, full=True),
                           "target": best["target"]})
        # … a který soubor to je (název a velikost, jak je na Přehraj.to), spolu s tlačítkem na jeho stažení
        detail["file"] = _file_line(good[0])
        download = _download_action(good[0], state, best["target"]["params"])
        if download:
            actions.insert(1, download)
        rows.append({"title": "Verze na Přehraj.to (%d)" % len(good),
                     "items": [_version_card(version, state, choice) for version in good]})
    elif lower:
        # Film je na Přehraj.to jen v nižší kvalitě, než si uživatel přeje vidět: pustí se nejlepší z nich
        # (dřív se nenabídl vůbec) a stránka řekne proč – a kde nižší kvalitu povolit natrvalo.
        best = _version_card(lower[0], state, choice)
        wanted = api.MINIMUM_LABEL.get(state["prefs"]["minimum"], "")
        actions.insert(0, {"title": "Přehrát", "subtitle": "nižší kvalita · " + _version_label(lower[0], state, full=True),
                           "target": best["target"]})
        detail["file"] = _file_line(lower[0])
        download = _download_action(lower[0], state, best["target"]["params"])
        if download:
            actions.insert(1, download)
        rows.append({"title": "Verze v nižší kvalitě, než máte nastavenou (%d)" % len(lower),
                     "items": [_version_card(version, state, choice) for version in lower]})
        detail["plot"] = (LOW_QUALITY % wanted + "\n\n" + detail["plot"]).strip()
    else:
        detail["plot"] = (NOT_FOUND + "\n\n" + detail["plot"]).strip()
    rest = [version for version in versions if version["short"] or not any(version is kept for kept in good)]
    if rest:
        rows.append({"title": "Ukázky a neúplné soubory", "items": [_version_card(v, state, choice) for v in rest]})
    undo = _wrong_undo(choice)
    if undo:
        actions.append(undo)      # verze vyřazené jako jiný obsah jde vrátit (omyl)
    page = {"detail": detail, "actions": actions, "rows": rows + _related_rows(kind, params, info, state)}
    if failed:
        page["retry"] = True   # obrazovka to za chvíli zkusí sama znovu (výpadek bývá krátký)
    return page, bool(good) and not failed


SEASON_ROWS = 6   # tolik řad ukáže stránka seriálu rovnou s díly; další jsou za kartou řady


def _saved_episodes(lib, state, tmdb_id):
    """Díly seriálu, které jsou stažené nebo se stahují: ``{"tv:<id>:<řada>:<díl>": záznam o stažení}``."""
    prefix = "tv:%s:" % tmdb_id
    found = {}
    for vid, entry in (state.get("downloads") or {}).items():
        choice = lib.get_kv(api.ART_PREFIX + vid) or ""
        if choice.startswith(prefix):
            found[choice] = entry
    return found


def _episode_card(params, season, number, episode, state, vid, saved=None):
    """Karta dílu: po výběru se rovnou přehraje nejlepší verze. V nabídce karty (podržení OK) je výběr
    verze – i v jiné kvalitě – a stažení dílu na disk; ``saved`` jsou stažené díly (``_saved_episodes``)."""
    label = "%d×%02d" % (season, int(number))
    name = "%s · %s" % (label, episode["title"]) if episode.get("title") else label
    chosen = dict(params, season=season, episode=int(number))
    point = state["resume"].get(vid) if vid else None
    menu = [{"title": "Přehrát", "target": api._target("play", "discover_episode_play", chosen)}]
    if point and point[0] > 0:
        menu.append({"title": "Přehrát od začátku",
                     "target": api._target("play", "discover_episode_play", dict(chosen, restart=True))})
    menu.append({"title": "Vybrat verzi a kvalitu", "target": api._target(
        "list", "discover_episode", chosen, "%s %s" % (params.get("title") or "", label))})
    entry = (saved or {}).get("tv:%s:%s:%s" % (params.get("id") or 0, season, int(number)))
    badge = ""
    if entry and entry.get("state") == "done":
        badge = "Staženo" if os.path.exists(entry.get("path") or "") else ""
        menu.append({"title": "Smazat stažený díl",
                     "target": api._target("command", "download_remove", {"vid": entry.get("vid")})})
    elif entry and entry.get("state") in ("queued", "downloading"):
        badge = "Stahuje se"
        menu.append({"title": "Zrušit stahování",
                     "target": api._target("command", "download_remove", {"vid": entry.get("vid")})})
    elif params.get("id"):
        menu.append({"title": "Stáhnout díl na disk",
                     "target": api._target("command", "discover_download_episode", chosen)})
    return api._card(name, api._target("play", "discover_episode_play", chosen), (episode.get("plot") or "")[:120],
                     episode.get("still") or "", api._percent(point), wide=True,
                     watched=bool(vid) and vid in state["watched"], icon="series", menu=menu, badges=[badge] if badge else None)


def _season_download_card(params, season, count):
    """Karta na konci řady: stáhne ji celou (před zařazením se zeptá a řekne, kolik dílů to je)."""
    target = api._target("command", "discover_download_season", dict(params, season=season))
    target["confirm"] = api.app_extras.space_question(
        "Stáhnout celou řadu?", min(count, SEASON_DOWNLOAD_MAX),
        note="Díly se nejdřív vyhledají na Přehraj.to; kolik místa zaberou, se ukáže potom.")
    return api._card("Stáhnout celou řadu", target, "Vyhledá a zařadí všechny díly", icon="download")


def _played_episodes(lib, tmdb_id, season, numbers):
    """Verze, kterou si uživatel u dílu pustil: nese stav zhlédnutí celého dílu."""
    return {number: lib.get_kv(api.CHOICE_PREFIX + "tv:%s:%s:%s" % (tmdb_id, season, number)) for number in numbers}


def _series_rows(params, state, last=None):
    """Řady stránky seriálu (díly po řadách), tlačítko, které pustí díl, na kterém se skončilo, a kde
    ten díl v řadách je (``(řada, pozice)``).

    Rovnou s díly je jen ``SEASON_ROWS`` řad; u dlouhého seriálu je to okno kolem naposledy sledované
    řady (``last``), aby „Pokračovat“ vidělo i díly ze sedmé a dalších řad.
    """
    client = _tmdb()
    tmdb_id = int(params["id"])
    title = params.get("title") or ""
    state.pop("series_end", None)
    state.pop("series_vid", None)
    with api._library() as lib:
        history = series_history(lib, "tv:%s" % tmdb_id, state)
    if history:
        last = max(history, key=lambda place: (history[place]["played"], place))[0]   # naposledy sledovaná řada
    seasons = client.seasons(tmdb_id)
    numbers = [season["number"] for season in seasons]
    start = 0
    if str(last or "").isdigit() and int(last) in numbers:
        # okno končí řadou po té naposledy sledované (další díl může být až v ní)
        start = max(0, min(numbers.index(int(last)) + 2, len(seasons)) - SEASON_ROWS)
    shown = seasons[start:start + SEASON_ROWS]
    rows, order = [], []
    complete = bool(seasons) and bool(shown) and shown[-1] is seasons[-1]   # je vidět až do konce seriálu?
    for season in shown:
        try:
            episodes = client.season_episodes(tmdb_id, season["number"])
        except TmdbError:
            episodes = {}
            complete = False        # řadu se nepodařilo načíst: co následuje, není jisté
        if not episodes:
            continue
        numbers = sorted(episodes, key=int)
        with api._library() as lib:
            played = _played_episodes(lib, tmdb_id, season["number"], numbers)
            saved = _saved_episodes(lib, state, tmdb_id)
        cards = []
        for number in numbers:
            # díl přehraný odkudkoli (i z hledání nebo katalogu) nese svůj stav zhlédnutí
            seen = history.get((season["number"], int(number))) if str(number).isdigit() else None
            vid = seen["vid"] if seen else played.get(number)
            card = _episode_card(params, season["number"], number, episodes[number], state, vid, saved)
            order.append((card, vid, (len(rows), len(cards)), seen))
            cards.append(card)
        # na konci řady: stáhnout ji celou (jednotlivý díl se stahuje z nabídky své karty)
        rows.append({"title": "%s (%d dílů)" % (season["title"], len(cards)),
                     "items": cards + [_season_download_card(params, season["number"], len(cards))]})
    rest = [api._card(season["title"], api._target(
        "list", "discover_season", dict(params, season=season["number"]), "%s – %s" % (title, season["title"])),
        "%d dílů" % season["episodes"] if season["episodes"] else "",
        season["poster"] or params.get("poster") or "", icon="series")
        for season in seasons[:start] + seasons[start + SEASON_ROWS:]]
    if rest:
        rows.append({"title": "Další řady", "items": rest})
    if not order:
        return rows, None, None
    # Rozhoduje naposledy přehraný díl: rozkoukaný → pokračovat v něm, zhlédnutý → další v pořadí.
    # (Dřív měl přednost kterýkoli rozkoukaný díl – i dávno opuštěný – a díly puštěné jinudy než
    # z Objevuj se nepočítaly: nabízel se díl, který už byl zhlédnutý.)
    unfinished = [index for index, entry in enumerate(order) if entry[1] and state["resume"].get(entry[1])
                  and entry[1] not in state["watched"]]
    watched = [index for index, entry in enumerate(order) if entry[1] and entry[1] in state["watched"]]
    recent = max((index for index, entry in enumerate(order) if entry[3]),
                 key=lambda index: (order[index][3]["played"], index), default=None)   # při shodě pozdější díl
    if recent is not None and not (order[recent][3]["resume"] or order[recent][3]["watched"]):
        # Naposledy puštěný díl se sotva rozběhl. Když je to starší díl než ten, u kterého se opravdu
        # skončilo (omylem puštěný, jen nakouknutí), rozhoduje ten druhý; novější díl (po „Další díl“) platí.
        settled = max((index for index, entry in enumerate(order)
                       if entry[3] and (entry[3]["resume"] or entry[3]["watched"])),
                      key=lambda index: (order[index][3]["played"], index), default=None)
        if settled is not None and recent < settled:
            recent = settled
    if recent is not None and not order[recent][3]["watched"]:
        # rozkoukaný, nebo sotva puštěný díl (pár sekund po „Další díl“): pokračuje se jím – ne starším
        # rozkoukaným dílem, který uživatel dávno opustil
        unfinished = [recent]
    elif recent is not None:
        later = [index for index in range(recent + 1, len(order)) if index not in watched]
        unfinished, watched = [], [later[0] - 1] if later else watched
    if unfinished:
        chosen, verb = order[unfinished[-1]], "Pokračovat"
        state["series_vid"] = chosen[1]
    elif watched and watched[-1] + 1 < len(order):
        chosen, verb = order[watched[-1] + 1], "Přehrát další díl"
    else:
        chosen, verb = order[0], "Přehrát"
        if watched and watched[-1] == len(order) - 1:
            # po posledním zhlédnutém dílu už nic nenásleduje: seriál je dokoukaný – pokud je vidět
            # až do konce; jinak se další řada jen nepodařila načíst
            state["series_end"] = "done" if complete else "unknown"
            verb = "Přehrát znovu od začátku" if complete else verb
    card = chosen[0]
    target = dict(card["target"], params=dict(card["target"]["params"], resume=True)) if unfinished else card["target"]
    return rows, {"title": verb, "subtitle": card["title"], "target": target}, chosen[2]


def discover_episode_play(params):
    """Přehraje díl seriálu z Objevuj rovnou: nejlepší verzi podle předvoleb (nebo tu naposledy zvolenou)."""
    season, episode = int(params.get("season") or 0), int(params.get("episode") or 0)
    tmdb_id = params.get("id") or 0
    with api._library() as lib:
        state = api._title_state(lib, api._state(lib), "tv:%s" % tmdb_id)
        if tmdb_id:
            _remember_title(lib, "tv", params)
    choice = "tv:%s:%s:%s" % (tmdb_id, season, episode) if tmdb_id else ""
    with api._library() as lib:
        saved = _downloaded(lib, state, choice) if choice else ""
    if saved:
        # díl je stažený na disku: hraje ze souboru, bez hledání a bez internetu
        request = {"vid": saved, "choice": choice}
        request.update({key: params[key] for key in ("restart", "online") if params.get(key)})
        stream = api.play(request)
        stream["choice"] = choice
        return stream
    versions = _episode_versions(_names(params, "tv"), (season, episode), state, choice,
                                 runtime=_episode_minutes(tmdb_id, season, episode))
    if not versions:
        raise api.ApiError("Na Přehraj.to jsem tento díl nenašel.\n\nPodržte OK na dílu a zvolte „Vybrat verzi "
                           "a kvalitu“, nebo ho zkuste najít hledáním.")
    versions.sort(key=lambda version: version["bad"])   # verze, která nešla přehrát, až po ostatních
    best = versions[0]
    request = {"vid": best["video"]["id"], "web_result": best["result"]}
    if choice:
        request["choice"] = choice
    for key in ("restart", "fresh", "online"):
        if params.get(key):
            request[key] = params[key]
    stream = api.play(request)
    stream["choice"] = choice   # přehrávač podle něj po dokoukání nabídne další díl
    if best.get("low"):
        stream["notice"] = LOWER_NOTICE   # přehrávač to řekne: lepší verze na Přehraj.to není
    return stream


def discover_movie_play(params):
    """Přehraje film z Objevuj rovnou, bez otevření jeho stránky: nejlepší verzi podle předvoleb."""
    tmdb_id = params.get("id") or 0
    with api._library() as lib:
        state = api._title_state(lib, api._state(lib), "movie:%s" % tmdb_id)
    choice = "movie:%s" % tmdb_id if tmdb_id else ""
    with api._library() as lib:
        saved = _downloaded(lib, state, choice) if choice else ""
    if saved:
        # film je stažený na disku: hraje ze souboru, bez hledání a bez internetu
        request = {"vid": saved, "choice": choice}
        request.update({key: params[key] for key in ("restart", "online") if params.get(key)})
        stream = api.play(request)
        stream["choice"] = choice
        return stream
    versions = _movie_versions(_names(params, "movie"), int(params.get("year") or 0), state, choice,
                               runtime=_film_minutes(tmdb_id))
    if not versions:
        raise api.ApiError("Na Přehraj.to jsem tento film nenašel.\n\nOtevřete jeho stránku a zkuste „Hledat ručně“.")
    versions.sort(key=lambda version: version["bad"])
    best = versions[0]
    request = {"vid": best["video"]["id"], "web_result": best["result"]}
    if choice:
        request["choice"] = choice
    for key in ("restart", "fresh", "online"):
        if params.get(key):
            request[key] = params[key]
    stream = api.play(request)
    stream["choice"] = choice
    if best.get("low"):
        stream["notice"] = LOWER_FILM_NOTICE   # přehrávač to řekne: lepší verze na Přehraj.to není
    return stream


OTHER_VERSIONS = 2   # tolikrát nejvýš přehrávač po chybě zkusí jinou verzi téhož titulu


def play_other(params):
    """Verzi ``track`` se nepodařilo přehrát: pustí jinou verzi téhož titulu (``choice`` říká kterého –
    ``movie:<číslo TMDB>`` nebo ``tv:<číslo>:<řada>:<díl>``), nejlepší podle předvoleb. ``tried`` jsou
    verze, které už selhaly. Vrací adresu pro přehrávač a ``switched`` (popis verze pro oznámení)."""
    track, choice = str(params.get("track") or ""), str(params.get("choice") or "")
    tried = {str(vid) for vid in params.get("tried") or []} | {track}
    parts = choice.split(":")
    if len(parts) < 2 or parts[0] not in ("movie", "tv") or not parts[1].isdigit() or len(tried) > OTHER_VERSIONS:
        raise api.ApiError("Jinou verzi se nepodařilo najít.")
    api.play_failed({"track": track})        # příště se tahle verze nenabídne jako první
    return _next_version(choice, tried)


WRONG_PREFIX = "wrong:"   # + volba titulu („movie:603“, „tv:1399:1:5“): verze, které jsou jiný obsah
WRONG_KEEP = 200          # tolik takových verzí si titul pamatuje nejvýš


def wrong_versions(choice, lib=None):
    """Verze titulu (``choice``), u kterých uživatel řekl „tohle není ten film / díl“. U seriálu jako
    celku (``tv:<číslo>``, tak se ověřuje jeho dostupnost) verze vyřazené u kteréhokoli jeho dílu."""
    if not choice:
        return set()
    if lib is None:
        with api._library() as opened:
            return wrong_versions(choice, opened)
    parts = choice.split(":")
    if parts[0] == "tv" and len(parts) == 2:
        saved = [row[0] for row in lib.conn.execute(
            "SELECT v FROM settings_kv WHERE k LIKE ?", (WRONG_PREFIX + choice + ":%",)).fetchall()]
    else:
        saved = [lib.get_kv(WRONG_PREFIX + choice) or "[]"]
    found = set()
    for text in saved:
        try:
            wrong = json.loads(text or "[]")
        except ValueError:
            continue
        if isinstance(wrong, list):
            found.update(str(vid) for vid in wrong)
    return found


def _wrong_undo(choice, lib=None):
    """Karta / tlačítko, které vrátí verze vyřazené jako jiný obsah (pro případ omylu); None když žádné nejsou."""
    count = len(wrong_versions(choice, lib))
    if not count:
        return None
    return {"title": "Vrátit vyřazené verze", "subtitle": "%d označeno jako jiný obsah" % count,
            "target": api._target("command", "wrong_clear", {"choice": choice})}


def wrong_clear(params):
    """Zruší označení „jiný obsah“ u všech verzí titulu nebo dílu ``choice`` – zase se nabízejí."""
    choice = str(params.get("choice") or "")
    parts = choice.split(":")
    if len(parts) < 2 or parts[0] not in ("movie", "tv") or not parts[1].isdigit():
        raise api.ApiError("Chybí titul.")
    with api._library() as lib:
        lib.set_kv(WRONG_PREFIX + choice, "[]")
    return {"message": "", "toast": "Vyřazené verze se zase nabízejí."}


def play_wrong(params):
    """Ve verzi ``track`` je něco úplně jiného než titul ``choice``: zapamatuje si ji (k tomuto titulu se
    už nenabídne – ani na jeho stránce, ani při ověřování, jestli titul na Přehraj.to je), vyřadí ji
    z Rozkoukaných a pustí další nejlepší verzi. Když žádná jiná není, film zmizí ze seznamů dostupných
    titulů. Vrací totéž co ``play_other``."""
    track, choice = str(params.get("track") or ""), str(params.get("choice") or "")
    parts = choice.split(":")
    if not track or len(parts) < 2 or parts[0] not in ("movie", "tv") or not parts[1].isdigit():
        raise api.ApiError("U tohoto videa jinou verzi hledat nejde.")
    with api._library() as lib:
        wrong = [vid for vid in sorted(wrong_versions(choice)) if vid != track][-(WRONG_KEEP - 1):] + [track]
        lib.set_kv(WRONG_PREFIX + choice, json.dumps(wrong))
        lib.remove_history(track)             # rozkoukaný jiný obsah do Rozkoukaných nepatří
        if lib.get_kv(api.CHOICE_PREFIX + choice) == track:
            lib.set_kv(api.CHOICE_PREFIX + choice, "")   # a příště se nepustí jako „naposledy zvolená“
    tried = {str(vid) for vid in params.get("tried") or []} | {track}
    return _next_version(choice, tried, marked=True)


def _next_version(choice, tried, marked=False):
    """Nejlepší verze titulu ``choice`` kromě ``tried``, puštěná přehrávačem (viz ``play_other``).
    ``marked``: uživatel právě vyřadil verzi jako jiný obsah – u filmu se hned opraví, kolik verzí má
    (a když žádná nezbyla, přestane se nabízet mezi dostupnými)."""
    parts = choice.split(":")
    kind, tmdb_id = parts[0], int(parts[1])
    position = None
    if kind == "tv":
        if len(parts) != 4 or not (parts[2].isdigit() and parts[3].isdigit()):
            raise api.ApiError("Jinou verzi se nepodařilo najít.")
        position = (int(parts[2]), int(parts[3]))
    try:
        info = _tmdb().details(tmdb_id, want_series=kind == "tv")
    except TmdbError:
        raise api.ApiError("Jinou verzi se nepodařilo najít (TMDB neodpovídá).")
    title = {"id": tmdb_id, "title": info.get("title") or "", "orig": info.get("orig_title") or "",
             "year": info.get("year") or 0}
    with api._library() as lib:
        state = api._title_state(lib, api._state(lib), choice)
    if kind == "tv":
        # díl: stejný výběr jako při přehrání (i verze v nižší kvalitě, soubory s jinou délkou až nakonec)
        found = _episode_versions(_names(title, kind), position, state, choice,
                                  runtime=_episode_minutes(tmdb_id, position[0], position[1]))
    else:
        found = _movie_versions(_names(title, kind), int(title["year"] or 0), state, choice,
                                runtime=int(info.get("runtime") or 0))
    if marked and kind == "movie" and "minimum" not in (state.get("own") or {}):
        # (film s vlastní nejnižší kvalitou se do seznamu dostupných nezapisuje – viz stránka titulu)
        count, summary = _available([version for version in found if not version.get("low")],
                                    [version for version in found if version.get("low")])
        _remember_availability("movie", tmdb_id, count, year=int(title["year"] or 0), extra=summary, certain=True)
    versions = [version for version in found if not version["bad"] and version["video"]["id"] not in tried]
    if not versions:
        raise api.ApiError("Jiná verze, která by šla přehrát, na Přehraj.to není.")
    best = versions[0]
    request = {"vid": best["video"]["id"], "web_result": best["result"], "choice": choice, "fresh": True}
    stream = api.play(request)
    stream["choice"] = choice
    stream["switched"] = _version_label(best, state)
    # Čím si přehrávač řekne o tutéž verzi znovu (nová adresa po chybě): jinak by se vrátil k té
    # původní, která nejde přehrát.
    stream["again"] = {"call": "play", "params": request}
    return stream


def discover_season(params):
    """Díly jedné řady podle TMDB; každý díl vede na své verze na Přehraj.to."""
    season = int(params.get("season") or 0)
    tmdb_id = int(params.get("id") or 0)
    episodes = _tmdb().season_episodes(tmdb_id, season)
    with api._library() as lib:
        state = api._title_state(lib, api._state(lib), "tv:%s" % tmdb_id)
        played = _played_episodes(lib, tmdb_id, season, episodes)
        saved = _saved_episodes(lib, state, tmdb_id)
    cards = [_episode_card(params, season, number, episodes[number], state, played.get(number), saved)
             for number in sorted(episodes, key=int)]
    if cards:
        cards.append(_season_download_card(params, season, len(cards)))
    return {"items": cards, "next": None, "empty": "TMDB u této řady neuvádí žádné díly."}


def discover_download_season(params):
    """Stáhne celou řadu seriálu z Objevuj: ke každému dílu vyhledá nejlepší verzi a zařadí ji do fronty."""
    def work():
        season, tmdb_id = int(params.get("season") or 0), int(params.get("id") or 0)
        episodes = _tmdb().season_episodes(tmdb_id, season)
        with api._library() as lib:
            state = api._title_state(lib, api._state(lib), "tv:%s" % tmdb_id)
        numbers = sorted(episodes, key=int)[:SEASON_DOWNLOAD_MAX]
        added, missing, known, unknown = 0, 0, 0, 0
        for index, number in enumerate(numbers, 1):
            api._STATE["progress"] = "Hledám díly: %d/%d" % (index, len(numbers))
            choice = "tv:%s:%s:%s" % (tmdb_id, season, number)
            try:
                good = _episode_versions(_names(params), (season, int(number)), state, choice, pages=1,
                                         runtime=_episode_minutes(tmdb_id, season, number, episodes))
            except api.ApiError:
                missing += 1
                continue
            if not good:
                missing += 1
                continue
            vid = good[0]["video"]["id"]
            entry = state["downloads"].get(vid) or {}
            if entry.get("state") in ("queued", "downloading") or api._saved(state, vid):
                continue
            api.download_add({"vid": vid, "web_result": good[0]["result"], "choice": choice})
            added += 1
            size = api._size_bytes(good[0]["result"].get("size"))
            known, unknown = known + size, unknown + (0 if size else 1)
        note = " %d dílů jsem na Přehraj.to nenašel." % missing if missing else ""
        estimate = api.app_extras.size_note(known, unknown)
        note += " Potřeba %s." % estimate if estimate and added else ""
        return {"message": "Zařazeno ke stažení: %d dílů.%s" % (added, note), "start": bool(added)}

    return api._exclusive(work)


def discover_download_episode(params):
    """Stáhne jeden díl seriálu z Objevuj: nejlepší verzi podle předvoleb (tu, kterou by pustilo Přehrát)."""
    season, episode = int(params.get("season") or 0), int(params.get("episode") or 0)
    tmdb_id = int(params.get("id") or 0)
    if not tmdb_id or not season or not episode:
        raise api.ApiError("Chybí díl.")
    with api._library() as lib:
        state = api._title_state(lib, api._state(lib), "tv:%s" % tmdb_id)
        _remember_title(lib, "tv", params)
    choice = "tv:%s:%s:%s" % (tmdb_id, season, episode)
    versions = _episode_versions(_names(params, "tv"), (season, episode), state, choice,
                                 runtime=_episode_minutes(tmdb_id, season, episode))
    if not versions:
        raise api.ApiError("Na Přehraj.to jsem tento díl nenašel.")
    best = sorted(versions, key=lambda version: version["bad"])[0]
    api.download_add({"vid": best["video"]["id"], "web_result": best["result"], "choice": choice})
    label = "%d×%02d" % (season, episode)
    note = " Je jen v nižší kvalitě, než máte nastavenou." if best.get("low") else ""
    size = best["result"].get("size") or ""
    return {"message": "", "toast": "Zařazeno ke stažení: %s%s.%s" % (label, " (%s)" % size if size else "", note),
            "start": True}


def _remember_title(lib, kind, params):
    if params.get("id"):
        lib.set_kv(TITLE_PREFIX + "%s:%s" % (kind, params["id"]), json.dumps({
            key: params.get(key) or "" for key in ("id", "title", "orig", "year", "poster")}))


def _title_info(lib, kind, tmdb_id):
    try:
        info = json.loads(lib.get_kv(TITLE_PREFIX + "%s:%s" % (kind, tmdb_id)) or "null")
    except ValueError:
        info = None
    return info if isinstance(info, dict) and info.get("title") else None


def _recent_series(lib):
    try:
        recent = json.loads(lib.get_kv(RECENT_SERIES) or "[]")
    except ValueError:
        recent = []
    return [item for item in recent if isinstance(item, (int, str))] if isinstance(recent, list) else []


def remember_series(lib, choice):
    """Přehrává se díl seriálu z Objevuj (``tv:<id>:<řada>:<díl>``): seriál patří mezi rozkoukané."""
    _prefix, tmdb_id, season = (choice.split(":") + ["", ""])[:3]
    if not tmdb_id.isdigit() or not season.isdigit():
        return
    lib.set_kv("last_season:%s" % tmdb_id, season)
    recent = [item for item in _recent_series(lib) if str(item) != tmdb_id]
    lib.set_kv(RECENT_SERIES, json.dumps(([int(tmdb_id)] + recent)[:10]))


def discover_episode(params):
    season, episode = int(params.get("season") or 0), int(params.get("episode") or 0)
    tmdb_id = params.get("id") or 0
    with api._library() as lib:
        state = api._title_state(lib, api._state(lib), "tv:%s" % tmdb_id)
        if tmdb_id:
            lib.set_kv("last_season:%s" % tmdb_id, str(season))  # pro „Pokračovat“ na stránce seriálu
            _remember_title(lib, "tv", params)
    choice = "tv:%s:%s:%s" % (tmdb_id, season, episode) if tmdb_id else ""
    versions = _find_versions(_names(params, "tv"), 0, (season, episode), state, choice=choice,
                              runtime=_episode_minutes(tmdb_id, season, episode))
    # i verze v nižší kvalitě, než je nastavená (až za ostatními, s poznámkou): starší seriály jinou nemají
    versions = versions + list(state.get("lower") or [])
    cards = [_version_card(version, state, choice) for version in versions]
    query = search_results.format_query(params.get("title") or "", 0, (season, episode))
    if not cards:
        cards = [api._card("Na Přehraj.to jsem tento díl nenašel", api._target("search", "search", {"q": query}),
                           "Zkuste hledat ručně", icon="search")]
    undo = _wrong_undo(choice)
    if undo:
        cards.append(api._card(undo["title"], undo["target"], undo["subtitle"], icon="history"))
    return {"items": cards, "next": None}


# ---------------------------------------------------------------------------
# Po dokoukání: další díl seriálu, nebo další film série
# ---------------------------------------------------------------------------

def _next_item(title, subtitle, target, auto=False):
    """Návrh pro přehrávač; ``auto`` = spustit sám po odpočtu (jen další díl, ne celý další film)."""
    return {"title": title, "subtitle": subtitle, "target": target, "auto": auto}


def _catalogue_next_episode(lib, video, state):
    """Další díl seriálu z vlastního katalogu (nejlepší verze podle předvoleb)."""
    best = {}
    for other in lib.videos_for_meta(video["meta_key"]):
        if not other["episode"]:
            continue
        position = (other["season"], other["episode"])
        rank = api._version_rank(other, state["prefs"], state["bad"])
        if position not in best or rank < best[position][0]:
            best[position] = (rank, other)
    # dvojdíl (1×01–02) končí druhým dílem: další je až ten za ním
    later = sorted(position for position in best if position > (video["season"], api._last_episode(video)))
    if not later:
        return None
    following = best[later[0]][1]
    return following, _episode_label(lib, following)


def _missing_between(video, following):
    """Díl, který mezi dokoukaným a nabízeným chybí: ``(řada, díl)``, nebo None, když na sebe navazují.

    Navazuje díl s číslem o jedna vyšším a první díl další řady (kolik dílů řada má, katalog neví)."""
    position, later = (video["season"], api._last_episode(video)), (following["season"], following["episode"])
    if later == (position[0], position[1] + 1) or later == (position[0] + 1, 1):
        return None
    return position[0], position[1] + 1


def _episode_label(lib, video, position=None):
    meta = lib.get_meta(video["meta_key"]) or {}
    code = "%d×%02d" % position if position else api._episode_code(video)
    return "%s %s" % (api._display_title(meta) or video["title"], code)


def _searched_next_episode(lib, video, state):
    """Další díl seriálu, který v katalogu není: vyhledá se na Přehraj.to podle názvu seriálu."""
    following = (video["season"], api._last_episode(video) + 1)
    meta = lib.get_meta(video["meta_key"]) or {}
    names = [api._display_title(meta) or video["title"], meta.get("orig_title") or "", video["title"]]
    versions = [version for version in _find_versions(names, 0, following, state, pages=1) if not version["short"]]
    if not versions:
        return None
    return _next_item("Další díl", _episode_label(lib, video, following),
                      _version_card(versions[0], state)["target"], auto=True)


def _following_episode(client, tmdb_id, season, episode):
    """Díl, který podle TMDB následuje po ``season``×``episode``: ``((řada, díl), díly té řady, False)``.
    Když žádný není: ``(None, {}, True)`` u dokoukané poslední řady, ``(None, …, False)`` u další řady,
    která ještě díly nemá."""
    episodes = client.season_episodes(int(tmdb_id), season)
    # další díl podle číslování TMDB (čísla nemusejí jít po jedné)
    later = sorted(int(number) for number in episodes if str(number).isdigit() and int(number) > episode)
    if later:
        return (season, later[0]), episodes, False
    if not any(item["number"] == season + 1 for item in client.seasons(int(tmdb_id))):
        return None, {}, True
    episodes = client.season_episodes(int(tmdb_id), season + 1)
    return ((season + 1, 1) if "1" in episodes else None), episodes, False


AHEAD_SPARE = 500 * 1024 * 1024    # tolik místa má na disku po stažení dílu dopředu zůstat


def download_ahead(params):
    """Díl seriálu z Objevuj se pustil ze staženého souboru (``track``): zařadí ke stažení další díl nebo
    dva (podle Nastavení), pokud nejsou stažené, ve frontě ani zhlédnuté. Tak je při sledování „z disku“
    vždy připravený další díl; dokoukaný, který se stáhl takto sám, se smaže (``progress_save``).
    Vrací ``{"start": bool}`` – jestli má aplikace spustit stahování. Nic nehlásí: je to jen pohodlí."""
    track = str(params.get("track") or "")
    count = api._download_ahead()
    nothing = {"start": False, "added": 0}
    if not count or not track:
        return nothing
    with api._library() as lib:
        choice = lib.get_kv(api.ART_PREFIX + track) or ""
        video = lib.find_video(track) or {}
    playing = api._downloads().get(track) or {}
    _prefix, tmdb_id, season, episode = (choice.split(":") + ["", "", ""])[:4]
    if not (tmdb_id.isdigit() and season.isdigit() and episode.isdigit()) or playing.get("state") != "done" \
            or not os.path.exists(playing.get("path") or ""):
        return nothing                  # jen u dílu, který se opravdu hraje ze staženého souboru
    season, episode, added = int(season), max(int(episode), int(video.get("episode_end") or 0)), 0
    try:
        client = _tmdb()
        for _step in range(count):
            following, episodes, _ended = _following_episode(client, tmdb_id, season, episode)
            if not following:
                break
            season, episode = following
            new_choice = "tv:%s:%d:%d" % (tmdb_id, season, episode)
            with api._library() as lib:
                info = _title_info(lib, "tv", tmdb_id)
                state = api._title_state(lib, api._state(lib), "tv:%s" % tmdb_id)
                seen = lib.get_kv(api.CHOICE_PREFIX + new_choice) in state["watched"]
                saved = _saved_episodes(lib, state, tmdb_id).get(new_choice) or {}
            if not info:
                break
            if seen or saved.get("state") in ("queued", "downloading") or (
                    saved.get("state") == "done" and os.path.exists(saved.get("path") or "")):
                continue                # zhlédnutý, stažený nebo už ve frontě: jde se na další
            versions = _episode_versions([info["title"], info.get("orig") or ""], (season, episode), state,
                                         new_choice, runtime=_episode_minutes(tmdb_id, season, episode, episodes))
            if not versions:
                break                   # díl na Přehraj.to není: dál se nehledá (nestahovat na přeskáčku)
            best = sorted(versions, key=lambda version: version["bad"])[0]
            size = api._size_bytes(best["result"].get("size"))
            try:
                free = shutil.disk_usage(os.path.dirname(playing["path"])).free
            except OSError:
                free = 0
            if free and free - size < AHEAD_SPARE:
                api._remember_error("stahování dopředu", "Na disku není dost místa pro další díl (%d×%02d)."
                                    % (season, episode))
                break
            api.download_add({"vid": best["video"]["id"], "web_result": best["result"], "choice": new_choice,
                              "auto": True})
            added += 1
    except (api.ApiError, TmdbError) as error:
        # bez připojení nebo bez přihlášení: zkusí se zase u dalšího dílu; důvod je vidět v Diagnostice
        api._remember_error("stahování dopředu", str(error))
    return {"start": added > 0, "added": added}


def _tmdb_next_episode(lib, choice, state, early=False, last=0):
    """Další díl seriálu z Objevuj: stejná řada, nebo první díl následující. Když další díl není
    (dokoukaný poslední díl poslední řady), seriál zmizí z Rozkoukaných – jen po dokoukání, ne když se
    přehrávač ptá předem (``early``)."""
    _prefix, tmdb_id, season, episode = (choice.split(":") + ["", "", ""])[:4]
    info = _title_info(lib, "tv", tmdb_id)
    if not info or not season.isdigit() or not episode.isdigit():
        return None
    # ``last``: poslední díl v souboru s víc díly („S01E01-E02“) – pokračuje se až po něm
    following, episodes, ended = _following_episode(_tmdb(), tmdb_id, int(season), max(int(episode), int(last or 0)))
    if not following:
        if ended and not early:
            _series_done(lib, tmdb_id)
        return None
    new_choice = "tv:%s:%d:%d" % (tmdb_id, following[0], following[1])
    versions = _episode_versions([info["title"], info.get("orig") or ""], following, state, new_choice,
                                 runtime=_episode_minutes(tmdb_id, following[0], following[1], episodes))
    if not versions:
        return None
    card = _version_card(versions[0], state, new_choice)
    label = "%s %d×%02d" % (info["title"], following[0], following[1])
    name = (episodes.get(str(following[1])) or {}).get("title")
    return _next_item("Další díl", " · ".join(part for part in (label, name) if part), card["target"], auto=True)


def _next_film(lib, tmdb_id, state):
    """Další film stejné série (kolekce v TMDB) podle data uvedení."""
    client = _tmdb()
    collection = client.details(int(tmdb_id)).get("collection_id")
    if not collection:
        return None
    parts = client.collection_movies(collection)
    index = next((i for i, part in enumerate(parts) if part["id"] == int(tmdb_id)), None)
    if index is None or index + 1 >= len(parts):
        return None
    part = parts[index + 1]
    date = part.get("release_date") or ""
    year = int(date[:4]) if date[:4].isdigit() else 0
    names = [part["title"], part.get("original_title") or ""]
    choice = "movie:%s" % part["id"]
    label = "%s (%d)" % (part["title"], year) if year else part["title"]
    # nejdřív vlastní katalog, pak hledání na Přehraj.to; když není nikde, nabídne se stránka titulu
    wanted = search_results.aliases(*names)
    for meta in lib.search(part["title"])[0]:
        if search_results.normalize(api._display_title(meta)) in wanted and (not year or api._year(meta) == year):
            versions = lib.videos_grouped([meta["key"]])
            if versions.get(meta["key"]):
                return _next_item("Další film série", label, api._movie_card(meta, state, versions)["target"])
    own = api._title_state(lib, state, choice)   # další film může mít jazyk a kvalitu nastavené po svém
    found = [version for version in _find_versions(names, year, None, own, choice=choice) if not version["short"]]
    if found:
        return _next_item("Další film série", label, _version_card(found[0], own, choice)["target"])
    poster = part.get("poster_path") or ""
    return _next_item("Další film série", label, api._target("title", "discover_title", {
        "kind": "movie", "id": part["id"], "title": part["title"], "year": year,
        "poster": IMG + "w342" + poster if poster.startswith("/") else "",
        "orig": part.get("original_title") or ""}, part["title"]))


def play_next(params):
    """Co nabídnout po dokoukání videa: ``{"next": {"title", "subtitle", "target"} | None}``.

    Díl seriálu → další díl (z katalogu, nebo u seriálu z Objevuj vyhledaný na Přehraj.to).
    Film → další film stejné série podle TMDB. Když nic dalšího není nebo to nejde zjistit, nic.
    """
    track = str(params.get("track") or "")
    choice = str(params.get("choice") or "")
    if track.startswith(api.IVYS):
        try:
            return {"next": api.ivys_next(track[len(api.IVYS):])}   # další díl téhož pořadu z iVysílání
        except api.ApiError:
            return {"next": None}
    try:
        with api._library() as lib:
            state = api._state(lib)
            video = lib.find_video(track) if track else None
            if choice.startswith("tv:"):
                # další díl se vybírá podle předvoleb seriálu, pokud nějaké vlastní má
                return {"next": _tmdb_next_episode(lib, choice, api._title_state(lib, state, choice),
                                                   early=bool(params.get("early")),
                                                   last=int((video or {}).get("episode_end") or 0))}
            if video and video["kind"] == "episode" and video["episode"]:
                found = _catalogue_next_episode(lib, video, state)
                gap = _missing_between(video, found[0]) if found else None
                if found and not gap:
                    return {"next": _next_item("Další díl", found[1],
                                               api._target("play", "play", {"vid": found[0]["id"]}), auto=True)}
                # Bezprostředně následující díl v katalogu není: nejdřív ho zkusit najít na Přehraj.to.
                try:
                    searched = _searched_next_episode(lib, video, state)
                except api.ApiError:
                    searched = None
                if searched or not found:
                    return {"next": searched}
                # Katalog má až pozdější díl: nabídnout ho, ale nespouštět sám a říct, který chybí.
                return {"next": _next_item("Další díl v katalogu", "%s · díl %d×%02d chybí" % ((found[1],) + gap),
                                           api._target("play", "play", {"vid": found[0]["id"]}))}
            tmdb_id = choice[len("movie:"):] if choice.startswith("movie:") else ""
            if not tmdb_id and video and api._tmdb().enabled:
                meta = lib.get_meta(video["meta_key"]) or {}
                tmdb_id = meta.get("tmdb_id") or ""
                if not tmdb_id and meta.get("status") != "ok":
                    # film z hledání bez metadat: dohledat podle názvu a roku ze jména souboru
                    found = api._tmdb().find(video["title"], video["year"] or 0)
                    tmdb_id = (found or {}).get("tmdb_id") or ""
            if str(tmdb_id).isdigit() and int(tmdb_id) > 0:
                return {"next": _next_film(lib, tmdb_id, state)}
    except (api.ApiError, TmdbError):
        pass  # návrh je jen pohodlí: když se nepovede, přehrávač se prostě zavře
    return {"next": None}


def series_key(lib, video, aliases=None):
    """Čím se pozná seriál, ke kterému díl patří: titul z Objevuj („tv:1399“), když se díl pustil odtamtud,
    jinak seriál z katalogu (``meta_key``) – a když je ten v ``aliases`` (viz ``series_aliases``), zase
    titul z Objevuj. Podle toho má každý seriál v Rozkoukaných jen jednu kartu."""
    title = api._title_of(lib.get_kv(api.ART_PREFIX + video["id"]) or "")
    meta = video.get("meta_key") or ""
    return title or (aliases or {}).get(meta) or meta or video["id"]


def series_aliases(lib):
    """Seriály z Objevuj podle seriálu v katalogu: ``{"show:<klíč názvu>": "tv:<id>"}``. Díl puštěný
    jinudy (hledání na Přehraj.to, katalog) tak patří k témuž seriálu – dřív měl seriál v Rozkoukaných
    dvě karty a ta z Objevuj o takovém dílu nevěděla (nabízela díl, který už byl zhlédnutý)."""
    aliases = {}
    for tmdb_id in _recent_series(lib):
        info = _title_info(lib, "tv", tmdb_id) or {}
        for name in (info.get("title"), info.get("orig")):
            if not name:
                continue
            key = "show:" + nameparser.show_key(name)
            meta = lib.get_meta(key) or {}
            if meta.get("tmdb_id") and str(meta["tmdb_id"]) != str(tmdb_id):
                continue            # stejně pojmenovaný, ale jiný seriál (remake): neslučovat
            aliases.setdefault(key, "tv:%s" % tmdb_id)
    return aliases


def _episode_of(lib, video):
    """(řada, díl) přehraného videa: z volby titulu, když se pustilo z Objevuj, jinak z názvu souboru."""
    parts = (lib.get_kv(api.ART_PREFIX + video["id"]) or "").split(":")
    if len(parts) == 4 and parts[2].isdigit() and parts[3].isdigit():
        return int(parts[2]), int(parts[3])
    if video.get("kind") == "episode" and video.get("episode"):
        season = video.get("season")
        return int(1 if season is None else season), int(video["episode"])   # řada 0 = speciály, ne první řada
    return None


def is_episode(lib, video):
    """Je video díl seriálu? Podle názvu souboru, nebo podle toho, že se pustilo jako díl seriálu z Objevuj
    (ručně vybraná verze může mít název, ze kterého se díl nepozná)."""
    if video.get("kind") == "episode":
        return True
    parts = (lib.get_kv(api.ART_PREFIX + video["id"]) or "").split(":")
    return len(parts) == 4 and parts[0] == "tv" and parts[2].isdigit() and parts[3].isdigit()


def _settled(video, state):
    """Díl, u kterého se opravdu sledovalo: je rozkoukaný nebo zhlédnutý (ne jen na pár sekund puštěný)."""
    return video["id"] in state["watched"] or bool(state["resume"].get(video["id"]))


def _place(lib, video):
    return _episode_of(lib, video) or (0, 0)


def current_episodes(lib, state, aliases=None, limit=400):
    """Díl, kterým každý seriál pokračuje: ``{klíč seriálu: video}`` (klíč viz ``series_key``).

    Je to naposledy puštěný díl. Jen když se sotva rozběhl a je starší než díl, u kterého se opravdu
    skončilo (omylem puštěný, jen nakouknutí), platí ten druhý."""
    aliases = series_aliases(lib) if aliases is None else aliases
    played = {}
    for video in lib.history_videos(limit=limit, include_search=True):   # od naposledy přehraného
        if is_episode(lib, video):
            played.setdefault(series_key(lib, video, aliases), []).append(video)
    current = {}
    for key, videos in played.items():
        chosen = videos[0]
        if not _settled(chosen, state):
            settled = next((video for video in videos if _settled(video, state)), None)
            if settled and _place(lib, chosen) < _place(lib, settled):
                chosen = settled
        current[key] = chosen
    return current


def moved_on(lib, state, aliases=None, limit=400):
    """Díly, které uživatel opustil: seriál už pokračuje jiným dílem (``current_episodes``). Takový díl
    se nenabízí k pokračování (velký panel, Rozkoukané, Pokračovat ve sledování na domovské obrazovce).
    Jinak se po přeskočení na další díl nabízel díl dávno viděný – zůstal totiž rozkoukaný."""
    aliases = series_aliases(lib) if aliases is None else aliases
    current = current_episodes(lib, state, aliases, limit)
    left = set()
    for video in lib.history_videos(limit=limit, include_search=True):
        if is_episode(lib, video) and current[series_key(lib, video, aliases)]["id"] != video["id"]:
            left.add(video["id"])
    return left


def series_history(lib, key, state, aliases=None, limit=400):
    """Přehrané díly seriálu ``key`` („tv:<id>“), ať se pustily odkudkoli:
    ``{(řada, díl): {"vid", "played", "watched", "resume"}}``. U dílu přehraného ve víc verzích
    rozhoduje zhlédnutá verze, jinak naposledy přehraná."""
    aliases = series_aliases(lib) if aliases is None else aliases
    found = {}
    for video in lib.history_videos(limit=limit, include_search=True):
        if not is_episode(lib, video) or series_key(lib, video, aliases) != key:
            continue
        place = _episode_of(lib, video)
        if not place:
            continue
        seen = video["id"] in state["watched"]
        # soubor s víc díly („S01E01-E02“) platí pro všechny své díly
        last = max(place[1], int(video.get("episode_end") or 0))
        for number in range(place[1], min(last, place[1] + 5) + 1):
            entry = found.setdefault((place[0], number), {"vid": video["id"], "played": video.get("last_played") or 0,
                                                          "watched": seen, "resume": False})
            if seen and not entry["watched"]:
                entry.update(vid=video["id"], watched=True)   # zhlédnutá verze má přednost
            entry["played"] = max(entry["played"], video.get("last_played") or 0)
    for entry in found.values():
        entry["resume"] = not entry["watched"] and bool(state["resume"].get(entry["vid"]))
    return found


def next_up_entries(lib, state, limit=10):
    """Co nabídnout po dokoukaném dílu: ``[{"time", "key", "card", "page"}]``. U seriálu z katalogu je
    karta rovnou další díl (``page`` False), u seriálu z Objevuj karta jeho stránky (``page`` True, stránka
    sama nabídne díl, kterým se pokračuje). ``time`` je, kdy se hrál dokoukaný díl; ``key`` viz ``series_key``."""
    entries, seen = [], set()
    aliases = series_aliases(lib)
    hidden = {meta["key"] for meta in lib.hidden_progress()}   # seriály, u kterých si uživatel další díly nepřál
    for video in lib.history_videos(limit=40, include_search=True):
        if video["kind"] != "episode" or not video["episode"] or video["meta_key"] in seen:
            continue
        seen.add(video["meta_key"])      # rozhoduje naposledy přehraný díl seriálu
        if video["id"] not in state["watched"] or video["meta_key"] in hidden:
            continue
        if series_key(lib, video, aliases).startswith("tv:"):
            continue                     # seriál z Objevuj má vlastní kartu (níž): ne dvě vedle sebe
        found = _catalogue_next_episode(lib, video, state)
        if found and found[0]["id"] not in state["watched"] and not state["resume"].get(found[0]["id"]):
            meta = lib.get_meta(video["meta_key"])
            card = api._video_card(found[0], meta, state)
            gap = _missing_between(video, found[0])
            note = "Další v katalogu, %d×%02d chybí" % gap if gap else "Další díl"
            card["subtitle"] = " · ".join(part for part in (note, card["subtitle"]) if part)
            card["menu"] = (card.get("menu") or []) + [{"title": "Nenabízet další díly", "target": api._target(
                "command", "next_up_hide", {"key": video["meta_key"]})}]
            entries.append({"time": video.get("last_played") or 0, "key": series_key(lib, video), "card": card,
                            "page": False})
    # Seriál z Objevuj: jedna karta s jeho plakátem, dokud se nedokouká poslední díl poslední řady.
    # Klepnutí pokračuje rozkoukaným dílem, jinak pustí další v pořadí (``discover_series_play``).
    latest = current_episodes(lib, state, aliases)   # díl, kterým každý seriál pokračuje
    for tmdb_id in _recent_series(lib):
        info = _title_info(lib, "tv", tmdb_id)
        if not info:
            continue
        key = "tv:%s" % tmdb_id
        card = _title_card("tv", info.get("id") or tmdb_id, info["title"], int(info.get("year") or 0),
                           info.get("poster") or "", info.get("orig") or "", state)
        page = card["target"]
        last = latest.get(key)
        episode = _episode_of(lib, last) if last else None
        place = "%d×%02d" % episode if episode else ""
        if last and last["id"] not in state["watched"]:
            # rozkoukaný i sotva puštěný díl: karta pustí právě ten (viz ``_series_rows``)
            card["subtitle"] = "Pokračovat · %s" % place if place else "Pokračovat ve sledování"
        else:
            card["subtitle"] = "Další díl po %s" % place if place else "Pokračovat ve sledování"
        card["target"] = api._target("play", "discover_series_play", dict(page["params"], resume=True))
        card["menu"] = [{"title": "Pokračovat ve sledování", "target": card["target"]},
                        {"title": "Otevřít řady a díly", "target": page},
                        favorite_item(state.get("favorites", {}), tmdb_favorite(
                            "tv", info.get("id") or tmdb_id, info["title"], int(info.get("year") or 0),
                            info.get("poster") or "", info.get("orig") or "")),
                        {"title": "Odebrat z Rozkoukaných", "target": api._target(
                            "command", "next_up_hide", {"tmdb": tmdb_id})}]
        # karta seriálu má přednost před kartou jeho rozkoukaného dílu (stejný klíč, o chlup později)
        played = (last.get("last_played") or 0) + 0.5 if last else 0
        entries.append({"time": played, "key": key, "card": card, "page": False})
    return entries[:limit]


def _series_done(lib, tmdb_id):
    """Dokoukaný poslední díl poslední řady: seriál z Rozkoukaných zmizí."""
    recent = [item for item in _recent_series(lib) if str(item) != str(tmdb_id)]
    lib.set_kv(RECENT_SERIES, json.dumps(recent))


def next_up_hide(params):
    """Seriál z řady „Další díly“ zmizí, dokud se z něj zase něco nepustí."""
    with api._library() as lib:
        if params.get("key"):
            lib.set_progress_hidden(str(params["key"]), True)
        elif params.get("tmdb"):
            recent = [item for item in _recent_series(lib) if str(item) != str(params["tmdb"])]
            lib.set_kv(RECENT_SERIES, json.dumps(recent))
        else:
            raise api.ApiError("Chybí seriál.")
    return {"message": "", "toast": "Seriál z Rozkoukaných zmizel; vrátí se, až si z něj zase něco pustíte."}


def search_titles(query):
    """Filmy a seriály z TMDB pro hledaný výraz; bez klíče TMDB nebo při chybě nic."""
    client = api._tmdb()
    if not client.enabled:
        return []
    try:
        items, _pages = client.search_titles(query)
    except TmdbError:
        return []
    return [item for item in items[:20] if isinstance(item, dict) and item.get("id")]


def title_rows(items, state, results):
    """Řady Filmy a Seriály z výsledků TMDB. ``results`` jsou soubory, které na stejný dotaz vrátilo
    Přehraj.to: titul, který mezi nimi je, dostane štítek a jde dopředu – je vidět hned, co se dá pustit."""
    parsed = [nameparser.parse(result["title"]) for result in results
              if isinstance(result, dict) and result.get("title")]
    rows = []
    for kind, name in (("movie", "Filmy"), ("tv", "Seriály")):
        listed = [item for item in items if (item.get("media_type") == "tv") == (kind == "tv")]
        available = {}
        for item in listed:
            names = search_results.aliases(item.get("title") or item.get("name") or "",
                                           item.get("original_title") or item.get("original_name") or "")
            date = item.get("release_date") or item.get("first_air_date") or ""
            year = int(date[:4]) if date[:4].isdigit() else 0
            if kind == "movie":
                count = len([entry for entry in parsed if search_results.filename_matches(entry, names, year, None, "movie")])
            else:
                count = len([entry for entry in parsed
                             if entry["kind"] == "episode" and search_results.normalize(entry["title"]) in names])
            if count:
                available["%s:%s" % (kind, item["id"])] = count
        listed.sort(key=lambda item: "%s:%s" % (kind, item["id"]) not in available)   # dostupné první, jinak pořadí TMDB
        marked = dict(state, available=available)
        cards = [_item_card(item, kind, marked) for item in listed]
        if cards:
            rows.append({"title": name, "items": cards})
    return rows


DEPARTMENTS = {"Acting": "herectví", "Directing": "režie", "Writing": "scénář", "Production": "produkce"}
PEOPLE_MAX = 8                   # tolik osob nejvýš v řadě Herci a režiséři
PERSON_PAGE = 20                 # tolik titulů filmografie na jedno načtení (a jedno ověřování dostupnosti)
PERSON_ROW = 15                  # tolik nejznámějších titulů osoby rovnou ve výsledcích hledání
# Vystoupení, která do filmografie nepatří: osoba hraje sama sebe, archivní záběry, neuvedená v titulcích
_SELF_RE = re.compile(r"\b(?:self|himself|herself|themselves|s[aá]m sebe|sama sebe)\b|archiv|uncredited|neuveden",
                      re.I)
_NOT_FICTION = {10767, 10763, 10764}   # žánry TMDB: talk show, zpravodajství, reality show
_DOCUMENTARY = 99


def _name_matches(name, query):
    """Odpovídá jméno hledanému výrazu? Každé hledané slovo musí být začátkem některého slova jména
    (bez ohledu na diakritiku): „sverak“ najde Svěráka, „tom han“ Toma Hankse, ale „avatar“ nikoho."""
    words = search_results.normalize(name).split()
    wanted = search_results.normalize(query).split()
    return bool(wanted) and all(any(word.startswith(part) for word in words) for part in wanted)


def _known_for(person, limit=2):
    """Nejznámější tituly osoby, jak je uvádí TMDB – ať je poznat, o koho jde."""
    titles = [(item.get("title") or item.get("name") or "").strip() for item in person.get("known_for") or []
              if isinstance(item, dict)]
    return [title for title in titles if title][:limit]


def find_people(query):
    """Osoby, které odpovídají hledanému výrazu, od nejznámější: ``[osoba z TMDB]``.

    TMDB vrací na jméno i desítky lidí, kteří se jen podobně jmenují nebo o nich nic neví. Zůstanou
    jen ti, jejichž jméno výrazu opravdu odpovídá (``_name_matches``) a kteří mají fotku nebo známé
    tituly; první je přesná shoda jména, pak podle oblíbenosti. Když jménu neodpovídá nikdo (TMDB
    hledá i v přezdívkách a přepisech), nechají se ti nejznámější z toho, co vrátilo."""
    client = api._tmdb()
    if not client.enabled:
        return []
    try:
        people, _pages = client.search_people(query)
    except TmdbError:
        return []
    people = [person for person in people if person.get("profile_path") or person.get("known_for")]
    matching = [person for person in people if _name_matches(person["name"], query)]
    if not matching:
        matching = [person for person in people if (person.get("popularity") or 0) >= 5]
    target = search_results.normalize(query)
    matching.sort(key=lambda person: (search_results.normalize(person["name"]) != target,
                                      -(person.get("popularity") or 0), person["name"]))
    return matching[:PEOPLE_MAX]


def _person_card(person):
    photo = person.get("profile_path") or ""
    department = person.get("known_for_department") or ""
    subtitle = " · ".join(part for part in (DEPARTMENTS.get(department, ""), ", ".join(_known_for(person))) if part)
    return api._card(
        person["name"], api._target("list", "discover_person",
                                    {"id": person["id"], "name": person["name"], "dept": department}, person["name"]),
        subtitle, IMG + "h632" + photo if isinstance(photo, str) and photo.startswith("/") else "",
        wide=not photo, icon="movies")


PERSON_QUERY_MIN = 4             # od tolika písmen se k osobě, která výrazu odpovídá, rovnou ukážou její tituly


def people_rows(query, state):
    """Řady pro hledání osob: ``(řady, osoba napřed)``. Řada Herci a režiséři a řada nejznámějších titulů
    osoby, kterou někdo nejspíš hledá: té, jejíž jméno výrazu přesně odpovídá, jinak nejznámější z těch,
    jejichž jménu výraz odpovídá (stačí příjmení: „forman“, „tarantino“). Hledá-li někdo režiséra nebo
    herce, chce jeho filmy – ne tituly, které mají to jméno v názvu, ani jen kartu osoby.

    ``osoba napřed``: výraz je přesně jméno osoby – její řady patří před tituly."""
    people = find_people(query)
    if not people:
        return [], False
    rows = [{"title": "Herci a režiséři", "items": [_person_card(person) for person in people]}]
    first = people[0]
    exact = search_results.normalize(first["name"]) == search_results.normalize(query)
    named = exact or (len(search_results.normalize(query).replace(" ", "")) >= PERSON_QUERY_MIN
                      and _name_matches(first["name"], query))
    if named:
        try:
            credits = _person_credits(first["id"], first.get("known_for_department") or "")
        except (TmdbError, api.ApiError):
            credits = []
        if credits:
            lead = credits[:PERSON_ROW * 2]
            # dostupnost, jak ji aplikace zná; co ještě nezná, se zařadí k ověření (příště už to ví)
            known = _person_known(lead, dict(state, checking=set(), unverified=0))
            _mark_known(state, known)

            def place(entry):
                record = known.get("%s:%s" % (_credit_kind(entry[1]), entry[1]["id"]))
                return 0 if record and (record["n"] or record["iv"]) else 2 if record else 1
            # co je k mání, jde dopředu, pak tituly, o kterých se to ještě neví; co k mání není, se neukazuje
            shown = sorted((entry for entry in lead if place(entry) < 2), key=place)[:PERSON_ROW]
            cards = [_credit_card(role, item, state) for role, item in shown]
            cards.append(api._card("Zobrazit vše", api._target(
                "list", "discover_person", {"id": first["id"], "name": first["name"],
                                            "dept": first.get("known_for_department") or ""}, first["name"]),
                "Co je k mání; seřadit podle roku nebo hodnocení", icon="all"))
            rows.append({"title": "%s – nejznámější tituly" % first["name"], "items": cards})
    return rows, exact


def _credit_kind(item):
    return "tv" if item.get("media_type") == "tv" else "movie"


def _credit_card(role, item, state):
    card = _item_card(item, _credit_kind(item), state)
    card["subtitle"] = " · ".join(part for part in (card["subtitle"], role) if part)
    return card


def _released(item):
    """Titul už byl uveden (má datum a to není v budoucnu)."""
    date = item.get("release_date") or item.get("first_air_date") or ""
    return bool(date) and date[:10] <= time.strftime("%Y-%m-%d")


def _real_role(item):
    """Je to skutečná role ve filmu nebo seriálu? Ne vystoupení v talk show, zpravodajství nebo reality
    show, ne „sám sebe“ v dokumentu, archivní záběry, role neuvedená v titulcích ani hostování
    v jediném dílu seriálu."""
    genres = set(item.get("genre_ids") or [])
    character = item.get("character") or ""
    if genres & _NOT_FICTION or _SELF_RE.search(character):
        return False
    if _DOCUMENTARY in genres and not character:
        return False
    if item.get("media_type") == "tv" and item.get("episode_count") == 1:
        return False
    return not item.get("video")


# Čím osoba je: podle toho se vybírají její tituly. (klíč, nadpis dlaždice, popisek dlaždice, do nadpisu výpisu)
PERSON_ROLES = (("acting", "Herecké role", "Tituly, ve kterých hraje", "herecké role"),
                ("directing", "Režie", "Tituly, které režíroval(a)", "režie"),
                ("writing", "Scénář a předlohy", "Tituly podle scénáře nebo předlohy", "scénář"))
_ROLE_OF = {"Acting": "acting", "Directing": "directing", "Writing": "writing"}
_SOURCE_JOBS = ("Novel", "Book", "Author", "Short Story", "Comic Book", "Graphic Novel", "Original Story")
ROLE_TILE_MIN = 3    # od tolika titulů má jiná role osoby ve výpisu vlastní dlaždici


def _guest(item):
    """Práce na jediném dílu seriálu (hostující režisér nebo scenárista): do filmografie nepatří."""
    return item.get("media_type") == "tv" and item.get("episode_count") == 1


def _person_roles(person_id):
    """Filmografie osoby rozdělená podle toho, co na titulu dělala: ``{"acting": [(role, titul)],
    "directing": […], "writing": […]}`` – jen uvedené tituly, skutečné role (``_real_role``) a žádné
    hostování na jediném dílu; v každé skupině od nejznámějšího titulu."""
    client = _tmdb()
    fiction = lambda item: not set(item.get("genre_ids") or []) & _NOT_FICTION   # noqa: E731

    def known(entry):
        item = entry[1]
        return (-(item.get("vote_count") or 0), -(item.get("popularity") or 0),
                item.get("release_date") or item.get("first_air_date") or "")

    roles = {
        "acting": [(item.get("character") or "", item) for item in client.acting_credits(person_id)
                   if _released(item) and _real_role(item)],
        "directing": [("režie", item) for item in client.directing_credits(person_id)
                      if _released(item) and fiction(item) and not _guest(item)],
        "writing": [("předloha" if item.get("job") in _SOURCE_JOBS else "scénář", item)
                    for item in client.writing_credits(person_id)
                    if _released(item) and fiction(item) and not _guest(item)],
    }
    return {name: sorted(credits, key=known) for name, credits in roles.items()}


def _person_role(roles, department="", role=""):
    """Kterou roli výpis ukáže: tu vyžádanou (``role``), jinak tu, kterou je osoba známá (``department``
    z TMDB: herec, režisér, scenárista), a když v ní nic nemá nebo je známá něčím jiným, tu, ve které
    má nejvíc titulů."""
    for wanted in (role, _ROLE_OF.get(department or "")):
        if wanted and roles.get(wanted):
            return wanted
    return max((name for name, _title, _note, _word in PERSON_ROLES), key=lambda name: len(roles.get(name) or []))


def _person_credits(person_id, department="", role=""):
    """Tituly osoby v jedné její roli (``_person_role``): ``[(role, titul)]`` od nejznámějšího.

    Dřív se míchaly herecké role s režií: ve výpisu režiséra byly i filmy, kde si jen zahrál, a u herce
    i ty, které režíroval. Ostatní role mají ve výpisu vlastní dlaždici (``discover_person``)."""
    roles = _person_roles(person_id)
    return roles[_person_role(roles, department, role)]


PERSON_SORTER = (("new", "Podle roku (nejnovější)"), ("rating", "Podle hodnocení"))
PERSON_VOTES = 30    # hodnocení od méně hlasujících nic neříká: takové tituly jdou při řazení až za ostatní
PERSON_TITLES = 200  # tolik titulů filmografie (od nejznámějších) se nejvýš prochází a ověřuje


def person_sorts(params):
    """Řazení filmografie osoby (dlaždice Seřadit)."""
    return sort_choices(params, PERSON_SORTER, PERSON_SORTER[0][0])


def _sorted_credits(credits, sort):
    """Filmografie podle roku uvedení (nejnovější napřed), nebo podle hodnocení."""
    if sort == "rating":
        return sorted(credits, key=lambda entry: ((entry[1].get("vote_count") or 0) >= PERSON_VOTES,
                                                  _percent(entry[1]), entry[1].get("vote_count") or 0), reverse=True)
    return sorted(credits, key=lambda entry: entry[1].get("release_date") or entry[1].get("first_air_date") or "",
                  reverse=True)


def _person_known(credits, state):
    """Co se ví o dostupnosti titulů filmografie; co se neví, zařadí k ověření na pozadí (po dávkách, od
    nejznámějších titulů – výpis se mezitím obnovuje a doplňuje). Stav je ve ``state["checking"]``
    a ``state["unverified"]`` jako u výpisů Objevuj. Vrací ``{"movie:11": záznam}``."""
    checking = state.setdefault("checking", set())
    state.setdefault("unverified", 0)
    now = time.time()
    with _VERIFY_LOCK:
        failed = dict(_VERIFY["failed"])
    known = {}
    for kind in ("movie", "tv"):
        items = [item for _role, item in credits if _credit_kind(item) == kind]
        if not items:
            continue
        with api._library() as lib:
            found = _known(lib, kind, [item["id"] for item in items])
        todo = [item for item in items if not _fresh(found, "%s:%s" % (kind, item["id"]))]
        if BACKGROUND:
            # co se nedávno ověřit nepovedlo, se chvíli nechává být (jinak by se výpis obnovoval donekonečna)
            ready = [item for item in todo if failed.get((kind, item["id"]), 0) <= now]
            unknown = [item for item in ready if "%s:%s" % (kind, item["id"]) not in found]
            stale = [item for item in ready if "%s:%s" % (kind, item["id"]) in found]
            # K ověření se zařadí celá filmografie najednou (ne jen první dávka): doběhne na pozadí,
            # i když se výpis mezitím zavře, a příště je hotová. Tituly hlouběji ve výpisu jdou pomaleji.
            batch = unknown[:VERIFY_QUEUE] + stale[:SORT_VERIFY]
            with _VERIFY_LOCK:
                _VERIFY.setdefault("far", set()).update((kind, item["id"]) for item in unknown[SORT_VERIFY:])
            pending = {"%s:%s" % key for key in _verify_later(kind, batch, state)}
            checking.update(key for key in pending if key not in found)
            checking.update("%s:%s" % (kind, item["id"]) for item in unknown[VERIFY_QUEUE:])   # přijdou na řadu
            state["rechecking"] = state.get("rechecking", 0) + len([key for key in pending if key in found])
        elif todo:
            found.update(_check_available(kind, todo, state) or {})
        state["unverified"] += len([item for item in todo if "%s:%s" % (kind, item["id"]) not in found
                                    and "%s:%s" % (kind, item["id"]) not in checking])
        _mark_known(state, found)
        known.update(found)
    return known


def discover_person(params):
    """Filmy a seriály jedné osoby (herce, režiséra), které jsou k mání na Přehraj.to nebo v iVysílání –
    nic jiného se neukazuje. Seřazené podle roku, nebo podle hodnocení (``sort``, dlaždice Seřadit).

    Výpis ukazuje tituly v jedné roli osoby (``_person_role``): u herce ty, ve kterých hraje, u režiséra
    ty, které režíroval. Kdo dělá víc věcí, má pro ostatní role dlaždici (``role`` v parametrech).

    Bere se celá očištěná filmografie (``_person_credits``) najednou: co se o dostupnosti ví, je vidět
    hned a správně seřazené; zbytek se ověřuje na pozadí a výpis se sám doplňuje (řádek dole říká,
    kolik titulů zbývá). Dřív se šlo po dvaceti titulech a dál se nedalo, dokud se neověřily."""
    person_id = int(params.get("id") or 0)
    if not person_id:
        raise api.ApiError("Chybí osoba.")
    offset = api._offset(params)
    sort = params.get("sort") if params.get("sort") in dict(PERSON_SORTER) else PERSON_SORTER[0][0]
    roles = _person_roles(person_id)
    current = _person_role(roles, params.get("dept") or "", params.get("role") or "")
    credits = roles[current][:PERSON_TITLES]
    with api._library() as lib:
        state = api._state(lib)
    known = _person_known(credits, state)
    found = _sorted_credits([(role, item) for role, item in credits if _there(known, _credit_kind(item), item)], sort)
    cards = [_credit_card(role, item, state) for role, item in found[offset:offset + PERSON_PAGE]]
    if offset == 0:
        base = {key: value for key, value in params.items() if key not in ("offset", "all")}
        tiles = []
        if found:
            tiles.append(api._card("Seřadit", {"type": "filter", "call": "person_sorts", "params": base},
                                   dict(PERSON_SORTER)[sort], icon="settings:search"))
        # osoba, která dělá víc věcí (herec a režisér, scenárista…): ostatní role mají vlastní výpis
        name = params.get("name") or ""
        for other, title, note, word in PERSON_ROLES:
            if other != current and len(roles[other]) >= ROLE_TILE_MIN:
                tiles.append(api._card(title, api._target(
                    "list", "discover_person", dict({key: value for key, value in base.items() if key != "sort"},
                                                    role=other), "%s – %s" % (name, word) if name else title),
                    note, icon="all"))
        cards = tiles + cards
    more = offset + PERSON_PAGE < len(found)
    following = {"call": "discover_person", "params": dict(params, offset=offset + PERSON_PAGE)} if more else None
    return dict(_checking_note(state), title=params.get("name") or "", items=cards, next=following,
                count=count_text(len(found), bool(state.get("checking"))),
                empty="Z filmů a seriálů této osoby teď není nic na Přehraj.to ani v iVysílání."
                if any(roles.values()) else "TMDB u této osoby neuvádí žádné filmy ani seriály.")


ACTIONS = {
    "favorites": favorites, "favorite_toggle": favorite_toggle,
    "discover": discover, "discover_years": discover_years, "discover_genres": discover_genres,
    "discover_sorts": discover_sorts, "discover_download_episode": discover_download_episode,
    "download_ahead": download_ahead, "discover_title": discover_title,
    "discover_season": discover_season, "discover_episode": discover_episode, "discover_check": discover_check,
    "play_next": play_next, "play_other": play_other, "play_wrong": play_wrong, "wrong_clear": wrong_clear, "title_csfd": title_csfd, "favorites_check": favorites_check,
    "discover_download_season": discover_download_season, "discover_filters": discover_filters,
    "discover_person": discover_person, "person_sorts": person_sorts, "discover_episode_play": discover_episode_play,
    "discover_movie_play": discover_movie_play, "discover_series_play": discover_series_play, "discover_row": discover_row, "discover_for_you": discover_for_you, "next_up_hide": next_up_hide,
}
