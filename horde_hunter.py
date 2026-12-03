"""
Horde Hunter: keeps retrying Horde character creation on the WoW Forever PvP ruleset.

What it does, in a loop:
  * launches WoW Forever through Battle.net (Battle.net does the login, no password needed)
  * goes to the PvP ruleset, picks a Horde race, rolls a random name and clicks Finish
  * reads the result with Windows' built-in OCR:
      - "faction is currently unavailable"  -> waits, then tries again
      - "currently throttled"               -> backs off for several minutes
      - name problems                       -> rolls a new name
      - back at character select            -> SUCCESS: alarm, screenshot, stops
  * fully closes and relaunches the game every N minutes (fresh session), and whenever it gets stuck

Stop it at any time with Ctrl+Shift+Q, by slamming the mouse into the top-left corner of the screen,
or by closing the console window.

Usage:
  python horde_hunter.py                 run until success (or until stopped)
  python horde_hunter.py --until 09:00   also stop at 9:00 AM
  python horde_hunter.py --detect        print what the script sees on screen right now, then exit
  python horde_hunter.py --setup         create config.json with private phone-alert topics (Setup.cmd runs this)
  python horde_hunter.py --test-alert    send a test phone alert, then exit
"""
from __future__ import annotations

import argparse
import csv
import ctypes
import ctypes.wintypes as wt
import datetime as dt
import json
import random
import re
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
import winsound
from pathlib import Path

import mss
import winocr
from PIL import Image

ROOT = Path(__file__).resolve().parent
LOG_DIR = ROOT / "logs"
SHOT_DIR = ROOT / "screenshots"
CONFIG_PATH = ROOT / "config.json"

DEFAULT_CONFIG = {
    "battlenet_path": r"C:\Program Files (x86)\Battle.net\Battle.net.exe",
    "launch_code": "WoWF",
    "wow_exe_suffix": r"\_forever_\wow.exe",
    "ruleset": "PvP",
    "attempt_interval_seconds": [45, 75],
    "throttle_backoff_seconds": [300, 600],
    "restart_every_minutes": 15,
    "stuck_timeout_seconds": 180,
    "launch_timeout_seconds": 150,
    "alarm_seconds": 60,
    "notify": {"ntfy_topic": "", "ntfy_log_topic": "", "log_digest_minutes": 10, "discord_webhook": ""},
}
EXAMPLE_CONFIG_PATH = ROOT / "config.example.json"

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32


# --------------------------------------------------------------------------- setup / logging

def set_dpi_aware() -> None:
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per-monitor v2
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            user32.SetProcessDPIAware()


def keep_awake(on: bool = True) -> None:
    # ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED: no sleep, no screen-off, no idle lock
    kernel32.SetThreadExecutionState(0x80000003 if on else 0x80000000)


def load_config() -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONFIG_PATH.exists():
        user = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))  # tolerate Notepad's BOM
        for k, v in user.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    return cfg


def setup_config() -> int:
    """Create config.json (from config.example.json) with fresh private ntfy topics, plus QR codes for them."""
    if CONFIG_PATH.exists():
        print("config.json already exists; keeping your settings.")
    else:
        topic = f"horde-hunter-{secrets.token_hex(12)}"
        if EXAMPLE_CONFIG_PATH.exists():
            text = EXAMPLE_CONFIG_PATH.read_text(encoding="utf-8-sig")
            text = (text.replace('"ntfy_topic": ""', f'"ntfy_topic": "{topic}"')
                        .replace('"ntfy_log_topic": ""', f'"ntfy_log_topic": "{topic}-log"'))
        else:
            cfg = json.loads(json.dumps(DEFAULT_CONFIG))
            cfg["notify"].update(ntfy_topic=topic, ntfy_log_topic=f"{topic}-log")
            text = json.dumps(cfg, indent=2) + "\n"
        json.loads(text)  # make sure it is still valid JSON
        CONFIG_PATH.write_text(text, encoding="utf-8")
        print("Created config.json with your own private phone-alert topics.")
    n = load_config()["notify"]
    server = n.get("ntfy_server", "https://ntfy.sh").rstrip("/")
    topics = [(n.get("ntfy_topic"), "phone-alerts-qr.png", "alerts (success)"),
              (n.get("ntfy_log_topic"), "phone-log-qr.png", "log digest (optional)")]
    try:
        import qrcode
    except ImportError:
        qrcode = None
    for topic, file, what in topics:
        if not topic:
            continue
        print(f"  ntfy topic for {what}: {topic}")
        if qrcode:
            qrcode.make(f"{server}/{topic}").save(ROOT / file)
            print(f"    QR code to scan with the ntfy app: {file}")
    return 0


def now() -> float:
    return time.time()


def stamp() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


LOG_BUFFER: list[str] = []  # lines not yet sent in a phone log digest


def log(msg: str) -> None:
    line = f"[{stamp()}] {msg}"
    print(line, flush=True)
    LOG_BUFFER.append(line)
    LOG_DIR.mkdir(exist_ok=True)
    with open(LOG_DIR / f"hunter_{dt.date.today():%Y-%m-%d}.log", "a", encoding="utf-8") as f:
        f.write(line + "\n")


def record_attempt(result: str, detail: str = "") -> None:
    LOG_DIR.mkdir(exist_ok=True)
    path = LOG_DIR / "attempts.csv"
    new = not path.exists()
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if new:
            w.writerow(["time", "result", "detail"])
        w.writerow([stamp(), result, detail])


def save_shot(img: Image.Image, tag: str) -> Path:
    SHOT_DIR.mkdir(exist_ok=True)
    path = SHOT_DIR / f"{dt.datetime.now():%Y%m%d_%H%M%S}_{tag}.png"
    img.save(path)
    # keep the folder from growing forever (successes are never deleted)
    shots = sorted(p for p in SHOT_DIR.glob("*.png") if "SUCCESS" not in p.name)
    for old in shots[:-60]:
        old.unlink(missing_ok=True)
    return path


# --------------------------------------------------------------------------- stop controls

class StopHunt(Exception):
    pass


STOP_AT: dt.datetime | None = None


def check_stop() -> None:
    ks = user32.GetAsyncKeyState
    if ks(0x11) & 0x8000 and ks(0x10) & 0x8000 and ks(0x51) & 0x8000:  # Ctrl+Shift+Q
        raise StopHunt("Ctrl+Shift+Q pressed")
    pt = wt.POINT()
    user32.GetCursorPos(ctypes.byref(pt))
    if pt.x <= 2 and pt.y <= 2:
        raise StopHunt("mouse moved to the top-left corner")
    if STOP_AT and dt.datetime.now() >= STOP_AT:
        raise StopHunt(f"reached stop time {STOP_AT:%H:%M}")


def sleep(seconds: float) -> None:
    end = now() + seconds
    while True:
        check_stop()
        left = end - now()
        if left <= 0:
            return
        time.sleep(min(0.1, left))


# --------------------------------------------------------------------------- process / window

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000


def process_path(pid: int) -> str:
    h = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wt.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        kernel32.CloseHandle(h)


def pids_by_image(image: str) -> list[int]:
    out = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {image}", "/FO", "CSV", "/NH"],
                         capture_output=True, text=True, creationflags=0x08000000).stdout
    pids = []
    for row in csv.reader(out.splitlines()):
        if len(row) > 1 and row[0].lower() == image.lower():
            try:
                pids.append(int(row[1]))
            except ValueError:
                pass
    return pids


def wow_pids(cfg) -> list[int]:
    suffix = cfg["wow_exe_suffix"].lower()
    return [p for p in pids_by_image("Wow.exe") if process_path(p).lower().endswith(suffix)]


def find_wow_window(cfg) -> int | None:
    pids = set(wow_pids(cfg))
    if not pids:
        return None
    found: list[tuple[int, int]] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    def cb(hwnd, _):
        if user32.IsWindowVisible(hwnd):
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in pids:
                r = wt.RECT()
                user32.GetClientRect(hwnd, ctypes.byref(r))
                found.append((r.right * r.bottom, hwnd))
        return True

    user32.EnumWindows(cb, 0)
    found = [f for f in found if f[0] > 640 * 480]
    return max(found)[1] if found else None


def client_rect(hwnd: int) -> tuple[int, int, int, int]:
    r = wt.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(r))
    pt = wt.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return pt.x, pt.y, r.right, r.bottom


def desktop_locked() -> bool:
    """True while Windows is on the lock screen (nothing can be seen or clicked then)."""
    h = user32.OpenInputDesktop(0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
    if not h:
        return True
    try:
        return not user32.SwitchDesktop(h)
    finally:
        user32.CloseDesktop(h)


user32.GetForegroundWindow.restype = wt.HWND
user32.GetWindowThreadProcessId.argtypes = [wt.HWND, ctypes.POINTER(wt.DWORD)]


def focus(hwnd: int) -> bool:
    """Bring the game to the front. Returns False if another window stays on top."""
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        time.sleep(0.5)
    if user32.GetForegroundWindow() != hwnd:
        user32.keybd_event(0x12, 0, 0, 0)  # tap Alt so Windows allows the focus change
        user32.keybd_event(0x12, 0, 2, 0)
        user32.SetForegroundWindow(hwnd)
        user32.BringWindowToTop(hwnd)
        time.sleep(0.4)
    if user32.GetForegroundWindow() != hwnd:
        fg = user32.GetForegroundWindow()
        fg_tid = user32.GetWindowThreadProcessId(fg, None) if fg else 0
        my_tid = kernel32.GetCurrentThreadId()
        if fg_tid and fg_tid != my_tid:
            user32.AttachThreadInput(my_tid, fg_tid, True)
            user32.SetForegroundWindow(hwnd)
            user32.BringWindowToTop(hwnd)
            user32.AttachThreadInput(my_tid, fg_tid, False)
        time.sleep(0.4)
    return user32.GetForegroundWindow() == hwnd


def click(x: float, y: float) -> None:
    check_stop()
    user32.SetCursorPos(int(x), int(y))
    time.sleep(0.12)
    user32.SetCursorPos(int(x) + 1, int(y))  # nudge so the game registers a hover
    time.sleep(0.08)
    user32.mouse_event(0x0002, 0, 0, 0, 0)  # left down
    time.sleep(0.07)
    user32.mouse_event(0x0004, 0, 0, 0, 0)  # left up
    time.sleep(0.15)


# --------------------------------------------------------------------------- screen reading

def squash(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", s.lower())


class Screen:
    def __init__(self, img: Image.Image, origin: tuple[int, int]):
        self.img = img
        self.ox, self.oy = origin
        self.w, self.h = img.size
        res = winocr.recognize_pil_sync(img, "en-US")
        self.lines = []
        for line in res.get("lines", []):
            rects = [w["bounding_rect"] for w in line["words"]]
            if not rects:
                continue
            x0 = min(r["x"] for r in rects)
            y0 = min(r["y"] for r in rects)
            x1 = max(r["x"] + r["width"] for r in rects)
            y1 = max(r["y"] + r["height"] for r in rects)
            self.lines.append({"text": line["text"], "sq": squash(line["text"]), "box": (x0, y0, x1, y1)})
        self.all = "".join(l["sq"] for l in self.lines)

    def has(self, *words: str) -> bool:
        return all(squash(w) in self.all for w in words)

    def any(self, *words: str) -> bool:
        return any(squash(w) in self.all for w in words)

    def find(self, label: str, exact: bool = True, region: tuple[float, float, float, float] | None = None):
        """Screen (absolute) center of the first OCR line matching label. region = fractions x0,y0,x1,y1."""
        target = squash(label)
        for pass_exact in ([True, False] if not exact else [True]):
            for l in self.lines:
                x0, y0, x1, y1 = l["box"]
                cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
                if region and not (region[0] * self.w <= cx <= region[2] * self.w and
                                   region[1] * self.h <= cy <= region[3] * self.h):
                    continue
                if (l["sq"] == target) if pass_exact else (target in l["sq"]):
                    return self.ox + cx, self.oy + cy
        return None

    def text(self) -> str:
        return " | ".join(l["text"] for l in self.lines)


def capture(hwnd: int) -> Screen:
    x, y, w, h = client_rect(hwnd)
    with mss.MSS() as s:
        shot = s.grab({"left": x, "top": y, "width": w, "height": h})
    img = Image.frombytes("RGB", shot.size, shot.rgb)
    return Screen(img, (x, y))


def read_name(scr: Screen) -> str:
    """OCR the (small) name boxes on the Customize screen at 2x for accuracy."""
    lab = scr.find("Full Name", region=(0.25, 0, 0.75, 0.15))
    if not lab:
        return ""
    lx, ly = lab[0] - scr.ox, lab[1] - scr.oy
    for top, bottom, half in ((0.0075, 0.038, 0.37), (0.012, 0.035, 0.333), (-0.008, 0.034, 0.36)):
        box = (int(max(0, lx - half * scr.h)), int(max(0, ly + top * scr.h)),
               int(min(scr.w, lx + half * scr.h)), int(min(scr.h, ly + bottom * scr.h)))
        crop = scr.img.crop(box)
        crop = crop.resize((crop.width * 2, crop.height * 2), Image.LANCZOS)
        res = winocr.recognize_pil_sync(crop, "en-US")
        parts = [w for l in res.get("lines", [])
                 if squash(l["text"]) not in ("fullname", "typesecondaryname", "")
                 for w in l["text"].split() if re.fullmatch(r"[A-Z][a-z']+", w)]
        if parts:
            return " ".join(parts)
    return ""


# --------------------------------------------------------------------------- state detection

NAME_PROBLEMS = ("invalid", "inuse", "taken", "notallowed", "reserved", "profan", "alreadyexists",
                 "toolong", "tooshort", "mustcontain", "consecutive", "cannotuse", "unavailable")


def classify(scr: Screen) -> str:
    if scr.any("throttled"):
        return "THROTTLED"
    if scr.has("unavailable") and scr.any("imbalance", "population"):
        return "LOCKED"
    if scr.any("positioninqueue", "inqueue", "estimatedtime", "realmisfull", "rulesetisfull"):
        return "QUEUE"
    if scr.any("disconnected", "lostconnection", "unabletoconnect", "reconnect", "connectionlost"):
        return "DISCONNECTED"
    okay = scr.find("Okay")
    if okay and scr.has("name") and scr.any(*NAME_PROBLEMS):
        return "NAME_ERROR"
    if scr.has("chooseyourgameplayruleset"):
        return "RULESET"
    if scr.any("loggingin", "connecting", "retrieving", "authenticating", "creatingcharacter",
               "loadingcharacter", "pleasewait"):
        return "BUSY"
    if okay:
        return "POPUP"
    if scr.has("fullname") and scr.has("finish"):
        return "CUSTOMIZE"
    if scr.has("customize") and scr.any("horde", "alliance"):
        return "RACE"
    if scr.has("enterworld"):
        return "CHARSELECT"
    return "UNKNOWN"


def charselect_ruleset(scr: Screen) -> str:
    for name in ("Roleplay PvP", "Roleplay", "PvP", "Normal"):
        if scr.find(name, region=(0.6, 0, 1, 0.25)):
            return name
    return "?"


def charselect_has_characters(scr: Screen) -> bool:
    return any(re.match(r"^level\d+", l["sq"]) for l in scr.lines)


# --------------------------------------------------------------------------- game control

def battlenet_running() -> bool:
    return bool(pids_by_image("Battle.net.exe"))


def launch_game(cfg) -> int | None:
    bnet = cfg["battlenet_path"]
    if not battlenet_running():
        log("Starting Battle.net...")
        subprocess.Popen(f'"{bnet}"', creationflags=0x08000000)
        sleep(35)  # a cold Battle.net ignores launch commands until it has finished starting
    for attempt in range(3):
        log(f"Launching WoW Forever (launch {cfg['launch_code']})...")
        subprocess.Popen(f'"{bnet}" --exec="launch {cfg["launch_code"]}"', creationflags=0x08000000)
        end = now() + cfg["launch_timeout_seconds"]
        while now() < end:
            hwnd = find_wow_window(cfg)
            if hwnd:
                log("Game window is up.")
                sleep(8)
                return hwnd
            sleep(3)
        log("Game did not open in time; retrying launch.")
    return None


def close_game(cfg) -> None:
    hwnd = find_wow_window(cfg)
    if hwnd:
        user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE, a normal quit
    end = now() + 20
    while now() < end and wow_pids(cfg):
        sleep(1)
    for pid in wow_pids(cfg):
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True, creationflags=0x08000000)
    sleep(4)


def notify(cfg, message: str, priority: str = "urgent", tags: str = "") -> bool:
    """Push to the phone. priority: urgent (success), default, low (nightly summary)."""
    n = cfg.get("notify", {})
    try:
        if n.get("ntfy_topic"):
            headers = {"Title": "Horde Hunter", "Priority": priority}
            if tags:
                headers["Tags"] = tags
            req = urllib.request.Request(f"{n.get('ntfy_server', 'https://ntfy.sh').rstrip('/')}/{n['ntfy_topic']}",
                                         data=message.encode("utf-8"), headers=headers)
            urllib.request.urlopen(req, timeout=10)
        if n.get("discord_webhook"):
            req = urllib.request.Request(n["discord_webhook"], data=json.dumps({"content": message}).encode(),
                                         headers={"Content-Type": "application/json", "User-Agent": "HordeHunter"})
            urllib.request.urlopen(req, timeout=10)
        return True
    except Exception as e:  # never let a notification failure crash the hunt
        log(f"Notification failed: {e}")
        return False


_next_digest = 0.0


def build_digest(lines: list[str]) -> str:
    """Condense log lines: count attempts, keep every notable line (restarts, errors, popups...)."""
    attempts = [l for l in lines if "] Attempt " in l]
    locked = sum("still locked" in l for l in attempts)
    throttled = sum("throttled" in l for l in attempts)
    restarts = sum("Restarting the game" in l for l in lines)
    routine = ("] Screen: ", "] Clicking Finish", "] Attempt ", "] Game window is up", "=====", "] Stop: Ctrl")
    notable = [f"{l[12:20]} {l[22:]}" for l in lines if not any(r in l for r in routine)]
    head = f"{lines[0][12:17]}-{lines[-1][12:17]}: {len(attempts)} attempts"
    if attempts:
        head += f" ({locked} locked" + (f", {throttled} throttled" if throttled else "") + ")"
        head += f", last at {attempts[-1][12:17]}"
    if restarts:
        head += f", {restarts} game restart" + ("s" if restarts > 1 else "")
    body = "\n".join(notable)
    if len(body) > 3300:  # ntfy messages over 4 KB turn into attachments
        body = "...\n" + body[-3300:]
    return head + ("\n" + body if body else "")


def send_log_digest(cfg, force: bool = False) -> None:
    """Every few minutes, post the new log lines (condensed) to the separate log topic."""
    global _next_digest
    n = cfg.get("notify", {})
    topic = n.get("ntfy_log_topic")
    if not topic:
        LOG_BUFFER.clear()
        return
    if not force and now() < _next_digest:
        return
    _next_digest = now() + float(n.get("log_digest_minutes", 10)) * 60
    if not LOG_BUFFER:
        return
    lines = LOG_BUFFER[:]
    LOG_BUFFER.clear()
    try:
        req = urllib.request.Request(f"{n.get('ntfy_server', 'https://ntfy.sh').rstrip('/')}/{topic}",
                                     data=build_digest(lines).encode("utf-8"),
                                     headers={"Title": "Horde Hunter log", "Priority": "min", "Tags": "scroll"})
        urllib.request.urlopen(req, timeout=10)
    except Exception as e:
        print(f"[{stamp()}] Log digest failed: {e}", flush=True)  # print only, so it isn't re-sent
        LOG_BUFFER[:0] = lines[-200:]  # try again next time


def celebrate(cfg, scr: Screen, message: str) -> None:
    path = save_shot(scr.img, "SUCCESS")
    log(f"*** {message} *** screenshot: {path}")
    record_attempt("SUCCESS", message)
    notify(cfg, message, "urgent", "tada,crossed_swords")
    keep_awake(True)

    def alarm():
        end = now() + cfg["alarm_seconds"]
        while now() < end:
            winsound.PlaySound("SystemExclamation", winsound.SND_ALIAS)
            time.sleep(0.6)

    threading.Thread(target=alarm, daemon=True).start()
    user32.MessageBoxW(0, message + "\n\nThe game was left open at character select.", "Horde Hunter", 0x40040)


# --------------------------------------------------------------------------- main loop

class Hunter:
    def __init__(self, cfg):
        self.cfg = cfg
        self.session_start = now()
        self.next_attempt = 0.0
        self.need_name = True
        self.finish_at: float | None = None   # when we last clicked Finish
        self.finish_name = ""
        self.attempts = 0
        self.locked_count = 0
        self.stuck_since: float | None = None
        self.last_state = ""
        self.last_charselect_check: str | None = None
        self.unknown_shots = 0
        self.locked_alert_sent = False
        self.waiting = False  # True during the pause between attempts
        self.last_focus_warn = 0.0

    # -- helpers
    def restart(self, why: str) -> None:
        log(f"Restarting the game ({why}).")
        record_attempt("RESTART", why)
        close_game(self.cfg)
        self.session_start = now()
        self.finish_at = None
        self.need_name = True
        self.stuck_since = None
        self.last_charselect_check = None
        if not launch_game(self.cfg):
            log("Launch failed 3 times; waiting 5 minutes before trying again.")
            sleep(300)

    def restart_due(self) -> bool:
        return now() - self.session_start > self.cfg["restart_every_minutes"] * 60

    def click_label(self, scr: Screen, label: str, exact=True, region=None) -> bool:
        pos = scr.find(label, exact=exact, region=region)
        if pos:
            click(*pos)
            return True
        return False

    def wait_between_attempts(self) -> None:
        lo, hi = self.cfg["attempt_interval_seconds"]
        self.next_attempt = now() + random.uniform(lo, hi)

    # -- one step of the state machine
    def step(self) -> bool:
        """Returns True when the hunt is over (success)."""
        cfg = self.cfg
        if desktop_locked():
            if self.last_state != "PC_LOCKED":
                log("The PC is locked - waiting until it is unlocked (sign in to let the hunt continue).")
                self.last_state = "PC_LOCKED"
                if not self.locked_alert_sent:
                    notify(cfg, "Your PC is locked, so the hunt is paused. Sign in to let it continue.",
                           "default", "lock")
                    self.locked_alert_sent = True
            sleep(30)
            self.stuck_since = None
            return False
        hwnd = find_wow_window(cfg)
        if not hwnd:
            self.restart("game not running")
            return False
        if self.waiting and now() < self.next_attempt:
            # Between attempts: leave the PC alone (no focus grabbing) until the next try.
            sleep(min(5.0, self.next_attempt - now()))
            return False
        self.waiting = False
        was_in_front = user32.GetForegroundWindow() == hwnd
        if focus(hwnd) and not was_in_front:
            sleep(1.0)  # the game ignores clicks for a moment right after it gets focus
        if user32.GetForegroundWindow() != hwnd:
            # Something else is on top: don't read or click anything until the game is in front.
            if now() - self.last_focus_warn > 60:
                log("WoW isn't in front (another window is on top); waiting to get focus back.")
                self.last_focus_warn = now()
            sleep(2)
            return False
        scr = capture(hwnd)
        state = classify(scr)
        if state != self.last_state:
            log(f"Screen: {state}")
            self.last_state = state

        if state in ("UNKNOWN", "BUSY", "QUEUE"):
            if state == "QUEUE":
                self.stuck_since = None
                sleep(15)
                return False
            # If Finish led somewhere unexpected (e.g. straight into the world), the stuck-restart below
            # relaunches the game and the PvP character list then shows the new character -> success.
            self.stuck_since = self.stuck_since or now()
            if now() - self.stuck_since > cfg["stuck_timeout_seconds"]:
                if self.finish_at:
                    log("Game left the creation screen after Finish - possibly created! Relaunching to check.")
                if self.unknown_shots < 20:
                    save_shot(scr.img, f"stuck_{state}")
                    self.unknown_shots += 1
                log(f"Stuck on {state} screen. Text seen: {scr.text()[:300]}")
                self.restart(f"stuck on {state}")
            else:
                sleep(2)
            return False
        self.stuck_since = None

        if state == "DISCONNECTED":
            log(f"Disconnected: {scr.text()[:200]}")
            self.restart("disconnected")
            return False

        if state == "LOCKED":
            self.attempts += 1
            self.locked_count += 1
            self.finish_at = None
            log(f"Attempt {self.attempts}: Horde is still locked.")
            record_attempt("LOCKED", self.finish_name)
            self.click_label(scr, "Okay")
            self.wait_between_attempts()
            self.waiting = True
            if self.restart_due():
                self.restart(f"scheduled fresh session every {cfg['restart_every_minutes']} min")
            return False

        if state == "THROTTLED":
            self.attempts += 1
            self.finish_at = None
            lo, hi = cfg["throttle_backoff_seconds"]
            wait = random.uniform(lo, hi)
            log(f"Attempt {self.attempts}: throttled by the server. Backing off {wait / 60:.1f} min.")
            record_attempt("THROTTLED", self.finish_name)
            self.click_label(scr, "Okay")
            self.next_attempt = now() + wait
            self.waiting = True
            return False

        if state == "NAME_ERROR":
            self.finish_at = None
            log(f"Name rejected ({self.finish_name}): {scr.text()[:160]}")
            record_attempt("NAME_ERROR", self.finish_name)
            self.click_label(scr, "Okay")
            self.need_name = True
            self.next_attempt = now() + 3
            return False

        if state == "POPUP":
            log(f"Unrecognized popup, pressing Okay: {scr.text()[:200]}")
            save_shot(scr.img, "popup")
            record_attempt("POPUP", scr.text()[:200])
            self.click_label(scr, "Okay")
            self.finish_at = None
            self.need_name = True
            self.next_attempt = max(self.next_attempt, now() + 20)
            return False

        if state == "RULESET":
            want = cfg["ruleset"]
            if self.click_label(scr, want, region=(0, 0.25, 1, 0.5)):
                sleep(1)
                self.click_label(scr, "Select", region=(0.75, 0.85, 1, 1))
                sleep(6)
            else:
                log(f"Could not find the '{want}' ruleset card. Text: {scr.text()[:200]}")
                sleep(3)
            return False

        if state == "RACE":
            lab = scr.find("HORDE", region=(0, 0, 0.25, 0.15))
            if lab:
                rx, ry = lab[0], lab[1] + 0.049 * scr.h
            else:
                rx, ry = scr.ox + 0.228 * scr.h, scr.oy + 0.130 * scr.h
            click(rx, ry)  # first Horde race (Orc)
            sleep(1.5)
            self.click_label(scr, "Customize", region=(0.75, 0.85, 1, 1))
            self.need_name = True
            sleep(3)
            return False

        if state == "CUSTOMIZE":
            if self.finish_at:
                # Finish was clicked but no popup came back (yet).
                if now() - self.finish_at < 7:
                    sleep(1.0)
                    return False
                log("No reply to Finish after 7s (click probably missed); clicking again.")
                self.finish_at = None
            if now() < self.next_attempt:
                sleep(min(2.0, self.next_attempt - now()))
                return False
            if self.restart_due():
                self.restart(f"scheduled fresh session every {cfg['restart_every_minutes']} min")
                return False
            name = read_name(scr)
            if self.need_name or not name.strip():
                lab = scr.find("Full Name", region=(0.25, 0, 0.75, 0.15))
                if lab:
                    click(lab[0] - 0.3052 * scr.h, lab[1] + 0.0222 * scr.h)  # random-name dice
                    sleep(1.2)
                    name = read_name(capture(hwnd))
                self.need_name = False
            fin = scr.find("Finish", region=(0.75, 0.85, 1, 1))
            if not fin:
                sleep(2)
                return False
            self.finish_name = name
            log(f"Clicking Finish as '{name or '?'}'.")
            click(*fin)
            self.finish_at = now()
            sleep(3)
            return False

        if state == "CHARSELECT":
            ruleset = charselect_ruleset(scr)
            if self.finish_at and now() - self.finish_at < 120:
                sleep(3)  # let the list refresh, then confirm
                scr2 = capture(hwnd)
                tokens = [squash(t)[:5] for t in self.finish_name.split() if len(squash(t)) >= 4]
                confirmed = any(t in scr2.all for t in tokens)
                celebrate(cfg, scr2, f"HORDE CHARACTER CREATED on {ruleset}: {self.finish_name or '(name not read)'}"
                                     + ("" if confirmed else " (name not confirmed on screen - please check)"))
                return True
            # Not right after Finish: decide where to go.
            if ruleset != self.cfg["ruleset"]:
                if self.last_charselect_check != "ruleset":
                    log(f"Character select is on '{ruleset}', switching to {cfg['ruleset']}.")
                self.last_charselect_check = "ruleset"
                if not self.click_label(scr, "Ruleset", region=(0.3, 0, 0.7, 0.1)):
                    sleep(3)
                else:
                    sleep(3)
                return False
            if charselect_has_characters(scr):
                # Check twice a few seconds apart: right after switching rulesets the old list can linger.
                if self.last_charselect_check != "has_chars":
                    self.last_charselect_check = "has_chars"
                    sleep(6)
                    return False
                celebrate(cfg, scr, f"You already have a character on the {ruleset} ruleset. "
                                    "If it is Horde, you're done; if it is Alliance, it blocks Horde creation.")
                return True
            self.last_charselect_check = None
            if not self.click_label(scr, "Create Character", region=(0.6, 0.8, 1, 1)):
                sleep(3)
            else:
                sleep(3)
            return False

        sleep(2)
        return False


def detect_only(cfg) -> None:
    hwnd = find_wow_window(cfg)
    if not hwnd:
        print("WoW Forever is not running.")
        return
    focus(hwnd)
    scr = capture(hwnd)
    state = classify(scr)
    print(f"Window: {client_rect(hwnd)}  State: {state}")
    if state == "CHARSELECT":
        print(f"Ruleset: {charselect_ruleset(scr)}  has characters: {charselect_has_characters(scr)}")
    if state in ("CUSTOMIZE",):
        print(f"Name: {read_name(scr)!r}")
    for l in scr.lines:
        print(f"  {l['text']!r} @ {tuple(int(v) for v in l['box'])}")


def main() -> int:
    global STOP_AT
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--until", help="stop at this local time, e.g. 09:00")
    ap.add_argument("--detect", action="store_true", help="show what the script sees, then exit")
    ap.add_argument("--interval", type=int, nargs=2, metavar=("MIN", "MAX"), help="seconds between attempts")
    ap.add_argument("--restart-minutes", type=float, help="relaunch the game every N minutes")
    ap.add_argument("--test-alert", action="store_true", help="send a test phone alert, then exit")
    ap.add_argument("--setup", action="store_true", help="create config.json with private alert topics, then exit")
    args = ap.parse_args()

    if args.setup:
        return setup_config()
    set_dpi_aware()
    cfg = load_config()
    if args.test_alert:
        if not (cfg["notify"].get("ntfy_topic") or cfg["notify"].get("discord_webhook")):
            print("No alert set up in config.json (notify.ntfy_topic / notify.discord_webhook).")
            return 1
        ok = notify(cfg, "Test alert: phone alerts are working. You'll get an urgent one like this "
                         "the moment a Horde character is created.", "urgent", "white_check_mark")
        print("Test alert sent." if ok else "Test alert FAILED - see the message above.")
        if cfg["notify"].get("ntfy_log_topic"):
            LOG_BUFFER.clear()
            log("Test: the hunt log shows up here as a digest every few minutes.")
            send_log_digest(cfg, force=True)
            print("Test log digest sent to the log topic.")
        return 0 if ok else 1
    if args.interval:
        cfg["attempt_interval_seconds"] = args.interval
    if args.restart_minutes:
        cfg["restart_every_minutes"] = args.restart_minutes
    if args.detect:
        detect_only(cfg)
        return 0

    if args.until:
        hh, mm = map(int, args.until.split(":"))
        t = dt.datetime.now().replace(hour=hh, minute=mm, second=0, microsecond=0)
        if t <= dt.datetime.now():
            t += dt.timedelta(days=1)
        STOP_AT = t

    # Only one hunter at a time (e.g. a manual run is still going when the 11 PM task fires).
    global _MUTEX
    _MUTEX = kernel32.CreateMutexW(None, False, "Local\\WoWForeverHordeHunter")
    if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
        log("Another Horde Hunter is already running - this copy will exit.")
        return 0

    log("=" * 60)
    log(f"Horde Hunter started. Ruleset {cfg['ruleset']}, attempt every {cfg['attempt_interval_seconds']} s, "
        f"fresh session every {cfg['restart_every_minutes']} min"
        + (f", stopping at {STOP_AT:%a %H:%M}" if STOP_AT else "") + ".")
    log("Stop: Ctrl+Shift+Q, or move the mouse to the top-left corner of the screen.")
    keep_awake(True)
    global _next_digest
    _next_digest = now() + 120  # first phone log digest ~2 min in, then every log_digest_minutes
    hunter = Hunter(cfg)
    if not find_wow_window(cfg) and not desktop_locked():
        launch_game(cfg)
        hunter.session_start = now()
    try:
        while True:
            try:
                if hunter.step():
                    send_log_digest(cfg, force=True)
                    return 0
                send_log_digest(cfg)
            except StopHunt:
                raise
            except Exception as e:  # keep hunting through odd glitches
                log(f"Error: {e!r}; continuing in 10s.")
                sleep(10)
    except StopHunt as e:
        log(f"Stopped: {e}. {hunter.attempts} attempts this run ({hunter.locked_count} locked).")
        if str(e).startswith("reached stop time"):
            notify(cfg, f"Run finished at {dt.datetime.now():%H:%M}: {hunter.attempts} attempts, "
                        f"Horde still locked. It will try again tonight.", "low", "zzz")
        send_log_digest(cfg, force=True)
        return 0
    finally:
        keep_awake(False)


if __name__ == "__main__":
    sys.exit(main())
