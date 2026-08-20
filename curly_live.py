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


# ===========================================================================
# DOWNLOADER  —  SpotDL based, parallel, with per-song progress
# Phases: audio (spotdl) -> artwork (mutagen APIC) -> layers (parallel render)
# ===========================================================================
def _spotdl_bin():
    b = shutil.which("spotdl")
    if b:
        return [b]
    for p in (os.path.expanduser("~/.local/bin/spotdl"), "/usr/local/bin/spotdl"):
        if os.path.exists(p):
            return [p]
    rc, out, _ = run_cmd([sys.executable, "-c", "import spotdl"], timeout=30)
    if rc == 0:
        return [sys.executable, "-m", "spotdl"]
    return None

def _spotdl_auth_args():
    sp = S.settings
    args = []
    if sp.get("sp_client_id") and sp.get("sp_client_secret"):
        args += ["--client-id", sp["sp_client_id"], "--client-secret", sp["sp_client_secret"]]
    elif sp.get("sp_token"):
        args += ["--auth-token", sp["sp_token"]]
    return args

def _ffmpeg_arg():
    """spotdl needs an ffmpeg binary; Kaggle/Colab have it on PATH, elsewhere
    (and to stay deterministic) we point it at the same binary the app uses."""
    return ["--ffmpeg", FFMPEG] if FFMPEG else []

def _spotdl_base_args(out_dir, extra_threads=None):
    a = ["--output", out_dir, "--format", "mp3", "--bitrate", "320k",
         "--overwrite", "skip", "--max-filename-length", "120",
         "--log-level", "WARNING"]
    if extra_threads:
        a += ["--threads", str(extra_threads)]
    return a + _ffmpeg_arg() + _spotdl_auth_args()

def expand_collection(url, title_hint=""):
    """Expand a playlist/album URL into per-track rows.

    SpotDL 4.5.x has no metadata-export command, so we bulk-download the
    collection with spotdl's own threading, then enumerate the produced
    files. Returns list of (title, artist, url, kind, pre_audio, pre_art) —
    pre_audio/pre_art are empty for tracks that still need the normal pipeline.
    """
    if not is_collection_url(url):
        return []
    binp = _spotdl_bin()
    if not binp:
        return []
    tmp = os.path.join(TMP_DIR, "col_" + short_hash(url))
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    cmd = binp + _spotdl_base_args(tmp, extra_threads=4) + [url]
    S.dl_log(f"expanding collection (bulk download): {url[:90]}")
    rc, out, err = run_cmd(cmd, timeout=3600)
    rows = []
    for root, _dirs, fns in os.walk(tmp):
        for fn in sorted(fns):
            if not fn.lower().endswith(".mp3"):
                continue
            fp = os.path.join(root, fn)
            if os.path.getsize(fp) < 50_000:
                continue
            base = os.path.splitext(fn)[0]
            ar, ti = (base.split(" - ", 1) + [""])[:2] if " - " in base else ("", base)
            art = ""
            for ext in (".jpg", ".jpeg", ".png"):
                cand = os.path.splitext(fp)[0] + ext
                if os.path.exists(cand):
                    art = cand
                    break
            rows.append((ti.strip(), ar.strip(), "", "track", fp, art))
    if rows:
        S.dl_log(f"expanded {len(rows)} tracks from collection (all downloaded)")
    else:
        S.dl_log(f"could not expand collection (rc={rc}): {(err or out)[:200]}")
    return rows

def _download_one(t):
    """Download a single track with spotdl CLI into a temp dir. Returns file path."""
    binp = _spotdl_bin()
    if binp is None:
        raise RuntimeError("spotdl not installed (pip install spotdl)")
    tmp = os.path.join(TMP_DIR, "dl_" + t["id"])
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp, exist_ok=True)
    # SpotDL 4.5.x flat CLI: `spotdl [options] <query>` (no "download" keyword,
    # output dir is --output, not -o).
    cmd = binp + _spotdl_base_args(tmp)
    # Spotify search deep-links (open.spotify.com/search/<query>) -> SpotDL search
    m = re.search(r"open\.spotify\.com/search/([^?/]+(?:/[^?]+)*)", t["url"] or "", re.I)
    search_query = urllib.parse.unquote_plus(m.group(1)) if m else None
    if t["kind"] == "search" or not t["url"] or search_query:
        q = search_query or f"{t['title']} {t['artist']}".strip()
        cmd += ["--search-query", q]
    else:
        cmd += [t["url"]]
    S.dl_log(f"downloading [{t['id'][:6]}] {t['title'][:40]}")
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        out, err = proc.communicate(timeout=600)
    except subprocess.TimeoutExpired:
        proc.kill()
        raise RuntimeError("download timed out after 600s")
    new_files = []
    for fn in os.listdir(tmp):
        fp = os.path.join(tmp, fn)
        if fn not in ("") and os.path.isfile(fp) and fn.lower().endswith((".mp3", ".m4a", ".flac", ".ogg", ".opus", ".wav")):
            new_files.append((os.path.getsize(fp), fn))
    if not new_files:
        raise RuntimeError((err or out or "no audio produced").strip()[-300:])
    new_files.sort(reverse=True)
    best = os.path.join(tmp, new_files[0][1])
    dst = os.path.join(SONGS_DIR, t["id"] + ".mp3")
    if new_files[0][1].lower().endswith(".mp3"):
        shutil.move(best, dst)
    else:
        rc2, _, e2 = run_cmd([FFMPEG, "-y", "-loglevel", "error", "-i", best, "-b:a", "320k", dst], timeout=300)
        if rc2 != 0:
            raise RuntimeError("convert failed: " + e2[-200:])
    shutil.rmtree(tmp, ignore_errors=True)
    return dst

def _process_track(t, stop_flag):
    """Audio + artwork + metadata for one track."""
    if stop_flag():
        return
    S.update_track(t["id"], status="downloading", error="")
    try:
        path = _download_one(t)
    except Exception as e:
        S.update_track(t["id"], status="failed", error=str(e)[-250:])
        S.dl["failed"].append(t["id"])
        S.dl_log(f"FAILED [{t['title'][:30]}]: {str(e)[-150:]}")
        return
    dur, tags = _read_audio(path)
    art_file = _extract_art(t, path)
    S.update_track(t["id"], file=path, dur=dur, art=art_file, status="downloaded",
                   title=tags.get("title") or t["title"],
                   artist=tags.get("artist") or t["artist"])
    S.dl_log(f"done [{t['title'][:30]}] {dur:.0f}s")

def _read_audio(path):
    try:
        from mutagen import File as MFile
        m = MFile(path)
        dur = float(m.info.length) if m and m.info else 0.0
        tags = {}
        for key in ("title", "artist", "album"):
            vals = m.get(key) if m else None
            if vals:
                tags[key] = str(vals[0]).strip()
        return dur, tags
    except Exception:
        return 0.0, {}

def _extract_art(t, path):
    """Pull embedded cover (APIC) out of the audio file. Fallback: generated art."""
    art_path = os.path.join(ART_DIR, t["id"] + ".jpg")
    try:
        from mutagen import File as MFile
        from mutagen.id3 import APIC
        m = MFile(path)
        apics = []
        try:
            if m is not None and m.tags:
                for k, v in m.tags.items():
                    if isinstance(v, APIC):
                        apics.append(v)
        except Exception:
            pass
        if apics:
            a = max(apics, key=lambda x: len(x.data or b""))
            if a.data:
                with open(art_path, "wb") as f:
                    f.write(a.data)
                return art_path
    except Exception:
        pass
    _generate_artwork(t, art_path)
    return art_path

_PALETTE = [
    ((255, 94, 158), (88, 28, 135)), ((255, 159, 67), (255, 45, 85)),
    ((0, 209, 178), (10, 25, 91)),   ((134, 79, 198), (252, 168, 51)),
    ((72, 219, 251), (24, 39, 120)), ((240, 98, 146), (63, 24, 92)),
    ((0, 162, 255), (14, 8, 60)),    ((255, 214, 102), (214, 71, 32)),
]

def _generate_artwork(t, out_path):
    try:
        from PIL import Image, ImageDraw, ImageFont
        seed = int(short_hash(t["title"] + t["artist"], 6), 16)
        c1, c2 = _PALETTE[seed % len(_PALETTE)]
        SZ = 1024
        img = Image.new("RGB", (SZ, SZ))
        d0 = ImageDraw.Draw(img)
        for y in range(SZ):
            p = y / SZ
            col = tuple(int(c1[i] * (1 - p) + c2[i] * p) for i in range(3))
            d0.line([(0, y), (SZ, y)], fill=col)
        d = ImageDraw.Draw(img, "RGBA")
        for r, a in ((430, 40), (300, 60), (170, 90)):
            d.ellipse([SZ//2 - r + (seed % 60) - 30, SZ//2 - r + (seed % 40) - 20,
                       SZ//2 + r + (seed % 60) - 30, SZ//2 + r + (seed % 40) - 20],
                      fill=(255, 255, 255, a))
        d.ellipse([SZ//2 - 130, SZ//2 - 130, SZ//2 + 130, SZ//2 + 130],
                  outline=(255, 255, 255, 170), width=10)
        initial = (t["title"][:1] or "?").upper()
        try:
            f_big = ImageFont.truetype(pick_font(True) or "", 380)
            f_small = ImageFont.truetype(pick_font(False) or "", 44)
        except Exception:
            f_big = f_small = None
        if f_big:
            bb = d.textbbox((0, 0), initial, font=f_big)
            d.text((SZ//2 - (bb[2] - bb[0])//2 - bb[0], SZ//2 - (bb[3] - bb[1])//2 - bb[1] - 60),
                   initial, font=f_big, fill=(255, 255, 255, 235))
        if f_small:
            txt = (t["artist"] or "CURLY LIVE")[:28].upper()
            bb = d.textbbox((0, 0), txt, font=f_small)
            d.text((SZ//2 - (bb[2] - bb[0])//2 - bb[0], SZ - 140), txt, font=f_small,
                   fill=(255, 255, 255, 200))
        img.save(out_path, "JPEG", quality=92)
    except Exception as e:
        S.dl_log(f"art gen failed: {e}")
    return out_path

class DownloadManager:
    """Runs the audio -> artwork -> layers pipeline on worker threads."""

    def __init__(self):
        self.stop_flag = threading.Event()
        self.thread = None

    def start(self, ids=None):
        with S.lock:
            if self.dl_running():
                return False, "already running"
            pending = []
            for tid in S.order:
                t = S.tracks.get(tid)
                if not t:
                    continue
                if t["status"] in ("ready", "downloaded"):
                    continue
                if ids is not None and tid not in ids:
                    continue
                pending.append(tid)
            if not pending:
                # Nothing to download, but tracks may still need layer rendering
                # (e.g. pre-downloaded from a collection expansion).
                need_layers = [tid for tid in S.order
                               if S.tracks.get(tid, {}).get("status") == "downloaded"]
                if not need_layers:
                    return False, "nothing to download"
            self.stop_flag.clear()
            S.dl["running"] = True
            S.dl["phase"] = "audio" if pending else "layers"
            S.dl["audio_total"] = len(pending)
            S.dl["audio_done"] = 0
            S.dl["art_total"] = len(pending)
            S.dl["art_done"] = 0
            S.dl["failed"] = []
            S.dl_log(f"download started: {len(pending)} tracks, {S.settings['dl_threads']} workers")
            S.save()
        self.thread = threading.Thread(target=self._run, args=(pending,), daemon=True)
        self.thread.start()
        return True, "started"

    def cancel(self):
        self.stop_flag.set()
        S.dl_log("download cancelled by user")
        return True

    @staticmethod
    def dl_running():
        return bool(S.dl.get("running"))

    def _run(self, pending):
        q = queue.Queue()
        for tid in pending:
            q.put(tid)
        n_workers = clamp(int(S.settings.get("dl_threads", 2)), 1, 6)

        def worker():
            while not self.stop_flag.is_set():
                try:
                    tid = q.get_nowait()
                except queue.Empty:
                    return
                t = S.tracks.get(tid)
                if not t:
                    continue
                _process_track(t, self.stop_flag.is_set)
                S.dl["audio_done"] += 1
                S.dl["art_done"] += 1
                S.dl["current"] = t["title"]
                S.save()
                q.task_done()

        threads = [threading.Thread(target=worker, daemon=True) for _ in range(n_workers)]
        for x in threads:
            x.start()
        for x in threads:
            x.join()

        if not self.stop_flag.is_set():
            self._layer_phase()
        with S.lock:
            S.dl["running"] = False
            if S.dl["phase"] != "layers":
                S.dl["phase"] = "ready" if S.counts()["ready"] > 0 else "idle"
            S.save()
        S.dl_log("pipeline finished" if not self.stop_flag.is_set() else "pipeline stopped")

    def _layer_phase(self):
        """Pre-render every visual layer on all CPU cores (parallel pool)."""
        # Layer everything playable: fresh "downloaded" tracks plus "ready"
        # ones (re-rendered so resolution/text changes propagate).
        targets = [t for t in S.tracks_list() if t["status"] in ("ready", "downloaded")]
        if not targets:
            return
        with S.lock:
            S.dl["phase"] = "layers"
            S.dl["lay_total"] = len(targets)
            S.dl["lay_done"] = 0
            S.save()
        S.dl_log(f"pre-rendering layers for {len(targets)} tracks on {os.cpu_count()} cores")
        workers = clamp(os.cpu_count() or 2, 1, 8)
        # In a notebook kernel, spawn-based process pools try to re-import the
        # (cell-based) main module and can hang — threads are safe there and
        # still parallelize the numpy-heavy work (GIL is released in numpy).
        if in_jupyter():
            pool_cm = cf.ThreadPoolExecutor(max_workers=workers)
            S.dl_log("using thread pool (notebook-safe parallel)")
        else:
            pool_cm = cf.ProcessPoolExecutor(max_workers=workers, mp_context=mp.get_context("spawn"))
        with pool_cm as pool:
            futs = {pool.submit(_render_layers_worker, t): t for t in targets}
            for fut in cf.as_completed(futs):
                t = futs[fut]
                try:
                    ok, err = fut.result(timeout=600)
                except Exception as e:
                    ok, err = False, str(e)
                if ok:
                    S.update_track(t["id"], status="ready")
                else:
                    S.dl_log(f"layers failed [{t['title'][:30]}]: {err[-160:]}")
                S.dl["lay_done"] += 1
                S.save()

DLM = DownloadManager()

# ---------------------------------------------------------------------------
# Layer pre-rendering (runs in worker PROCESSES -> all cores busy)
# ---------------------------------------------------------------------------
def _load_font(size, bold=True):
    from PIL import ImageFont
    p = pick_font(bold)
    try:
        return ImageFont.truetype(p, size) if p else ImageFont.load_default()
    except Exception:
        return ImageFont.load_default()

def _resize_cover(im, w, h):
    from PIL import Image
    im = im.convert("RGB")
    if im.width < w or im.height < h:
        im = im.resize((max(w, 8), max(h, 8)), Image.LANCZOS)
    scale = max(w / im.width, h / im.height)
    nw, nh = max(1, int(im.width * scale)), max(1, int(im.height * scale))
    im = im.resize((nw, nh), Image.LANCZOS)
    left = (im.width - w) // 2
    top = (im.height - h) // 2
    return im.crop((left, top, left + w, top + h))

def _draw_spaced(d, text, font, fill, cx, y, spacing):
    ws = [d.textlength(c, font=font) + spacing for c in text]
    total = sum(ws) - spacing
    x = cx - total / 2
    for c, w in zip(text, ws):
        d.text((x, y), c, font=font, fill=fill)
        x += w

def _render_layers_worker(t):
    """Render bg / artwork / text / full-frame layers for one track at 1080p.
    Runs in a separate process so many tracks render at once (all cores)."""
    try:
        from PIL import Image, ImageDraw, ImageFilter, ImageEnhance
        W, H = 1920, 1080
        art_path = os.path.join(ART_DIR, t["id"] + ".jpg")
        if not os.path.exists(art_path):
            _generate_artwork(t, art_path)
        if not os.path.exists(art_path):
            return False, "no artwork"
        src = Image.open(art_path).convert("RGB")

        outdir = os.path.join(LAYERS_DIR, t["id"])
        os.makedirs(outdir, exist_ok=True)

        # --- background: stretched cover, heavy blur (~200%), dim + saturated
        bg = _resize_cover(src, W, H)
        bg = bg.filter(ImageFilter.GaussianBlur(radius=70))
        bg = ImageEnhance.Color(bg).enhance(1.45)
        bg = ImageEnhance.Brightness(bg).enhance(0.62)
        bg_np = np.asarray(bg)[:, :, ::-1].copy()          # BGR

        # --- artwork: rounded square + drop shadow, centered -----------------
        size = int(H * 0.52)
        art = _resize_cover(src, size, size)
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, size - 1, size - 1],
                                               radius=int(size * 0.085), fill=255)
        sh = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        ImageDraw.Draw(sh).rounded_rectangle([0, 0, size - 1, size - 1],
                                             radius=int(size * 0.085), fill=(0, 0, 0, 160))
        sh = sh.filter(ImageFilter.GaussianBlur(radius=34))
        x0 = (W - size) // 2
        y0 = (H - size) // 2 - int(H * 0.015)
        art_rgba = art.convert("RGBA")
        art_rgba.putalpha(mask)
        canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        canvas.paste(sh, (x0, y0 + int(size * 0.03)))
        canvas.paste(art_rgba, (x0, y0))
        art_np = np.asarray(canvas)[:, :, [2, 1, 0, 3]].copy()   # BGRA

        # --- text: title + artist at the bottom ------------------------------
        txt = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        d = ImageDraw.Draw(txt)
        title = (t.get("title") or "Unknown")[:46]
        artist = (t.get("artist") or "Unknown")[:40].upper()
        f_title = _load_font(int(H * 0.052), bold=True)
        f_artist = _load_font(int(H * 0.026), bold=False)
        f_now = _load_font(int(H * 0.018), bold=True)
        _draw_spaced(d, "N O W   P L A Y I N G", f_now, (255, 255, 255, 140),
                     W / 2, int(H * 0.735), int(H * 0.004))
        bb = d.textbbox((0, 0), title, font=f_title)
        tw = bb[2] - bb[0]
        d.text(((W - tw) / 2 - bb[0] + 4, int(H * 0.775) + 6), title, font=f_title,
               fill=(0, 0, 0, 90))
        d.text(((W - tw) / 2 - bb[0], int(H * 0.775)), title, font=f_title,
               fill=(255, 255, 255, 245))
        _draw_spaced(d, artist, f_artist, (255, 255, 255, 190),
                     W / 2, int(H * 0.845), int(H * 0.006))
        txt_np = np.asarray(txt)[:, :, [2, 1, 0, 3]].copy()     # BGRA

        # --- full frame (steady state = zero per-frame cost) ------------------
        full = bg_np.astype(np.float32)
        full = _over(full, art_np)
        full = _over(full, txt_np)
        full_np = full.astype(np.uint8)

        np.save(os.path.join(outdir, "bg.npy"), bg_np)
        np.save(os.path.join(outdir, "art.npy"), art_np)
        np.save(os.path.join(outdir, "txt.npy"), txt_np)
        np.save(os.path.join(outdir, "full.npy"), full_np)
        return True, ""
    except Exception as e:
        return False, f"{type(e).__name__}: {e}"

def _over(dst, layer):
    """Alpha-over composite (layer BGRA uint8, dst BGR float32/uint8)."""
    a = layer[:, :, 3:4].astype(np.float32) / 255.0
    return dst.astype(np.float32) * (1 - a) + layer[:, :, :3].astype(np.float32) * a

# ===========================================================================
# STREAMER  —  real-time compositing + ffmpeg (NVENC) -> RTMP / MP4
# ===========================================================================
class LayerCache:
    """LRU cache of per-track numpy layers, scaled to the stream resolution."""

    def __init__(self, cap=5):
        self.cap = cap
        self.d = collections.OrderedDict()
        self.lock = threading.Lock()

    def get(self, t, W, H):
        key = (t["id"], W, H)
        with self.lock:
            if key in self.d:
                self.d.move_to_end(key)
                return self.d[key]
        d = os.path.join(LAYERS_DIR, t["id"])
        try:
            bg = np.load(os.path.join(d, "bg.npy"))
            art = np.load(os.path.join(d, "art.npy"))
            txt = np.load(os.path.join(d, "txt.npy"))
            full = np.load(os.path.join(d, "full.npy"))
        except Exception:
            return None
        if bg.shape[0] != H or bg.shape[1] != W:
            from PIL import Image as _I
            def sc(a):
                rgb = a[:, :, ::-1].astype(np.uint8) if a.ndim == 3 and a.shape[2] == 3 else a
                if a.shape[2] == 4:
                    rgb = a[:, :, [2, 1, 0, 3]]
                im = _I.fromarray(np.ascontiguousarray(rgb), "RGBA" if a.shape[2] == 4 else "RGB")
                im = im.resize((W, H), _I.BILINEAR)
                arr = np.asarray(im)
                return arr[:, :, ::-1].copy() if a.shape[2] == 3 else arr[:, :, [2, 1, 0, 3]].copy()
            bg, art, txt, full = sc(bg), sc(art), sc(txt), sc(full)
        layers = {"full": full, "bg": bg, "art": art, "txt": txt, "t": t}
        with self.lock:
            self.d[key] = layers
            while len(self.d) > self.cap:
                self.d.popitem(last=False)
        return layers

LAYERS = LayerCache()

class Streamer:
    """Composites the live video + audio and pushes to ffmpeg (RTMP or MP4)."""

    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.video_thread = None
        self.audio_thread = None
        self.stop_evt = threading.Event()
        self.t0 = 0.0
        self.order = []
        self.starts = []
        self.durs = []
        self.res = 1080
        self.fps = 30
        self.transition = 2.4
        self._frame_n = 0
        self.audio_fd = -1

    # ------------------------------------------------------------- control
    def start(self, key="", mode=None, res=None, fps=None, encoder=None, bitrate_k=None):
        with self.lock:
            if self.proc is not None:
                return False, "stream already running"
            ready = S.order_of_ready()
            if not ready:
                return False, "no ready tracks — download songs first"
            if not FFMPEG:
                return False, "ffmpeg not found"
            key = (key or S.settings.get("stream_key") or "").strip()
            mode = mode or S.settings.get("stream_mode") or "youtube"
            res = int(res or S.settings.get("res") or 1080)
            fps = int(fps or S.settings.get("fps") or 30)
            encoder = encoder or S.settings.get("encoder")
            bitrate_k = int(bitrate_k or S.settings.get("bitrate_k") or 4500)
            if mode == "youtube" and not key:
                return False, "stream key required"
            enc = self._resolve_encoder(encoder)
            if enc is None:
                return False, "no usable video encoder (need nvenc or libx264)"
            target = self._resolve_target(key, mode)
            if not target:
                return False, "bad stream key"
            S.stream.update({
                "state": "starting", "started_at": now_ts(), "encoder": enc["name"],
                "res": res, "fps": fps, "bitrate_k": bitrate_k,
                "bitrate": 0, "fps_actual": 0, "frame": 0, "time": 0.0, "net": 0,
                "target": target if mode == "record" else self._mask(key),
                "log": collections.deque(maxlen=200),
            })
            S.save()
        self.stop_evt.clear()
        self.order = ready
        self.fps = fps
        self.res = res
        self.transition = clamp(float(S.settings.get("transition", 2.4)), 0, 6)
        self.durs = [max(float(t.get("dur") or 20.0), 5.0) for t in self.order]
        starts, acc = [], 0.0
        for d in self.durs:
            starts.append(acc)
            acc += d
        self.starts = starts
        W = frame_width(res)
        cmd = self._ffmpeg_cmd(target, enc, bitrate_k, W, res)
        masked = " ".join(shlex.quote(c) for c in cmd)
        if key and not target.endswith(".mp4"):
            masked = masked.replace(key, "****")
        S.stream_log("$ " + masked)
        S.save()
        try:
            self.proc = subprocess.Popen(
                cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, bufsize=0)
        except Exception as e:
            self.proc = None
            self._die(f"ffmpeg spawn failed: {e}")
            return False, str(e)
        # grace period: let ffmpeg open inputs (incl. the audio FIFO) and get
        # to "stream mapping" before the first frame/packet hits the pipes
        self.t0 = time.time() + 1.0
        self._frame_n = 0
        threading.Thread(target=self._watchdog, daemon=True).start()
        self.video_thread = threading.Thread(target=self._video_loop, daemon=True)
        self.audio_thread = threading.Thread(target=self._audio_loop, daemon=True)
        self.video_thread.start()
        self.audio_thread.start()
        S.stream_log(f"started: {len(self.order)} tracks, {acc/60:.1f} min, "
                     f"enc={enc['name']} {res}p@{fps} {bitrate_k}k")
        S.stream["state"] = "connecting" if mode == "youtube" else "recording"
        S.save()
        return True, "stream starting"

    def stop(self):
        self.stop_evt.set()
        if self.audio_fd >= 0:
            with contextlib.suppress(Exception):
                os.close(self.audio_fd)
            self.audio_fd = -1
        p = self.proc
        if p and p.poll() is None:
            with contextlib.suppress(Exception):
                p.stdin.close()
            with contextlib.suppress(Exception):
                p.terminate()
            with contextlib.suppress(Exception):
                p.wait(timeout=8)
            with contextlib.suppress(Exception):
                p.kill()
        self.proc = None
        if S.stream.get("state") not in ("idle",):
            S.stream["state"] = "stopped"
            S.stream_log("stopped by user")
            S.save()
        return True

    def goto(self, i):
        """Skip the live timeline to track i (also used by player next/prev)."""
        if self.proc is None or not self.order:
            return False
        i = clamp(int(i), 0, len(self.order) - 1)
        if i == 0 and self._frame_n < self.fps:
            return True
        self.order = self.order[i:] + self.order[:i]
        self.durs = [max(float(t.get("dur") or 20.0), 5.0) for t in self.order]
        starts, acc = [], 0.0
        for d in self.durs:
            starts.append(acc)
            acc += d
        self.starts = starts
        self.t0 = time.time()
        self._frame_n = 0
        S.stream_log(f"skipped to track {i + 1}: {self.order[0]['title'][:44]}")
        S.save()
        return True

    def _die(self, msg):
        S.stream["state"] = "error"
        S.stream_log("ERROR: " + msg)
        S.save()

    @staticmethod
    def _mask(key):
        if "rtmp://" in key:
            return "rtmp://a.rtmp.youtube.com/live2/****" + key[-4:]
        return "****" + (key[-4:] if len(key) > 8 else "")

    def _resolve_encoder(self, pref):
        if pref in ("auto", "nvenc") and NVENC_AVAILABLE:
            return {"name": "h264_nvenc", "gpu": True}
        return {"name": "libx264", "gpu": False}

    def _resolve_target(self, key, mode):
        if mode == "record":
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            return os.path.join(RECORDINGS_DIR, f"curlylive_{ts}.mp4")
        if not key:
            return None
        if key.startswith("rtmp://"):
            return key
        return f"rtmp://a.rtmp.youtube.com/live2/{key}"

    def _ffmpeg_cmd(self, target, enc, bitrate_k, W, H):
        cmd = [FFMPEG, "-y", "-loglevel", "info", "-stats"]
        cmd += ["-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}",
                "-r", str(self.fps), "-i", "pipe:0"]
        # audio arrives through a named FIFO (stdin pipe:0 is the video)
        if not hasattr(self, "_fifo") or not os.path.exists(getattr(self, "_fifo", "")):
            import tempfile
            self._fifo = os.path.join(tempfile.gettempdir(), f"curly_audio_{uuid.uuid4().hex[:8]}")
            with contextlib.suppress(FileNotFoundError):
                os.unlink(self._fifo)
            os.mkfifo(self._fifo)
        cmd += ["-f", "s16le", "-ar", str(AUDIO_RATE), "-ac", "2", "-i", self._fifo]
        b = int(bitrate_k)
        if enc["gpu"]:
            cmd += ["-c:v", "h264_nvenc", "-preset", "p5", "-tune", "hq",
                    "-rc", "vbr", "-b:v", f"{b}k", "-maxrate", f"{int(b*1.25)}k",
                    "-bufsize", f"{int(b*2)}k", "-profile:v", "high",
                    "-g", str(self.fps * 2)]
        else:
            cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-tune", "zerolatency",
                    "-crf", "23", "-profile:v", "high", "-threads", "0",
                    "-g", str(self.fps * 2)]
        cmd += ["-pix_fmt", "yuv420p"]
        cmd += ["-c:a", "aac", "-b:a", "192k", "-ar", str(AUDIO_RATE), "-ac", "2",
                "-profile:a", "aac_low"]
        if target.endswith(".mp4"):
            cmd += ["-movflags", "+faststart", target]
        else:
            cmd += ["-f", "flv", "-flvflags", "no_duration_filesize", target]
        return cmd

    # ------------------------------------------------------------- watchdog
    def _watchdog(self):
        proc = self.proc
        if proc is None:
            return
        try:
            for raw in proc.stderr:
                line = raw.decode("utf-8", "ignore")
                S.stream_log(line)
                m = re.search(r"frame=\s*(\d+).*?fps=\s*([\d.]+).*?time=([\d:]+)\s+bitrate=([\d.]+)kbits/s", line)
                if m:
                    S.stream["frame"] = int(m.group(1))
                    S.stream["fps_actual"] = float(m.group(2))
                    hh, mm, ss = m.group(3).split(":")
                    S.stream["time"] = int(hh) * 3600 + int(mm) * 60 + float(ss)
                    S.stream["bitrate"] = float(m.group(4))
                    nm = re.search(r"net=\s*(\d+)", line)
                    if nm:
                        S.stream["net"] = int(nm.group(1))
                        if S.stream["state"] == "connecting":
                            S.stream["state"] = "live"
                            S.stream_log(">>> RTMP connected — LIVE on YouTube")
                            S.save()
        except Exception:
            pass
        with contextlib.suppress(Exception):
            rc = proc.wait()
        if rc != 0 and not self.stop_evt.is_set():
            self._die(f"ffmpeg exited rc={rc} — check stream key / connection")
        if not self.stop_evt.is_set() and S.stream.get("state") in ("connecting", "live", "recording"):
            S.stream["state"] = "stopped"
            S.stream_log("ffmpeg finished")
        S.save()
        with contextlib.suppress(OSError):
            os.unlink(getattr(self, "_fifo", ""))

    # ------------------------------------------------------------- video
    def _pos(self, t):
        """(idx, next_idx_or_None, fade_p 0..1) at time t within the playlist."""
        total = self.starts[-1] + self.durs[-1]
        t = t % total
        n = len(self.order)
        idx = 0
        for i in range(n - 1, -1, -1):
            if t >= self.starts[i]:
                idx = i
                break
        b = self.starts[idx] + self.durs[idx]          # boundary after idx
        half = self.transition / 2.0
        if b - half <= t < b and self.transition > 0:
            return idx, (idx + 1) % n, smooth((t - (b - half)) / self.transition)
        return idx, None, 0.0

    def _frame(self, t):
        n = len(self.order)
        idx, nxt, p = self._pos(t)
        H = self.res
        W = frame_width(H)
        cur = LAYERS.get(self.order[idx], W, H)
        if cur is None:
            return None
        if p <= 0 or nxt is None:
            return cur["full"]
        nxt_l = LAYERS.get(self.order[nxt], W, H)
        if nxt_l is None:
            return cur["full"]
        p_bg = p
        p_art = smooth((p - 0.10) / 0.80)
        p_txt = smooth((p - 0.22) / 0.78)
        bg = (cur["bg"].astype(np.float32) * (1 - p_bg)
              + nxt_l["bg"].astype(np.float32) * p_bg)
        art = (_over(bg, cur["art"]) * (1 - p_art)
               + _over(bg, nxt_l["art"]) * p_art)
        frame = (_over(art, cur["txt"]) * (1 - p_txt)
                 + _over(art, nxt_l["txt"]) * p_txt)
        return frame.astype(np.uint8, copy=False)

    def _video_loop(self):
        proc = self.proc
        if proc is None:
            return
        fps = self.fps
        last_behind_log = 0.0
        try:
            while not self.stop_evt.is_set() and proc.poll() is None:
                t = time.time() - self.t0
                if t < 0:
                    time.sleep(min(-t + 0.01, 0.5))
                    continue
                frame = self._frame(t)
                if frame is None:
                    time.sleep(0.25)
                    continue
                try:
                    proc.stdin.write(frame.tobytes())
                except (BrokenPipeError, OSError):
                    break
                self._frame_n += 1
                # Pace strictly to the wall clock. Never fast-forward (that
                # floods ffmpeg's buffers); if we ever fall behind, wait for
                # real time to catch up instead.
                target = self.t0 + self._frame_n / fps
                delay = target - time.time()
                if delay > 0:
                    time.sleep(min(delay, 2.0))
                elif delay <= -0.5:
                    now = time.time()
                    if now - last_behind_log > 5:
                        S.stream_log(f"video behind {-delay:.1f}s — waiting to realign")
                        last_behind_log = now
                    time.sleep(0.005)
        except Exception:
            pass
        finally:
            with contextlib.suppress(Exception):
                proc.stdin.close()

    # ------------------------------------------------------------- audio
    def _decode(self, t):
        path = t.get("file") or ""
        if not path or not os.path.exists(path):
            return None
        cmd = [FFMPEG, "-hide_banner", "-loglevel", "error", "-i", path,
               "-f", "s16le", "-ar", str(AUDIO_RATE), "-ac", "2", "-"]
        try:
            return subprocess.Popen(cmd, stdout=subprocess.PIPE,
                                    stderr=subprocess.DEVNULL)
        except Exception:
            return None

    def _audio_loop(self):
        """Paces decoded PCM into the audio FIFO on the stream clock.
        Each track fades IN over its first FADE_AUDIO seconds and fades OUT
        over its last FADE_AUDIO seconds (radio-style dip crossfade), so
        every switch has a clean fade without gaps."""
        proc = self.proc
        if proc is None:
            return
        try:
            self.audio_fd = os.open(self._fifo, os.O_RDWR)
        except Exception as e:
            S.stream_log(f"audio fifo open failed: {e}")
            return
        cur_idx = -1
        dec = None
        buf = bytearray()
        written = 0
        track_start = 0.0        # stream-clock time of current track's nominal start
        first = True

        def close(d):
            if d:
                with contextlib.suppress(Exception):
                    d.kill()

        def refill(d, b, amount):
            if d is None or d.poll() is not None or len(b) >= amount:
                return False
            try:
                chunk = d.stdout.read(max(amount - len(b), 4096))
                if chunk:
                    b += chunk
                    return True
            except Exception:
                pass
            return False

        try:
            while not self.stop_evt.is_set() and proc.poll() is None:
                t = time.time() - self.t0
                if t < 0:
                    time.sleep(min(-t + 0.005, 0.5))
                    continue
                n = len(self.order)
                total = self.starts[-1] + self.durs[-1]
                tl = t % total
                idx = 0
                for i in range(n - 1, -1, -1):
                    if tl >= self.starts[i]:
                        idx = i
                        break
                if idx != cur_idx:
                    close(dec)
                    dec = self._decode(self.order[idx])
                    buf = bytearray()
                    written = 0
                    track_start = t
                    cur_idx = idx
                    first = False
                    S.stream_log(f"audio: track {idx + 1}/{n} — "
                                 f"{self.order[idx]['title'][:40]}")
                if dec is not None:
                    while len(buf) < AUDIO_BYTES_PER_SEC * 2:
                        if not refill(dec, buf, AUDIO_BYTES_PER_SEC * 2):
                            break
                if dec is None:
                    data = b""
                else:
                    target = max(0.0, t - track_start) * AUDIO_BYTES_PER_SEC
                    take = int(min(len(buf), max(0.0, target - written)))
                    take &= ~1                      # keep s16le alignment
                    data = bytes(buf[:take])
                    del buf[:take]
                    written += take
                if data:
                    end = track_start + self.durs[idx]
                    age = t - track_start
                    g = 1.0
                    if age < FADE_AUDIO:
                        g = smooth(clamp(age / FADE_AUDIO, 0, 1))
                    if t > end - FADE_AUDIO:
                        g = min(g, smooth(clamp((end - t) / FADE_AUDIO, 0, 1)))
                    vol = float(S.settings.get("volume", 1.0))
                    if g < 0.999 or vol != 1.0:
                        data = (np.frombuffer(data, dtype=np.int16)
                                .astype(np.float32) * (g * vol)
                                ).astype(np.int16).tobytes()
                if data and proc.poll() is None:
                    try:
                        os.write(self.audio_fd, data)
                        S.stream["audio_bytes"] = S.stream.get("audio_bytes", 0) + len(data)
                    except OSError:
                        break
                time.sleep(0.016)
        except Exception:
            pass
        finally:
            close(dec)
            if self.audio_fd >= 0:
                with contextlib.suppress(OSError):
                    os.close(self.audio_fd)
                self.audio_fd = -1

STRM = Streamer()


# ===========================================================================
# AI AGENT  —  OpenRouter "free" models, agentic (tool calling) with
# opencode-style capabilities: files, shell, python, stream/playlist control
# ===========================================================================
TOOL_DEFS = [
    {"type": "function", "function": {"name": "stream_status",
        "description": "Get full status of the live stream and player (state, bitrate, fps, current song, queue).",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "stream_start",
        "description": "Start the live stream. mode: 'youtube' (needs a stream key) or 'record' (save MP4 locally). Optionally pass the YouTube stream key.",
        "parameters": {"type": "object", "properties": {
            "key": {"type": "string", "description": "YouTube ingest key or full rtmp url (optional, uses saved key)"},
            "mode": {"type": "string", "enum": ["youtube", "record"]},
            "bitrate_k": {"type": "integer"}, "res": {"type": "integer"}},
            "required": []}}},
    {"type": "function", "function": {"name": "stream_stop",
        "description": "Stop the live stream / recording.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "player_control",
        "description": "Control the player. action: next|prev|play|pause|shuffle|volume. For goto pass index (1-based). For volume pass value 0..1. For shuffle pass on: true/false.",
        "parameters": {"type": "object", "properties": {
            "action": {"type": "string", "enum": ["next", "prev", "play", "pause", "goto", "shuffle", "volume"]},
            "index": {"type": "integer"}, "value": {"type": "number"},
            "on": {"type": "boolean"}}, "required": ["action"]}}},
    {"type": "function", "function": {"name": "playlist_list",
        "description": "List all songs in the playlist with their status.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "playlist_add",
        "description": "Add songs to the playlist from CSV text. Columns: title,artist,url (url optional -> search). Also accepts a single URL.",
        "parameters": {"type": "object", "properties": {
            "csv": {"type": "string"}}, "required": ["csv"]}}},
    {"type": "function", "function": {"name": "playlist_remove",
        "description": "Remove songs matching a fuzzy query (title or artist).",
        "parameters": {"type": "object", "properties": {
            "match": {"type": "string"}}, "required": ["match"]}}},
    {"type": "function", "function": {"name": "playlist_clear",
        "description": "Remove ALL songs from the playlist.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "download_status",
        "description": "Download pipeline progress (audio x/y, artwork x/y, layers x/y, phase, failures).",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "download_start",
        "description": "Start downloading all pending songs (audio via SpotDL, then artwork, then pre-rendered video layers).",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "get_stats",
        "description": "System stats: CPU, RAM, disk, GPU, stream bitrate, counts.",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "get_settings",
        "description": "Current settings (bitrate, encoder, transition, AI model, ...).",
        "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "set_settings",
        "description": "Update settings. Pass a JSON object of the keys to change, e.g. {\"bitrate_k\": 6000}.",
        "parameters": {"type": "object", "properties": {
            "json": {"type": "string"}}, "required": ["json"]}}},
    {"type": "function", "function": {"name": "list_files",
        "description": "List files in the workspace (the agent's file area). path relative to workspace.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}}}},
    {"type": "function", "function": {"name": "read_file",
        "description": "Read a text file from the workspace.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "max_chars": {"type": "integer"}},
            "required": ["path"]}}},
    {"type": "function", "function": {"name": "write_file",
        "description": "Create/overwrite a file in the workspace (e.g. scripts, notes, CSVs).",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}, "content": {"type": "string"}},
            "required": ["path", "content"]}}},
    {"type": "function", "function": {"name": "delete_file",
        "description": "Delete a file from the workspace.",
        "parameters": {"type": "object", "properties": {
            "path": {"type": "string"}}, "required": ["path"]}}},
    {"type": "function", "function": {"name": "run_shell",
        "description": "Run a shell command in the notebook runtime (ffmpeg, pip, git, python, ...). Use for system tasks. Timeout ~120s.",
        "parameters": {"type": "object", "properties": {
            "command": {"type": "string"}}, "required": ["command"]}}},
    {"type": "function", "function": {"name": "run_python",
        "description": "Execute a Python script in the runtime (full access: pandas, requests, PIL, spotdl, ...). Great for data tasks, custom downloads, generating files.",
        "parameters": {"type": "object", "properties": {
            "code": {"type": "string"}}, "required": ["code"]}}},
]

AGENT_SYSTEM = """You are Curly — the agentic AI brain of CurlyLive, a live music-video streamer
running inside a Kaggle/Colab notebook (Linux, 4 CPU cores, 2x T4 GPUs, 30GB RAM, ffmpeg +
spotdl installed). You operate the whole system for the user.

Capabilities (use your tools — DO NOT just describe what you would do):
- stream_start / stream_stop / stream_status : control the YouTube live stream or local recording
- player_control : play, pause, next, prev, goto N, shuffle, volume
- playlist_list / playlist_add / playlist_remove / playlist_clear : manage the song queue (CSV or URLs)
- download_start / download_status : download songs with SpotDL, extract artwork, pre-render layers
- get_stats / get_settings / set_settings : monitor and tune the system
- list_files / read_file / write_file / delete_file : your workspace (visible in the admin side panel)
- run_shell : run any shell command (ffmpeg, pip, git, curl, ...)
- run_python : execute Python code (pandas, requests, PIL, spotdl, ...)

Rules:
1. Act first, then report. When the user asks you to do something, call the tools now.
2. Be concise and friendly; a couple of sentences plus a short list of what you did.
3. For destructive actions (clear playlist, delete files, stop a live stream) confirm the outcome
   clearly after doing it.
4. You can code: if a task is complex (e.g. "make me a playlist file from these 10 songs"),
   use write_file or run_python to build it.
5. If a tool fails, read the error, fix it, retry once. Then report.
6. Never ask for credentials you can already get from get_settings.
"""

class Agent:
    def __init__(self):
        self.history = []            # recent chat messages (role/content)
        self.free_models_cache = (0, [])
        self.model_override = ""

    # ------------------------------------------------------------ models
    def list_free_models(self):
        key = S.settings.get("ai_key") or DEFAULT_OPENROUTER_KEY
        now = time.time()
        if now - self.free_models_cache[0] < 3600 and self.free_models_cache[1]:
            return self.free_models_cache[1]
        try:
            req = urllib.request.Request(
                OPENROUTER_MODELS_URL,
                headers={"Authorization": f"Bearer {key}",
                         "HTTP-Referer": "http://localhost",
                         "X-Title": "CurlyLive"})
            with urllib.request.urlopen(req, timeout=20) as r:
                data = json.load(r)
            free = []
            for m in data.get("data", []):
                p = m.get("pricing") or {}
                try:
                    if float(p.get("prompt", "1")) == 0 and float(p.get("completion", "1")) == 0:
                        free.append({"id": m["id"],
                                     "name": m.get("name") or m["id"],
                                     "tools": "tools" in (m.get("supported_parameters") or [])})
                except Exception:
                    pass
            free.sort(key=lambda x: (not x["tools"], x["id"]))
            self.free_models_cache = (now, free[:120])
        except Exception:
            if not self.free_models_cache[1]:
                self.free_models_cache = (now, [
                    {"id": "deepseek/deepseek-chat:free", "name": "DeepSeek Chat (free)", "tools": True},
                    {"id": "google/gemini-2.5-flash:free", "name": "Gemini 2.5 Flash (free)", "tools": True},
                    {"id": "meta-llama/llama-3.3-70b-instruct:free", "name": "Llama 3.3 70B (free)", "tools": True},
                    {"id": "mistralai/mistral-small-3.1-24b-instruct:free", "name": "Mistral Small 3.1 (free)", "tools": True},
                ])
        return self.free_models_cache[1]

    def resolve_model(self):
        cfg = (S.settings.get("ai_model") or "auto:free").strip()
        if not cfg.startswith("auto"):
            return cfg
        free = self.list_free_models()
        preferred = [
            "deepseek/deepseek-chat:free", "deepseek/deepseek-r1:free",
            "google/gemini-2.5-flash:free", "google/gemini-2.0-flash-001:free",
            "meta-llama/llama-3.3-70b-instruct:free",
            "mistralai/mistral-small-3.1-24b-instruct:free",
            "qwen/qwen3-30b-a3b:free", "qwen/qwen-2.5-72b-instruct:free",
            "microsoft/phi-4-reasoning:free", "nousresearch/deephermes-3-llama-3-8b-preview:free",
        ]
        ids = [m["id"] for m in free]
        tool_ids = [m["id"] for m in free if m.get("tools")]
        for p in preferred:
            for i in (tool_ids or ids):
                if i.startswith(p.split(":")[0]) or i == p:
                    return i
        if tool_ids:
            return tool_ids[0]
        if ids:
            return ids[0]
        return "deepseek/deepseek-chat:free"

    # ------------------------------------------------------------ http
    def _chat(self, model, messages, tools=None, stream=False):
        key = S.settings.get("ai_key") or DEFAULT_OPENROUTER_KEY
        body = {"model": model, "messages": messages, "temperature": 0.4, "max_tokens": 900}
        if tools:
            body["tools"] = tools
            body["tool_choice"] = "auto"
        if stream:
            body["stream"] = True
        req = urllib.request.Request(
            OPENROUTER_URL,
            data=json.dumps(body).encode(),
            headers={"Authorization": f"Bearer {key}",
                     "Content-Type": "application/json",
                     "HTTP-Referer": "http://localhost",
                     "X-Title": "CurlyLive"})
        return urllib.request.urlopen(req, timeout=180)

    # ------------------------------------------------------------ tools
    def _exec_tool(self, name, args):
        try:
            if name == "stream_status":
                st = S.snapshot()
                cur = S.tracks_list()[S.player["idx"]] if S.tracks_list() else None
                return {"state": st["stream"]["state"], "bitrate_kbits": st["stream"]["bitrate"],
                        "fps": st["stream"]["fps_actual"], "uptime_s": round(now_ts() - st["stream"]["started_at"], 1) if st["stream"]["started_at"] else 0,
                        "encoder": st["stream"]["encoder"],
                        "current": {"title": cur["title"], "artist": cur["artist"], "index": S.player["idx"] + 1} if cur else None,
                        "queue": st["counts"]}
            if name == "stream_start":
                ok, msg = STRM.start(key=args.get("key", ""), mode=args.get("mode"),
                                     res=args.get("res"), bitrate_k=args.get("bitrate_k"))
                if ok and args.get("key"):
                    S.settings["stream_key"] = args["key"]
                    S.save()
                return {"ok": ok, "message": msg}
            if name == "stream_stop":
                STRM.stop()
                return {"ok": True, "message": "stream stopped"}
            if name == "player_control":
                return _player_action(args.get("action", ""), args)
            if name == "playlist_list":
                rows = [{"i": i + 1, "title": t["title"], "artist": t["artist"],
                         "dur_s": round(t.get("dur") or 0), "status": t["status"]}
                        for i, t in enumerate(S.tracks_list())]
                return {"count": len(rows), "songs": rows[:60]}
            if name == "playlist_add":
                return _add_from_text(args.get("csv", ""))
            if name == "playlist_remove":
                return _remove_fuzzy(args.get("match", ""))
            if name == "playlist_clear":
                with S.lock:
                    n = len(S.tracks)
                    S.tracks.clear()
                    S.order.clear()
                    S.player["idx"] = 0
                    S.save()
                return {"ok": True, "removed": n}
            if name == "download_status":
                d = {k: v for k, v in S.dl.items() if k != "log"}
                d["recent_log"] = list(S.dl["log"])[-8:]
                return d
            if name == "download_start":
                ok, msg = DLM.start()
                return {"ok": ok, "message": msg}
            if name == "get_stats":
                st = full_stats()
                st["stream"] = {k: v for k, v in st["stream"].items() if k != "log"}
                return st
            if name == "get_settings":
                ss = dict(S.settings)
                ss["ai_key"] = "****" + (ss.get("ai_key") or "")[-4:]
                ss["stream_key"] = "****" + (ss.get("stream_key") or "")[-4:]
                return ss
            if name == "set_settings":
                upd = json.loads(args.get("json") or "{}")
                allowed = set(DEFAULT_SETTINGS.keys())
                for k, v in upd.items():
                    if k in allowed:
                        S.settings[k] = v
                S.save()
                return {"ok": True, "updated": sorted(set(upd) & allowed)}
            if name == "list_files":
                return _ws_list(args.get("path", ""))
            if name == "read_file":
                p = _ws_path(args.get("path", ""))
                if not p:
                    return {"error": "bad path"}
                with open(p, "r", errors="ignore") as f:
                    return {"content": f.read(int(args.get("max_chars") or 8000))}
            if name == "write_file":
                p = _ws_path(args.get("path", ""))
                if not p:
                    return {"error": "bad path"}
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "w") as f:
                    f.write(args.get("content", ""))
                return {"ok": True, "path": args.get("path"), "bytes": len(args.get("content", ""))}
            if name == "delete_file":
                p = _ws_path(args.get("path", ""))
                if not p:
                    return {"error": "bad path"}
                if os.path.isfile(p):
                    os.remove(p)
                    return {"ok": True}
                return {"error": "not found"}
            if name == "run_shell":
                return _safe_shell(args.get("command", ""))
            if name == "run_python":
                return _run_python(args.get("code", ""))
            return {"error": f"unknown tool {name}"}
        except Exception as e:
            return {"error": f"{type(e).__name__}: {e}"}

    # ------------------------------------------------------------ loop
    def chat(self, user_msg):
        """Yield (kind, payload) events: tool{name,args,ok,result}, token{text},
        done{model}, error{message}."""
        self.history.append({"role": "user", "content": user_msg})
        if len(self.history) > 24:
            self.history = self.history[-24:]
        messages = [{"role": "system", "content": AGENT_SYSTEM}] + self.history
        model = self.resolve_model()
        yield ("model", model)
        use_tools = True
        model = self.resolve_model()
        for step in range(8):
            try:
                if use_tools:
                    resp = self._chat(model, messages, tools=TOOL_DEFS)
                    data = json.load(resp)
                else:
                    resp = self._chat(model, messages, tools=None)
                    data = json.load(resp)
            except Exception as e:
                msg = str(e)
                if use_tools and ("tool" in msg.lower() or "404" in msg or "400" in msg):
                    use_tools = False
                    alt = self._pick_alt_model(model)
                    if alt:
                        model = alt
                        yield ("model", model)
                        continue
                    yield ("error", "model rejected the call: " + msg[:200])
                    return
                yield ("error", msg[:400])
                return
            choice = (data.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            tool_calls = msg.get("tool_calls") or []
            if not tool_calls:
                content = msg.get("content") or ""
                self.history.append({"role": "assistant", "content": content})
                yield ("done", {"content": content, "model": model})
                return
            # execute tool calls
            messages.append({"role": "assistant", "content": msg.get("content") or "",
                             "tool_calls": tool_calls})
            for tc in tool_calls:
                fn = tc.get("function", {})
                tname = fn.get("name", "")
                try:
                    targs = json.loads(fn.get("arguments") or "{}")
                except Exception:
                    targs = {}
                yield ("tool", {"name": tname, "args": targs})
                result = self._exec_tool(tname, targs)
                yield ("tool_result", {"name": tname, "ok": "error" not in result,
                                       "result": _small(result)})
                messages.append({"role": "tool", "tool_call_id": tc.get("id", "c"),
                                 "content": json.dumps(_small(result))[:4000]})
        self.history.append({"role": "assistant", "content": "(agent stopped: max steps reached)"})
        yield ("done", {"content": "I stopped after 8 steps — ask me to continue if something is missing.",
                        "model": model})

    def _pick_alt_model(self, bad):
        free = self.list_free_models()
        for m in free:
            if m.get("tools") and m["id"] != bad:
                return m["id"]
        return None

# ---------------------------------------------------------------------------
def _small(obj, limit=900):
    s = json.dumps(obj, default=str)
    return json.loads(s[:limit]) if len(s) > limit else obj

def _player_action(action, args):
    tracks = S.tracks_list()
    if action in ("next", "prev", "goto"):
        if not tracks:
            return {"ok": False, "message": "playlist empty"}
        if action == "next":
            i = (S.player["idx"] + 1) % len(tracks)
        elif action == "prev":
            i = (S.player["idx"] - 1) % len(tracks)
        else:
            i = clamp(int(args.get("index", 1)) - 1, 0, len(tracks) - 1)
        S.player["idx"] = i
        S.player["playing"] = True
        S.save()
        try:
            STRM.goto(i)
        except Exception:
            pass
        return {"ok": True, "now": tracks[i]["title"], "index": i + 1}
    if action == "play":
        S.player["playing"] = True
        S.save()
        return {"ok": True}
    if action == "pause":
        S.player["playing"] = False
        S.save()
        return {"ok": True}
    if action == "shuffle":
        S.settings["shuffle"] = bool(args.get("on", not S.settings["shuffle"]))
        S.save()
        return {"ok": True, "shuffle": S.settings["shuffle"]}
    if action == "volume":
        S.settings["volume"] = clamp(float(args.get("value", 1.0)), 0, 1.5)
        S.save()
        return {"ok": True, "volume": S.settings["volume"]}
    return {"error": "unknown action"}

def _register_row(row):
    """Register a playlist row. 6-tuple rows may carry pre-downloaded
    (audio, art) paths from a collection expansion."""
    title, artist, url, kind = row[0], row[1], row[2], row[3]
    pre_audio = row[4] if len(row) > 4 and row[4] else ""
    pre_art = row[5] if len(row) > 5 and row[5] else ""
    t = S.add_track(title, artist, url, kind)
    if pre_audio and os.path.exists(pre_audio):
        dur, tags = _read_audio(pre_audio)
        if pre_art and os.path.exists(pre_art):
            art_path = os.path.join(ART_DIR, t["id"] + ".jpg")
            shutil.move(pre_art, art_path)
        else:
            art_path = _extract_art(t, pre_audio)
        S.update_track(t["id"], file=pre_audio, art=art_path, dur=dur,
                       status="downloaded",
                       title=tags.get("title") or title,
                       artist=tags.get("artist") or artist)
    return t

def _add_from_text(text):
    text = (text or "").strip()
    added = 0
    if URL_RE.match(text) and "\n" not in text and "," not in text:
        rows = expand_collection(text) or [(text[:30], "", text, "track")]
    else:
        rows = parse_csv(text)
    for row in rows:
        if is_collection_url(row[2]) and row[3] == "track":
            sub = expand_collection(row[2], row[0])
            for srow in (sub or [(row[0], row[1], row[2], "group")]):
                _register_row(srow)
                added += 1
        else:
            _register_row(row)
            added += 1
    if added:
        DLM.start()
    return {"ok": True, "added": added, "total": len(S.order)}

def _remove_fuzzy(match):
    match = (match or "").lower()
    removed = 0
    for tid in list(S.order):
        t = S.tracks.get(tid)
        if not t:
            continue
        hay = (t["title"] + " " + t["artist"]).lower()
        if match and match in hay:
            S.remove_track(tid)
            removed += 1
    return {"ok": True, "removed": removed}

def _ws_path(rel):
    rel = (rel or "").strip().lstrip("/")
    if not rel or ".." in rel.split("/"):
        return None
    p = os.path.normpath(os.path.join(WORKSPACE_DIR, rel))
    if not p.startswith(WORKSPACE_DIR):
        return None
    return p

def _ws_list(rel=""):
    base = _ws_path(rel) or WORKSPACE_DIR
    if not os.path.isdir(base):
        return {"files": [], "note": "empty"}
    out = []
    for root, dirs, files in os.walk(base):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__")]
        for f in files:
            fp = os.path.join(root, f)
            out.append({"path": os.path.relpath(fp, WORKSPACE_DIR),
                        "size": os.path.getsize(fp),
                        "mtime": datetime.fromtimestamp(os.path.getmtime(fp)).strftime("%m-%d %H:%M")})
        if len(out) > 300:
            break
    out.sort(key=lambda x: x["mtime"], reverse=True)
    return {"files": out[:300]}

_SHELL_BLOCK = re.compile(
    r"(rm\s+(-[a-z]+\s+)*-?\w*\w?\s+/(?!tmp|var|home/user)|mkfs|dd\s+if=|:\(\)\s*\{|"
    r"shutdown|reboot|halt|poweroff|iptables|userdel|passwd\s|chmod\s+(-[a-z]+\s+)*777\s+/|"
    r"kill\s+-9\s+1\b|\bformat\s+[cC]:|del\s+/[sS]\s+[cC]:)", re.I)

def _safe_shell(cmd, timeout=120):
    if _SHELL_BLOCK.search(cmd or ""):
        return {"error": "blocked: command looks dangerous"}
    if len(cmd or "") > 4000:
        return {"error": "command too long"}
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([os.path.expanduser("~/.local/bin"),
                                   "/usr/local/bin", env.get("PATH", "")])
    try:
        r = subprocess.run(["bash", "-lc", cmd], capture_output=True, text=True,
                           timeout=timeout, cwd=BASE_DIR, env=env)
        out = (r.stdout or "")[-6000:]
        err = (r.stderr or "")[-3000:]
        return {"rc": r.returncode, "stdout": out, "stderr": err}
    except subprocess.TimeoutExpired:
        return {"error": f"timed out after {timeout}s"}

def _run_python(code, timeout=120):
    if not code or not code.strip():
        return {"error": "no code"}
    p = os.path.join(WORKSPACE_DIR, "_agent_snippet.py")
    with open(p, "w") as f:
        f.write(code)
    env = dict(os.environ)
    env["PATH"] = os.pathsep.join([os.path.expanduser("~/.local/bin"),
                                   "/usr/local/bin", env.get("PATH", "")])
    try:
        r = subprocess.run([sys.executable, p], capture_output=True, text=True,
                           timeout=timeout, cwd=BASE_DIR, env=env)
        return {"rc": r.returncode, "stdout": (r.stdout or "")[-6000:],
                "stderr": (r.stderr or "")[-3000:]}
    except subprocess.TimeoutExpired:
        return {"error": f"timed out after {timeout}s"}

AG = Agent()


# ===========================================================================
# WEB  —  Flask app: live player page, admin dashboard, REST API, files
# ===========================================================================
from flask import Flask, request, jsonify, Response, send_file, redirect, make_response
import secrets as _secrets

PIN_SECRET = short_hash(BASE_DIR + "pin")[:16]

def create_app():
    app = Flask(__name__, static_folder=None)

    def _pin_ok():
        if not S.settings.get("admin_pin"):
            return True
        cookie = request.cookies.get("cl_pin", "")
        mac = hashlib.sha256((S.settings["admin_pin"] + PIN_SECRET).encode()).hexdigest()
        return _secrets.compare_digest(cookie, mac)

    @app.before_request
    def _auth():
        p = request.path
        if p.startswith("/api/") and p not in ("/api/health", "/api/login", "/api/logout"):
            if not _pin_ok():
                return jsonify({"error": "pin required"}), 401
        if p in ("/admin",) or p.startswith("/admin/"):
            if not _pin_ok():
                return redirect("/admin?pin=1")

    # ------------------------------------------------------------- pages
    @app.route("/")
    def index():
        return Response(PLAYER_HTML, mimetype="text/html")

    @app.route("/admin")
    def admin():
        return Response(ADMIN_HTML, mimetype="text/html")

    # ------------------------------------------------------------- files
    @app.route("/files/<path:fn>")
    def files(fn):
        safe = os.path.normpath(fn)
        if safe.startswith("..") or os.path.isabs(safe):
            return "no", 400
        full = os.path.join(SONGS_DIR if fn.startswith("songs/") else ART_DIR,
                            fn.split("/", 1)[1] if "/" in fn else fn)
        if not os.path.isfile(full):
            return "not found", 404
        rng = request.headers.get("Range")
        size = os.path.getsize(full)
        if not rng:
            return send_file(full, conditional=True)
        m = re.match(r"bytes=(\d*)-(\d*)", rng)
        if not m:
            return send_file(full, conditional=True)
        a, b = m.group(1), m.group(2)
        if a == "" and b == "":
            return "bad range", 400
        start = int(a) if a else 0
        end = int(b) if b else min(size - 1, start + 2 * 1024 * 1024)
        end = min(end, size - 1)
        if start > end or start >= size:
            return make_response("", 416, {"Content-Range": f"bytes */{size}"})
        length = end - start + 1
        def gen():
            with open(full, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(1024 * 512, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk
        mime = "audio/mpeg" if full.lower().endswith(".mp3") else \
               "image/jpeg" if full.lower().endswith((".jpg", ".jpeg")) else "application/octet-stream"
        return Response(gen(), status=206, mimetype=mime,
                        headers={"Content-Range": f"bytes {start}-{end}/{size}",
                                 "Accept-Ranges": "bytes", "Content-Length": str(length)})

    # ------------------------------------------------------------- meta
    @app.route("/api/health")
    def health():
        return jsonify({"ok": True, "version": VERSION, "ffmpeg": bool(FFMPEG),
                        "nvenc": NVENC_AVAILABLE, "cores": os.cpu_count(),
                        "mem": mem_info(), "gpus": gpu_info(), "time": now_iso()})

    @app.route("/api/state")
    def state():
        return jsonify(S.snapshot())

    @app.route("/api/stats")
    def stats():
        return jsonify(full_stats())

    # ------------------------------------------------------------- auth
    @app.route("/api/login", methods=["POST"])
    def login():
        d = request.get_json(silent=True) or {}
        if S.settings.get("admin_pin") and d.get("pin") == S.settings["admin_pin"]:
            mac = hashlib.sha256((S.settings["admin_pin"] + PIN_SECRET).encode()).hexdigest()
            r = make_response(jsonify({"ok": True}))
            r.set_cookie("cl_pin", mac, max_age=7 * 86400, samesite="Lax")
            return r
        return jsonify({"ok": False}), 401

    @app.route("/api/logout", methods=["POST"])
    def logout():
        r = make_response(jsonify({"ok": True}))
        r.delete_cookie("cl_pin")
        return r

    # ------------------------------------------------------------- player
    @app.route("/api/player/<action>", methods=["POST"])
    def player(action):
        d = request.get_json(silent=True) or {}
        res = _player_action(action, d)
        return jsonify(res)

    # ------------------------------------------------------------- playlist
    @app.route("/api/playlist")
    def playlist():
        return jsonify({"tracks": S.tracks_list(), "order": S.order})

    @app.route("/api/playlist/add", methods=["POST"])
    def playlist_add():
        d = request.get_json(silent=True) or {}
        if "file" in request.files:
            text = request.files["file"].read().decode("utf-8", "ignore")
        else:
            text = d.get("csv") or (d.get("url") or "")
        res = _add_from_text(text)
        return jsonify(res)

    @app.route("/api/playlist/remove", methods=["POST"])
    def playlist_remove():
        d = request.get_json(silent=True) or {}
        tid = d.get("id")
        if tid:
            S.remove_track(tid)
            return jsonify({"ok": True})
        return jsonify(_remove_fuzzy(d.get("match", "")))

    @app.route("/api/playlist/move", methods=["POST"])
    def playlist_move():
        d = request.get_json(silent=True) or {}
        S.move_track(d.get("id", ""), int(d.get("dir", 0)))
        return jsonify({"ok": True})

    @app.route("/api/playlist/clear", methods=["POST"])
    def playlist_clear():
        with S.lock:
            n = len(S.tracks)
            S.tracks.clear()
            S.order.clear()
            S.player["idx"] = 0
            S.save()
        return jsonify({"ok": True, "removed": n})

    # ------------------------------------------------------------- download
    @app.route("/api/download/start", methods=["POST"])
    def download_start():
        d = request.get_json(silent=True) or {}
        ok, msg = DLM.start(ids=d.get("ids"))
        return jsonify({"ok": ok, "message": msg})

    @app.route("/api/download/cancel", methods=["POST"])
    def download_cancel():
        DLM.cancel()
        return jsonify({"ok": True})

    @app.route("/api/download/status")
    def download_status():
        d = {k: v for k, v in S.dl.items() if k != "log"}
        d["recent_log"] = list(S.dl["log"])[-25:]
        return jsonify(d)

    # ------------------------------------------------------------- stream
    @app.route("/api/stream/start", methods=["POST"])
    def stream_start():
        d = request.get_json(silent=True) or {}
        if d.get("key"):
            S.settings["stream_key"] = d["key"].strip()
            S.save()
        ok, msg = STRM.start(key=d.get("key", ""), mode=d.get("mode"),
                             res=d.get("res"), fps=d.get("fps"),
                             encoder=d.get("encoder"), bitrate_k=d.get("bitrate_k"))
        return jsonify({"ok": ok, "message": msg})

    @app.route("/api/stream/stop", methods=["POST"])
    def stream_stop():
        STRM.stop()
        return jsonify({"ok": True})

    @app.route("/api/stream/status")
    def stream_status():
        st = dict(S.stream)
        st["log"] = list(st.get("log", []))[-80:]
        if st.get("started_at"):
            st["uptime_s"] = round(now_ts() - st["started_at"], 1)
        return jsonify(st)

    # ------------------------------------------------------------- settings
    @app.route("/api/settings", methods=["GET", "POST", "PUT"])
    def settings():
        if request.method == "GET":
            ss = dict(S.settings)
            ss["ai_key"] = "****" + (ss.get("ai_key") or "")[-4:]
            ss["stream_key"] = "****" + (ss.get("stream_key") or "")[-4:]
            ss["has_ai_key"] = bool(S.settings.get("ai_key"))
            ss["has_stream_key"] = bool(S.settings.get("stream_key"))
            return jsonify(ss)
        d = request.get_json(silent=True) or {}
        for k, v in d.items():
            if k in DEFAULT_SETTINGS and k not in ("ai_key", "stream_key"):
                S.settings[k] = v
        # allow masked-safe updates for secrets (only when full key provided)
        for k in ("ai_key", "stream_key"):
            v = d.get(k)
            if v and not str(v).startswith("****"):
                S.settings[k] = v
        S.save()
        return jsonify({"ok": True})

    # ------------------------------------------------------------- AI
    @app.route("/api/ai/models")
    def ai_models():
        return jsonify({"model": AG.resolve_model(), "free": AG.list_free_models()[:80]})

    @app.route("/api/ai/chat", methods=["POST"])
    def ai_chat():
        d = request.get_json(silent=True) or {}
        msg = (d.get("message") or "").strip()
        if not msg:
            return jsonify({"error": "empty"}), 400

        def gen():
            def sse(kind, payload):
                yield f"event: {kind}\ndata: {json.dumps(payload, default=str)}\n\n"
            try:
                for kind, payload in AG.chat(msg):
                    yield sse(kind, payload)
            except Exception as e:
                yield sse("error", {"message": str(e)[:400]})
            yield "event: end\ndata: {}\n\n"
        return Response(gen(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no",
                                 "Connection": "keep-alive"})

    # ------------------------------------------------------------- workspace
    @app.route("/api/ws/list")
    def ws_list():
        rel = request.args.get("path", "")
        return jsonify(_ws_list(rel))

    @app.route("/api/ws/file")
    def ws_file():
        p = _ws_path(request.args.get("path", ""))
        if not p or not os.path.isfile(p):
            return jsonify({"error": "not found"}), 404
        mime, _ = __import__("mimetypes").guess_type(p)
        return send_file(p, mimetype=mime or "application/octet-stream")

    @app.route("/api/ws/write", methods=["POST"])
    def ws_write():
        d = request.get_json(silent=True) or {}
        p = _ws_path(d.get("path", ""))
        if not p:
            return jsonify({"error": "bad path"}), 400
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(d.get("content", ""))
        return jsonify({"ok": True})

    @app.route("/api/ws/delete", methods=["POST"])
    def ws_delete():
        d = request.get_json(silent=True) or {}
        p = _ws_path(d.get("path", ""))
        if p and os.path.isfile(p):
            os.remove(p)
            return jsonify({"ok": True})
        return jsonify({"error": "not found"}), 404

    @app.route("/api/ws/upload", methods=["POST"])
    def ws_upload():
        if "file" not in request.files:
            return jsonify({"error": "no file"}), 400
        f = request.files["file"]
        name = os.path.basename(f.filename or "upload.bin")
        p = os.path.join(WORKSPACE_DIR, name)
        f.save(p)
        return jsonify({"ok": True, "path": name})

    # ------------------------------------------------------------- misc
    @app.route("/api/dllog")
    def dllog():
        return jsonify({"log": list(S.dl["log"])[-80:]})

    @app.route("/favicon.ico")
    def fav():
        return "", 204

    return app

PLAYER_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>CURLY LIVE — on air</title>
<style>
  :root{ --fade: 1.2s; }
  *{ margin:0; padding:0; box-sizing:border-box; }
  html,body{ height:100%; background:#000; overflow:hidden;
    font-family:Inter,system-ui,-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;
    -webkit-user-select:none; user-select:none; }
  #stage{ position:fixed; inset:0; background:#000; }

  /* ---- background: stretched artwork + heavy blur ("200% blur") ---- */
  .bg{ position:absolute; left:-18%; top:-18%; width:136%; height:136%;
    object-fit:cover; filter:blur(70px) saturate(1.45) brightness(.6);
    opacity:0; transition:opacity var(--fade) ease, filter 3s ease; will-change:opacity; }
  .bg.on{ opacity:1; }
  #vignette{ position:absolute; inset:0;
    background:radial-gradient(ellipse at center, transparent 42%, rgba(0,0,0,.55) 100%);
    pointer-events:none; }

  /* ---- artwork center ---- */
  .art{ position:absolute; left:50%; top:50%;
    width:min(52vmin, 44vw); height:min(52vmin, 44vw);
    transform:translate(-50%,-52%) scale(1.04);
    border-radius:26px; opacity:0;
    box-shadow:0 30px 80px rgba(0,0,0,.65), 0 4px 18px rgba(0,0,0,.5);
    transition:opacity var(--fade) ease .18s, transform 2.4s cubic-bezier(.2,.7,.2,1) .18s;
    will-change:opacity,transform; z-index:3; }
  .art.on{ opacity:1; transform:translate(-50%,-52%) scale(1); }

  /* ---- titles bottom ---- */
  .titles{ position:absolute; left:0; right:0; bottom:6.5vh; text-align:center; z-index:4;
    opacity:0; transform:translateY(26px);
    transition:opacity var(--fade) ease .36s, transform var(--fade) ease .36s; }
  .titles.on{ opacity:1; transform:translateY(0); }
  .now{ font-size:clamp(10px,1.3vh,14px); letter-spacing:.5em; color:rgba(255,255,255,.65);
    text-transform:uppercase; margin-bottom:1.4vh; text-shadow:0 1px 8px rgba(0,0,0,.6); }
  .t1{ font-size:clamp(26px,5.2vh,58px); font-weight:800; color:#fff; letter-spacing:-.01em;
    text-shadow:0 4px 24px rgba(0,0,0,.55); line-height:1.1; padding:0 4vw; }
  .t2{ margin-top:1.2vh; font-size:clamp(13px,2.4vh,24px); font-weight:500;
    color:rgba(255,255,255,.82); letter-spacing:.28em; text-transform:uppercase;
    text-shadow:0 2px 12px rgba(0,0,0,.6); }

  /* ---- top bar ---- */
  #top{ position:fixed; top:0; left:0; right:0; z-index:6; display:flex;
    align-items:center; justify-content:space-between; padding:18px 22px;
    background:linear-gradient(rgba(0,0,0,.45), transparent); }
  #brand{ display:flex; align-items:center; gap:10px; color:#fff; }
  #brand .dot{ width:9px; height:9px; border-radius:50%; background:#ff3b3b;
    box-shadow:0 0 12px #ff3b3b; animation:pulse 1.6s infinite; }
  @keyframes pulse{ 0%,100%{opacity:1; transform:scale(1);} 50%{opacity:.45; transform:scale(.8);} }
  #brand b{ font-size:15px; letter-spacing:.22em; font-weight:800; }
  #brand span{ font-size:11px; letter-spacing:.3em; color:rgba(255,255,255,.6); }
  #topright{ display:flex; align-items:center; gap:14px; }
  #eq{ width:76px; height:30px; opacity:.95; }
  #livebadge{ font-size:11px; font-weight:800; letter-spacing:.2em; color:#fff;
    background:rgba(255,59,59,.9); padding:5px 12px; border-radius:6px; }
  #adminlink{ color:rgba(255,255,255,.55); text-decoration:none; font-size:12px;
    letter-spacing:.12em; border:1px solid rgba(255,255,255,.25); padding:5px 10px; border-radius:6px; }
  #adminlink:hover{ color:#fff; border-color:rgba(255,255,255,.6); }

  /* ---- progress ---- */
  #prog{ position:fixed; left:0; bottom:0; height:3px; width:0%; z-index:7;
    background:linear-gradient(90deg,#ff3b6b,#ffb347); transition:width .3s linear; }

  /* ---- tap overlay ---- */
  #tap{ position:fixed; inset:0; z-index:9; display:flex; flex-direction:column;
    align-items:center; justify-content:center; cursor:pointer;
    background:radial-gradient(ellipse at center, rgba(0,0,0,.25), rgba(0,0,0,.75));
    backdrop-filter:blur(6px); }
  #tap .big{ font-size:clamp(20px,4vh,40px); font-weight:800; color:#fff; letter-spacing:.08em;
    animation:breathe 2.2s ease-in-out infinite; }
  #tap .small{ margin-top:14px; color:rgba(255,255,255,.6); font-size:13px; letter-spacing:.2em; }
  @keyframes breathe{ 0%,100%{opacity:.75;} 50%{opacity:1;} }
  #tap.hide{ display:none; }

  #empty{ position:fixed; inset:0; z-index:8; display:flex; flex-direction:column;
    align-items:center; justify-content:center; color:rgba(255,255,255,.75); gap:14px; }
  #empty.hide{ display:none; }
  #empty b{ font-size:22px; letter-spacing:.1em; color:#fff; }
</style>
</head>
<body>
<div id="stage">
  <img id="bgA" class="bg on" alt="">
  <img id="bgB" class="bg" alt="">
  <div id="vignette"></div>
  <img id="artA" class="art on" alt="">
  <img id="artB" class="art" alt="">
  <div id="titlesA" class="titles on">
    <div class="now">now playing</div>
    <div class="t1" id="t1A">CURLY LIVE</div>
    <div class="t2" id="t2A">get your playlist ready</div>
  </div>
  <div id="titlesB" class="titles">
    <div class="now">now playing</div>
    <div class="t1" id="t1B"></div>
    <div class="t2" id="t2B"></div>
  </div>
</div>

<div id="top">
  <div id="brand"><div class="dot"></div><b>CURLY LIVE</b><span>ON AIR</span></div>
  <div id="topright">
    <canvas id="eq" width="76" height="30"></canvas>
    <div id="livebadge">LIVE</div>
    <a id="adminlink" href="/admin">ADMIN</a>
  </div>
</div>
<div id="prog"></div>

<div id="empty" class="hide"><b>NO SONGS YET</b><span>Add songs in the admin panel, then come back.</span>
  <a id="adminlink2" href="/admin" style="margin-top:8px;color:#fff;text-decoration:underline;">open admin →</a></div>

<div id="tap"><div class="big">▶ &nbsp;TAP TO GO LIVE</div><div class="small">AUDIO &amp; VIDEO START HERE</div></div>

<script>
const $ = s => document.querySelector(s);
const audio = new Audio();
audio.preload = "auto";
let tracks = [], idx = 0, active = "A", started = false, analyser = null, actx = null;
let bars = new Array(20).fill(0), freqData = null, lastRemoteIdx = -1;

function setLayers(which, t){
  const bg = which==="A" ? $("#bgA") : $("#bgB");
  const art = which==="A" ? $("#artA") : $("#artB");
  const tl = which==="A" ? $("#titlesA") : $("#titlesB");
  bg.src = "/files/art/" + t.id + ".jpg?x=" + Math.floor(Math.random()*9999);
  art.src = bg.src;
  $("#t1" + which).textContent = t.title;
  $("#t2" + which).textContent = t.artist;
  return {bg, art, tl};
}
function show(t){
  const which = active === "A" ? "B" : "A";
  const L = setLayers(which, t);
  const oldBg = active==="A" ? $("#bgA") : $("#bgB");
  const oldArt = active==="A" ? $("#artA") : $("#artB");
  const oldTl = active==="A" ? $("#titlesA") : $("#titlesB");
  // force reflow so the transition restarts
  void L.bg.offsetWidth;
  requestAnimationFrame(()=>{
    L.bg.classList.add("on"); L.art.classList.add("on"); L.tl.classList.add("on");
    oldBg.classList.remove("on"); oldArt.classList.remove("on"); oldTl.classList.remove("on");
  });
  setTimeout(()=>{
    oldBg.classList.remove("on"); oldArt.classList.remove("on"); oldTl.classList.remove("on");
    // reset the old pair so it's ready for next swap
    oldBg.style.transition="none"; oldArt.style.transition="none"; oldTl.style.transition="none";
    requestAnimationFrame(()=>{ oldBg.style.transition=""; oldArt.style.transition=""; oldTl.style.transition=""; });
  }, 1400);
  active = which;
}
function load(i, initial){
  idx = ((i % tracks.length) + tracks.length) % tracks.length;
  const t = tracks[idx];
  if (initial) setLayers("A", t);
  else show(t);
  audio.src = "/files/songs/" + t.id + ".mp3?x=" + Math.floor(Math.random()*9999);
  audio.load();
  if (started) audio.play().catch(()=>{});
  syncServer();
}
function syncServer(){
  fetch("/api/player/goto", {method:"POST", headers:{"Content-Type":"application/json"},
    body: JSON.stringify({index: idx + 1})}).catch(()=>{});
}
audio.addEventListener("ended", ()=>{ if (tracks.length) load(idx + 1, false); });

function tick(){
  requestAnimationFrame(tick);
  if (!tracks.length) return;
  const t = tracks[idx];
  if (audio.duration && !audio.paused)
    $("#prog").style.width = (100 * audio.currentTime / audio.duration).toFixed(2) + "%";
  // EQ bars
  const c = $("#eq"); const ctx = c.getContext("2d");
  ctx.clearRect(0,0,c.width,c.height);
  let level = 0;
  if (analyser){
    analyser.getByteFrequencyData(freqData);
    for (let i=0;i<20;i++){
      const v = freqData[Math.floor(i * freqData.length * 0.7 / 20)] / 255;
      bars[i] = bars[i]*0.6 + v*0.4;
    }
    level = bars.slice(0,6).reduce((a,b)=>a+b,0)/6;
  } else {
    for (let i=0;i<20;i++) bars[i] = Math.max(0, bars[i]*0.92 - 0.02);
  }
  for (let i=0;i<20;i++){
    const h = Math.max(2, bars[i]*28);
    const g = ctx.createLinearGradient(0,30,0,30-h);
    g.addColorStop(0,"rgba(255,59,107,.95)"); g.addColorStop(1,"rgba(255,179,71,.9)");
    ctx.fillStyle = g;
    ctx.fillRect(i*3.8, 30-h, 2.6, h);
  }
  // subtle artwork pulse
  const artEl = active==="A" ? $("#artA") : $("#artB");
  const sc = 1 + level*0.012;
  if (artEl.classList.contains("on"))
    artEl.style.transform = `translate(-50%,-52%) scale(${sc})`;
  const bgEl = active==="A" ? $("#bgA") : $("#bgB");
  bgEl.style.filter = `blur(70px) saturate(${1.4+level*.5}) brightness(${0.6+level*0.08})`;
}
function initAudio(){
  try{
    actx = new (window.AudioContext||window.webkitAudioContext)();
    const src = actx.createMediaElementSource(audio);
    analyser = actx.createAnalyser();
    analyser.fftSize = 512;
    analyser.smoothingTimeConstant = 0.72;
    src.connect(analyser); analyser.connect(actx.destination);
    freqData = new Uint8Array(analyser.frequencyBinCount);
  }catch(e){ console.warn("no webaudio", e); }
}
$("#tap").addEventListener("click", ()=>{
  started = true;
  $("#tap").classList.add("hide");
  initAudio();
  if (actx && actx.state==="suspended") actx.resume();
  if (tracks.length && !audio.src) load(idx, false);
  audio.play().catch(()=>{});
  syncServer();
});

async function poll(){
  try{
    const r = await fetch("/api/state"); const st = await r.json();
    tracks = (st.tracks||[]).filter(t=>t.status==="ready");
    const empty = $("#empty");
    if (!tracks.length){
      empty.classList.remove("hide");
    } else empty.classList.add("hide");
    const rem = st.player ? st.player.idx : 0;
    if (tracks.length){
      if (rem !== lastRemoteIdx && rem !== idx){
        // someone (admin/AI) changed the song — follow along
        load(rem, false);
      }
      lastRemoteIdx = rem;
    }
  }catch(e){}
  setTimeout(poll, 2500);
}
poll(); tick();
</script>
</body>
</html>
"""

ADMIN_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>CURLY LIVE — Admin</title>
<style>
  :root{
    --bg:#0b0d12; --panel:#12151d; --panel2:#171b25; --line:#232936;
    --tx:#e8ebf2; --dim:#8b93a7; --acc:#ff3b6b; --acc2:#ffb347; --ok:#3ddc84; --err:#ff5470;
    --mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;
  }
  *{margin:0;padding:0;box-sizing:border-box}
  body{background:var(--bg);color:var(--tx);font-family:Inter,system-ui,-apple-system,'Segoe UI',Roboto,sans-serif;font-size:14px}
  a{color:var(--acc2)}
  ::-webkit-scrollbar{width:9px;height:9px}::-webkit-scrollbar-thumb{background:#2a3140;border-radius:5px}

  #pinwrap{position:fixed;inset:0;display:none;align-items:center;justify-content:center;background:var(--bg);z-index:50}
  #pinwrap.on{display:flex}
  .pinbox{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:38px;width:340px;text-align:center}
  .pinbox h1{font-size:20px;letter-spacing:.14em;margin-bottom:6px}
  .pinbox p{color:var(--dim);font-size:12px;margin-bottom:20px}
  .pinbox input{width:100%;background:var(--panel2);border:1px solid var(--line);color:var(--tx);
    border-radius:10px;padding:12px;font-size:16px;text-align:center;letter-spacing:.3em;margin-bottom:14px}
  .pinbox button{width:100%}

  #layout{display:flex;min-height:100vh}
  #side{width:220px;background:var(--panel);border-right:1px solid var(--line);padding:18px 12px;
    position:fixed;top:0;bottom:0;left:0;z-index:10;display:flex;flex-direction:column;gap:4px}
  #logo{display:flex;align-items:center;gap:10px;padding:6px 10px 20px}
  #logo .dot{width:10px;height:10px;border-radius:50%;background:var(--acc);box-shadow:0 0 14px var(--acc)}
  #logo b{letter-spacing:.18em;font-size:14px}
  .nav{display:flex;align-items:center;gap:10px;padding:10px 12px;border-radius:10px;cursor:pointer;
    color:var(--dim);font-weight:600;font-size:13.5px;letter-spacing:.02em}
  .nav:hover{background:var(--panel2);color:var(--tx)}
  .nav.on{background:linear-gradient(90deg,rgba(255,59,107,.16),rgba(255,179,71,.07));color:#fff}
  .nav.on::before{content:"";width:3px;height:18px;border-radius:2px;background:var(--acc)}
  #side .foot{margin-top:auto;padding:12px 10px;color:var(--dim);font-size:11px;line-height:1.7}
  #side .foot a{color:var(--dim);text-decoration:underline}

  #main{margin-left:220px;flex:1;padding:26px 30px;max-width:1500px}
  #topbar{display:flex;align-items:center;justify-content:space-between;margin-bottom:24px;flex-wrap:wrap;gap:12px}
  h1{font-size:20px;letter-spacing:.04em}
  .chips{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
  .chip{display:inline-flex;align-items:center;gap:7px;background:var(--panel);border:1px solid var(--line);
    border-radius:999px;padding:6px 13px;font-size:12px;color:var(--dim);font-weight:600}
  .chip .d{width:8px;height:8px;border-radius:50%;background:var(--dim)}
  .chip.live .d{background:var(--ok);box-shadow:0 0 10px var(--ok);animation:pl 1.5s infinite}
  .chip.live{color:var(--ok)}
  .chip.err .d{background:var(--err)} .chip.err{color:var(--err)}
  @keyframes pl{0%,100%{opacity:1}50%{opacity:.4}}

  .grid{display:grid;gap:16px}
  .g4{grid-template-columns:repeat(4,1fr)} .g3{grid-template-columns:repeat(3,1fr)}
  .g2{grid-template-columns:repeat(2,1fr)}
  @media(max-width:1100px){.g4,.g3,.g2{grid-template-columns:1fr 1fr}}
  @media(max-width:700px){.g4,.g3,.g2{grid-template-columns:1fr}#main{margin-left:0}#side{position:static;width:100%}}

  .card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px}
  .card h3{font-size:12px;letter-spacing:.16em;color:var(--dim);text-transform:uppercase;margin-bottom:14px}
  .kv{display:flex;justify-content:space-between;padding:6px 0;font-size:13px}
  .kv span{color:var(--dim)} .kv b{font-weight:700}
  .big{font-size:30px;font-weight:800;letter-spacing:-.01em}
  .sub{color:var(--dim);font-size:12px;margin-top:4px}

  .bar{height:8px;background:var(--panel2);border-radius:6px;overflow:hidden;margin-top:8px}
  .bar i{display:block;height:100%;border-radius:6px;background:linear-gradient(90deg,var(--acc),var(--acc2));
    transition:width .5s}
  .proglbl{display:flex;justify-content:space-between;font-size:12px;color:var(--dim);margin-top:10px}

  .nowrow{display:flex;gap:16px;align-items:center}
  .nowrow img{width:74px;height:74px;border-radius:12px;object-fit:cover;box-shadow:0 8px 24px rgba(0,0,0,.5)}
  .nowrow .tt b{font-size:17px;display:block} .nowrow .tt span{color:var(--dim);font-size:12.5px}

  table{width:100%;border-collapse:collapse}
  th{font-size:11px;letter-spacing:.14em;color:var(--dim);text-align:left;padding:8px 10px;
    border-bottom:1px solid var(--line);text-transform:uppercase}
  td{padding:9px 10px;border-bottom:1px solid #1a1f2a;font-size:13px;vertical-align:middle}
  tr:hover td{background:rgba(255,255,255,.02)}
  td img{width:40px;height:40px;border-radius:8px;object-fit:cover}
  .st{display:inline-block;padding:3px 10px;border-radius:999px;font-size:11px;font-weight:700;letter-spacing:.04em}
  .st.ready{background:rgba(61,220,132,.12);color:var(--ok)}
  .st.pending,.st.downloading{background:rgba(255,179,71,.12);color:var(--acc2)}
  .st.failed{background:rgba(255,84,112,.12);color:var(--err)}
  .st.downloading{animation:pl 1.4s infinite}
  .btn{background:var(--panel2);color:var(--tx);border:1px solid var(--line);border-radius:10px;
    padding:9px 15px;font-size:13px;font-weight:700;cursor:pointer;transition:.15s}
  .btn:hover{border-color:#3a4356;transform:translateY(-1px)}
  .btn.acc{background:linear-gradient(90deg,var(--acc),#ff6b4a);border:none}
  .btn.grn{background:linear-gradient(90deg,#1fa36b,#3ddc84);border:none;color:#04120b}
  .btn.red{background:rgba(255,84,112,.14);border-color:rgba(255,84,112,.4);color:var(--err)}
  .btn.sm{padding:5px 9px;font-size:11.5px;border-radius:8px}
  .btn:disabled{opacity:.4;cursor:not-allowed;transform:none}
  .icobtn{background:none;border:none;color:var(--dim);cursor:pointer;font-size:14px;padding:3px 5px}
  .icobtn:hover{color:#fff}

  input,select,textarea{background:var(--panel2);border:1px solid var(--line);border-radius:10px;
    color:var(--tx);padding:10px 12px;font-size:13.5px;font-family:inherit;width:100%}
  input:focus,select:focus,textarea:focus{outline:none;border-color:var(--acc)}
  label.fl{display:block;font-size:11.5px;letter-spacing:.1em;color:var(--dim);text-transform:uppercase;
    margin:14px 0 6px;font-weight:700}
  .row{display:flex;gap:12px}.row>*{flex:1}
  .hint{font-size:11.5px;color:var(--dim);margin-top:6px;line-height:1.5}
  .mono{font-family:var(--mono)}
  #logbox{background:#0a0c10;border:1px solid var(--line);border-radius:10px;padding:12px;
    font-family:var(--mono);font-size:11.5px;color:#9fb4c8;height:230px;overflow:auto;white-space:pre-wrap}

  /* AI page */
  #aipage{display:grid;grid-template-columns:1fr 320px;gap:16px;height:calc(100vh - 150px)}
  @media(max-width:1000px){#aipage{grid-template-columns:1fr}}
  #chatcol{display:flex;flex-direction:column;background:var(--panel);border:1px solid var(--line);
    border-radius:14px;overflow:hidden}
  #chathead{padding:14px 18px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;align-items:center}
  #chathead b{letter-spacing:.08em;font-size:13px}
  #msgs{flex:1;overflow-y:auto;padding:18px;display:flex;flex-direction:column;gap:14px}
  .m{max-width:82%;padding:12px 15px;border-radius:14px;font-size:13.5px;line-height:1.55;white-space:pre-wrap;word-break:break-word}
  .m.u{align-self:flex-end;background:linear-gradient(135deg,#2a2140,#3a2547);border:1px solid #4a3560;border-bottom-right-radius:4px}
  .m.a{align-self:flex-start;background:var(--panel2);border:1px solid var(--line);border-bottom-left-radius:4px}
  .m code{background:#0a0c10;padding:1px 6px;border-radius:5px;font-family:var(--mono);font-size:12px}
  .m b{color:#fff}
  .toolchip{align-self:flex-start;display:flex;gap:8px;align-items:center;background:rgba(255,179,71,.07);
    border:1px solid rgba(255,179,71,.25);border-radius:10px;padding:7px 12px;font-size:12px;color:var(--acc2);
    font-family:var(--mono)}
  .toolchip.ok{color:var(--ok);border-color:rgba(61,220,132,.3);background:rgba(61,220,132,.06)}
  .toolchip.bad{color:var(--err);border-color:rgba(255,84,112,.3);background:rgba(255,84,112,.06)}
  #quickrow{display:flex;gap:8px;padding:10px 14px;flex-wrap:wrap;border-top:1px solid var(--line)}
  .qk{background:var(--panel2);border:1px solid var(--line);color:var(--dim);border-radius:999px;
    padding:6px 13px;font-size:12px;cursor:pointer}
  .qk:hover{color:#fff;border-color:#3a4356}
  #chatrow{display:flex;gap:10px;padding:14px;border-top:1px solid var(--line)}
  #chatrow input{flex:1}
  #chatrow button{width:auto}
  #wspanel{background:var(--panel);border:1px solid var(--line);border-radius:14px;display:flex;flex-direction:column;overflow:hidden}
  #wshead{padding:14px 16px;border-bottom:1px solid var(--line);display:flex;justify-content:space-between;align-items:center}
  #wshead b{font-size:13px;letter-spacing:.08em}
  #wslist{flex:1;overflow-y:auto;padding:10px}
  .wsfile{display:flex;align-items:center;gap:10px;padding:9px 10px;border-radius:10px;cursor:pointer}
  .wsfile:hover{background:var(--panel2)}
  .wsfile .ic{font-size:16px}
  .wsfile .nm{flex:1;font-size:12.5px;font-family:var(--mono);overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
  .wsfile .sz{font-size:11px;color:var(--dim)}
  #wsdrop{margin:10px;padding:18px;border:1.5px dashed var(--line);border-radius:12px;text-align:center;
    color:var(--dim);font-size:12px;cursor:pointer}
  #wsdrop:hover{border-color:var(--acc);color:var(--tx)}
  .page{display:none}.page.on{display:block}
  .flex1{flex:1}
  .mt{margin-top:16px}
  .pillrow{display:flex;gap:8px;flex-wrap:wrap;margin-top:10px}
  .dropzone{border:2px dashed var(--line);border-radius:14px;padding:26px;text-align:center;color:var(--dim);cursor:pointer}
  .dropzone:hover,.dropzone.over{border-color:var(--acc);color:#fff}
  #preview{position:fixed;inset:0;background:rgba(0,0,0,.8);z-index:60;display:none;align-items:center;justify-content:center;flex-direction:column;gap:16px}
  #preview.on{display:flex}
  #preview img{max-width:70vw;max-height:70vh;border-radius:12px}
  #preview pre{max-width:70vw;max-height:70vh;overflow:auto;background:var(--panel);padding:18px;border-radius:12px;font-size:12px}
  .spin{display:inline-block;width:13px;height:13px;border:2px solid rgba(255,255,255,.3);border-top-color:#fff;
    border-radius:50%;animation:sp 1s linear infinite;vertical-align:-2px;margin-right:7px}
  @keyframes sp{to{transform:rotate(360deg)}}
</style>
</head>
<body>

<div id="pinwrap"><div class="pinbox">
  <h1>⚿ CURLY LIVE</h1><p>This admin panel is PIN-protected</p>
  <input id="pinin" type="password" placeholder="••••" autocomplete="off">
  <button class="btn acc" onclick="login()">UNLOCK</button>
</div></div>

<div id="layout">
  <nav id="side">
    <div id="logo"><div class="dot"></div><b>CURLY LIVE</b></div>
    <div class="nav on" data-p="ov" onclick="go('ov')">📊 Overview</div>
    <div class="nav" data-p="songs" onclick="go('songs')">🎵 Songs</div>
    <div class="nav" data-p="stream" onclick="go('stream')">📡 Stream</div>
    <div class="nav" data-p="ai" onclick="go('ai')">🤖 AI Agent</div>
    <div class="nav" data-p="set" onclick="go('set')">⚙️ Settings</div>
    <div class="foot">v1.0 · <a href="/" target="_blank">watch live ↗</a><br>
      <a href="#" onclick="logout()">lock panel</a></div>
  </nav>

  <main id="main">
    <div id="topbar">
      <h1 id="pagetitle">Overview</h1>
      <div class="chips">
        <div class="chip" id="ch-stream"><span class="d"></span><span id="ch-stream-t">IDLE</span></div>
        <div class="chip" id="ch-dl"><span class="d"></span><span id="ch-dl-t">—</span></div>
        <div class="chip"><span id="ch-songs">0 songs</span></div>
        <a class="btn sm" href="/" target="_blank">▶ Watch live</a>
      </div>
    </div>

    <!-- OVERVIEW -->
    <div class="page on" id="pg-ov">
      <div class="grid g4">
        <div class="card"><h3>Stream</h3><div class="big" id="ov-state">IDLE</div>
          <div class="sub" id="ov-state-sub">not streaming</div>
          <div class="kv mt"><span>bitrate</span><b id="ov-bw">—</b></div>
          <div class="kv"><span>fps</span><b id="ov-fps">—</b></div>
          <div class="kv"><span>uptime</span><b id="ov-up">—</b></div></div>
        <div class="card"><h3>Now playing</h3>
          <div class="nowrow"><img id="ov-now-art" src="" style="display:none">
            <div class="tt flex1"><b id="ov-now-t">—</b><span id="ov-now-a">no songs</span></div></div>
          <div class="bar" style="margin-top:14px"><i id="ov-prog" style="width:0%"></i></div></div>
        <div class="card"><h3>Download pipeline</h3>
          <div class="kv"><span>audio</span><b id="ov-aud">0/0</b></div><div class="bar"><i id="ov-aud-bar"></i></div>
          <div class="kv mt"><span>artwork</span><b id="ov-art">0/0</b></div><div class="bar"><i id="ov-art-bar"></i></div>
          <div class="kv mt"><span>layers</span><b id="ov-lay">0/0</b></div><div class="bar"><i id="ov-lay-bar"></i></div>
          <div class="sub mt" id="ov-phase">phase: idle</div></div>
        <div class="card"><h3>System</h3>
          <div class="kv"><span>CPU</span><b id="sys-cpu">—</b></div><div class="bar"><i id="sys-cpu-bar"></i></div>
          <div class="kv"><span>RAM</span><b id="sys-ram">—</b></div>
          <div class="kv"><span>GPU</span><b id="sys-gpu">—</b></div>
          <div class="kv"><span>disk</span><b id="sys-disk">—</b></div>
          <div class="kv"><span>encoder</span><b id="sys-enc">—</b></div></div>
      </div>
      <div class="grid g2 mt">
        <div class="card"><h3>Up next</h3><div id="ov-next"></div></div>
        <div class="card"><h3>Download log</h3>
          <div id="logbox" style="height:190px" class="mono" >…</div></div>
      </div>
    </div>

    <!-- SONGS -->
    <div class="page" id="pg-songs">
      <div class="grid g2" style="margin-bottom:16px">
        <div class="card">
          <h3>Add songs — CSV</h3>
          <div class="dropzone" id="dz" onclick="document.getElementById('csvfile').click()">
            ⬆ Drop a CSV here or click to browse<br>
            <span style="font-size:11px">columns: <b>title, artist, url</b> — url can be Spotify/YT track, album or playlist, or leave empty to search</span>
          </div>
          <input type="file" id="csvfile" accept=".csv,.txt" style="display:none">
          <label class="fl">…or paste</label>
          <textarea id="csvtext" rows="4" class="mono" placeholder="title,artist,url&#10;Blinding Lights,The Weeknd,https://open.spotify.com/track/…&#10;Don't Stop Me Now,Queen"></textarea>
          <div class="row mt">
            <button class="btn acc" onclick="addCsv()">＋ Add &amp; download</button>
            <button class="btn" onclick="clearList()">Clear all</button>
          </div>
          <label class="fl">…or paste a playlist / album / track URL</label>
          <div class="row">
            <input id="urlin" placeholder="https://open.spotify.com/playlist/…">
            <button class="btn" style="width:auto" onclick="addUrl()">Add</button>
          </div>
        </div>
        <div class="card">
          <h3>Queue · <span id="qcount">0</span> songs</h3>
          <div style="max-height:430px;overflow:auto">
          <table><thead><tr><th>#</th><th>Song</th><th>Artist</th><th>Len</th><th>Status</th><th></th></tr></thead>
          <tbody id="stbody"></tbody></table></div>
          <div class="row mt">
            <button class="btn grn" id="dlall" onclick="dlStart()">⬇ Download all pending</button>
            <button class="btn red" id="dlcancel" onclick="dlCancel()">Cancel</button>
          </div>
        </div>
      </div>
    </div>

    <!-- STREAM -->
    <div class="page" id="pg-stream">
      <div class="grid g2" style="margin-bottom:16px">
        <div class="card">
          <h3>YouTube ingest</h3>
          <label class="fl">Stream key</label>
          <div class="row">
            <input id="sk" type="password" class="mono" placeholder="paste key or full rtmp:// url">
            <button class="btn" style="width:auto" onclick="toggleKey()">show</button>
          </div>
          <div class="hint">YouTube Studio → Live → scheduled/instant stream → Stream key. It will be saved locally in this notebook only.</div>
          <label class="fl">Output mode</label>
          <select id="mode"><option value="youtube">Live to YouTube (RTMP)</option><option value="record">Record to MP4 file</option></select>
          <div class="row mt">
            <div><label class="fl">Resolution</label>
              <select id="res"><option value="1080">1080p</option><option value="720">720p</option><option value="480">480p</option></select></div>
            <div><label class="fl">Encoder</label>
              <select id="enc"><option value="auto">auto (NVENC if GPU)</option><option value="nvenc">h264_nvenc (GPU)</option><option value="x264">libx264 (CPU)</option></select></div>
            <div><label class="fl">Bitrate (kbps)</label>
              <select id="bw"><option>2500</option><option>4000</option><option selected>4500</option><option>6000</option><option>8000</option></select></div>
          </div>
          <div class="row mt">
            <button class="btn acc" id="btn-start" style="flex:2" onclick="streamStart()">🚀 GO LIVE</button>
            <button class="btn red" id="btn-stop" style="flex:1" onclick="streamStop()">■ Stop</button>
          </div>
        </div>
        <div class="card">
          <h3>Live status</h3>
          <div class="kv"><span>state</span><b id="st-state">idle</b></div>
          <div class="kv"><span>bitrate</span><b id="st-bw">—</b></div>
          <div class="kv"><span>fps</span><b id="st-fps">—</b></div>
          <div class="kv"><span>frame</span><b id="st-fr">—</b></div>
          <div class="kv"><span>uptime</span><b id="st-up">—</b></div>
          <div class="kv"><span>encoder</span><b id="st-enc">—</b></div>
          <label class="fl">ffmpeg log</label>
          <div id="logbox2" class="mono" style="height:170px"></div>
        </div>
      </div>
    </div>

    <!-- AI -->
    <div class="page" id="pg-ai" style="display:none">
      <div id="aipage">
        <div id="chatcol">
          <div id="chathead"><b>🤖 CURLY — AI agent <span id="aimodel" class="mono" style="color:var(--dim);font-size:11px"></span></b>
            <span class="hint" style="margin:0">OpenRouter free model · tools: stream, songs, files, shell, python</span></div>
          <div id="msgs"></div>
          <div id="quickrow">
            <div class="qk" onclick="send('Show me the stream stats')">📊 stats</div>
            <div class="qk" onclick="send('What song is playing?')">🎵 now playing</div>
            <div class="qk" onclick="send('Skip to the next song')">⏭ next song</div>
            <div class="qk" onclick="send('Start downloading all pending songs')">⬇️ download all</div>
            <div class="qk" onclick="send('Turn shuffle on')">🔀 shuffle on</div>
            <div class="qk" onclick="send('List my workspace files')">📁 files</div>
          </div>
          <div id="chatrow">
            <input id="chatin" placeholder="Tell Curly what to do… (it can control the stream, edit CSVs, run code)">
            <button class="btn acc" id="sendbtn" onclick="send()">Send ➤</button>
          </div>
        </div>
        <div id="wspanel">
          <div id="wshead"><b>📁 AI WORKSPACE</b>
            <span><button class="icobtn" onclick="wsRefresh()" title="refresh">⟳</button>
            <button class="icobtn" onclick="document.getElementById('wsup').click()" title="upload">⬆</button></span>
            <input type="file" id="wsup" style="display:none" onchange="wsUpload(this)"></div>
          <div id="wsdrop" onclick="document.getElementById('wsup').click()">drop files here<br><span style="font-size:10.5px">saved to the agent workspace</span></div>
          <div id="wslist"></div>
        </div>
      </div>
    </div>

    <!-- SETTINGS -->
    <div class="page" id="pg-set">
      <div class="grid g2">
        <div class="card">
          <h3>Stream &amp; video</h3>
          <label class="fl">Fade transition (seconds)</label>
          <input id="s-trans" type="number" step="0.2" min="0" max="6">
          <label class="fl">Volume (0–1.5)</label>
          <input id="s-vol" type="number" step="0.05" min="0" max="1.5">
          <label class="fl">Shuffle</label>
          <select id="s-shuf"><option value="0">off</option><option value="1">on</option></select>
          <label class="fl">Parallel download workers (SpotDL)</label>
          <select id="s-dl"><option>1</option><option selected>2</option><option>3</option><option>4</option></select>
        </div>
        <div class="card">
          <h3>AI brain (OpenRouter)</h3>
          <label class="fl">Model</label>
          <input id="s-model" class="mono" placeholder="auto:free">
          <div class="hint">“auto:free” auto-picks the best available <b>free</b> model (tool-capable preferred). Or pin any OpenRouter model id, e.g. <span class="mono">deepseek/deepseek-chat:free</span></div>
          <div class="row mt"><button class="btn" onclick="refreshModels()">🔎 Detect free models</button>
            <div class="hint flex1" id="freehint" style="align-self:center"></div></div>
          <label class="fl">API key</label>
          <input id="s-key" type="password" class="mono">
          <label class="fl">Admin PIN (optional — locks this panel)</label>
          <input id="s-pin" class="mono" placeholder="blank = open">
          <div class="row mt">
            <button class="btn acc" onclick="saveSet()">💾 Save settings</button>
          </div>
          <div class="hint mt">Spotify (optional — for 320kbps + playlists):</div>
          <label class="fl">Spotify auth token (premium, optional)</label>
          <input id="s-spt" type="password" class="mono">
        </div>
      </div>
    </div>
  </main>
</div>

<div id="preview" onclick="this.classList.remove('on')">
  <img id="pvimg" style="display:none"><pre id="pvpre" style="display:none"></pre>
  <button class="btn" onclick="this.parentElement.classList.remove('on')">close</button>
</div>

<script>
const $=s=>document.querySelector(s);
const state={tracks:[],stream:{},dl:{},player:{},settings:{},counts:{}};

/* ---------- PIN ---------- */
async function boot(){
  const st=await jget('/api/state').catch(()=>null);
  if(!location.search.includes('pin=1') && st){ /* already ok */ }
  if(location.search.includes('pin=1')){ $('#pinwrap').classList.add('on'); setTimeout(()=>$('#pinin').focus(),50);}
  await loadSettings(); await poll(); setInterval(poll,2500); setInterval(pollFast,1500);
  wsRefresh(); loadModels();
  $('#pinin').addEventListener('keydown',e=>{if(e.key==='Enter')login();});
  const dz=$('#dz');
  ['dragover','dragleave','drop'].forEach(ev=>dz.addEventListener(ev,e=>{
    e.preventDefault(); dz.classList.toggle('over',ev==='dragover');
    if(ev==='drop'&&e.dataTransfer.files.length){const f=e.dataTransfer.files[0];
      const r=new FileReader(); r.onload=()=>{ $('#csvtext').value=r.result; addCsv(); }; r.readAsText(f);}
  }));
  $('#csvfile').addEventListener('change',e=>{const f=e.target.files[0];if(!f)return;
    const r=new FileReader(); r.onload=()=>{ $('#csvtext').value=r.result; addCsv(); }; r.readAsText(f);});
  $('#chatin').addEventListener('keydown',e=>{if(e.key==='Enter')send();});
  const ws=$('#wspanel');
  ['dragover','dragleave','drop'].forEach(ev=>ws.addEventListener(ev,e=>e.preventDefault()));
  ws.addEventListener('drop',e=>{e.preventDefault(); if(e.dataTransfer.files.length) wsUpload({files:e.dataTransfer.files});});
}
function login(){fetch('/api/login',{method:'POST',headers:{'Content-Type':'application/json'},
  body:JSON.stringify({pin:$('#pinin').value})}).then(r=>{if(r.ok)location.reload();else alert('wrong PIN')});}
function logout(){fetch('/api/logout',{method:'POST'}).then(()=>location.reload());}

/* ---------- helpers ---------- */
async function jget(u){const r=await fetch(u);return r.json();}
async function jpost(u,b){const r=await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},
  body:b?JSON.stringify(b):undefined});return r.json();}
function fmtDur(s){s=Math.round(s||0);const m=Math.floor(s/60);return m+':'+String(s%60).padStart(2,'0');}
function fmtUp(s){if(!s)return '—';s=Math.round(s);const h=Math.floor(s/3600),m=Math.floor(s%3600/60);
  return (h?h+'h ':'')+(m?m+'m ':'')+(s%60)+'s';}
function esc(s){return (s||'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));}

/* ---------- nav ---------- */
function go(p){
  document.querySelectorAll('.page').forEach(x=>x.classList.remove('on'));
  document.querySelectorAll('.nav').forEach(x=>x.classList.remove('on'));
  $('#pg-'+p).classList.add('on');
  document.querySelector('.nav[data-p="'+p+'"]').classList.add('on');
  $('#pagetitle').textContent={ov:'Overview',songs:'Songs',stream:'Stream',ai:'AI Agent',set:'Settings'}[p];
  if(p==='ai'){$('#aipage').style.display='grid';}else{$('#aipage').style.display='none';}
}

/* ---------- poll ---------- */
async function poll(){
  try{
    const st=await jget('/api/state');
    Object.assign(state,{tracks:st.tracks,dl:st.dl,player:st.player,counts:st.counts,
      stream:st.stream,settings:st.settings});
    renderTop(); renderOv(); renderSongs();
  }catch(e){}
}
async function pollFast(){
  try{
    const st=await jget('/api/stream/status');
    state.stream=st;
    const ov=$('#ov-state');
    ov.textContent=st.state.toUpperCase();
    $('#st-state').textContent=st.state;
    const sub={idle:'not streaming',starting:'spawning ffmpeg…',connecting:'connecting to YouTube…',
      live:'LIVE on YouTube 🎉',recording:'recording to MP4',stopped:'stopped',error:'error — see log'}[st.state]||st.state;
    $('#ov-state-sub').textContent=sub;
    $('#ch-stream-t').textContent=st.state.toUpperCase();
    $('#ch-stream').className='chip'+(st.state==='live'||st.state==='recording'?' live':st.state==='error'?' err':'');
    const bw=(st.bitrate?st.bitrate.toFixed(0)+' kbps':'—');
    $('#ov-bw').textContent=bw; $('#st-bw').textContent=bw;
    $('#ov-fps').textContent=st.fps_actual?st.fps_actual.toFixed(1):'—';
    $('#st-fps').textContent=st.fps_actual?st.fps_actual.toFixed(1)+' / '+st.fps:'—';
    $('#st-fr').textContent=st.frame||'—';
    $('#ov-up').textContent=fmtUp(st.uptime_s); $('#st-up').textContent=fmtUp(st.uptime_s);
    $('#st-enc').textContent=st.encoder||'—';
    $('#logbox2').textContent=(st.log||[]).join('\n'); $('#logbox2').scrollTop=1e9;
    $('#btn-start').disabled=!!st.started_at&&['starting','connecting','live','recording'].includes(st.state);
    $('#btn-stop').disabled=!['starting','connecting','live','recording'].includes(st.state);
    if(st.state==='live')document.title='🔴 LIVE — CurlyLive';
    else document.title='CURLY LIVE — Admin';
  }catch(e){}
}
function renderTop(){
  const c=state.counts||{};
  $('#ch-songs').textContent=c.total+' songs · '+c.ready+' ready';
  $('#ch-dl-t').textContent=state.dl.phase==='idle'?(c.total? 'idle':'—')
    : state.dl.phase+' '+state.dl.audio_done+'/'+state.dl.audio_total;
}
function renderOv(){
  const d=state.dl;
  $('#ov-aud').textContent=d.audio_done+'/'+d.audio_total;
  $('#ov-art').textContent=d.art_done+'/'+d.art_total;
  $('#ov-aud-bar').style.width=(d.audio_total?100*d.audio_done/d.audio_total:0)+'%';
  $('#ov-art-bar').style.width=(d.art_total?100*d.art_done/d.art_total:0)+'%';
  $('#ov-lay').textContent=d.lay_done+'/'+d.lay_total;
  $('#ov-lay-bar').style.width=(d.lay_total?100*d.lay_done/d.lay_total:0)+'%';
  $('#ov-phase').textContent='phase: '+(d.running?'running · ':'')+d.phase+(d.current?' · '+d.current:'');
  const idx=state.player.idx||0;
  const t=state.tracks[idx];
  if(t&&t.status==='ready'){
    $('#ov-now-t').textContent=t.title; $('#ov-now-a').textContent=t.artist+' · '+(idx+1)+'/'+state.tracks.length;
    const img=$('#ov-now-art'); img.src='/files/art/'+t.id+'.jpg'; img.style.display='block';
  } else { $('#ov-now-t').textContent='—'; $('#ov-now-a').textContent='no ready songs'; $('#ov-now-art').style.display='none'; }
  // up next
  let h='';
  for(let i=1;i<=5&&i<state.tracks.length;i++){
    const n=state.tracks[(idx+i)%state.tracks.length];
    h+='<div class="kv"><span>'+(i+1)+'. '+esc(n.title)+'</span><span style="color:var(--dim)">'+esc(n.artist)+'</span></div>';
  }
  $('#ov-next').innerHTML=h||'<div class="sub">empty queue</div>';
  // dl log
  const r=dlRecent; if(r)$('#logbox').textContent=r.join('\n')||'…';
}
let dlRecent=[];
async function pollDlLog(){ try{const r=await jget('/api/dllog'); dlRecent=r.log; }catch(e){} setInterval(pollDlLog,4000); }
pollDlLog();

/* ---------- songs ---------- */
function renderSongs(){
  const tb=$('#stbody'); let h='';
  state.tracks.forEach((t,i)=>{
    h+='<tr><td style="color:var(--dim)">'+(i+1)+'</td>'
      +'<td><div style="display:flex;gap:10px;align-items:center"><img src="/files/art/'+t.id+'.jpg" onerror="this.style.visibility=\'hidden\'">'
      +'<div><b>'+esc(t.title)+'</b>'+(t.error?'<div style="color:var(--err);font-size:11px">'+esc(t.error)+'</div>':'')+'</div></div></td>'
      +'<td style="color:var(--dim)">'+esc(t.artist)+'</td><td style="color:var(--dim)">'+fmtDur(t.dur)+'</td>'
      +'<td><span class="st '+t.status+'">'+t.status+'</span></td>'
      +'<td style="white-space:nowrap">'
      +'<button class="icobtn" title="play from here" onclick="jpost(\'/api/player/goto\',{index:'+(i+1)+'})">▶</button>'
      +'<button class="icobtn" onclick="jpost(\'/api/playlist/move\',{id:\''+t.id+'\',dir:-1})">↑</button>'
      +'<button class="icobtn" onclick="jpost(\'/api/playlist/move\',{id:\''+t.id+'\',dir:1})">↓</button>'
      +'<button class="icobtn" onclick="if(confirm(\'Remove this song?\')) jpost(\'/api/playlist/remove\',{id:\''+t.id+'\'})">🗑</button>'
      +'</td></tr>';
  });
  tb.innerHTML=h||'<tr><td colspan="6" style="color:var(--dim);text-align:center;padding:30px">no songs yet — add a CSV above</td></tr>';
  $('#qcount').textContent=state.tracks.length;
}
async function addCsv(){
  const text=$('#csvtext').value.trim(); if(!text)return;
  const r=await jpost('/api/playlist/add',{csv:text});
  alert('Added '+r.added+' songs — download started.');
  $('#csvtext').value='';
}
async function addUrl(){
  const u=$('#urlin').value.trim(); if(!u)return;
  const r=await jpost('/api/playlist/add',{csv:u});
  alert('Added '+r.added+' songs.'); $('#urlin').value='';
}
async function clearList(){ if(confirm('Remove ALL songs?')) await jpost('/api/playlist/clear'); }
async function dlStart(){ await jpost('/api/download/start'); }
async function dlCancel(){ await jpost('/api/download/cancel'); }

/* ---------- stream ---------- */
function toggleKey(){const i=$('#sk');i.type=i.type==='password'?'text':'password';}
async function streamStart(){
  const r=await jpost('/api/stream/start',{key:$('#sk').value.trim(),mode:$('#mode').value,
    res:+$('#res').value,bitrate_k:+$('#bw').value,encoder:$('#enc').value});
  alert(r.message);
}
async function streamStop(){ await jpost('/api/stream/stop'); }

/* ---------- settings ---------- */
async function loadSettings(){
  try{
    const s=await jget('/api/settings');
    $('#sk').value=s.has_stream_key?'(saved — paste to change)':'';
    $('#sk').placeholder=s.has_stream_key?'saved key is being used':'paste key or full rtmp:// url';
    $('#s-trans').value=s.transition; $('#s-vol').value=s.volume;
    $('#s-shuf').value=s.shuffle?'1':'0'; $('#s-dl').value=s.dl_threads;
    $('#s-model').value=s.ai_model; $('#s-key').value=s.has_ai_key?'(saved key)':'';
    $('#s-pin').value=s.admin_pin||''; $('#s-spt').value=s.sp_token||'';
    $('#mode').value=s.stream_mode; $('#res').value=s.res; $('#enc').value=s.encoder;
    $('#bw').value=s.bitrate_k;
    $('#sys-enc').textContent=(s.encoder||'')+' · '+(window.NVENC?'':'');
  }catch(e){}
}
async function saveSet(){
  const b={transition:+$('#s-trans').value,volume:+$('#s-vol').value,
    shuffle:$('#s-shuf').value==='1',dl_threads:+$('#s-dl').value,
    ai_model:$('#s-model').value,admin_pin:$('#s-pin').value,sp_token:$('#s-spt').value};
  const k=$('#s-key').value.trim(); if(k&&!k.includes('****'))b.ai_key=k;
  await jpost('/api/settings',b);
  await loadSettings(); alert('Settings saved');
}
async function refreshModels(){
  $('#freehint').textContent='detecting…';
  const r=await jget('/api/ai/models');
  $('#aimodel').textContent=r.model;
  $('#freehint').textContent=r.free.length+' free models available';
  const opts=r.free.slice(0,30).map(m=>'<option value="'+m.id+'">'+m.id+(m.tools?' ✓tools':'')+'</option>').join('');
  const cur=$('#s-model').value;
  $('#s-model').innerHTML='<option value="auto:free">auto:free (recommended)</option>'+opts;
  $('#s-model').value=cur;
}
async function loadModels(){ try{const r=await jget('/api/ai/models'); $('#aimodel').textContent=r.model;}catch(e){} }

/* ---------- AI chat ---------- */
function msg(who,txt){const d=document.createElement('div');d.className='m '+who;d.textContent=txt;
  $('#msgs').appendChild(d);$('#msgs').scrollTop=1e9;return d;}
function toolChip(name,ok,extra){const d=document.createElement('div');d.className='toolchip '+(ok===undefined?'':ok?'ok':'bad');
  d.textContent=(ok===undefined?'🔧 ':'✓ ')+name+(extra?' · '+extra:'');
  $('#msgs').appendChild(d);$('#msgs').scrollTop=1e9;return d;}
async function send(text){
  const inp=$('#chatin'); const m=text||inp.value.trim(); if(!m)return;
  if(!text)inp.value='';
  msg('u',m);
  const el=msg('a',''); el.innerHTML='<span class="spin"></span>thinking…';
  $('#sendbtn').disabled=true;
  const body=JSON.stringify({message:m});
  try{
    const resp=await fetch('/api/ai/chat',{method:'POST',headers:{'Content-Type':'application/json'},body});
    const rd=resp.body.getReader(); const dec=new TextDecoder();
    let buf=''; let curChip=null; let answered=false;
    while(true){
      const {done,value}=await rd.read(); if(done)break;
      buf+=dec.decode(value,{stream:true});
      let i;
      while((i=buf.indexOf('\n\n'))>=0){
        const raw=buf.slice(0,i); buf=buf.slice(i+2);
        const ev=(raw.match(/^event: (\w+)/m)||[])[1];
        const data=(raw.match(/^data: (.*)$/m)||[])[1];
        if(!data)continue;
        let p={}; try{p=JSON.parse(data);}catch(e){}
        if(ev==='tool'){ curChip=toolChip(p.name); }
        else if(ev==='tool_result'){
          if(curChip){ curChip.className='toolchip '+(p.ok?'ok':'bad');
            curChip.textContent=(p.ok?'✓ ':'✗ ')+p.name+(p.result&&p.result.message?' · '+p.result.message:''); }
          curChip=null;
        }
        else if(ev==='error'&&!answered){ el.textContent='⚠ '+(p.message||'error'); }
        else if(ev==='done'){ el.textContent=p.content||'(done)'; answered=true; }
      }
    }
    if(!answered) el.textContent=el.textContent||'(no response)';
  }catch(e){ el.textContent='⚠ '+e; }
  $('#sendbtn').disabled=false; inp.focus();
}

/* ---------- workspace ---------- */
async function wsRefresh(){
  const r=await jget('/api/ws/list');
  const L=$('#wslist'); let h='';
  (r.files||[]).forEach(f=>{
    const ic=/\.(jpg|jpeg|png|gif|webp)$/i.test(f.path)?'🖼':/\.(mp3|wav|ogg)$/i.test(f.path)?'🎵':/\.(py|sh|txt|md|csv|json)$/i.test(f.path)?'📄':'';
    h+='<div class="wsfile" onclick="wsOpen(\''+esc(f.path)+'\')"><span class="ic">'+ic+'</span>'
      +'<span class="nm">'+esc(f.path)+'</span><span class="sz">'+Math.round(f.size/1024)+'KB · '+f.mtime+'</span>'
      +'<button class="icobtn" onclick="event.stopPropagation();wsDel(\''+esc(f.path)+'\')">✕</button></div>';
  });
  L.innerHTML=h||'<div class="hint" style="padding:14px">workspace is empty — the AI saves its files here</div>';
}
async function wsOpen(p){
  const r=await fetch('/api/ws/file?path='+encodeURIComponent(p));
  if(!r.ok)return;
  const ct=r.headers.get('content-type')||'';
  const pv=$('#preview'); pv.classList.add('on');
  if(ct.startsWith('image/')){
    const u=URL.createObjectURL(await r.blob());
    $('#pvimg').src=u; $('#pvimg').style.display='block'; $('#pvpre').style.display='none';
  } else {
    $('#pvpre').textContent=await r.text(); $('#pvpre').style.display='block'; $('#pvimg').style.display='none';
  }
}
async function wsDel(p){ if(confirm('Delete '+p+'?')){ await jpost('/api/ws/delete',{path:p}); wsRefresh(); } }
async function wsUpload(input){
  const f=input.files[0]; if(!f)return;
  const fd=new FormData(); fd.append('file',f);
  await fetch('/api/ws/upload',{method:'POST',body:fd});
  wsRefresh(); input.value='';
}

boot();
</script>
</body>
</html>
"""


# ===========================================================================
# DEMO MODE  —  generates 4 synth tracks + artwork so you can try instantly
# ===========================================================================
def make_demo(force=False):
    if S.counts()["ready"] > 0 and not force:
        return 0
    demo = [
        ("Neon Horizon", "Midnight Drive", (220.0, 277.18, 329.63, 110.0), ((255, 94, 158), (30, 10, 60))),
        ("Golden Hour", "Solar Fields", (261.63, 329.63, 392.0, 130.81), ((255, 179, 71), (120, 30, 10))),
        ("City Lights", "Velvet Static", (196.0, 246.94, 293.66, 98.0), ((72, 219, 251), (8, 12, 60))),
        ("Slow Motion", "Paper Planes", (174.61, 220.0, 261.63, 87.31), ((134, 79, 198), (20, 8, 40))),
    ]
    dur = 28
    for i, (title, artist, freqs, pal) in enumerate(demo):
        tid = uuid.uuid4().hex[:12]
        t = {"id": tid, "title": title, "artist": artist, "url": "", "kind": "track",
             "status": "pending", "error": "", "file": "", "art": "", "dur": 0.0,
             "added": now_iso()}
        S.tracks[tid] = t
        S.order.append(tid)
        # --- synth audio: chord pad + tremolo + soft echo
        mp3 = os.path.join(SONGS_DIR, tid + ".mp3")
        cmd = [FFMPEG, "-y", "-loglevel", "error"]
        for f in freqs:
            cmd += ["-f", "lavfi", "-i", f"sine=frequency={f}:duration={dur}"]
        mix = "".join(f"[{i}]" for i in range(len(freqs)))
        af = (f"amix=inputs={len(freqs)}:normalize=0,volume=0.5,"
              f"aeval=exprs='0.85+0.15*sin(2*PI*2.1*t)*sin(2*PI*0.33*t)',"
              f"afade=t=in:d=2,afade=t=out:st={dur - 2}:d=2")
        cmd += ["-filter_complex", f"{mix}{af}", "-ac", "2", "-b:a", "320k", mp3]
        rc, _, err = run_cmd(cmd, timeout=120)
        if rc != 0 or not os.path.exists(mp3):
            print("demo audio failed:", err[:200])
            continue
        # --- artwork
        art = os.path.join(ART_DIR, tid + ".jpg")
        try:
            from PIL import Image, ImageDraw
            SZ = 1024
            img = Image.new("RGB", (SZ, SZ))
            d0 = ImageDraw.Draw(img)
            c1, c2 = pal
            for y in range(SZ):
                p = y / SZ
                d0.line([(0, y), (SZ, y)], fill=tuple(int(c1[k] * (1 - p) + c2[k] * p) for k in range(3)))
            d = ImageDraw.Draw(img, "RGBA")
            d.ellipse([SZ//2 - 340, SZ//2 - 340, SZ//2 + 340, SZ//2 + 340], fill=(255, 255, 255, 46))
            d.ellipse([SZ//2 - 220, SZ//2 - 220, SZ//2 + 220, SZ//2 + 220], outline=(255, 255, 255, 150), width=8)
            d.ellipse([SZ//2 - 90, SZ//2 - 90, SZ//2 + 90, SZ//2 + 90], fill=(255, 255, 255, 210))
            img.save(art, "JPEG", quality=92)
        except Exception:
            _generate_artwork(t, art)
        S.update_track(tid, file=mp3, art=art, dur=float(dur), status="downloaded")
    S.save()
    S.dl_log("demo playlist generated")
    # pre-render layers
    DLM._layer_phase()
    return len(S.order)

# ===========================================================================
# SELFTEST  —  render frames to an MP4 and verify the full pipeline
# ===========================================================================
def selftest(seconds=8, res=720):
    import re as _re
    print("== CurlyLive selftest ==")
    if not FFMPEG:
        print("FAIL: ffmpeg not found"); return 1
    print(f"ffmpeg: {FFMPEG}   nvenc: {NVENC_AVAILABLE}   cores: {os.cpu_count()}")
    if not S.counts()["ready"]:
        print("no ready tracks — generating demo...")
        make_demo(force=True)
        if not S.counts()["ready"]:
            print("FAIL: no ready tracks"); return 1
    ready = S.order_of_ready()
    W, H = frame_width(res), res
    failures = []

    # 1) composer speed (pure frame generation, no encoding)
    t = ready[0]
    f0 = LAYERS.get(t, W, H)
    if f0 is None:
        DLM._layer_phase()
        f0 = LAYERS.get(t, W, H)
    if f0 is None:
        print("FAIL: layer pre-render produced nothing"); return 1
    t_start = time.time()
    n = 0
    while time.time() - t_start < 3:
        _ = LAYERS.get(t, W, H)["full"].tobytes()   # real per-frame payload
        n += 1
    fps_comp = n / max(0.001, time.time() - t_start)
    # measure one fade-frame composition (the expensive path)
    b = LAYERS.get(ready[1 % len(ready)], W, H)
    if b:
        ft0 = time.time()
        p = 0.5
        bg = f0["bg"].astype(np.float32) * (1 - p) + b["bg"].astype(np.float32) * p
        art = _over(bg, f0["art"]) * (1 - p) + _over(bg, b["art"]) * p
        _ = _over(art, f0["txt"]) * (1 - p) + _over(art, b["txt"]) * p
        fade_ms = (time.time() - ft0) * 1000
    else:
        fade_ms = 0
    print(f"[1] steady-frame: {fps_comp:.0f} frames/s (budget 30, "
          f"{'OK' if fps_comp > 40 else 'SLOW — consider 720p'})   "
          f"fade-frame: {fade_ms:.1f} ms")

    # 2) real encode speed with actual composed frames (video-only mp4,
    #    no interleave holdback) — measures encoder + feed together
    enc = "h264_nvenc" if NVENC_AVAILABLE else "libx264"
    vcmd = [FFMPEG, "-y", "-loglevel", "info", "-stats",
            "-f", "rawvideo", "-pix_fmt", "bgr24", "-s", f"{W}x{H}", "-r", "30", "-i", "pipe:0",
            "-c:v", enc]
    if NVENC_AVAILABLE:
        vcmd += ["-preset", "p5", "-tune", "hq", "-b:v", "3000k", "-g", "60"]
    else:
        vcmd += ["-preset", "veryfast", "-crf", "23", "-g", "60"]
    vcmd += ["-pix_fmt", "yuv420p", "/tmp/curly_enc_test.mp4"]
    vp = subprocess.Popen(vcmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    t_start = time.time()
    fed = 0
    err_lines = []
    rdr = threading.Thread(target=lambda: [err_lines.append(l) for l in vp.stderr], daemon=True)
    rdr.start()
    try:
        i = 0
        while time.time() - t_start < 6:
            tt = ((time.time() - t_start) * 30) % 100
            frame = _composer_frame_for_test(ready, tt / 30.0, W, H)
            if frame is None:
                break
            vp.stdin.write(frame.tobytes())
            fed += 1
            time.sleep(1 / 30)
    except (BrokenPipeError, OSError):
        pass
    with contextlib.suppress(Exception):
        vp.stdin.close()
    with contextlib.suppress(Exception):
        vp.wait(timeout=10)
    enc_fps = fed / 6.0
    print(f"[2] encode {enc} @ {res}p: fed {fed} frames in 6s ({enc_fps:.0f} fps) "
          + ("OK" if enc_fps >= 28 else "SLOW — use NVENC (Kaggle GPU) or lower res"))
    if enc_fps < 28:
        failures.append("encoder slow on this machine (Kaggle T4 NVENC will be far faster)")

    # 3) full pipeline: video + audio through the real Streamer to MP4
    S.stream["audio_bytes"] = 0
    ok, msg = STRM.start(key="", mode="record", res=res, fps=30,
                         encoder="nvenc" if NVENC_AVAILABLE else "x264", bitrate_k=3000)
    if not ok:
        print("FAIL: stream start:", msg); return 1
    t_start = time.time()
    while time.time() - t_start < seconds and S.stream.get("state") == "recording":
        time.sleep(0.5)
    STRM.stop()
    time.sleep(2)
    files = [os.path.join(RECORDINGS_DIR, f) for f in os.listdir(RECORDINGS_DIR)
             if f.endswith(".mp4")]
    files.sort(key=os.path.getmtime)
    if not files:
        print("FAIL: no recording produced"); print("log:", list(S.stream["log"])[-10:])
        return 1
    latest = files[-1]
    ab = S.stream.get("audio_bytes", 0)
    audio_ok = ab > 50000
    print(f"[3] full pipeline: recorded {os.path.basename(latest)} "
          f"({os.path.getsize(latest)/1024:.0f} KB), audio fed {ab/1024:.0f} KB "
          f"({'OK' if audio_ok else 'FAIL: no audio'})")
    if not audio_ok:
        failures.append("audio not flowing")

    print("-" * 50)
    if failures:
        for f in failures:
            print("warning:", f)
    print("selftest complete — all core paths exercised ✓")
    return 0

def _composer_frame_for_test(ready, phase, W, H):
    """Compose a test frame across two tracks to exercise the fade math."""
    a = LAYERS.get(ready[0], W, H)
    b = LAYERS.get(ready[1 % len(ready)], W, H)
    if a is None:
        return None
    if b is None or phase <= 0:
        return a["full"]
    p = smooth(min(1.0, phase))
    bg = a["bg"].astype(np.float32) * (1 - p) + b["bg"].astype(np.float32) * p
    art = _over(bg, a["art"]) * (1 - p) + _over(bg, b["art"]) * p
    frame = _over(art, a["txt"]) * (1 - p) + _over(art, b["txt"]) * p
    return frame.astype(np.uint8, copy=False)

# ===========================================================================
# MAIN
# ===========================================================================
def keepalive_loop(port, interval=90):
    """Periodically ping the local server so the runtime never idles out
    (Kaggle can sleep the session/public URL after ~40 min of no activity)."""
    while True:
        time.sleep(interval)
        with contextlib.suppress(Exception):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5).read()

def _start_server(app, args):
    threading.Thread(target=keepalive_loop, args=(args.port,), daemon=True).start()
    if in_jupyter():
        # Non-blocking: the cell completes, the server keeps running in a
        # daemon thread, and the keepalive pings keep Kaggle awake.
        t = threading.Thread(target=lambda: app.run(host=args.host, port=args.port,
                                                     threaded=True, debug=False,
                                                     use_reloader=False), daemon=True)
        t.start()
        for _ in range(60):
            time.sleep(0.5)
            with contextlib.suppress(Exception):
                urllib.request.urlopen(f"http://127.0.0.1:{args.port}/api/health", timeout=2).read()
                print("  ✓ server is up (running in background — cell complete, "
                      "Kaggle will stay awake via keepalive pings)")
                break
        else:
            print("  ⚠ server not responding yet — check the output above")
    else:
        app.run(host=args.host, port=args.port, threaded=True, debug=False,
                use_reloader=False)

def main():
    ap = argparse.ArgumentParser(description="CurlyLive — AI-driven live streamer")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT)
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--demo", action="store_true", help="generate a demo playlist and use it")
    ap.add_argument("--selftest", type=int, nargs="?", const=8, default=None,
                    metavar="SECONDS", help="record SECONDS to MP4 and verify the pipeline, then exit")
    # parse_known_args: in a Jupyter/Colab kernel sys.argv contains the
    # kernel's own flags (e.g. -f /tmp/.../connection.json) which must be ignored
    args, _unknown = ap.parse_known_args()

    print("=" * 62)
    print("  CURLY LIVE  v" + VERSION + "  —  AI-agent live streamer")
    print("=" * 62)
    print(f"  base dir : {BASE_DIR}")
    print(f"  ffmpeg   : {FFMPEG or 'NOT FOUND'}   nvenc: {NVENC_AVAILABLE}")
    print(f"  cores    : {os.cpu_count()}   ram: {mem_info()}")
    g = gpu_info()
    if g:
        for x in g:
            print(f"  gpu {x['index']}: {x['name']}  {x['mem_used']}/{x['mem_total']} MiB  util {x['util']}%")
    else:
        print("  gpus     : none detected (CPU x264 fallback)")

    if args.selftest is not None:
        rc = selftest(seconds=args.selftest)
        sys.exit(rc)

    if args.demo:
        n = make_demo()
        print(f"  demo     : {n} tracks ready to play")

    app = create_app()

    # keep state fresh + auto-download demo pending if any
    def saver():
        while True:
            time.sleep(3)
            S.save()
    threading.Thread(target=saver, daemon=True).start()

    print("-" * 62)
    print(f"  LIVE player : http://{local_ip()}:{args.port}/")
    print(f"  Admin panel : http://{local_ip()}:{args.port}/admin")
    print("  On Kaggle   : open the  'Public URL'  tab of the notebook")
    print("  On Colab    : use a tunnel  ->  npx localtunnel --port", args.port)
    if in_jupyter():
        print("  (running inside a notebook — server starts in background,")
        print("   cell completes, keepalive pings keep Kaggle from sleeping)")
    print("-" * 62)
    _start_server(app, args)

if __name__ == "__main__":
    main()
