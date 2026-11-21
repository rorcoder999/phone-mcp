# /// script
# requires-python = ">=3.11"
# dependencies = ["mcp>=1.2,<2", "pillow>=10"]
# ///
"""phone-mcp: let Claude see and control an Android phone (Galaxy S24 FE) over ADB.

All coordinates the tools accept and report are in SCREENSHOT pixels (the downscaled
image returned by `screenshot`). The server converts them to real device pixels.
"""
from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import time
import xml.etree.ElementTree as ET

from mcp.server.fastmcp import FastMCP, Image
from PIL import Image as PILImage

ADB = os.environ.get("ADB_PATH") or shutil.which("adb") or os.path.expandvars(
    r"%LOCALAPPDATA%\Android\Sdk\platform-tools\adb.exe"
)
SHOT_WIDTH = int(os.environ.get("PHONE_SHOT_WIDTH", "540"))  # smaller = fewer tokens

mcp = FastMCP("phone")
_serial: str | None = os.environ.get("ANDROID_SERIAL")
_scale = 2.0  # device px per screenshot px; refreshed on every screenshot
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _auto_serial() -> str | None:
    """With no device chosen, pick one. The same phone can be listed twice (USB, ip:port and an
    mDNS name), so prefer ip:port, then USB, then mDNS."""
    out = subprocess.run([ADB, "devices"], capture_output=True, text=True,
                         creationflags=NO_WINDOW).stdout
    ready = [l.split()[0] for l in out.splitlines()[1:] if l.strip().endswith("device")]
    if len(ready) <= 1:
        return None
    ready.sort(key=lambda s: (0 if re.match(r"\d+\.\d+\.\d+\.\d+:\d+$", s) else
                              2 if "._adb-tls" in s else 1))
    return ready[0]


def _adb(*args: str, timeout: float = 30, binary: bool = False):
    serial = _serial or _auto_serial()
    cmd = [ADB] + (["-s", serial] if serial else []) + list(args)
    r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    if r.returncode != 0:
        err = (r.stderr or r.stdout).decode("utf-8", "replace").strip()
        raise RuntimeError(f"adb {' '.join(args[:3])} failed: {err}")
    return r.stdout if binary else r.stdout.decode("utf-8", "replace")


def _sh(cmd: str, timeout: float = 30) -> str:
    return _adb("shell", cmd, timeout=timeout)


def _dev(v: float) -> int:
    return int(round(v * _scale))


def _screen_size() -> tuple[int, int]:
    out = _sh("wm size")
    m = re.findall(r"(\d+)x(\d+)", out)
    w, h = map(int, m[-1])  # last line = override size if any
    return w, h


def _refresh_scale() -> None:
    global _scale
    _scale = _screen_size()[0] / SHOT_WIDTH


# ---------------------------------------------------------------- devices

@mcp.tool()
def devices() -> str:
    """List connected Android devices and which one is selected."""
    out = subprocess.run([ADB, "devices", "-l"], capture_output=True, text=True,
                         creationflags=NO_WINDOW).stdout
    return out.strip() + f"\n\nselected: {_serial or '(default - only device)'}"


@mcp.tool()
def select_device(serial: str) -> str:
    """Pick which device to control (serial from `devices`, or ip:port for Wi-Fi)."""
    global _serial
    _serial = serial
    return f"selected {serial}"


@mcp.tool()
def connect_wifi(address: str, pairing_code: str | None = None, pair_address: str | None = None) -> str:
    """Connect over Wi-Fi debugging. On the phone: Settings > Developer options > Wireless debugging.
    First time: pass pair_address (ip:port from 'Pair device with pairing code') and pairing_code.
    `address` is the ip:port shown on the Wireless debugging screen itself."""
    out = ""
    if pairing_code and pair_address:
        out += subprocess.run([ADB, "pair", pair_address, pairing_code], capture_output=True,
                              text=True, timeout=30, creationflags=NO_WINDOW).stdout
    out += subprocess.run([ADB, "connect", address], capture_output=True, text=True,
                          timeout=30, creationflags=NO_WINDOW).stdout
    return out.strip()


# ---------------------------------------------------------------- seeing

@mcp.tool()
def screenshot() -> Image:
    """Capture the phone screen. Use the returned image's pixel coordinates for tap/swipe."""
    global _scale
    png = _adb("exec-out", "screencap", "-p", binary=True, timeout=30)
    img = PILImage.open(io.BytesIO(png)).convert("RGB")
    _scale = img.width / SHOT_WIDTH
    img = img.resize((SHOT_WIDTH, round(img.height / _scale)), PILImage.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=80)
    return Image(data=buf.getvalue(), format="jpeg")


def _dump_nodes() -> list[dict]:
    _refresh_scale()
    xml = ""
    for _ in range(3):  # uiautomator fails while the screen is animating; retry
        try:
            _sh("uiautomator dump /sdcard/window_dump.xml", timeout=20)
            xml = _sh("cat /sdcard/window_dump.xml")
            if xml.strip().startswith("<?xml"):
                break
        except RuntimeError:
            pass
        time.sleep(0.6)
    if not xml.strip().startswith("<?xml"):
        raise RuntimeError("could not read the UI tree (screen busy or secure); use screenshot instead")
    nodes = []
    for n in ET.fromstring(xml).iter("node"):
        m = re.findall(r"\d+", n.get("bounds", ""))
        if len(m) != 4:
            continue
        x1, y1, x2, y2 = map(int, m)
        if x2 <= x1 or y2 <= y1:
            continue
        nodes.append({
            "text": n.get("text", ""), "desc": n.get("content-desc", ""),
            "id": n.get("resource-id", "").split(":id/")[-1],
            "cls": n.get("class", "").split(".")[-1],
            "click": n.get("clickable") == "true", "scroll": n.get("scrollable") == "true",
            "edit": "EditText" in n.get("class", ""), "checked": n.get("checked") == "true",
            "cx": round((x1 + x2) / 2 / _scale), "cy": round((y1 + y2) / 2 / _scale),
        })
    return nodes


@mcp.tool()
def ui_elements(only_interactive: bool = True) -> str:
    """List on-screen UI elements (text, description, id) with tap coordinates in screenshot
    pixels. Cheaper and more precise than reading a screenshot for most navigation."""
    lines = []
    for n in _dump_nodes():
        label = n["text"] or n["desc"]
        interactive = n["click"] or n["scroll"] or n["edit"]
        if only_interactive and not interactive and not label:
            continue
        if not label and not n["id"] and not interactive:
            continue
        flags = "".join(f for f, on in (("C", n["click"]), ("S", n["scroll"]), ("E", n["edit"]),
                                         ("✓", n["checked"])) if on)
        lines.append(f"({n['cx']},{n['cy']}) [{flags or '-'}] {n['cls']} "
                     f"{label!r}" + (f" id={n['id']}" if n["id"] else ""))
    return "flags: C=clickable S=scrollable E=editable\n" + "\n".join(lines) if lines else "no elements"


# ---------------------------------------------------------------- acting

@mcp.tool()
def tap(x: float, y: float) -> str:
    """Tap at screenshot coordinates."""
    _sh(f"input tap {_dev(x)} {_dev(y)}")
    return f"tapped ({x},{y})"


@mcp.tool()
def tap_text(text: str, index: int = 0) -> str:
    """Find an element whose text/description contains `text` (case-insensitive) and tap it."""
    t = text.lower()
    hits = [n for n in _dump_nodes() if not n["edit"]  # skip search boxes echoing the query
            and (t in n["text"].lower() or t in n["desc"].lower())]
    if not hits:
        return f"no element containing {text!r}"
    n = hits[min(index, len(hits) - 1)]
    _sh(f"input tap {_dev(n['cx'])} {_dev(n['cy'])}")
    return f"tapped {(n['text'] or n['desc'])!r} at ({n['cx']},{n['cy']}); {len(hits)} match(es)"


@mcp.tool()
def long_press(x: float, y: float, ms: int = 800) -> str:
    """Long-press at screenshot coordinates."""
    _sh(f"input swipe {_dev(x)} {_dev(y)} {_dev(x)} {_dev(y)} {ms}")
    return f"long-pressed ({x},{y})"


@mcp.tool()
def swipe(x1: float, y1: float, x2: float, y2: float, ms: int = 300) -> str:
    """Swipe/drag between screenshot coordinates."""
    _sh(f"input swipe {_dev(x1)} {_dev(y1)} {_dev(x2)} {_dev(y2)} {ms}")
    return "swiped"


@mcp.tool()
def scroll(direction: str = "down") -> str:
    """Scroll the screen content: up, down, left or right."""
    _refresh_scale()
    w, h = _screen_size()
    cx, cy = w // 2, h // 2
    d = {"down": (cx, int(h * .7), cx, int(h * .3)), "up": (cx, int(h * .3), cx, int(h * .7)),
         "left": (int(w * .8), cy, int(w * .2), cy), "right": (int(w * .2), cy, int(w * .8), cy)}
    if direction not in d:
        return "direction must be up/down/left/right"
    _sh("input swipe {} {} {} {} 350".format(*d[direction]))
    return f"scrolled {direction}"


def _escape_input(s: str) -> str:
    out = []
    for ch in s:
        if ch == " ":
            out.append("%s")
        elif ch in "\\'\"`$&|;<>()[]{}*?!#~^%":
            out.append("\\" + ch)
        else:
            out.append(ch)
    return "".join(out)


@mcp.tool()
def type_text(text: str, submit: bool = False) -> str:
    """Type text into the focused field (tap the field first). ASCII is typed directly;
    other characters are pasted via the clipboard."""
    if text.isascii():
        for line_i, line in enumerate(text.split("\n")):
            if line_i:
                _sh("input keyevent 66")
            if line:
                _sh("input text " + _escape_input(line))
    else:
        # `input text` is ASCII-only and this phone has no shell clipboard command.
        return ("can't type non-ASCII text (Tamil, emoji, ...) with adb input. Workaround: "
                "shell `am start -a android.intent.action.SEND -t text/plain --es "
                "android.intent.extra.TEXT '<text>' -p <app package>` and pick the chat.")
    if submit:
        _sh("input keyevent 66")
    return f"typed {len(text)} chars" + (" + enter" if submit else "")


KEYS = {"home": 3, "back": 4, "recents": 187, "enter": 66, "delete": 67, "backspace": 67,
        "power": 26, "volume_up": 24, "volume_down": 25, "mute": 164, "tab": 61, "escape": 111,
        "wake": 224, "sleep": 223, "play_pause": 85, "next": 87, "previous": 88,
        "notifications": None, "quick_settings": None, "camera": 27, "search": 84,
        "select_all": None, "copy": 278, "paste": 279, "cut": 277}


@mcp.tool()
def press_key(key: str, times: int = 1) -> str:
    """Press a key: home, back, recents, enter, delete, power, volume_up, volume_down, mute,
    wake, sleep, play_pause, next, previous, notifications, quick_settings, copy, paste,
    select_all, tab, escape, camera — or a raw Android keycode number."""
    k = key.lower().strip()
    if k == "notifications":
        _sh("cmd statusbar expand-notifications"); return "opened notifications"
    if k == "quick_settings":
        _sh("cmd statusbar expand-settings"); return "opened quick settings"
    if k == "select_all":
        _sh("input keycombination 113 29"); return "select all"
    code = int(k) if k.isdigit() else KEYS.get(k)
    if code is None:
        return f"unknown key {key!r}"
    for _ in range(max(1, times)):
        _sh(f"input keyevent {code}")
    return f"pressed {key} x{times}"


# ---------------------------------------------------------------- apps & state

@mcp.tool()
def list_apps(filter: str = "", include_system: bool = False) -> str:
    """List installed app package names (optionally filtered by substring)."""
    out = _sh("pm list packages" + ("" if include_system else " -3"))
    pk = sorted(l.split(":", 1)[1].strip() for l in out.splitlines() if l.startswith("package:"))
    if filter:
        pk = [p for p in pk if filter.lower() in p.lower()]
    return "\n".join(pk) or "none"


@mcp.tool()
def open_app(package_or_name: str) -> str:
    """Launch an app by package name (com.whatsapp) or a word in it (whatsapp, chrome, camera)."""
    q = package_or_name.strip()
    if "." not in q:
        cands = [l.split(":", 1)[1].strip() for l in _sh("pm list packages").splitlines()
                 if l.startswith("package:") and q.lower() in l.lower()]
        if not cands:
            return f"no package matching {q!r}; try list_apps"
        cands.sort(key=len)
        q = cands[0]
    out = _sh(f"monkey -p {q} -c android.intent.category.LAUNCHER 1")
    if "No activities found" in out or "aborted" in out.lower():
        return f"{q} has no launchable activity"
    return f"launched {q}"


@mcp.tool()
def open_url(url: str) -> str:
    """Open a URL or deep link (https://..., tel:..., geo:...) on the phone."""
    _sh(f"am start -a android.intent.action.VIEW -d '{url}'")
    return f"opened {url}"


@mcp.tool()
def current_app() -> str:
    """Report which app/activity is in the foreground."""
    out = _sh("dumpsys activity activities | grep -E 'topResumedActivity|mResumedActivity' | head -2")
    return out.strip() or "unknown"


@mcp.tool()
def device_info() -> str:
    """Model, Android version, battery, screen state and resolution."""
    model = _sh("getprop ro.product.model").strip()
    ver = _sh("getprop ro.build.version.release").strip()
    batt = _sh("dumpsys battery | grep -E '^  (level|status|AC powered|USB powered):'").strip()
    awake = _sh("dumpsys power | grep -m1 mWakefulness=").strip()
    lock = _sh("dumpsys window | grep -m1 -E 'mDreamingLockscreen|isKeyguardShowing|mShowingLockscreen'").strip()
    w, h = _screen_size()
    return (f"{model}, Android {ver}\nscreen {w}x{h} (screenshots are {SHOT_WIDTH} px wide)\n"
            f"{awake}\n{lock}\n{batt}")


@mcp.tool()
def shell(command: str) -> str:
    """Run an adb shell command on the phone and return its output (for anything not covered)."""
    return _sh(command, timeout=60)[-8000:]


@mcp.tool()
def start_mirror(stay_awake: bool = True) -> str:
    """Open a live scrcpy mirror window on the PC so the user can watch (and also control) the phone."""
    import glob
    exe = shutil.which("scrcpy") or next(iter(glob.glob(os.path.expandvars(
        r"%LOCALAPPDATA%\Microsoft\WinGet\Packages\Genymobile.scrcpy*\**\scrcpy.exe"),
        recursive=True)), "")
    if not exe or not os.path.exists(exe):
        return "scrcpy not found; install with: winget install Genymobile.scrcpy"
    args = [exe, "--window-title", "Phone (Claude)", "--max-size", "1280"]
    if stay_awake:
        args.append("--stay-awake")
    serial = _serial or _auto_serial()
    if serial:
        args += ["-s", serial]
    env = dict(os.environ, ADB=ADB)
    subprocess.Popen(args, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return "mirror window started"


if __name__ == "__main__":
    mcp.run()
