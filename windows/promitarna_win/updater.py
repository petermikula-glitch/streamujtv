"""Aktualizace přenosné verze pro Windows: program si sám zjistí, že vyšla nová verze, a nainstaluje ji.

Jak to probíhá:

1. ``check`` se zeptá GitHubu na vydání ``win-v<verze>`` tohoto projektu. Nabídne jen soubor
   ``Promitarna-<verze>-windows.zip`` z vydání tohoto repozitáře (``SOURCE``), u kterého GitHub uvádí
   otisk SHA-256.
2. ``start`` zip stáhne do ``data/aktualizace``, ověří velikost a otisk a rozbalí ho vedle (jen soubory
   uvnitř složky ``Promitarna``; nic mimo ni).
3. ``apply`` spustí ``Promitarna.exe`` z rozbalené nové verze s příkazem ``--instalovat``. Starý program
   skončí; nový počká, až skončí, zkopíruje sám sebe přes starou složku (složka ``data`` zůstává, jak je)
   a spustí program z původního místa. Kopíruje se tedy v Pythonu, ne dávkou – cesty s diakritikou
   nevadí.

Když se cokoli nepovede, starý program zůstává, jak byl, a hlášení řekne proč; zip jde vždy stáhnout
a rozbalit ručně. Zbytky po aktualizaci (zip a rozbalená složka) uklidí ``cleanup`` při dalším spuštění.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import zipfile

RELEASES = "https://api.github.com/repos/petermikula-glitch/streamujtv/releases?per_page=30"
# aktualizace se bere jen z vydání tohoto repozitáře (stejně jako u aplikace pro Android TV)
SOURCE = "https://github.com/petermikula-glitch/streamujtv/releases/download/"
PAGE = "https://github.com/petermikula-glitch/streamujtv/releases"
TAG = "win-v"
FOLDER = "Promitarna"            # složka programu uvnitř zipu
PROGRAM = "Promitarna.exe"
INSTALL = "--instalovat"         # příkaz pro novou verzi: ``Promitarna.exe --instalovat <cílová složka> <číslo procesu>``
CHECK_EVERY = 12 * 3600          # s: na novou verzi se program ptá nejvýš jednou za tuto dobu
TIMEOUT = 20
MAX_SIZE = 400 * 1024 * 1024     # větší zip než tohle Promítárna není
WAIT_FOR_OLD = 60                # s: tak dlouho nová verze čeká, než starý program skončí a pustí soubory
KEEP = ("data",)                 # co se ve složce programu při aktualizaci nepřepisuje


class UpdateError(Exception):
    pass


def version_key(text):
    """„0.1.15“ → (0, 1, 15): verze se porovnávají po číslech, ne jako text."""
    parts = []
    for part in str(text or "").split("."):
        digits = "".join(char for char in part if char.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts)


def newest(releases, current):
    """Nejnovější vydání Windows verze novější než ``current``:
    ``{"version", "url", "size", "sha256", "notes"}``, nebo ``None``."""
    best = None
    for release in releases if isinstance(releases, list) else []:
        if not isinstance(release, dict) or release.get("draft") or release.get("prerelease"):
            continue
        tag = str(release.get("tag_name") or "")
        if not tag.startswith(TAG):
            continue
        version = tag[len(TAG):]
        if version_key(version) <= version_key(current):
            continue
        wanted = "Promitarna-%s-windows.zip" % version
        asset = next((item for item in release.get("assets") or []
                      if isinstance(item, dict) and item.get("name") == wanted), None)
        if not asset:
            continue
        url = str(asset.get("browser_download_url") or "")
        digest = str(asset.get("digest") or "")
        size = int(asset.get("size") or 0)
        # jen soubor z vydání tohoto repozitáře, se známým otiskem a rozumnou velikostí
        if not url.startswith(SOURCE) or not (digest.startswith("sha256:") and len(digest) == 71) \
                or not 0 < size <= MAX_SIZE:
            continue
        if best is None or version_key(version) > version_key(best["version"]):
            best = {"version": version, "url": url, "size": size, "sha256": digest[7:].lower(),
                    "notes": str(release.get("body") or "").strip()[:1200]}
    return best


def _fetch_releases(current):
    request = urllib.request.Request(RELEASES, headers={
        "User-Agent": "Promitarna-Windows/%s" % (current or "0"), "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def _open(url, current):
    request = urllib.request.Request(url, headers={"User-Agent": "Promitarna-Windows/%s" % (current or "0")})
    return urllib.request.urlopen(request, timeout=TIMEOUT)


def extract(archive, target):
    """Rozbalí zip nové verze do ``target``: jen soubory uvnitř složky ``Promitarna`` (žádné cesty ven),
    a jen když v něm program opravdu je. Vrací složku s rozbaleným programem."""
    root = os.path.realpath(target)
    with zipfile.ZipFile(archive) as source:
        names = source.namelist()
        if FOLDER + "/" + PROGRAM not in names:
            raise UpdateError("Stažený soubor není Promítárna pro Windows.")
        for info in source.infolist():
            name = info.filename
            parts = name.split("/")
            if name.startswith("/") or "\\" in name or ":" in name or ".." in parts or parts[0] != FOLDER:
                raise UpdateError("Stažený soubor má neočekávaný obsah (%s)." % name[:80])
            path = os.path.realpath(os.path.join(root, *parts))
            if os.path.commonpath([root, path]) != root:
                raise UpdateError("Stažený soubor má neočekávaný obsah (%s)." % name[:80])
            if name.endswith("/"):
                os.makedirs(path, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with source.open(info) as data, open(path, "wb") as output:
                shutil.copyfileobj(data, output, 1024 * 1024)
    return os.path.join(root, FOLDER)


def _wait_for(pid, seconds):
    """Počká, až proces ``pid`` skončí (Windows); jinde a při potížích jen chvíli počká – kopírování
    si na zamčené soubory umí počkat samo."""
    if sys.platform != "win32" or not pid:
        return
    try:
        import ctypes
        synchronize = 0x00100000
        handle = ctypes.windll.kernel32.OpenProcess(synchronize, False, int(pid))
        if handle:
            ctypes.windll.kernel32.WaitForSingleObject(handle, int(seconds * 1000))
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        time.sleep(2)


def copy_over(source, target, patience=WAIT_FOR_OLD, pause=0.5):
    """Zkopíruje novou verzi (``source``) přes starou (``target``); ``KEEP`` v cíli nechává být.
    Soubor, který starý program ještě drží, se zkouší znovu (celkem nejdéle ``patience`` sekund)."""
    deadline = time.time() + patience
    for root, dirs, files in os.walk(source):
        relative = os.path.relpath(root, source)
        if relative == ".":
            dirs[:] = [name for name in dirs if name not in KEEP]
            relative = ""
        os.makedirs(os.path.join(target, relative), exist_ok=True)
        for name in files:
            origin, final = os.path.join(root, name), os.path.join(target, relative, name)
            while True:
                try:
                    shutil.copy2(origin, final)
                    break
                except OSError:
                    if time.time() >= deadline:
                        raise
                    time.sleep(pause)


def install(target, pid=0, source=None, launch=True):
    """Běží v NOVÉ verzi (spuštěné z rozbalené složky): počká na konec starého programu, zkopíruje se
    přes něj a spustí program z původního místa. Vrací 0, nebo 1 při chybě (ta je v ``data/aktualizace.log``)."""
    source = source or os.path.dirname(os.path.abspath(sys.executable))
    code = 0
    try:
        if os.path.realpath(source) == os.path.realpath(target):
            raise UpdateError("nová verze běží ze složky, kterou má přepsat")
        if not os.path.isfile(os.path.join(source, PROGRAM)):
            raise UpdateError("ve složce nové verze chybí %s" % PROGRAM)
        _wait_for(pid, WAIT_FOR_OLD)
        copy_over(source, target)
    except Exception as error:   # cokoli se pokazí, musí být vidět – a starý program se zkusí spustit
        code = 1
        try:
            os.makedirs(os.path.join(target, "data"), exist_ok=True)
            with open(os.path.join(target, "data", "aktualizace.log"), "a", encoding="utf-8") as log:
                log.write("%s Aktualizace se nepovedla: %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), error))
        except OSError:
            pass
    program = os.path.join(target, PROGRAM)
    if launch and os.path.isfile(program):
        _detached([program], target)
    return code


def _detached(command, cwd):
    """Spustí program tak, aby běžel dál i po konci tohoto procesu."""
    flags = 0
    if sys.platform == "win32":
        flags = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    return subprocess.Popen(command, cwd=cwd, close_fds=True, creationflags=flags,
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


class Updater(object):
    """Stav aktualizace pro okno programu. ``status()`` vrací:
    ``{"state": "idle" | "available" | "downloading" | "ready" | "failed", "current", "version", "notes",
    "size", "done", "error", "auto"}`` – ``auto`` říká, jestli se umí nainstalovat sama (sestavený
    program ve Windows); jinak okno nabídne stránku vydání."""

    def __init__(self, program_dir, data_dir, current, frozen, fetch=None, opener=None):
        self.program_dir = program_dir
        self.work = os.path.join(data_dir, "aktualizace")
        self.memory = os.path.join(self.work, "stav.json")
        self.current = current
        self.auto = bool(frozen) and sys.platform == "win32"
        self.fetch = fetch or _fetch_releases
        self.opener = opener or _open
        self.lock = threading.Lock()
        self.offer = None
        self.state = "idle"
        self.done = 0
        self.error = ""
        self.thread = None
        self.ready_dir = ""

    def status(self):
        offer = self.offer or {}
        return {"state": self.state, "current": self.current, "version": offer.get("version", ""),
                "notes": offer.get("notes", ""), "size": offer.get("size", 0), "done": self.done,
                "error": self.error, "auto": self.auto, "page": PAGE}

    def _remembered(self):
        try:
            with open(self.memory, encoding="utf-8") as source:
                data = json.load(source)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _remember(self, offer):
        try:
            os.makedirs(self.work, exist_ok=True)
            with open(self.memory, "w", encoding="utf-8") as target:
                json.dump({"checked": int(time.time()), "offer": offer}, target)
        except OSError:
            pass

    def check(self, force=False):
        """Je novější verze? Bez ``force`` se GitHubu ptá nejvýš jednou za ``CHECK_EVERY`` (mezitím platí,
        co zjistil naposledy) a potíže se sítí mlčky přejde; s ``force`` je ohlásí."""
        with self.lock:
            if self.state in ("downloading", "ready"):
                return self.status()
            saved = self._remembered()
            fresh = time.time() - int(saved.get("checked") or 0) < CHECK_EVERY
            if force or not fresh:
                try:
                    offer = newest(self.fetch(self.current), self.current)
                    self._remember(offer)
                except Exception as error:   # síť, omezení dotazů, nečekaná odpověď
                    if force:
                        self.state, self.error = "failed", "Novou verzi se nepodařilo ověřit: %s" % error
                        return self.status()
                    offer = saved.get("offer")
            else:
                offer = saved.get("offer")
            # zapamatovaná nabídka platí, jen dokud je opravdu novější (po aktualizaci už není)
            if not isinstance(offer, dict) or version_key(offer.get("version")) <= version_key(self.current) \
                    or not str(offer.get("url") or "").startswith(SOURCE):
                offer = None
            self.offer = offer
            self.state, self.error = ("available" if offer else "idle"), ""
            return self.status()

    def start(self):
        """Začne stahovat nabídnutou verzi (na pozadí); průběh říká ``status()``."""
        with self.lock:
            if not self.offer or self.state == "downloading":
                return self.status()
            if not self.auto:
                self.state, self.error = "failed", "Tahle verze se neumí nainstalovat sama – stáhněte zip ze stránky vydání."
                return self.status()
            self.state, self.done, self.error = "downloading", 0, ""
            self.thread = threading.Thread(target=self._download, args=(dict(self.offer),), name="aktualizace")
            self.thread.daemon = True
            self.thread.start()
            return self.status()

    def _download(self, offer):
        try:
            self.ready_dir = self.fetch_and_unpack(offer)
            self.state = "ready"
        except Exception as error:
            self.error = str(error) if isinstance(error, UpdateError) else "Stažení se nepovedlo: %s" % error
            self.state = "failed"

    def fetch_and_unpack(self, offer):
        """Stáhne zip, ověří velikost a otisk a rozbalí ho; vrací složku s novou verzí."""
        cleanup(self.work, keep=("stav.json",))
        os.makedirs(self.work, exist_ok=True)
        archive = os.path.join(self.work, "Promitarna-%s-windows.zip" % offer["version"])
        digest = hashlib.sha256()
        self.done = 0
        with self.opener(offer["url"], self.current) as response, open(archive, "wb") as target:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                self.done += len(chunk)
                if self.done > MAX_SIZE or (offer["size"] and self.done > offer["size"]):
                    raise UpdateError("Stažený soubor je větší, než má být.")
                digest.update(chunk)
                target.write(chunk)
        if offer["size"] and self.done != offer["size"]:
            raise UpdateError("Stažení se přerušilo (soubor není celý). Zkuste to znovu.")
        if digest.hexdigest() != offer["sha256"]:
            os.remove(archive)
            raise UpdateError("Stažený soubor neodpovídá otisku z GitHubu – aktualizace se neprovede.")
        folder = extract(archive, os.path.join(self.work, "nova"))
        os.remove(archive)
        return folder

    def apply(self):
        """Spustí instalaci z rozbalené nové verze; volající pak ukončí tento program."""
        with self.lock:
            program = os.path.join(self.ready_dir or "", PROGRAM)
            if self.state != "ready" or not os.path.isfile(program):
                return False
            try:
                _detached([program, INSTALL, self.program_dir, str(os.getpid())], self.ready_dir)
            except OSError as error:
                self.state, self.error = "failed", "Instalaci se nepodařilo spustit: %s" % error
                return False
            return True


def cleanup(work, keep=("stav.json",)):
    """Smaže zbytky po aktualizaci (zip, rozbalená složka). Co zrovna nejde (ještě běží instalace),
    zůstane do příště."""
    if not os.path.isdir(work):
        return
    for name in os.listdir(work):
        if name in keep:
            continue
        path = os.path.join(work, name)
        try:
            if os.path.isdir(path):
                shutil.rmtree(path, ignore_errors=True)
            else:
                os.remove(path)
        except OSError:
            pass
