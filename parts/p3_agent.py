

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
