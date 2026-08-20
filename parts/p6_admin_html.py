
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
