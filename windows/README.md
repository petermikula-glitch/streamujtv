# Promítárna pro Windows (přenosná verze)

Stejná aplikace jako na Android TV, jen v okně na počítači: Oblíbené, Rozkoukané, Objevuj se seznamem
filmů a seriálů na Přehraj.to, iVysílání, hledání, stránky titulů s verzemi, jazyk a kvalita (i jen pro
jeden titul), profily, stahování na disk, záloha a diagnostika.

**Bez instalace:** zip z vydání `win-v<verze>` rozbalit a spustit `Promitarna.exe`. Data (katalog,
nastavení, profily, stažená videa, zálohy) jsou ve složce `data` vedle programu, takže celou složku jde
přenést jinam (i na flashku). Do systému se nic nezapisuje.

## Jak je to udělané

| Část | Soubor | Co dělá |
| --- | --- | --- |
| Logika | `android/app/src/main/python/` a sdílené moduly ze složky `shared/` | **stejné soubory jako na televizi** (při sestavení se zkopírují do `build/logic`) |
| Server okna | `promitarna_win/server.py` | jen na `127.0.0.1`, s tajným klíčem v adrese (bez něj nevydá úvodní stránku ani nic nevykoná), jen pro požadavky s hlavičkou `Host` 127.0.0.1/localhost a jen soubory ze složky `ui`; `POST /api/<akce>` = `app_api.call` |
| Okno | `ui/index.html`, `ui/app.js`, `ui/style.css` | vykresluje obrazovky podle dat z logiky – cíle karet (`target.type`) jako `Navigator.kt` |
| Ikony a malby | `build_assets.py` | vektorové ikony Androidu → SVG, malby `drawable-nodpi` beze změny, ikona programu ze znaku loga (do `ui/assets`, negeneruje se do gitu) |
| Přehrávání | `promitarna_win/player.py` | přibalený **mpv**; pozice se ukládá do logiky (`progress_save`), po dokoukání `play_next` |
| Stahování | `promitarna_win/downloads.py` | totéž co `DownloadService` na televizi (navazování `.part`, titulky) |
| Plnění na pozadí | `promitarna_win/background.py` | totéž co `IndexService` na televizi: každých 5 minut a po změně nastavení `index_keepalive`; počítač mezitím neusne (nejvýš 10 h) |
| Spuštění | `promitarna_win/app.py`, `Promitarna.py` | okno přes pywebview (WebView2), jinak Edge v režimu aplikace; po zavření okna skončí celý proces i s mpv a Edge (nic nedrží soubory) |
| Aktualizace | `promitarna_win/updater.py` | program se sám zeptá GitHubu na vydání `win-v<verze>`, nabídne ho, stáhne zip, ověří otisk SHA-256, rozbalí a nová verze přepíše starou (viz níže) |
| Sestavení | `build.py`, workflow `windows.yml` | PyInstaller + mpv → `dist/Promitarna-<verze>-windows.zip` |

Během přehrávání: klávesa **M** v mpv film zmenší a v okně aplikace ukáže panel se zvukovou stopou,
titulky (i „Najít titulky (OpenSubtitles)…“), velikostí, barvou a pozadím titulků a nastavením zvuku;
změny se do mpv posílají hned přes IPC (`set_property`, `sub-add`, `af`), nový výstup zvuku přehrávání
spustí znovu na stejném místě.

Zvuk v mpv podle nastavení z televize (`subtitle_style`): výstup „předat soundbaru“ = `--audio-spdif`
(passthrough Dolby/DTS přes HDMI), „dekóduje aplikace“ = dekóduje mpv, „s tlumenými basy“ = filtr
`lowshelf`, „Stereo“ = `--audio-channels=stereo`; posun zvuku = `--audio-delay`; noční režim =
kompresor `acompressor` (stejné hodnoty jako `NightAudioProcessor`).
Dokud si uživatel výstup nezvolí, Windows verze nechává zvuk dekódovat mpv (`app_extras.AUDIO_OUTPUT_DEFAULT = "pcm"`
v `app.py`): předaný Dolby/DTS by z reproduktorů, sluchátek ani z monitoru přes HDMI nezazněl.

Hlavní nabídka je stále nahoře (sekce vedle sebe), obsah má celou šířku okna; dlaždice bez plakátu
(kategorie, nástroje) jsou na šířku přes celé okno. Každé heslo nabídky má rozbalovací podnabídku
(řady dané sekce s jejich položkami): myší najetím, klávesnicí šipkou dolů. Položky se šipkou › (stránky
a výpisy kategorií – roky, žánry) se rozbalují o úroveň dál, nejvýš do tří úrovní; jednotlivé filmy ne.
Obsah se načte z logiky při prvním najetí a pět minut se pamatuje. Nabídka se otevírá a přepíná se
zpožděním (přejetí myší nic neotevře, šikmý pohyb do podnabídky ji nezavře). Na hlubší obrazovce je
vlevo nahoře tlačítko Zpět.

Ovládání: myš (boční tlačítko Zpět funguje), nebo klávesnice – šipky, Enter, Esc nebo Backspace (zpět), podržený Esc (hlavní nabídka), klávesa Menu,
`m` nebo pravé tlačítko myši (nabídka karty), `/` (hledat). V mpv: mezerník, šipky, `#` zvuková stopa,
`j` titulky, `f` celá obrazovka, `q` konec, `m` panel se zvukem a titulky v okně aplikace,
`i` přeskočit znělku seriálu (poprvé `i` na jejím začátku a `i` na konci – pamatuje se pro celý seriál;
`Ctrl+i` ji zapomene).

## Aktualizace programu

Chvíli po spuštění se okno zeptá (`/local/update_check`), jestli vyšla novější verze; nejvýš jednou
za 12 hodin, ručně tlačítkem „Zkontrolovat aktualizace“ v Nastavení. Nabízí se jen soubor
`Promitarna-<verze>-windows.zip` z vydání `win-v<verze>` tohoto repozitáře, u kterého GitHub uvádí
otisk SHA-256 (`updater.newest`). Po potvrzení:

1. zip se stáhne do `data/aktualizace`, ověří se velikost a otisk a rozbalí se (jen soubory uvnitř
   složky `Promitarna`),
2. spustí se `Promitarna.exe` z rozbalené nové verze s příkazem `--instalovat <složka programu> <pid>`
   a starý program skončí,
3. nová verze počká, až starý program skončí, zkopíruje se přes něj (složka `data` zůstává) a spustí
   program z původního místa; zbytky v `data/aktualizace` se smažou při dalším spuštění.

Když se cokoli nepovede, starý program zůstává a důvod je v okně, případně v `data/aktualizace.log`;
zip jde vždy stáhnout a rozbalit ručně přes složku programu. Při spuštění ze zdrojů (vývoj) se
aktualizace jen oznámí a odkáže na stránku vydání. Kopírování a kontroly zipu jsou pokryté testy
(`tests/test_windows.py`); samotná výměna běžícího programu jde vyzkoušet jen ve Windows.

## Co tu není (oproti televizi)

- **Chráněné pořady iVysílání (DRM)** – podle zásad projektu se přehrávají jen vestavěným Widevine
  zařízení s Android TV; na počítači se pouštějí na webu iVysílání.
- Řada „Pokračovat ve sledování“ na domovské obrazovce.
- Výběr disku a přesun stažených souborů: složka pro stahování se zadává v Nastavení.

## Zkoušení a sestavení

```bash
python3 windows/build_assets.py                      # ikony a malby pro okno
PROMITARNA_DATA=/tmp/promitarna python3 windows/Promitarna.py   # spuštění ze zdrojů (i v Linuxu)
python3 -m pytest -q -p no:cacheprovider tests/test_windows.py
python windows/build.py C:\cesta\k\mpv                 # ve Windows: zip do windows/dist
```

Sestavení na GitHubu bere jen připnuté věci, aby se do zipu nedostalo nic, co nikdo nevybral:

- **mpv** – jeden konkrétní soubor (`MPV_FILE` ve workflow `windows.yml`) s kontrolním součtem
  `MPV_SHA256`. Stahuje se z vlastní kopie ve vydáních tohoto repozitáře (`mpv-<datum>`, vytvoří ji první
  sestavení na `main`), jinak ze SourceForge projektu mpv-player-windows nebo z vydání
  shinchiro/mpv-winbuild-cmake. Když součet nesedí, sestavení skončí chybou.
  Povýšení: stáhnout nové sestavení `mpv-x86_64-<datum>-git-<commit>.7z`, spočítat `sha256sum` a ve
  workflow změnit `MPV_DATE`, `MPV_FILE` a `MPV_SHA256` (všechny tři najednou).
- **PyInstaller, pywebview, Pillow** a vše, co si přitáhnou – přesné verze se součty
  v `requirements-build.txt` (instaluje se s `--require-hashes`). Jak soubor vytvořit znovu, je v jeho
  hlavičce.

Vydání: zvýšit `VERSION` v `promitarna_win/__init__.py`, popsat změny v `RELEASE_NOTES.md`; po sloučení
do `main` workflow sestaví zip a vydá ho jako `win-v<verze>` (vydání se neoznačí jako „nejnovější“ –
podle nejnovějšího vydání hledá aktualizace aplikace pro Android TV).
