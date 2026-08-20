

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
