"""
Auto-update: on start, checks UPDATE_BASE/version.json. If its version is newer than the
local one, downloads the listed files, swaps them in and restarts the script.
Never touches config.json, blocklist.txt or lib/ (your settings stay yours).
"""
import json
import os
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

# Where the latest files live (a folder of raw files, e.g. a GitHub repo's raw URL).
UPDATE_BASE = "https://raw.githubusercontent.com/ben757119-cmyk/youtube-chat-overlay/main"

HERE = Path(__file__).resolve().parent
PROTECTED = {"config.json", "blocklist.txt"}


def _get(url):
    req = urllib.request.Request(url, headers={"Cache-Control": "no-cache", "User-Agent": "chat-overlay"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return r.read()


def local_version():
    try:
        return json.loads((HERE / "version.json").read_text(encoding="utf-8"))["version"]
    except Exception:
        return 0


def check_remote():
    """Returns the remote version info if it's newer than ours, else None."""
    base = UPDATE_BASE.rstrip("/")
    if not base:
        return None
    remote = json.loads(_get(f"{base}/version.json?t={int(time.time())}"))
    return remote if remote.get("version", 0) > local_version() else None


def apply_update(remote):
    """Downloads every file first, then swaps them in. Returns True on success."""
    base = UPDATE_BASE.rstrip("/")
    print(f"Updating to version {remote['version']}...")
    files = [f for f in remote.get("files", []) if f not in PROTECTED and "/" not in f and "\\" not in f]
    try:
        new = {name: _get(f"{base}/{urllib.parse.quote(name)}?t={int(time.time())}") for name in files}
    except Exception as e:
        print(f"Update download failed ({e}), keeping the current version.")
        return False
    old_reqs = (HERE / "requirements.txt").read_bytes() if (HERE / "requirements.txt").exists() else b""
    for name, data in new.items():
        tmp = HERE / (name + ".new")
        tmp.write_bytes(data)
        os.replace(tmp, HERE / name)
    (HERE / "version.json").write_bytes(json.dumps(remote, indent=2).encode())
    if "requirements.txt" in new and new["requirements.txt"] != old_reqs:
        print("Installing new libraries...")
        subprocess.call([sys.executable, "-m", "pip", "install", "--upgrade", "--target",
                         str(HERE / "lib"), "-r", str(HERE / "requirements.txt")])
    if remote.get("notes"):
        print("What's new:", remote["notes"])
    return True


def check_and_update():
    """Startup check. Returns True if files were updated (caller should restart)."""
    try:
        remote = check_remote()
    except Exception as e:
        print(f"Couldn't check for updates ({e.__class__.__name__}), starting anyway.")
        return False
    if not remote:
        print("You're on the latest version.")
        return False
    return apply_update(remote)


def relaunch():
    """Start a fresh launcher window and let the caller exit."""
    bat = HERE / "Start Chat Overlay.bat"
    args = " ".join(f'"{a}"' for a in sys.argv[1:] if a != "--no-update")
    subprocess.Popen(f'start "YouTube Chat Overlay" cmd /c ""{bat}" {args}"', shell=True, cwd=str(HERE))


def update_then_restart():
    print("Checking for updates...")
    if check_and_update():
        print("Restarting with the new version...\n")
        script = str(HERE / "chat_overlay.py")
        sys.exit(subprocess.call([sys.executable, script] + sys.argv[1:]))


if __name__ == "__main__":
    # Used by the launcher: exit code 3 means "updated, reopen me".
    sys.stdout.reconfigure(errors="replace")
    print("Checking for updates...")
    if check_and_update():
        print("Update installed. Reopening...")
        sys.exit(3)
