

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
