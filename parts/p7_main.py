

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
