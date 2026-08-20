# 🎶 CURLY LIVE

**AI-agent driven live music-video streamer for YouTube — built for Kaggle & Google Colab.**

Stream a cinematic "top hits" video live to YouTube straight from a notebook:
artwork in the middle, song name + artist at the bottom, the artwork stretched with a
heavy (200%) blur as the moving background, and smooth **fade-in / fade-out on every
song switch** (staggered across background → artwork → text, with an audio dip-fade too).

It looks like a rendered music video — but it's **100% live**, composed in real time
with zero heavy rendering, so it never lags on Kaggle's 4 cores / 2× T4 / 30 GB RAM.

---

## ✨ What you get

| | |
|---|---|
| 📡 **Live to YouTube** | RTMP push via `ffmpeg` + **h264_nvenc on the T4 GPU** (auto-detects; falls back to x264 on CPU). Also **Record to MP4** mode. |
| 🎵 **SpotDL integration** | Downloads **full songs** (never previews), embeds metadata, pulls cover art, runs on **parallel workers**, with per-song progress — *you always see `x of y` downloaded*. |
| 🧠 **AI agent — OpenRouter free models** | The brain uses `auto:free`: it live-discovers the best available **free** OpenRouter model (tool-capable preferred) and falls back gracefully. Change model/key in Settings. |
| 🤖 **Opencode-style agentic power** | The agent can **run shell commands and Python**, read/write/delete **workspace files**, manage the **playlist & CSV** (add/remove/clear/reorder), **start/stop/skip the stream**, change bitrate/encoder/settings, and report stats — all from the chat box. |
| 📁 **AI workspace side-panel** | In the admin panel's AI page, a side panel lists every file the agent saves — open, download, delete, or upload files into it. |
| 📊 **Public admin dashboard** | The public URL's `/admin`: stream key, live stats (bitrate, fps, uptime, CPU/RAM/GPU), download pipeline progress, song queue with status, ffmpeg log, settings, optional **admin PIN**. |
| ▶️ **Live player** | The public URL's `/` is the live video itself: real-time canvas composition with a Web-Audio **EQ visualizer**, artwork pulse, and the same fade choreography. |
| ⚡ **Max capacity / parallel logic** | All CPU cores work in parallel during download (N SpotDL workers) and layer pre-rendering (ProcessPool). The GPU encodes. Steady-state streaming cost ≈ one 6 MB memcpy per frame — silky 1080p30 on Kaggle. |

## 🚀 Quick start (Kaggle)

1. Create a Kaggle Notebook (GPU: T4 ×2 optional but recommended for NVENC).
2. Upload **`CurlyLive.ipynb`** (or copy its cells into a blank notebook).
3. Run all cells. Cell 3 prints when the server is up.
4. Open the notebook's **`Public URL`** tab → the **live player**.
5. Append **`/admin`** → the **control panel**.
6. Admin → **Stream**: paste your YouTube **stream key** (YouTube Studio → *Create* → *Go live* → *Stream key*) → **GO LIVE**.
7. Admin → **Songs**: upload a CSV (or ask the AI agent to add songs). Watch the
   pipeline: *audio x/y → artwork x/y → layers x/y* → **READY**.

### Colab
Same notebook. Colab has no built-in public URL, so after starting the server run the
**tunnel cell** (uses `npx localtunnel --port 8080`) and use the printed `loca.lt` URL
(+ `/admin`).

## 📄 Songs CSV

Upload in Admin → Songs, paste, or let the AI build it:

```csv
title,artist,url
Blinding Lights,The Weeknd,https://open.spotify.com/track/4qft1PC6RTbMbHhguWOc6g
Don't Stop Me Now,Queen
Bohemian Rhapsody,Queen,https://open.spotify.com/album/1d1oWQZnDgYs5Pjp60giuM
https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M
```

- `url` optional → SpotDL **searches** for `title artist`.
- **Track / album / playlist / artist URLs** are expanded into individual songs with
  per-song progress.
- Without a premium Spotify token songs come at 160 kbps; paste a token in
  *Settings* (optional) for 320 kbps.

## 🧠 Talking to the AI

Admin → **AI Agent**. Try:

- “Start the stream at 6000 kbps”
- “Add these 5 songs: …” (it writes a CSV to the workspace and queues downloads)
- “Skip to the next song” / “Shuffle on” / “Volume 0.8”
- “Check my CPU and GPU usage” / “Show me the download status”
- “Write a python script in my workspace that lists my longest songs” (then run it)

It answers like a colleague: it **acts with tools first, reports after**. Every file it
writes appears in the **workspace side-panel** on the right.

## 🔧 Settings

| Setting | Default | Notes |
|---|---|---|
| Stream key | — | stored only in `state.json` on the notebook |
| Encoder | auto | `auto` = NVENC if the GPU is available, else x264 |
| Resolution / bitrate | 1080p / 4500 k | 720p/480p available; YouTube 1080p30 likes 4500–6000 k |
| Fade transition | 2.4 s | 0–6 s, applies to bg/art/text stagger + audio dip |
| Download workers | 2 | 1–4 parallel SpotDL downloads |
| AI model | `auto:free` | or any OpenRouter model id, e.g. `deepseek/deepseek-chat:free` |
| Admin PIN | blank | locks `/admin` (player stays open) |

## ⚙️ How the video is built (logic, not rendering)

1. **Download** — parallel SpotDL workers pull full tracks (audio + metadata).
2. **Artwork** — embedded cover (APIC) is extracted per track; if missing, a branded
   artwork is generated so the stream never lacks art.
3. **Pre-render (all cores in parallel)** — each track becomes numpy layers at 1080p:
   blurred/stretched background, rounded artwork + drop shadow, title/artist text, and a
   full steady-state frame. 4 tracks render at once on a ProcessPool.
4. **Live compose** — one video thread blends the pre-baked layers (steady state is a
   single array copy; switches crossfade bg → art → text with smoothstep easing) and
   paces raw BGR frames to the wall clock at 30 fps into `ffmpeg`'s stdin.
5. **Audio** — each track is decoded in real time and paced through a FIFO with
   volume + 0.4 s fade-in/out, so switches dip instead of clicking.
6. **Encode + push** — `h264_nvenc` (T4, `-preset p5 -tune hq`) or `libx264 ultrafast`,
   AAC 192 k, out to `rtmp://a.rtmp.youtube.com/live2/<key>` or an MP4.

Steady-state cost is ~1 memcpy per frame; the GPU does the encoding. That's why it stays
smooth on the notebook hardware while running at max capacity.

## 📁 Repo layout

```
curly_live.py      the whole app (single file)
CurlyLive.ipynb    the Kaggle/Colab notebook (embeds curly_live.py)
build_notebook.py  regenerates CurlyLive.ipynb from curly_live.py
parts/             source fragments the single file is assembled from
requirements.txt   python deps
```

Runtime data (not in git): `state.json`, `media/` (songs/art/layers), `workspace/`
(AI files), `recordings/`, `logs/`.

## 🛠 Local dev / selftest

```bash
pip install -r requirements.txt
python3 curly_live.py --demo --selftest 8   # synthesize 4 songs, record 8s, verify
python3 curly_live.py --demo --port 8080    # run it for real
```

## 🔒 Notes

- The bundled OpenRouter key is a **free** key provided for this project; replace it in
  Settings (or via `OPENROUTER_API_KEY`) if the repo is public.
- The stream key is stored in `state.json` on the notebook only. Set an admin PIN if the
  public URL might be shared.
- The agent's shell/Python tools are powerful by design — it runs in *your* notebook
  runtime. The blocklist stops the obviously catastrophic commands, but treat it like a
  root shell with good intentions.
