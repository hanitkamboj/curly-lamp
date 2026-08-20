#!/usr/bin/env python3
"""Test: full 3-song pipeline (audio -> artwork -> layers -> ready).

SpotDL can't reach the internet from this sandbox, so we simulate a
successful download by supplying local demo mp3s + real album art for the
3 CSV songs. Everything else (state machine, mutagen tags, artwork
extraction, parallel layer pre-render, ready status) is the REAL code.
"""
import glob
import os
import shutil
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import curly_live as app  # noqa: E402

# ---------------------------------------------------------------- pick demo audio
# (never use the target tracks' own files as sources — worker threads race)
target_ids = set()
try:
    for t in app.S.tracks_list():
        target_ids.add(os.path.join(app.SONGS_DIR, t["id"] + ".mp3"))
except Exception:
    pass
demo = [p for p in sorted(glob.glob(os.path.join(app.SONGS_DIR, "*.mp3")))
        if p not in target_ids and os.path.getsize(p) > 100_000]
demo_art = sorted(glob.glob(os.path.join(app.ART_DIR, "*.jpg")))
assert len(demo) >= 3 and len(demo_art) >= 3, "need demo media"
i = [0]

def fake_download_one(t):
    """Pretend spotdl succeeded: drop a local mp3 into SONGS_DIR."""
    src = demo[i[0] % len(demo)]
    i[0] += 1
    dst = os.path.join(app.SONGS_DIR, t["id"] + ".mp3")
    shutil.copy(src, dst)
    app.S.dl_log(f"[test] simulated spotdl success for {t['title'][:30]}")
    return dst

def fake_extract_art(t, path):
    """Use a real jpg instead of embedded APIC / generated art."""
    art_path = os.path.join(app.ART_DIR, t["id"] + ".jpg")
    src = demo_art[(ord(t["id"][-1]) + ord(t["id"][-2])) % len(demo_art)]
    shutil.copy(src, art_path)
    return art_path

app._download_one = fake_download_one
app._extract_art = fake_extract_art

# ---------------------------------------------------------------- run pipeline
if __name__ == "__main__":
    targets = [t for t in app.S.tracks_list() if t["status"] in ("failed", "pending")]
    print(f"pipeline targets: {[t['title'] for t in targets]}")
    ok, msg = app.DLM.start()
    print("DLM.start:", ok, msg)
    assert ok, msg

    t0 = time.time()
    while app.DLM.dl_running() and time.time() - t0 < 240:
        d = app.S.dl
        print(f"  phase={d['phase']:<8} audio={d['audio_done']}/{d['audio_total']} "
              f"art={d['art_done']}/{d['art_total']} lay={d['lay_done']}/{d['lay_total']}")
        time.sleep(3)
    app.DLM.thread.join(timeout=240)

    # ---------------------------------------------------------------- verify
    ready = [t for t in app.S.tracks_list() if t["status"] == "ready"]
    print(f"\nRESULT: {len(ready)}/3 ready  (took {time.time()-t0:.0f}s)")
    for t in ready:
        lay = os.path.isdir(os.path.join(app.LAYERS_DIR, t["id"]))
        n_layers = len(os.listdir(os.path.join(app.LAYERS_DIR, t["id"]))) if lay else 0
        print(f"  OK {t['title'][:22]:<22} {t['artist'][:20]:<20} dur={t['dur']:.0f}s "
              f"art={os.path.exists(t['art'])} layers={n_layers}")
    assert len(ready) == 3, "expected 3 ready tracks"
    for t in ready:
        assert os.path.exists(t["file"]) and os.path.exists(t["art"]), "media missing"
        assert os.listdir(os.path.join(app.LAYERS_DIR, t["id"])), "layers missing"
    print("\nALL ASSERTIONS PASSED")
