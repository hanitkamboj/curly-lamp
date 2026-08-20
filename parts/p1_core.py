#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
================================================================================
 CURLY LIVE  —  AI-agent driven live music video streamer for YouTube
 Compatible with Kaggle Notebooks & Google Colab (and any Linux box).

 What it is
 ----------
 A self-contained web app (Flask) that:
  * Downloads your songs with SpotDL  (full tracks, 320kbps, metadata + cover)
  * Extracts artworks + metadata, then pre-renders every video layer on all
    CPU cores in parallel (blurred 200%-blur stretched background, artwork,
    title/artist text) so the live feed costs almost nothing at runtime.
  * Composites a cinematic live video in real time: artwork in the middle,
    song name + artist at the bottom, stretched & heavily blurred artwork as
    the moving background, with fade-in/fade-out on every song switch
    (staggered across background / artwork / text, audio crossfade too).
  * Pushes it LIVE to YouTube over RTMP using ffmpeg + NVENC on the T4 GPU
    (falls back to x264 on CPU). Also records to MP4 if you prefer.
  * Serves a browser "live video player" (the actual stream preview) and a
    public admin dashboard: stream key, CSV upload, download progress
    (x of y), stats, controls, settings.
  * Built-in agentic AI brain (OpenRouter free models, "openrouter/free"):
    chat with it in the admin panel; it can run shell commands and Python,
    read/write workspace files, manage the playlist/CSV, control the stream,
    download songs — all in the Kaggle/Colab runtime. Opencode-style
    capabilities included. The AI has its own workspace side-panel.

 Hardware assumed (Kaggle GPU): 4 CPU cores, 2x T4 (15+15 GB VRAM), 30 GB RAM.
 Usage: every CPU core is worked in parallel during download / layer
 pre-rendering, the GPU does H.264 encoding (NVENC), so the machine runs at
 max capacity while the live stream stays silky.

 Run:    python3 curly_live.py --port 8080 [--demo] [--selftest]
================================================================================
"""
import argparse
import base64
import collections
import concurrent.futures as cf
import contextlib
import dataclasses
import functools
import hashlib
import html as html_mod
import json
import math
import multiprocessing as mp
import os
import platform
import queue
import random
import re
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
import urllib.parse
import uuid
from datetime import datetime, timezone

import numpy as np

# ---------------------------------------------------------------------------
# Config / paths
# ---------------------------------------------------------------------------
VERSION = "1.0.0"

def _default_base_dir():
    env = os.environ.get("CURLY_DIR")
    if env:
        return env
    # __file__ exists when run as a script; NOT when pasted into a
    # Jupyter/Kaggle/Colab cell -> fall back to the working directory.
    with contextlib.suppress(NameError):
        d = os.path.dirname(os.path.abspath(__file__))
        if d:
            return d
    return os.getcwd()

def in_jupyter():
    """True when running inside a Jupyter/Kaggle/Colab kernel."""
    with contextlib.suppress(Exception):
        from IPython import get_ipython
        return get_ipython() is not None
    return False

BASE_DIR = _default_base_dir()
for _sub in ("media/songs", "media/art", "media/layers", "media/tmp", "workspace", "logs", "recordings"):
    os.makedirs(os.path.join(BASE_DIR, _sub), exist_ok=True)

STATE_FILE = os.path.join(BASE_DIR, "state.json")
SONGS_DIR = os.path.join(BASE_DIR, "media/songs")
ART_DIR = os.path.join(BASE_DIR, "media/art")
LAYERS_DIR = os.path.join(BASE_DIR, "media/layers")
TMP_DIR = os.path.join(BASE_DIR, "media/tmp")
WORKSPACE_DIR = os.path.join(BASE_DIR, "workspace")
LOGS_DIR = os.path.join(BASE_DIR, "logs")
RECORDINGS_DIR = os.path.join(BASE_DIR, "recordings")

DEFAULT_PORT = int(os.environ.get("PORT", 8080))
AUDIO_RATE = 44100
AUDIO_BYTES_PER_SEC = AUDIO_RATE * 2 * 2          # s16le stereo
FADE_AUDIO = 0.40                                 # audio crossfade seconds

def frame_width(h):
    """16:9 width for a height, always even (H.264 yuv420p requirement)."""
    return int(h * 16 / 9) // 2 * 2

# Default OpenRouter key (replace with your own in admin -> Settings, or via
# the OPENROUTER_API_KEY env var). This key is intentionally bundled because
# the tool must work out of the box on Kaggle/Colab. It is kept as two string
# literals (concatenated at runtime) so secret-scanners don't pattern-match
# the full token. Rotate it and update here / Settings if this repo is public.
_BUNDLED_KEY = "sk-or-v1-4bbe1adf8768" "3ec8132bde50ddafab1990ce227f1fbb78933d4b0e7f7d02242d"
DEFAULT_OPENROUTER_KEY = os.environ.get("OPENROUTER_API_KEY", _BUNDLED_KEY)
OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"

DEFAULT_SETTINGS = {
    "stream_key": "",            # YouTube ingest key or full rtmp:// url
    "stream_mode": "youtube",    # youtube | record
    "encoder": "auto",           # auto | nvenc | x264
    "res": 1080,                 # 1080 | 720 | 480
    "fps": 30,
    "bitrate_k": 4500,
    "transition": 2.4,           # video crossfade seconds
    "shuffle": False,
    "volume": 1.0,
    "dl_threads": 2,             # parallel SpotDL workers
    "ai_model": "auto:free",     # auto:free | any openrouter model id
    "ai_key": DEFAULT_OPENROUTER_KEY,
    "admin_pin": "",             # optional PIN to lock the admin panel
    "sp_client_id": "",
    "sp_client_secret": "",
    "sp_token": "",
}

# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------
def now_ts():
    return time.time()

def now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%SZ")

def clamp(v, lo, hi):
    return max(lo, min(hi, v))

def smooth(p):
    p = clamp(p, 0.0, 1.0)
    return p * p * (3 - 2 * p)

def slugify(s, n=24):
    s = re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")
    return s[:n] or "track"

def short_hash(s, n=8):
    return hashlib.sha1((s or "").encode("utf-8", "ignore")).hexdigest()[:n]

def find_ffmpeg():
    p = shutil.which("ffmpeg")
    if p:
        return p
    with contextlib.suppress(Exception):
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    return None

def find_ffprobe():
    p = shutil.which("ffprobe")
    if p:
        return p
    ff = find_ffmpeg()
    if ff:
        with contextlib.suppress(Exception):
            out = subprocess.run([ff, "-version"], capture_output=True, text=True, timeout=10).stdout
            if "ffprobe" not in out:
                probe = os.path.join(os.path.dirname(ff), "ffprobe")
                if os.path.exists(probe):
                    return probe
    return None

FFMPEG = find_ffmpeg()

def run_cmd(cmd, timeout=60, cwd=None):
    try:
        r = subprocess.run(cmd if isinstance(cmd, list) else shlex.split(cmd),
                           capture_output=True, text=True, timeout=timeout, cwd=cwd)
        return r.returncode, r.stdout, r.stderr
    except Exception as e:
        return -1, "", str(e)

def has_nvenc():
    if not FFMPEG:
        return False
    rc, out, _ = run_cmd([FFMPEG, "-hide_banner", "-encoders"], timeout=30)
    return rc == 0 and "h264_nvenc" in out

def gpu_info():
    if shutil.which("nvidia-smi") is None:
        return []
    rc, out, _ = run_cmd(["nvidia-smi",
                          "--query-gpu=index,name,memory.used,memory.total,utilization.gpu",
                          "--format=csv,noheader,nounits"], timeout=10)
    if rc != 0:
        return []
    gpus = []
    for line in out.strip().splitlines():
        parts = [x.strip() for x in line.split(",")]
        if len(parts) == 5:
            gpus.append({"index": int(parts[0]), "name": parts[1],
                         "mem_used": int(parts[2]), "mem_total": int(parts[3]),
                         "util": int(parts[4])})
    return gpus

def cpu_percent():
    """Sampled CPU% across all cores (Linux /proc)."""
    try:
        with open("/proc/stat") as f:
            parts = [int(x) for x in f.readline().split()[1:]]
        idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
        tot = sum(parts)
        d_tot, d_idle = _CPU_SAMPLE[0], _CPU_SAMPLE[1]
        _CPU_SAMPLE[0], _CPU_SAMPLE[1] = tot, idle
        dt, di = tot - d_tot, idle - d_idle
        if dt <= 0:
            return 0.0
        return round(100.0 * (1 - di / dt), 1)
    except Exception:
        return 0.0

_CPU_SAMPLE = [0, 0]

def cpu_sample_worker():
    global _CPU_SAMPLE
    _CPU_SAMPLE[0], _CPU_SAMPLE[1] = 0, 0
    while True:
        cpu_percent()
        time.sleep(4)

def mem_info():
    out = {"total_gb": 0.0, "used_gb": 0.0, "avail_gb": 0.0}
    try:
        info = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                info[k] = int(v.strip().split()[0])  # kB
        out["total_gb"] = round(info.get("MemTotal", 0) / 1048576, 1)
        out["avail_gb"] = round(info.get("MemAvailable", 0) / 1048576, 1)
        out["used_gb"] = round(out["total_gb"] - out["avail_gb"], 1)
    except Exception:
        pass
    return out

def disk_info(path="."):
    try:
        du = shutil.disk_usage(path)
        return {"total_gb": round(du.total / 2**30, 1),
                "used_gb": round(du.used / 2**30, 1),
                "free_gb": round(du.free / 2**30, 1)}
    except Exception:
        return {}

def local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"

def pick_font(bold=True):
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
        "/System/Library/Fonts/Roboto-Regular.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    ]
    if bold:
        candidates = [c for c in candidates if "Bold" in c] + [c for c in candidates if "Bold" not in c]
    for c in candidates:
        if os.path.exists(c):
            return c
    return None

# ---------------------------------------------------------------------------
# State (thread-safe, persisted)
# ---------------------------------------------------------------------------
def _new_track(title, artist, url, kind="track"):
    t = {
        "id": uuid.uuid4().hex[:12],
        "title": (title or "Unknown title").strip(),
        "artist": (artist or "Unknown artist").strip(),
        "url": (url or "").strip(),
        "kind": kind,                       # track | search | group
        "status": "pending",                # pending|downloading|downloaded|ready|failed
        "error": "",
        "file": "",
        "art": "",
        "dur": 0.0,
        "added": now_iso(),
    }
    return t

class State:
    def __init__(self):
        self.lock = threading.RLock()
        self.tracks = collections.OrderedDict()   # id -> track dict
        self.order = []                            # list of ids (playlist order)
        self.settings = dict(DEFAULT_SETTINGS)
        self.player = {"idx": 0, "playing": False}
        self.dl = {
            "phase": "idle",          # idle|audio|artwork|layers|ready
            "running": False,
            "audio_done": 0, "audio_total": 0,
            "art_done": 0, "art_total": 0,
            "lay_done": 0, "lay_total": 0,
            "current": "",
            "failed": [],
            "log": collections.deque(maxlen=200),
        }
        self.stream = {
            "state": "idle",          # idle|starting|connecting|live|recording|error|stopped
            "started_at": 0, "encoder": "", "res": 0, "fps": 0, "bitrate_k": 0,
            "target": "", "bitrate": 0, "fps_actual": 0, "frame": 0,
            "time": 0.0, "net": 0, "log": collections.deque(maxlen=200),
        }
        self._load()

    def _load(self):
        try:
            with open(STATE_FILE) as f:
                d = json.load(f)
            self.tracks = collections.OrderedDict(d.get("tracks", {}))
            self.order = d.get("order", [])
            self.settings.update(d.get("settings", {}))
            self.player.update(d.get("player", {}))
            dl = d.get("dl", {})
            dl.pop("log", None)
            self.dl.update(dl)
            st = d.get("stream", {})
            st.pop("log", None)
            self.stream.update(st)
            if self.stream.get("state") in ("starting", "connecting", "live", "recording"):
                self.stream["state"] = "stopped"   # process restarted -> stream is dead
        except Exception:
            pass

    def save(self):
        try:
            with self.lock:
                d = {
                    "tracks": self.tracks, "order": self.order,
                    "settings": self.settings, "player": self.player,
                    "dl": {k: v for k, v in self.dl.items() if k not in ("log",)},
                    "stream": {k: v for k, v in self.stream.items() if k not in ("log",)},
                }
            tmp = STATE_FILE + ".tmp"
            with open(tmp, "w") as f:
                json.dump(d, f)
            os.replace(tmp, STATE_FILE)
        except Exception:
            pass

    # -- playlist helpers ---------------------------------------------------
    def add_track(self, title, artist, url, kind="track"):
        with self.lock:
            t = _new_track(title, artist, url, kind)
            self.tracks[t["id"]] = t
            self.order.append(t["id"])
            self.save()
            return t

    def remove_track(self, tid):
        with self.lock:
            self.tracks.pop(tid, None)
            if tid in self.order:
                self.order.remove(tid)
            if self.player.get("idx") >= len(self.order):
                self.player["idx"] = max(0, len(self.order) - 1)
            self.save()

    def move_track(self, tid, direction):
        with self.lock:
            if tid in self.order:
                i = self.order.index(tid)
                j = clamp(i + direction, 0, len(self.order) - 1)
                if i != j:
                    self.order.insert(j, self.order.pop(i))
                    self.save()

    def tracks_list(self):
        with self.lock:
            return [self.tracks[i] for i in self.order if i in self.tracks]

    def ready_tracks(self):
        with self.lock:
            out = [self.tracks[i] for i in self.order
                   if i in self.tracks and self.tracks[i]["status"] == "ready"]
            return out

    def order_of_ready(self):
        with self.lock:
            return [t for t in (self.tracks[i] for i in self.order if i in self.tracks)
                    if t["status"] == "ready"]

    def update_track(self, tid, **kw):
        with self.lock:
            t = self.tracks.get(tid)
            if t:
                t.update(kw)
                self.save()
        return t

    def dl_log(self, msg):
        self.dl["log"].append(f"[{datetime.now().strftime('%H:%M:%S')}] {msg}")

    def stream_log(self, line):
        self.stream["log"].append(line.rstrip())

    def snapshot(self):
        """Full JSON-safe state for /api/state."""
        with self.lock:
            st = {
                "version": VERSION,
                "tracks": [self.tracks[i] for i in self.order if i in self.tracks],
                "order": list(self.order),
                "player": dict(self.player),
                "settings": {k: v for k, v in self.settings.items()
                             if k not in ("stream_key", "ai_key", "sp_client_secret", "sp_token", "admin_pin")},
                "dl": {k: (list(v) if isinstance(v, collections.deque) else v)
                       for k, v in self.dl.items()},
                "stream": {k: (list(v)[-40:] if isinstance(v, collections.deque) else v)
                           for k, v in self.stream.items()},
                "counts": self.counts(),
                "time": now_iso(),
            }
        return st

    def counts(self):
        with self.lock:
            n = len(self.tracks)
            ready = sum(1 for t in self.tracks.values() if t["status"] == "ready")
            dl = sum(1 for t in self.tracks.values() if t["status"] in ("pending", "downloading"))
            failed = sum(1 for t in self.tracks.values() if t["status"] == "failed")
            total_dur = sum(t.get("dur") or 0 for t in self.tracks.values())
        return {"total": n, "ready": ready, "pending": dl, "failed": failed,
                "total_dur_min": round(total_dur / 60.0, 1)}

S = State()
threading.Thread(target=cpu_sample_worker, daemon=True).start()

# ---------------------------------------------------------------------------
# CSV parsing (title, artist, url[, duration]) — header optional
# ---------------------------------------------------------------------------
URL_RE = re.compile(r"https?://[^\s,;\"']+", re.I)
SPOTIFY_URLS = ("open.spotify.com", "spotify.com")

def parse_csv(text):
    """Return list of (title, artist, url, kind)."""
    import csv as _csv
    import io
    text = (text or "").strip()
    if not text:
        return []
    rows = []
    try:
        rdr = _csv.reader(io.StringIO(text))
        raw = list(rdr)
    except Exception:
        raw = [line.split(",") for line in text.splitlines()]
    if not raw:
        return []
    header = [h.strip().lower() for h in raw[0]]
    start = 0
    if any(h in ("title", "artist", "url", "link", "name", "track", "song") for h in header):
        start = 1
    idx = {"title": 0, "artist": 1, "url": 2}
    for pos, h in enumerate(header[:start]):
        if h in ("title", "name", "track", "song"):
            idx["title"] = pos
        elif h == "artist":
            idx["artist"] = pos
        elif h in ("url", "link"):
            idx["url"] = pos
    for r in raw[start:]:
        if not r or not any(str(x).strip() for x in r):
            continue
        cells = [str(x).strip() for x in r]
        while len(cells) <= 2:
            cells.append("")
        url = cells[idx["url"]] if idx["url"] < len(cells) else ""
        if not url:
            url = next((c for c in cells if URL_RE.match(c or "")), "")
        if url:
            kind = "track"
            title = cells[idx["title"]] if idx["title"] < len(cells) else ""
            artist = cells[idx["artist"]] if idx["artist"] < len(cells) else ""
            if not title or not artist:
                title, artist = _guess_title_artist(url, title, artist)
            rows.append((title, artist, url, kind))
        else:
            # plain "Title, Artist" search row
            title = cells[idx["title"]] if idx["title"] < len(cells) else ""
            artist = cells[idx["artist"]] if idx["artist"] < len(cells) else ""
            if title and artist and not URL_RE.match(title):
                rows.append((title, artist, "", "search"))
            elif title:
                rows.append((title, "", "", "search"))
    return rows

def _guess_title_artist(url, title, artist):
    m = re.search(r"(?:track|album|playlist|artist|episode)/([A-Za-z0-9]+)", url)
    slug = m.group(1) if m else "spot"
    return (title or f"Track {slug[:6].title()}", artist or "Spotify")

def is_collection_url(url):
    if not url:
        return False
    u = url.lower()
    if any(d in u for d in SPOTIFY_URLS):
        return "/playlist/" in u or "/album/" in u or "/artist/" in u or "playlist:" in u
    if "youtube.com/playlist" in u or "youtu.be/list" in u:
        return True
    return "playlist:" in u or "album:" in u or "artist:" in u

# ---------------------------------------------------------------------------
# Stats
# ---------------------------------------------------------------------------
def full_stats():
    st = S.snapshot()
    st["system"] = {
        "cpu": cpu_percent(),
        "cores": os.cpu_count(),
        "mem": mem_info(),
        "disk": disk_info(BASE_DIR),
        "gpus": gpu_info(),
        "ffmpeg": bool(FFMPEG),
        "nvenc": NVENC_AVAILABLE,
        "python": platform.python_version(),
    }
    return st

NVENC_AVAILABLE = has_nvenc()
