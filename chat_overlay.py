"""
YouTube live chat overlay.

- Polls YouTube live chat (Data API v3)
- Filters slurs / profanity / links
- Serves a transparent overlay at http://localhost:8765  (add as an OBS Browser Source)
- Optionally shows the same overlay on top of your game (always-on-top, click-through)

Run:  python chat_overlay.py            (uses config.json)
      python chat_overlay.py --demo     (fake messages, no API needed)
"""
import argparse
import os
import socket
import json
import queue
import re
import sys
import threading
import time
import random
import urllib.parse
import urllib.request
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE / "lib"))  # libraries live next to the script
API = "https://www.googleapis.com/youtube/v3"

# ---------------------------------------------------------------- config
DEFAULTS = {
    "api_key": "",
    "channel_id": "",        # your channel: @handle, channel URL, or UC... id. Auto-finds your live stream.
    "video_id": "",          # optional: force one specific stream instead
    "port": 8765,
    "min_poll_seconds": 6,   # raise this for long streams (quota = 10,000 units/day, 5 per poll)
    "desktop_overlay": True, # show the always-on-top overlay over your game
    "desktop_position": "right",  # left | right
    "desktop_width": 420,
    "filter_mode": "drop",   # drop = hide the whole message, censor = replace bad words with ***
    "block_links": True,
    "max_message_length": 200,
}


def load_config():
    path = HERE / "config.json"
    cfg = dict(DEFAULTS)
    if path.exists():
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    else:
        path.write_text(json.dumps(DEFAULTS, indent=2), encoding="utf-8")
        print(f"Created {path}, fill in api_key and video_id.")
    return cfg


# ---------------------------------------------------------------- filter
LEET = str.maketrans({"0": "o", "1": "i", "!": "i", "|": "i", "3": "e", "4": "a", "@": "a",
                      "5": "s", "$": "s", "7": "t", "+": "t", "8": "b", "9": "g", "6": "g"})
LINK_RE = re.compile(r"(https?://|www\.)\S+|\b\S+\.(com|net|org|gg|io|xyz|ru|tk|ly)\b", re.I)


class ChatFilter:
    def __init__(self, cfg):
        self.mode = cfg["filter_mode"]
        self.block_links = cfg["block_links"]
        self.max_len = cfg["max_message_length"]
        try:
            from better_profanity import profanity
            profanity.load_censor_words()
            self.prof = profanity
        except ImportError:
            print("! better-profanity not installed, only blocklist.txt is used")
            self.prof = None
        self.extra = []
        bl = HERE / "blocklist.txt"
        if bl.exists():
            for line in bl.read_text(encoding="utf-8").splitlines():
                w = line.strip().lower()
                if w and not w.startswith("#"):
                    self.extra.append(self._squash(w))

    @staticmethod
    def _squash(text):
        # "N 1 g g . . ." -> "nig": leetspeak, remove separators, collapse repeats
        t = text.lower().translate(LEET)
        t = re.sub(r"[^a-z]", "", t)
        return re.sub(r"(.)\1+", r"\1", t)

    def _bad(self, text):
        # join spaced-out letters: "f u c k" / "f.u.c.k" -> "fuck"
        joined = re.sub(r"(?<![^\W_])(\w)(?:[\s.\-_*]+(\w)(?![^\W_]))+",
                        lambda m: re.sub(r"[\s.\-_*]", "", m.group(0)), text)
        if self.prof and any(self.prof.contains_profanity(t) for t in
                             (text, text.lower().translate(LEET), joined, joined.lower().translate(LEET))):
            return True
        sq = self._squash(text)
        return any(w and w in sq for w in self.extra)

    def clean(self, text):
        """Returns cleaned text, or None if the message should be hidden."""
        text = text.strip()
        if not text:
            return None
        if self.block_links and LINK_RE.search(text):
            return None
        if self._bad(text):
            if self.mode == "drop" or not self.prof:
                return None
            text = self.prof.censor(text, "*")
            if self._bad(text):
                return None
        if len(text) > self.max_len:
            text = text[: self.max_len - 1] + "…"
        return text


# ---------------------------------------------------------------- broadcasting (SSE)
class Hub:
    def __init__(self):
        self.clients = set()
        self.lock = threading.Lock()
        self.recent = []  # replay to clients that connect late

    def add(self):
        q = queue.Queue()
        with self.lock:
            self.clients.add(q)
        return q

    def remove(self, q):
        with self.lock:
            self.clients.discard(q)

    def send(self, msg):
        tag = f"[{msg['role'].upper()}] " if msg.get("role") else ""
        extra = f" ({msg['extra']})" if msg.get("extra") else ""
        print(f"{time.strftime('%H:%M:%S')}  {tag}{msg['name']}{extra}: {msg['text']}")
        with self.lock:
            self.recent = (self.recent + [msg])[-20:]
            for q in self.clients:
                q.put(msg)


HUB = Hub()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        if self.path.startswith("/quit"):  # a newer copy asks this one to step aside
            self.send_response(200); self.end_headers()
            print("Another copy started, closing this one.")
            threading.Timer(0.3, lambda: os._exit(0)).start()
            return
        if self.path.startswith("/events"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            q = HUB.add()
            try:
                while True:
                    try:
                        msg = q.get(timeout=15)
                        data = f"data: {json.dumps(msg)}\n\n"
                    except queue.Empty:
                        data = ": ping\n\n"
                    self.wfile.write(data.encode())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                pass
            finally:
                HUB.remove(q)
            return
        body = (HERE / "overlay.html").read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


# ---------------------------------------------------------------- youtube
def api_get(endpoint, **params):
    url = f"{API}/{endpoint}?{urllib.parse.urlencode(params)}"
    with urllib.request.urlopen(url, timeout=15) as r:
        return json.loads(r.read())


class NotLive(Exception):
    pass


_channel_cache = {}


def resolve_channel(cfg):
    """channel_id may be a UC... id, an @handle, or a channel URL."""
    raw = cfg["channel_id"].strip()
    if raw in _channel_cache:
        return _channel_cache[raw]
    m = re.search(r"(UC[\w-]{22})", raw)
    if m:
        cid = m.group(1)
    else:
        handle = re.search(r"@([\w.\-]+)", raw)
        handle = handle.group(1) if handle else raw
        res = api_get("channels", part="id", forHandle="@" + handle, key=cfg["api_key"])
        if not res.get("items"):
            raise RuntimeError(f"Couldn't find a YouTube channel for '{raw}'")
        cid = res["items"][0]["id"]
    _channel_cache[raw] = cid
    return cid


BROWSER_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
    "Accept-Language": "en-US,en;q=0.9",
    "Cookie": "CONSENT=YES+1; SOCS=CAI",  # skip the EU cookie wall
}


def _fetch(url):
    req = urllib.request.Request(url, headers=BROWSER_HEADERS)
    with urllib.request.urlopen(req, timeout=15) as r:
        return r.read().decode("utf-8", "ignore")


def _ids_in(html, limit):
    out = []
    for v in re.findall(r'"videoId":"([\w-]{11})"', html):
        if v not in out:
            out.append(v)
            if len(out) >= limit:
                break
    return out


def candidate_videos(cid):
    """Free (no API quota) list of the channel's newest streams/videos, newest first."""
    found = []
    sources = [
        f"https://www.youtube.com/channel/{cid}/streams",  # the Streams tab: live one is on top
        f"https://www.youtube.com/channel/{cid}/live",
    ]
    for url in sources:
        try:
            html = _fetch(url)
        except Exception:
            continue
        if url.endswith("/live"):
            m = re.search(r'<link rel="canonical" href="https://www\.youtube\.com/watch\?v=([\w-]{11})"', html)
            ids = [m.group(1)] if m else []
        else:
            ids = _ids_in(html, 12)
        found += [v for v in ids if v not in found]
    try:  # RSS feed as a backup
        rss = _fetch(f"https://www.youtube.com/feeds/videos.xml?channel_id={cid}")
        found += [v for v in re.findall(r"<yt:videoId>([\w-]{11})<", rss)[:5] if v not in found]
    except Exception:
        pass
    return found[:40]


def live_now(ids, cfg):
    """One API call (1 quota unit) for all candidates. Returns (video_id, chat_id, title) of the
    newest one that is live right now, or None."""
    if not ids:
        return None
    res = api_get("videos", part="liveStreamingDetails,snippet", id=",".join(ids), key=cfg["api_key"])
    live = []
    for v in res.get("items", []):
        d = v.get("liveStreamingDetails", {})
        if d.get("activeLiveChatId") and not d.get("actualEndTime") and d.get("actualStartTime"):
            live.append((d["actualStartTime"], v["id"], d["activeLiveChatId"], v["snippet"]["title"]))
    if not live:
        return None
    live.sort(reverse=True)  # newest start time first
    _, vid, chat, title = live[0]
    return vid, chat, title


_last_ids, _last_api = None, 0.0


def find_live_chat_id(cfg):
    vid = cfg["video_id"].strip()
    if vid:  # a specific stream given by hand (needed for unlisted streams)
        m = re.search(r"(?:v=|youtu\.be/|live/|shorts/)([\w-]{11})", vid)
        vid = m.group(1) if m else vid
        hit = live_now([vid], cfg)
    else:
        if not cfg["channel_id"]:
            raise RuntimeError("Set channel_id in config.json (your @handle works)")
        ids = candidate_videos(resolve_channel(cfg))
        # the page check is free; the API check costs quota, so only ask when something
        # new appeared on the channel, or every 2 minutes (e.g. a scheduled stream going live)
        global _last_ids, _last_api
        if ids == _last_ids and time.time() - _last_api < 120:
            raise NotLive()
        _last_ids, _last_api = ids, time.time()
        hit = live_now(ids, cfg)
    if not hit:
        raise NotLive()
    vid, chat, title = hit
    print(f'Found live stream: "{title}"  (https://youtu.be/{vid})')
    return chat


def to_message(item, filt):
    s, a = item["snippet"], item["authorDetails"]
    kind = s.get("type")
    text = s.get("displayMessage", "")
    extra = None
    if kind == "superChatEvent":
        extra = s["superChatDetails"]["amountDisplayString"]
        text = s["superChatDetails"].get("userComment", "")
    elif kind == "newSponsorEvent":
        extra, text = "New member", text
    elif kind != "textMessageEvent":
        return None
    text = filt.clean(text) if text else ""
    name = filt.clean(a["displayName"]) or "Viewer"
    if text is None or (not text and not extra):
        return None
    role = ("owner" if a.get("isChatOwner") else "mod" if a.get("isChatModerator")
            else "member" if a.get("isChatSponsor") else "")
    return {"id": item["id"], "name": name, "text": text, "avatar": a.get("profileImageUrl", ""),
            "role": role, "extra": extra}


def poll_youtube(cfg, filt):
    waiting_said = False
    while True:
        try:
            try:
                chat_id = find_live_chat_id(cfg)
            except NotLive:
                if not waiting_said:
                    print("Not live right now. Checking every 20s, will connect as soon as you go live...")
                    waiting_said = True
                time.sleep(20)
                continue
            waiting_said = False
            print("You're live! Connected to chat.")
            token, first = None, True
            while True:
                params = dict(liveChatId=chat_id, part="snippet,authorDetails",
                              maxResults=200, key=cfg["api_key"])
                if token:
                    params["pageToken"] = token
                res = api_get("liveChat/messages", **params)
                token = res.get("nextPageToken")
                items = res.get("items", [])
                if res.get("offlineAt"):
                    print("Stream ended. Waiting for the next one...")
                    break
                if first:  # skip everything said before the script started
                    items, first = [], False
                for it in items:
                    msg = to_message(it, filt)
                    if msg:
                        HUB.send(msg)
                    elif it["snippet"].get("type") == "textMessageEvent":
                        print(f"{time.strftime('%H:%M:%S')}  (hidden by filter) "
                              f"{it['authorDetails'].get('displayName', '?')}")
                wait = max(cfg["min_poll_seconds"], res.get("pollingIntervalMillis", 5000) / 1000)
                time.sleep(wait)
        except urllib.error.HTTPError as e:
            body = e.read().decode(errors="ignore")
            if "liveChatEnded" in body or "liveChatNotFound" in body or e.code == 404:
                print("Stream ended. Waiting for the next one...")
                time.sleep(15)
                continue
            print(f"YouTube API error {e.code}: {body[:300]}")
            if "quotaExceeded" in body:
                print("Daily quota used up. Raise min_poll_seconds. Retrying in 10 min.")
                time.sleep(600)
            else:
                time.sleep(20)
        except Exception as e:
            print("!", e, "- retrying in 20s")
            time.sleep(20)


def demo(filt):
    names = ["Steve", "Alex_Builds", "CreeperHater", "diamond.dan", "Notch Fan", "xXEnderXx"]
    lines = ["that build is insane", "go mine some diamonds!!", "how did you do that",
             "first time here, love the stream", "watch out for the creeper behind you",
             "GG", "what seed is this?", "check out www.spam.com", "LETS GOOO"]
    roles = ["", "", "", "mod", "member", "owner"]
    i = 0
    while True:
        i += 1
        text = filt.clean(random.choice(lines))
        if text:
            sc = random.random() < 0.12
            HUB.send({"id": str(i), "name": random.choice(names), "text": text, "avatar": "",
                      "role": random.choice(roles), "extra": "$5.00" if sc else None})
        time.sleep(random.uniform(1, 3))


# ---------------------------------------------------------------- desktop overlay
def run_desktop_overlay(cfg):
    try:
        from PySide6.QtCore import Qt, QUrl
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QApplication
        from PySide6.QtWebEngineWidgets import QWebEngineView
    except ImportError:
        print("! PySide6 not installed: desktop overlay off (OBS overlay still works)")
        return False
    app = QApplication(sys.argv)
    view = QWebEngineView()
    view.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
                        | Qt.WindowTransparentForInput | Qt.WindowDoesNotAcceptFocus)
    view.setAttribute(Qt.WA_TranslucentBackground)
    view.setAttribute(Qt.WA_ShowWithoutActivating)
    view.page().setBackgroundColor(QColor(0, 0, 0, 0))
    from PySide6.QtWebEngineCore import QWebEngineSettings
    view.settings().setAttribute(QWebEngineSettings.WebAttribute.PlaybackRequiresUserGesture, False)
    geo = app.primaryScreen().geometry()
    w = cfg["desktop_width"]
    x = geo.x() + 16 if cfg["desktop_position"] == "left" else geo.right() - w - 16
    view.setGeometry(x, geo.y() + 16, w, 420)  # top of the screen, room for 5 messages
    view.load(QUrl(f"http://localhost:{cfg['port']}/?desktop=1"))
    view.show()
    print("Desktop overlay on. Press Ctrl+C here to quit.")
    import signal
    signal.signal(signal.SIGINT, lambda *a: app.quit())
    from PySide6.QtCore import QTimer
    t = QTimer(); t.start(300); t.timeout.connect(lambda: None)  # lets Ctrl+C through
    app.exec()
    return True


class Server(ThreadingHTTPServer):
    allow_reuse_address = False  # on Windows reuse lets two copies share a port
    daemon_threads = True

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def start_server(port):
    for attempt in range(2):
        try:
            return Server(("127.0.0.1", port), Handler)
        except OSError:
            if attempt:
                break
            print("An older copy is running, closing it...")
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/quit", timeout=3).read()
            except Exception:
                pass
            time.sleep(1.5)
    sys.exit(f"Port {port} is in use by another program. Close the other chat overlay window and try again.")


UPDATE_MESSAGE = "\u26a0\ufe0f\u26a0\ufe0fCHAT OVERLAY UPDATING\u26a0\ufe0f\u26a0\ufe0f\u26a0\ufe0f\u26a0\ufe0f"


def live_update_loop(every=120):
    """While running: check for a new version every 2 minutes; if there is one, warn in chat,
    install it and reopen in a fresh window."""
    import updater
    while True:
        time.sleep(every)
        try:
            remote = updater.check_remote()
        except Exception:
            continue
        if not remote:
            continue
        print("\nNew version found while running.")
        HUB.send({"id": f"update-{time.time()}", "name": "Chat Overlay", "text": UPDATE_MESSAGE,
                  "avatar": "", "role": "", "extra": None})
        time.sleep(4)  # let the warning show on screen
        if updater.apply_update(remote):
            print("Reopening with the new version...")
            if os.environ.get("OVERLAY_LAUNCHER") == "1":
                os._exit(3)  # the launcher .bat sees code 3 and reopens itself
            updater.relaunch()
            os._exit(0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="fake chat messages for testing")
    ap.add_argument("--no-desktop", action="store_true", help="OBS overlay only")
    ap.add_argument("--no-update", action="store_true", help="skip the update check")
    ap.add_argument("--video", default="", help="link of a specific stream (needed for unlisted streams)")
    args = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True, errors="replace")
    if not args.no_update:
        import updater
        updater.update_then_restart()
    cfg = load_config()
    if args.video:
        cfg["video_id"] = args.video
    filt = ChatFilter(cfg)

    server = start_server(cfg["port"])
    threading.Thread(target=server.serve_forever, daemon=True).start()
    print(f"OBS Browser Source URL:  http://localhost:{cfg['port']}")

    if args.demo:
        threading.Thread(target=demo, args=(filt,), daemon=True).start()
    else:
        if not cfg["api_key"]:
            sys.exit("Put your YouTube API key in config.json (or run with --demo)")
        threading.Thread(target=poll_youtube, args=(cfg, filt), daemon=True).start()

    threading.Thread(target=live_update_loop, daemon=True).start()

    if cfg["desktop_overlay"] and not args.no_desktop and run_desktop_overlay(cfg):
        return
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
