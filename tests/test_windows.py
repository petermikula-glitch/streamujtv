"""Windows verze (``windows/``): server okna, přehrávač mpv a stahování – bez Windows a bez mpv.

Okno samo (JavaScript) se tu nezkouší; jeho vstupy a výstupy jsou stejné akce logiky jako na televizi,
které zkouší ``test_app_api.py``. Tady jde o to, co je ve Windows verzi navíc.
"""

import http.server
import json
import os
import socket
import sys
import textwrap
import threading
import time
import urllib.request

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "windows"))


class FakeApi(object):
    """Logika aplikace naoko: zapisuje, co se volalo, a vrací připravené odpovědi."""

    def __init__(self, answers=None):
        self.calls = []
        self.answers = answers or {}

    def call(self, action, params_json="{}"):
        params = json.loads(params_json)
        self.calls.append((action, params))
        answer = self.answers.get(action)
        if callable(answer):
            answer = answer(params)
        return json.dumps({"ok": True, "data": answer if answer is not None else {}})


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # jiné testy mění výchozí urlopen


def _get(url):
    return OPENER.open(url, timeout=5)


def _post(url, path, token, params):
    request = urllib.request.Request(url.split("/?")[0] + path, data=json.dumps(params).encode("utf-8"),
                                     headers={"Content-Type": "application/json", "X-Token": token or ""})
    try:
        with OPENER.open(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read().decode("utf-8"))


@pytest.fixture
def served(tmp_path):
    from promitarna_win.server import Backend, serve
    ui = tmp_path / "ui"
    ui.mkdir()
    (ui / "index.html").write_text('<script>window.TOKEN = "__TOKEN__";</script>', encoding="utf-8")
    (ui / "app.js").write_text("// okno", encoding="utf-8")
    api = FakeApi({"home": {"sections": []}})
    opened = []
    backend = Backend(api, None, None, str(ui))
    server, url = serve(backend)
    import promitarna_win.server as module
    original = module.webbrowser.open
    module.webbrowser.open = opened.append
    yield backend, url, api, opened
    module.webbrowser.open = original
    server.shutdown()


def test_server_serves_the_window_and_calls_the_logic_only_with_the_token(served):
    backend, url, api, opened = served
    with _get(url) as response:            # adresa okna nese klíč
        assert backend.token in response.read().decode("utf-8")
    with pytest.raises(urllib.error.HTTPError):
        _get(url.split("?")[0])            # bez klíče se okno neukáže
    with _get(url.split("/?")[0] + "/ui/app.js") as response:
        assert response.read() == b"// okno"
    with pytest.raises(urllib.error.HTTPError):
        _get(url.split("/?")[0] + "/ui/../tests/x")   # mimo složku okna nic
    assert _post(url, "/api/home", "spatny", {})[0] == 403                 # jiná stránka v prohlížeči neprojde
    status, answer = _post(url, "/api/home", backend.token, {"x": 1})
    assert status == 200 and answer == {"ok": True, "data": {"sections": []}} and api.calls == [("home", {"x": 1})]
    _post(url, "/local/open", backend.token, {"url": "file:///C:/Windows"})   # otevře se jen webová adresa
    _post(url, "/local/open", backend.token, {"url": "https://www.youtube.com/watch?v=abc"})
    assert opened == ["https://www.youtube.com/watch?v=abc"]
    before = backend.alive
    time.sleep(0.01)
    _post(url, "/local/alive", backend.token, {})
    assert backend.alive > before                                          # okno se hlásí, že je otevřené
    assert _post(url, "/local/quit", backend.token, {})[1]["ok"] and backend.quit.is_set()


def test_mpv_command_line_follows_the_audio_settings():
    from promitarna_win.player import build_args, NIGHT_FILTER
    stream = {"url": "https://cdn.example/v.mkv", "title": "Pelíšky", "subtitles": ["https://cdn.example/cz.srt"],
              "headers": {"User-Agent": "Promitarna/1"}}
    args = build_args("mpv", stream, 125.6, {"mode": "auto", "delay_ms": 100}, "/tmp/ipc")
    assert args[0] == "mpv" and args[-2:] == ["--", stream["url"]] and "--start=125" in args
    assert "--user-agent=Promitarna/1" in args and "--sub-file=https://cdn.example/cz.srt" in args
    assert "--audio-spdif=ac3,eac3,dts,dts-hd,truehd" in args             # předat soundbaru
    assert "--audio-delay=-0.100" in args                                  # zvuk ze soundbaru zní později
    assert "--input-ipc-server=/tmp/ipc" in args
    night = build_args("mpv", stream, 0, {"mode": "auto", "night": True})
    assert "--af-append=@noc:%s" % NIGHT_FILTER in night and not any(arg.startswith("--audio-spdif") for arg in night)
    assert not any(arg.startswith("--start") for arg in night)
    assert "--audio-channels=stereo" in build_args("mpv", stream, 0, {"mode": "stereo"})
    live = build_args("mpv", dict(stream, live=True), 300, {})
    assert not any(arg.startswith("--start") for arg in live)              # živé vysílání od živého okraje
    # vzhled titulků a zvuk/titulky naposledy zvolené u titulu
    styled = build_args("mpv", dict(stream, tracks={"key": "movie:11", "audio": "en", "subs": "off"}), 0, {},
                        style={"scale": 1.3, "rgb": "#FFE94D", "background": "shade"}, input_conf="/tmp/in.conf")
    assert "--sub-scale=1.30" in styled and "--sub-color=#FFE94D" in styled
    assert "--sub-border-style=background-box" in styled and "--sub-back-color=0.0/0.0/0.0/0.55" in styled
    assert "--alang=en,eng,cs,cze,ces,sk,slk,slo" in styled and "--sid=no" in styled
    assert "--input-conf=/tmp/in.conf" in styled
    czech = build_args("mpv", dict(stream, tracks={"audio": "", "subs": "sk"}), 0, {})
    assert "--slang=sk,slk,slo,cs,cze,ces,sk,slk,slo" in czech and "--sub-border-style=background-box" in czech


FAKE_MPV = textwrap.dedent('''
    import json, socket, sys, time
    path = [arg.split("=", 1)[1] for arg in sys.argv if arg.startswith("--input-ipc-server=")][0]
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    connection, _ = server.accept()
    stream = connection.makefile("rwb", buffering=0)
    for _ in range(3):
        stream.readline()                       # observe_property × 3
    def send(name, value):
        stream.write((json.dumps({"event": "property-change", "name": name, "data": value}) + "\\n").encode())
    send("duration", 1200.0)
    for position in (300.0, 610.5):
        send("time-pos", position)
        time.sleep(1.3)
    connection.close()
''')


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="náhradní mpv potřebuje unixový soket")
def test_player_saves_progress_and_reports_the_end(tmp_path):
    from promitarna_win.player import Player
    script = tmp_path / "fake_mpv.py"
    script.write_text(FAKE_MPV, encoding="utf-8")
    launcher = tmp_path / "mpv"
    launcher.write_text("#!/bin/sh\nexec %s %s \"$@\"\n" % (sys.executable, script), encoding="utf-8")
    launcher.chmod(0o755)
    saved = []
    player = Player(lambda action, params: saved.append((action, params)), str(launcher))
    state = player.start({"url": "https://cdn.example/v.mkv", "track": "1:pelisky:01", "choice": "movie:11",
                          "title": "Pelíšky"}, 300)
    assert state["playing"] and state["choice"] == "movie:11"
    for _ in range(100):
        if player.status().get("finished"):
            break
        time.sleep(0.1)
    status = player.status()
    assert status["finished"] and not status["playing"] and not status["ended"]   # skončil uprostřed
    assert saved and all(action == "progress_save" for action, _params in saved)
    last = saved[-1][1]
    assert last["track"] == "1:pelisky:01" and last["position"] == 610.5 and last["total"] == 1200.0
    assert not last["ended"]


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="náhradní mpv potřebuje unixový soket")
def test_next_episode_button_counts_the_episode_as_watched(tmp_path):
    # „Další díl“ v panelu: přehrávání skončí a díl se uloží jako dokoukaný (jako na televizi)
    from promitarna_win.player import Player
    script = tmp_path / "fake_mpv.py"
    script.write_text(FAKE_MPV.replace("time.sleep(1.3)", "time.sleep(5)"), encoding="utf-8")
    launcher = tmp_path / "mpv"
    launcher.write_text("#!/bin/sh\nexec %s %s \"$@\"\n" % (sys.executable, script), encoding="utf-8")
    launcher.chmod(0o755)
    saved = []
    player = Player(lambda action, params: saved.append((action, params)), str(launcher))
    player.start({"url": "https://cdn.example/d.mkv", "track": "2:archa:02", "choice": "tv:77:1:2",
                  "title": "Archa 1×02", "episode": True}, 0)
    for _ in range(50):
        if player.status().get("position"):
            break
        time.sleep(0.1)
    player.finish()
    for _ in range(100):
        if player.status().get("finished"):
            break
        time.sleep(0.1)
    assert player.status()["ended"]
    last = saved[-1][1]
    assert last["ended"] and last["position"] == last["total"] == 1200.0


def test_downloads_resume_a_partial_file_and_report_to_the_logic(tmp_path):
    from promitarna_win.downloads import Downloads
    payload = b"x" * 300000

    class Files(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            start = 0
            if self.headers.get("Range"):
                start = int(self.headers["Range"].split("=")[1].split("-")[0])
                self.send_response(206)
            else:
                self.send_response(200)
            body = payload[start:] if self.path == "/v.mp4" else b"1\n00:00:01,000 --> 00:00:02,000\nAhoj\n"
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    files = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Files)
    threading.Thread(target=files.serve_forever, daemon=True).start()
    base = "http://127.0.0.1:%d" % files.server_address[1]
    target = tmp_path / "Pelisky.mp4"
    (tmp_path / "Pelisky.mp4.part").write_bytes(payload[:100000])           # rozpracované z minula
    jobs = [{"vid": "1:pelisky:01", "title": "Pelíšky", "url": base + "/v.mp4", "headers": {}, "path": str(target),
             "part": str(target) + ".part", "total": 0,
             "subtitles": [{"url": base + "/cz.srt", "path": str(tmp_path / "Pelisky.1.srt")}]}]
    calls = []

    def call(action, params):
        calls.append(action)
        if action == "settings_get":
            return {"download_dir": str(tmp_path)}
        if action == "download_next":
            return jobs.pop(0) if jobs else {"vid": ""}
        if action == "download_finish":
            calls.append(params)
        return {}

    downloads = Downloads(call, str(tmp_path / "jinde"))
    downloads.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    downloads._run()
    files.shutdown()
    assert target.read_bytes() == payload and not os.path.exists(str(target) + ".part")   # navázalo, celé
    finish = calls[calls.index("download_finish") + 1]
    assert finish["size"] == len(payload) and finish["subtitles"] == [str(tmp_path / "Pelisky.1.srt")]
    assert "Staženo: Pelíšky" == downloads.message


def test_vector_icons_become_svg(tmp_path):
    sys.path.insert(0, os.path.join(ROOT, "windows"))
    import build_assets
    names = build_assets.build(str(tmp_path))
    assert "ic_tile_help" in names["icons"] and "logo.png" in names["art"]
    svg = (tmp_path / "ic_tile_help.svg").read_text(encoding="utf-8")
    assert svg.startswith("<svg") and 'stroke="currentColor"' in svg and "<path" in svg
    assert json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8")) == names


def test_background_listing_is_restarted_regularly_and_after_new_settings(served):
    """Plnění seznamu na pozadí: když se po otevření okna nerozběhlo (chybělo přihlášení), spustí se
    po změně nastavení a pak se pravidelně obnovuje – jako služba IndexService na televizi."""
    from promitarna_win.background import Keeper
    backend, url, api, _opened = served
    api.answers["index_keepalive"] = {"active": True}
    keeper = Keeper(backend.call, check_every=30, first_check=30)
    backend.keeper = keeper
    keeper.start()
    try:
        _post(url, "/api/home", backend.token, {})              # obyčejná akce nic nespouští
        time.sleep(0.2)
        assert [call for call in api.calls if call[0] == "index_keepalive"] == []
        _post(url, "/api/settings_set", backend.token, {"tmdb_key": "x"})
        for _ in range(50):
            if keeper.active:
                break
            time.sleep(0.05)
        assert keeper.active and ("index_keepalive", {}) in api.calls
    finally:
        keeper.stop()
        keeper.thread.join(2)
    assert not keeper.thread.is_alive()


def test_program_ends_soon_after_the_browser_window_is_closed(served):
    """Okno v Edge/prohlížeči ohlásí zavření: program skončí hned (nedrží soubory ve složce), ale
    obnovená stránka, která se zase ozve, ho neukončí."""
    from promitarna_win.app import CLOSE_GRACE, window_open
    backend, url, _api, _opened = served
    now = time.time()
    backend.alive = now - 1
    assert window_open(backend, now)
    assert _post(url, "/local/closed", backend.token, {})[1]["ok"]
    closed = backend.closed
    assert window_open(backend, closed + 1)                         # chvíli se čeká (obnovení stránky)
    assert not window_open(backend, closed + CLOSE_GRACE + 0.1)     # nikdo se neozval → konec
    backend.alive = closed + 0.5                                    # obnovená stránka se ozvala
    assert window_open(backend, closed + CLOSE_GRACE + 0.1)
    assert not window_open(backend, backend.alive + 60)             # okno se dlouho nehlásí → konec


FAKE_MPV_PANEL = textwrap.dedent("""
    import json, socket, sys, time
    path = [arg.split("=", 1)[1] for arg in sys.argv if arg.startswith("--input-ipc-server=")][0]
    log = open(sys.argv[-1], "a")                # adresa videa = soubor se záznamem příkazů
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    connection, _ = server.accept()
    stream = connection.makefile("rwb", buffering=0)
    def send(message):
        stream.write((json.dumps(message) + "\\n").encode())
    send({"event": "client-message", "args": ["promitarna-menu"]})          # uživatel stiskl M
    tracks = [{"id": 1, "type": "audio", "lang": "cze", "title": "Dabing", "demux-channel-count": 6,
               "codec": "ac3", "selected": True},
              {"id": 2, "type": "audio", "lang": "eng", "selected": False},
              {"id": 1, "type": "sub", "lang": "cze", "external": True, "selected": False},
              {"id": 1, "type": "video", "selected": True}]
    for line in stream:
        message = json.loads(line.decode())
        command = message.get("command") or []
        log.write(json.dumps(command) + "\\n")
        log.flush()
        if command and command[0] == "quit":
            break
        if "request_id" in message:
            data = tracks if command[:2] == ["get_property", "track-list"] else None
            send({"request_id": message["request_id"], "error": "success", "data": data})
""")


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="náhradní mpv potřebuje unixový soket")
def test_player_panel_switches_tracks_and_subtitle_style(tmp_path):
    """Panel během přehrávání (klávesa M): stopy z mpv, přepnutí, vzhled titulků, posun zvuku, titulky ze souboru."""
    from promitarna_win.player import Player
    script = tmp_path / "fake_mpv.py"
    script.write_text(FAKE_MPV_PANEL, encoding="utf-8")
    log = tmp_path / "commands.log"
    log.write_text("", encoding="utf-8")      # „přehrávaný soubor“ musí existovat (jinak ho přehrávač neotevře)
    launcher = tmp_path / "mpv"
    launcher.write_text("#!/bin/sh\nexec %s %s \"$@\"\n" % (sys.executable, script), encoding="utf-8")
    launcher.chmod(0o755)
    player = Player(lambda action, params: None, str(launcher), conf_dir=str(tmp_path / "data"))
    player.start({"url": str(log), "track": "1:pelisky:01", "title": "Pelíšky"}, 0, {}, {"scale": 1.0})
    for _ in range(50):
        if player.ipc is not None and player.status().get("menu"):
            break
        time.sleep(0.1)
    assert player.status()["menu"] == 1                                    # stisk M se dostal do aplikace
    conf = (tmp_path / "data" / "mpv-input.conf").read_text(encoding="utf-8")
    assert "m script-message promitarna-menu" in conf
    tracks = player.tracks()
    assert [track["title"] for track in tracks["audio"]] == ["Dabing · CZE · 6 kanálů · ac3", "ENG"]
    assert tracks["audio"][0]["selected"] and tracks["subs"][0]["title"] == "CZE · ze souboru"
    assert player.select("audio", 2) and player.select("subs", "no")
    assert player.style({"scale": 1.6, "rgb": "#FFE94D", "background": "outline"})
    player.audio_delay(150)
    assert player.add_subtitles("/tmp/cz.srt") and player.show(False)
    player.stop()
    commands = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert ["set_property", "aid", 2] in commands and ["set_property", "sid", "no"] in commands
    assert ["set_property", "sub-scale", "1.60"] in commands and ["set_property", "sub-color", "#FFE94D"] in commands
    assert ["set_property", "sub-border-style", "outline-and-shadow"] in commands
    assert ["set_property", "audio-delay", -0.15] in commands
    assert ["sub-add", "/tmp/cz.srt", "select"] in commands
    assert ["set_property", "window-minimized", True] in commands


FAKE_MPV_INTRO = textwrap.dedent("""
    import json, socket, sys, time
    path = [arg.split("=", 1)[1] for arg in sys.argv if arg.startswith("--input-ipc-server=")][0]
    log = open(sys.argv[-1], "a")                # adresa videa = soubor se záznamem příkazů
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    server.listen(1)
    connection, _ = server.accept()
    stream = connection.makefile("rwb", buffering=0)
    def send(message):
        stream.write((json.dumps(message) + "\\n").encode())
    # co divák postupně mačká: (čas ve videu, klávesa) – další stisk až po odpovědi na ten předchozí
    presses = [(42.4, "promitarna-intro"), (107.9, "promitarna-intro"), (40.0, "promitarna-intro"),
               (300.0, "promitarna-intro"), (310.0, "promitarna-intro-forget"), (5.0, "promitarna-intro")]
    def press():
        if presses:
            position, name = presses.pop(0)
            send({"event": "property-change", "name": "time-pos", "data": position})
            send({"event": "client-message", "args": [name]})
    send({"event": "property-change", "name": "duration", "data": 1200.0})
    press()
    for line in stream:
        message = json.loads(line.decode())
        command = message.get("command") or []
        if command and command[0] == "quit":
            break
        if "request_id" in message:
            send({"request_id": message["request_id"], "error": "success", "data": None})
        if command and command[0] in ("show-text", "seek"):
            log.write(json.dumps(command) + "\\n")
            log.flush()
            press()
""")


@pytest.mark.skipif(not hasattr(socket, "AF_UNIX"), reason="náhradní mpv potřebuje unixový soket")
def test_intro_key_marks_the_intro_once_and_then_skips_it(tmp_path):
    """Klávesa I v mpv: poprvé označí začátek a konec znělky (uloží se pro seriál), pak ji přeskakuje;
    Ctrl+I ji zapomene."""
    from promitarna_win.player import Player
    script = tmp_path / "fake_mpv.py"
    script.write_text(FAKE_MPV_INTRO, encoding="utf-8")
    log = tmp_path / "commands.log"
    log.write_text("", encoding="utf-8")
    launcher = tmp_path / "mpv"
    launcher.write_text("#!/bin/sh\nexec %s %s \"$@\"\n" % (sys.executable, script), encoding="utf-8")
    launcher.chmod(0o755)
    calls = []

    def call(action, params):
        calls.append((action, params))
        if action != "intro_set":
            return {}
        if not params.get("end"):
            return {"saved": True, "intro": {"key": params["key"], "start": 0, "length": 0}, "toast": "Zapomenuto."}
        start, end = int(params["start"]), int(params["end"])
        return {"saved": True, "intro": {"key": params["key"], "start": start, "length": end - start},
                "toast": "Zapamatováno: znělka trvá 1:05."}

    player = Player(call, str(launcher), conf_dir=str(tmp_path / "data"))
    player.start({"url": str(log), "track": "1:archa:01", "title": "Archa 1×01",
                  "intro": {"key": "tv:77", "start": 0, "length": 0}}, 0, {}, {"scale": 1.0})
    for _ in range(80):
        if len(log.read_text(encoding="utf-8").splitlines()) >= 6:
            break
        time.sleep(0.1)
    conf = (tmp_path / "data" / "mpv-input.conf").read_text(encoding="utf-8")
    assert "i script-message promitarna-intro\n" in conf and "Ctrl+i script-message promitarna-intro-forget" in conf
    commands = [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert commands[0][0] == "show-text" and "Začátek znělky je označený" in commands[0][1]
    assert commands[1][:2] == ["show-text", "Zapamatováno: znělka trvá 1:05."]
    assert commands[2] == ["seek", 107, "absolute"]            # u označeného místa: přesně na konec znělky
    assert commands[3] == ["seek", 365.0, "absolute"]          # jinde (úvodní scéna): o délku znělky dál
    assert commands[4][0] == "show-text" and commands[4][1].startswith("Zapomenuto.")
    assert "Začátek znělky je označený" in commands[5][1]      # po zapomenutí se označuje znovu
    sets = [params for action, params in calls if action == "intro_set"]
    assert sets == [{"key": "tv:77", "start": 42.4, "end": 107.9}, {"key": "tv:77"}]
    player.stop()
    # zapomenutá znělka platí i pro další spuštění přehrávače v tomto běhu programu
    assert player.intro == {"key": "tv:77", "start": 0, "length": 0} and player.intros["tv:77"]["length"] == 0


def test_failed_playback_reports_why_from_the_mpv_log(tmp_path):
    """Video se nerozběhne: okno a Diagnostika dostanou důvod ze záznamu mpv (ne prázdné zavření okna)."""
    from promitarna_win.player import build_args, failure
    log = tmp_path / "mpv.log"
    log.write_text("[cplayer] Playing: https://cdn.example/v.m3u8\n"
                   "[ytdl_hook] youtube-dl failed: not found\n"
                   "[ffmpeg] https: HTTP error 403 Forbidden\n"
                   "[cplayer] Failed to open https://cdn.example/v.m3u8.\n", encoding="utf-8")
    assert failure(str(log)) == ("[ffmpeg] https: HTTP error 403 Forbidden\n"
                                 "[cplayer] Failed to open https://cdn.example/v.m3u8.")
    assert failure(str(tmp_path / "zadny.log"), 2) == "Přehrávač mpv skončil s kódem 2."
    assert failure(str(tmp_path / "zadny.log"), 0) == ""
    args = build_args("mpv", {"url": "https://cdn.example/v.m3u8"}, 0, {}, log_file=str(log))
    assert "--ytdl=no" in args and "--log-file=%s" % log in args


def test_server_gives_the_token_only_with_the_token_and_only_files_of_the_window(served):
    """Úvodní stránka (nese klíč) jen s klíčem – i pod adresou /ui/index.html; nic mimo složku rozhraní
    a nic pro požadavek, který nemířil na 127.0.0.1 (cizí doména přeložená na tento počítač)."""
    backend, url, _api, _opened = served
    port = urllib.parse.urlparse(url).port

    def get(path, host=None):
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        connection.request("GET", path, headers={"Host": host} if host else {})
        response = connection.getresponse()
        body = response.read()
        connection.close()
        return response.status, body

    assert get("/ui/index.html")[0] == 403 and get("/")[0] == 403
    status, body = get("/ui/index.html?t=" + backend.token)
    assert status == 200 and backend.token.encode() in body
    assert get("/ui/app.js")[0] == 200                                     # soubory rozhraní klíč nenesou
    assert backend.token.encode() not in get("/ui/app.js")[1]
    for path in ("/ui/..%5C..%5Cdata%5Csettings.json", "/ui/assets%5C..%5C..%5Capp.js", "/ui/C:%5CWindows%5Cwin.ini",
                 "/ui/../promitarna_win/server.py", "/ui/%2e%2e/build.py"):
        assert get(path)[0] == 404, path
    assert get("/ui/app.js", host="zla-stranka.example:%d" % port)[0] == 403
    assert get("/?t=" + backend.token, host="zla-stranka.example:%d" % port)[0] == 403
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    connection.request("POST", "/local/alive?t=" + backend.token, body="{}",
                       headers={"Host": "zla-stranka.example:%d" % port})
    assert connection.getresponse().status == 403
    connection.close()


def test_player_opens_only_web_addresses_and_existing_files(tmp_path):
    from promitarna_win.player import Player, build_args, playable
    assert playable("https://cdn.example/v.mkv") and playable("http://cdn.example/v.mkv")
    video = tmp_path / "film.mkv"
    video.write_bytes(b"x")
    assert playable(str(video))
    for url in ("--include=//host/share/x.conf", "--script=x.lua", "", None, "file:///etc/passwd",
                str(tmp_path / "neni.mkv")):
        assert not playable(url), url
    player = Player(lambda action, params: None, "mpv-ktery-neni")
    with pytest.raises(RuntimeError, match="neotevře"):
        player.start({"url": "--include=x.conf"}, 0)
    assert build_args("mpv", {"url": "https://cdn.example/v.mkv"}, 0, {})[-2:] == ["--", "https://cdn.example/v.mkv"]


def test_build_takes_only_pinned_player_and_tools():
    """Sestavení na GitHubu: mpv je jeden soubor se součtem, nástroje mají přesné verze se součty."""
    import re

    with open(os.path.join(ROOT, ".github", "workflows", "windows.yml"), encoding="utf-8") as handle:
        workflow = handle.read()
    date = re.search(r"^\s+MPV_DATE: '(\d{8})'$", workflow, re.M).group(1)
    name = re.search(r"^\s+MPV_FILE: (\S+)$", workflow, re.M).group(1)
    assert re.fullmatch(r"mpv-x86_64-%s-git-[0-9a-f]+\.7z" % date, name)
    assert re.search(r"^\s+MPV_SHA256: [0-9a-f]{64}$", workflow, re.M)
    # Žádné „poslední vydání“ a žádná instalace bez součtů.
    assert "releases/latest" not in workflow
    assert "pip install --quiet --require-hashes -r windows/requirements-build.txt" in workflow
    assert "sha256sum --check" in workflow

    with open(os.path.join(ROOT, "windows", "requirements-build.txt"), encoding="utf-8") as handle:
        lines = [line.rstrip("\n") for line in handle]
    packages = [line for line in lines if line and not line.startswith(("#", " "))]
    assert packages
    assert all(re.fullmatch(r"[a-z0-9-]+==[0-9][^ ]* \\", line) for line in packages), packages
    for position, line in enumerate(lines):
        if line in packages:
            assert re.fullmatch(r"    --hash=sha256:[0-9a-f]{64}( \\)?", lines[position + 1])
    for wanted in ("pyinstaller", "pywebview", "pillow"):
        assert any(line.startswith(wanted + "==") for line in packages)


def _release(version, data=b"", url=None, digest=None, name=None, **extra):
    import hashlib
    name = name or "Promitarna-%s-windows.zip" % version
    asset = {"name": name, "size": len(data),
             "browser_download_url": url or "https://github.com/petermikula-glitch/streamujtv/releases/download/"
                                            "win-v%s/%s" % (version, name),
             "digest": digest if digest is not None else "sha256:" + hashlib.sha256(data).hexdigest()}
    return dict({"tag_name": "win-v" + version, "body": "Co je nového ve verzi %s." % version, "assets": [asset]}, **extra)


def _program_zip(tmp_path, files=None, name="nova.zip"):
    import zipfile
    path = tmp_path / name
    with zipfile.ZipFile(path, "w") as archive:
        for inner, text in (files or {"Promitarna/Promitarna.exe": "nový program", "Promitarna/mpv/mpv.exe": "mpv",
                                      "Promitarna/_internal/knihovna.dll": "nová knihovna"}).items():
            archive.writestr(inner, text)
    return path.read_bytes()


def test_update_offers_only_a_newer_windows_release_from_this_repository():
    from promitarna_win import updater
    data = b"zip"
    releases = [
        _release("0.1.16", data), _release("0.1.20", data, draft=True), _release("0.1.19", data, prerelease=True),
        {"tag_name": "app-v0.99.0", "assets": [{"name": "MojeVidea-0.99.0.apk"}]},          # aplikace pro televizi
        {"tag_name": "mpv-20261108", "assets": [{"name": "mpv-x86_64-20261108-git-55d3feb45c.7z"}]},
        _release("0.1.18", data, url="https://example.com/Promitarna-0.1.18-windows.zip"),   # soubor odjinud
        _release("0.1.17", data, digest=""),                                                 # bez otisku
        _release("0.1.21", data, name="neco-jineho.zip"), "nesmysl",
    ]
    offer = updater.newest(releases, "0.1.15")
    assert (offer["version"], offer["size"], offer["notes"]) == ("0.1.16", 3, "Co je nového ve verzi 0.1.16.")
    assert offer["url"].startswith(updater.SOURCE) and len(offer["sha256"]) == 64
    assert updater.newest(releases, "0.1.16") is None and updater.newest(releases, "0.2.0") is None
    assert updater.newest({"message": "API rate limit exceeded"}, "0.1.15") is None
    assert updater.version_key("0.1.9") < updater.version_key("0.1.10") < updater.version_key("0.2")


def test_update_is_downloaded_checked_and_unpacked(tmp_path):
    import io
    from promitarna_win import updater
    data = _program_zip(tmp_path)
    asked = []

    def fetch(current):
        asked.append(current)
        return [_release("0.1.16", data)]

    served = {"data": data}
    made = updater.Updater(str(tmp_path / "program"), str(tmp_path / "data"), "0.1.15", frozen=True,
                           fetch=fetch, opener=lambda url, current: io.BytesIO(served["data"]))
    status = made.check()
    assert (status["state"], status["version"], status["current"]) == ("available", "0.1.16", "0.1.15")
    made.check()
    assert asked == ["0.1.15"]                                               # podruhé se GitHubu neptá
    assert made.check(force=True)["state"] == "available" and len(asked) == 2

    folder = made.fetch_and_unpack(made.offer)                               # stažení, otisk, rozbalení
    assert open(os.path.join(folder, "Promitarna.exe")).read() == "nový program"
    assert os.path.isfile(os.path.join(folder, "mpv", "mpv.exe"))
    assert not [name for name in os.listdir(made.work) if name.endswith(".zip")]   # zip po rozbalení pryč

    served["data"] = data[:-1] + b"X"                                        # jiný obsah než podle otisku
    with pytest.raises(updater.UpdateError, match="otisku"):
        made.fetch_and_unpack(made.offer)
    served["data"] = data[:10]                                               # přerušené stažení
    with pytest.raises(updater.UpdateError, match="není celý"):
        made.fetch_and_unpack(made.offer)

    with pytest.raises(updater.UpdateError):                                 # zip, který není Promítárna
        bad = tmp_path / "jiny.zip"
        bad.write_bytes(_program_zip(tmp_path, {"neco/Promitarna.exe": "x"}, "j.zip"))
        updater.extract(str(bad), str(tmp_path / "ven"))
    with pytest.raises(updater.UpdateError, match="neočekávaný obsah"):      # cesta ven ze složky
        bad = tmp_path / "ven.zip"
        bad.write_bytes(_program_zip(tmp_path, {"Promitarna/Promitarna.exe": "x", "Promitarna/../../zlo.txt": "x"}, "v.zip"))
        updater.extract(str(bad), str(tmp_path / "ven2"))
    assert not (tmp_path / "zlo.txt").exists()

    newer = updater.Updater(str(tmp_path / "program"), str(tmp_path / "data"), "0.1.16", frozen=True,
                            fetch=lambda current: 1 / 0)                     # po aktualizaci: stará nabídka neplatí
    assert newer.check()["state"] == "idle"
    assert newer.check(force=True)["state"] == "failed"                      # ručně: chyba se ohlásí
    updater.cleanup(made.work)
    assert os.listdir(made.work) == ["stav.json"]


def test_new_version_copies_itself_over_the_old_one_and_keeps_the_data(tmp_path):
    from promitarna_win import updater
    old, new = tmp_path / "Promitarna", tmp_path / "Promitarna" / "data" / "aktualizace" / "nova" / "Promitarna"
    (old / "data" / "aplikace").mkdir(parents=True)
    (old / "_internal").mkdir()
    (old / "Promitarna.exe").write_text("starý program")
    (old / "_internal" / "knihovna.dll").write_text("stará knihovna")
    (old / "data" / "aplikace" / "settings.json").write_text("nastavení")
    (new / "_internal").mkdir(parents=True)
    (new / "data").mkdir()
    (new / "Promitarna.exe").write_text("nový program")
    (new / "_internal" / "knihovna.dll").write_text("nová knihovna")
    (new / "_internal" / "nova.dll").write_text("přibylo")
    (new / "data" / "cizi.txt").write_text("data z nové verze se nepřenášejí")

    assert updater.install(str(old), source=str(new), launch=False) == 0
    assert (old / "Promitarna.exe").read_text() == "nový program"
    assert (old / "_internal" / "knihovna.dll").read_text() == "nová knihovna"
    assert (old / "_internal" / "nova.dll").exists()
    assert (old / "data" / "aplikace" / "settings.json").read_text() == "nastavení"   # data zůstala
    assert not (old / "data" / "cizi.txt").exists()

    (new / "Promitarna.exe").unlink()                                        # rozbitá nová verze: nic se nepřepíše
    (old / "Promitarna.exe").write_text("starý program")
    assert updater.install(str(old), source=str(new), launch=False) == 1
    assert (old / "Promitarna.exe").read_text() == "starý program"
    assert "nepovedla" in (old / "data" / "aktualizace.log").read_text(encoding="utf-8")
    assert updater.install(str(old), source=str(old), launch=False) == 1     # nikdy sama přes sebe


def test_window_asks_the_program_about_updates(served, tmp_path):
    from promitarna_win import updater
    backend, url, _api, _opened = served
    assert _post(url, "/local/update_check", backend.token, {})[1]["ok"] is False   # bez aktualizací (testy, vývoj)
    data = _program_zip(tmp_path)
    backend.updater = updater.Updater(str(tmp_path / "program"), str(tmp_path / "data"), "0.1.15", frozen=False,
                                      fetch=lambda current: [_release("0.1.16", data)])
    answer = _post(url, "/local/update_check", backend.token, {"force": True})[1]["data"]
    assert (answer["state"], answer["version"], answer["auto"]) == ("available", "0.1.16", False)
    assert answer["page"].endswith("/releases")
    started = _post(url, "/local/update_start", backend.token, {})[1]["data"]     # ze zdrojů se sama neinstaluje
    assert started["state"] == "failed" and "stránky vydání" in started["error"]
    applied = _post(url, "/local/update_apply", backend.token, {})[1]["data"]
    assert applied["applied"] is False and not backend.quit.is_set()


def test_player_asks_for_next_episodes_when_an_episode_plays_from_disk():
    """Díl seriálu hraje ze staženého souboru: přehrávač požádá logiku o stažení dalších dílů dopředu
    a když něco přibylo do fronty, spustí stahování."""
    from promitarna_win.player import Player
    calls, started = [], []
    answers = [{"start": True, "added": 1}, {"start": False, "added": 0}, None]
    player = Player(lambda action, params: calls.append((action, params)) or answers.pop(0), "mpv")
    player.start_downloads = lambda: started.append(True)
    for _ in range(3):                                   # přibylo → stahuje se; nic nepřibylo ani chyba → ne
        player._ahead({"track": "1:archa:01", "choice": "tv:77:1:1", "local": True})
    assert calls == [("download_ahead", {"track": "1:archa:01"})] * 3 and started == [True]
