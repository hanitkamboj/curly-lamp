#!/usr/bin/env python3
"""Build CurlyLive.ipynb — a single self-contained Kaggle/Colab notebook
with the entire app embedded (base64) so it runs with zero setup beyond
`pip install` (which cell 1 does for you).

Usage:  python3 build_notebook.py
"""
import base64
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
APP = open(os.path.join(HERE, "curly_live.py"), "rb").read()
B64 = base64.b64encode(APP).decode()

SETUP_CELL = r'''# ============================================================
# 1) SETUP — installs everything (runs in ~1 minute)
# ============================================================
import subprocess, sys

pkgs = ["flask", "pillow", "numpy", "mutagen", "requests", "spotdl"]
for p in pkgs:
    try:
        __import__(p)
        print(f"  ✓ {p} already installed")
    except ImportError:
        print(f"  … installing {p}")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", p])

# ffmpeg (Kaggle & Colab ship it; this is a safety-net fallback)
import shutil
if not shutil.which("ffmpeg"):
    try:
        import imageio_ffmpeg  # noqa
        print("  ✓ ffmpeg via imageio-ffmpeg")
    except ImportError:
        subprocess.check_call([sys.executable, "-m", "pip", "install", "-q", "imageio-ffmpeg"])
        import imageio_ffmpeg
        ex = imageio_ffmpeg.get_ffmpeg_exe()
        os.makedirs(os.path.expanduser("~/.local/bin"), exist_ok=True)
        link = os.path.expanduser("~/.local/bin/ffmpeg")
        if not os.path.exists(link):
            os.symlink(ex, link)
        print("  ✓ ffmpeg installed (fallback):", ex)
print("setup complete ✓")
'''

CODE_CELL = f'''# ============================================================
# 2) WRITE THE APP (self-contained, {len(APP)//1024} KB)
# ============================================================
import base64, os
_B64 = """{B64}"""
with open("curly_live.py", "wb") as f:
    f.write(base64.b64decode(_B64))
print("curly_live.py written:", os.path.getsize("curly_live.py") // 1024, "KB")
'''

RUN_CELL = r'''# ============================================================
# 3) START CURLY LIVE  (keep this cell running)
# ============================================================
import subprocess, sys, time, json, os
import urllib.request

PORT = 8080
DEMO = True   # True = auto-generate 4 demo songs so you can try it instantly
              # False = start empty; add your own songs in the admin panel

subprocess.run(f"pkill -f curly_live.py || true", shell=True)
time.sleep(1)

cmd = [sys.executable, "curly_live.py", "--port", str(PORT)]
if DEMO:
    cmd.append("--demo")
out = open("curly_live.out", "ab")
proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, cwd=os.path.abspath("."))

print("starting CurlyLive (pid", proc.pid, ") ...")
ok = False
for _ in range(120):
    time.sleep(1)
    try:
        h = json.load(urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/health", timeout=3))
        if h.get("ok"):
            ok = True
            break
    except Exception:
        pass

if not ok:
    print("!! server did not come up — last lines of curly_live.out:")
    for line in open("curly_live.out").readlines()[-25:]:
        print("   ", line.rstrip())
else:
    print("\n" + "=" * 62)
    print("  🎉 CURLY LIVE is RUNNING")
    print("=" * 62)
    print("  • KAGGLE : open the  'Public URL'  tab of this notebook")
    print("              (that page is the LIVE video; /admin = control panel)")
    print("  • COLAB  : run cell 5 below to get a public tunnel URL")
    print("  • then:   paste your YouTube stream key in /admin → Stream")
    print("  • and:    upload your songs CSV in /admin → Songs")
'''

KEEPALIVE_CELL = r'''# ============================================================
# 4) KAGGLE ANTI-SLEEP — keeps the session / public URL awake
#    (Kaggle can idle-sleep a notebook after ~40 min; this
#     background process pings the server every 60s forever)
# ============================================================
import subprocess, time

subprocess.run("pkill -f curly_keepalive || true", shell=True)
with open("keepalive.sh", "w") as f:
    f.write("#!/bin/bash\nwhile true; do curl -s -m 5 http://127.0.0.1:8080/api/health >/dev/null 2>&1; sleep 60; done\n")
subprocess.Popen("nohup bash keepalive.sh > keepalive.log 2>&1 &", shell=True)
time.sleep(1)
print("✓ anti-sleep keepalive running (pings every 60s — cell completed,")
print("  the background process keeps Kaggle awake). The server also")
print("  self-pings every 90s internally.")
'''

TUNNEL_CELL = r'''# ============================================================
# 5) COLAB ONLY — public URL via localtunnel
#    (Kaggle users: skip this — use the 'Public URL' tab instead)
# ============================================================
import subprocess, time, re

p = subprocess.Popen("npx --yes localtunnel --port 8080", shell=True,
                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
try:
    for _ in range(30):
        line = p.stdout.readline()
        print(line, end="")
        m = re.search(r"https://[a-z0-9-]+\.loca\.lt", line)
        if m:
            url = m.group(0)
            print("\n  LIVE player :", url)
            print("🌐  Admin panel :", url + "/admin")
            print("⚠ keep this cell running — if it dies, re-run it.")
            break
        time.sleep(1)
except KeyboardInterrupt:
    p.kill()
print("to stop the tunnel:  !pkill -f localtunnel")
'''

STOP_CELL = r'''# ============================================================
# 6) STOP everything
# ============================================================
subprocess.run("pkill -f curly_live.py || true", shell=True)
subprocess.run("pkill -f keepalive.sh || true", shell=True)
subprocess.run("pkill -f localtunnel || true", shell=True)
print("stopped (server + anti-sleep keepalive).")
'''

MD1 = """# 🎶 CURLY LIVE — AI-agent live music video streamer for YouTube

**Live-streams a cinematic music video (top-hits style) to YouTube from a Kaggle or
Colab notebook.** Artwork in the middle, song + artist at the bottom, the artwork
stretched with heavy blur as the moving background, fade-in/out on every switch.

| Feature | |
|---|---|
| 📡 **Live to YouTube** | RTMP push with `ffmpeg` + **NVENC on the T4 GPU** (auto CPU fallback) — or record to MP4 |
| 🎵 **SpotDL downloads** | Full songs (not previews), metadata + cover art, parallel workers, per-song progress **x of y** |
| 🤖 **AI agent (OpenRouter free models)** | Chat with it in the admin panel; it runs shell/Python, edits files, manages the playlist & CSV, starts/stops the stream — opencode-style agentic power |
| 📁 **AI workspace side-panel** | Everything the agent writes is visible in the admin panel (view / download / delete / upload) |
| 📊 **Admin dashboard** | Public URL: stream key, stats (bitrate/fps/CPU/RAM/GPU), song queue, download log, settings, optional PIN |
| ⚡ **Max capacity** | All 4 CPU cores in parallel for downloads + layer pre-rendering, GPU for encoding, ~0% CPU while streaming (frames are pre-composited) |
| ▶️ **Live player** | The public URL itself is the live video (HTML canvas player, real-time EQ visualizer) |

## Quick start
1. Run **all cells top to bottom**.
2. **Kaggle:** open the notebook's **Public URL** tab → that's the live player. Append `/admin` for the control panel.
3. **Colab:** run the *tunnel* cell to get a `loca.lt` public URL.
4. In `/admin → Stream`: paste your YouTube **stream key** (YouTube Studio → Live → Stream key) and hit **GO LIVE**.
5. In `/admin → Songs`: upload a CSV `title,artist,url` (Spotify/YT track, album or playlist URLs work) — or just ask the AI agent to do it.
6. (Optional) In `/admin → Settings`: set an admin PIN, tune bitrate/encoder/fades, pin a specific free OpenRouter model.

Your OpenRouter API key is pre-filled (the free one provided with this project); you can
replace it in Settings. `DEMO = True` in the run cell generates 4 demo songs so you can
see the whole thing work before adding your own.
"""

MD2 = """## How the video is built (logic, not heavy rendering)
Every track is **pre-rendered into numpy layers on all 4 cores** right after download:
blurred 1080p background, rounded artwork with drop shadow, and title/artist text.
During the live stream the compositor just blends 3 pre-baked layers (a few ms per
frame) and feeds raw frames + real-time PCM audio to one `ffmpeg` process that encodes
with `h264_nvenc` (T4) and pushes RTMP. Steady-state CPU cost ≈ one memcpy per frame —
no lag, and the machine is at max capacity while you watch a silky live stream.

## CSV format
```
title,artist,url
Blinding Lights,The Weeknd,https://open.spotify.com/track/4qft1PC6RTbMbHhguWOc6g
Don't Stop Me Now,Queen
City of Stars,La La Soundtrack,https://open.spotify.com/album/xxxx
```
* `url` optional → the track is searched with SpotDL.
* Playlist / album / artist URLs are expanded into individual songs with per-song progress.
* No premium Spotify token → 160 kbps; add one in Settings (Spotify auth token) for 320 kbps.

## Files
* `curly_live.py` — the entire app (this notebook embeds it).
* `state.json` — playlist, settings & progress (auto-saved).
* `media/` — songs, artwork, pre-rendered layers. `workspace/` — AI agent files. `recordings/` — MP4s.
"""

nb = {
    "cells": [
        {"cell_type": "markdown", "metadata": {}, "source": MD1.splitlines(keepends=True)},
        {"cell_type": "code", "execution_count": None, "metadata": {}, "source": SETUP_CELL.splitlines(keepends=True)},
        {"cell_type": "code", "execution_count": None, "metadata": {}, "source": CODE_CELL.splitlines(keepends=True)},
        {"cell_type": "code", "execution_count": None, "metadata": {}, "source": RUN_CELL.splitlines(keepends=True)},
        {"cell_type": "code", "execution_count": None, "metadata": {}, "source": KEEPALIVE_CELL.splitlines(keepends=True)},
        {"cell_type": "code", "execution_count": None, "metadata": {}, "source": TUNNEL_CELL.splitlines(keepends=True)},
        {"cell_type": "code", "execution_count": None, "metadata": {}, "source": STOP_CELL.splitlines(keepends=True)},
        {"cell_type": "markdown", "metadata": {}, "source": MD2.splitlines(keepends=True)},
    ],
    "metadata": {
        "kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
        "language_info": {"name": "python", "version": "3.11"},
    },
    "nbformat": 4,
    "nbformat_minor": 4,
}

out = os.path.join(HERE, "CurlyLive.ipynb")
with open(out, "w") as f:
    json.dump(nb, f, indent=1)
print(f"built {out} ({os.path.getsize(out)//1024} KB, app embedded as {len(B64)//1024} KB base64)")
