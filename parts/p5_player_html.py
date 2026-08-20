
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
