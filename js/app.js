/* VidTipid frontend — arcade SPA. Developer: RTBRT Studios. */
(function(){
"use strict";
var $ = function(s, r){ return (r||document).querySelector(s); };
var $$ = function(s, r){ return Array.prototype.slice.call((r||document).querySelectorAll(s)); };
var Snd = window.VT.Sound;

var state = {
  page: "home", orientation: "landscape", credits: 0, serverOnline: false,
  engine: "demo", currentJob: null, currentVideo: null, pollTimer: null,
  localTimer: null, demoAnim: null, lastMilestone: -1
};
var ORIENT = {
  landscape: {w:832, h:480, label:"LANDSCAPE 16:9"},
  portrait:  {w:480, h:832, label:"PORTRAIT 9:16"},
  square:    {w:640, h:640, label:"SQUARE 1:1"}
};
var QUALITY_STEPS = {turbo:12, balanced:24, max:40};
var STAGE_MSGS = [
  "WARMING UP THE CRT…","INSERTING COIN… CREDIT ACCEPTED","SUMMONING PIXELS…",
  "FEEDING THE SPRITES…","ROLLING THE FILM STRIP…","PAINTING FRAMES ONE BY ONE…",
  "TEACHING THE ROBOT TO DREAM…","ALMOST THERE, PLAYER ONE…"
];

/* ---------------- toasts ---------------- */
function toast(msg, isErr){
  var box = $("#toasts"); if(!box) return;
  var el = document.createElement("div");
  el.className = "toast" + (isErr ? " err" : ""); el.textContent = msg;
  box.appendChild(el);
  setTimeout(function(){ el.remove(); }, 4200);
}
function fmtGB(b){ return (b/1e9).toFixed(2) + " GB"; }
function fmtMB(b){ return b >= 1e9 ? fmtGB(b) : (b/1e6).toFixed(1) + " MB"; }
function fmtETA(sec){
  if(!isFinite(sec) || sec < 0) return "--:--";
  sec = Math.round(sec);
  var m = Math.floor(sec/60), s = sec%60;
  return (m<10?"0":"")+m+":"+(s<10?"0":"")+s;
}
function expiryText(expiresAt){
  var left = expiresAt*1000 - Date.now();
  if(left <= 0) return "EXPIRED — pending auto-delete";
  var d = Math.floor(left/86400000), h = Math.floor(left%86400000/3600000), m = Math.floor(left%3600000/60000);
  return "Auto-deletes in " + d + "d " + h + "h " + m + "m — download your keeper!";
}

/* ---------------- credits + global click sounds ---------------- */
function addCredits(n){
  state.credits += n;
  $("#creditCount").textContent = ("0"+state.credits).slice(-2);
}
$("#creditBox").addEventListener("click", function(){ addCredits(1); Snd.coin(); });
document.addEventListener("click", function(e){
  if(e.target.closest && e.target.closest(".credits")) return; // handled above
  if(e.target.closest && e.target.closest("button, .chip, select, a.btn")) Snd.click();
});
var sndBtn = $("#soundToggle");
function paintSoundBtn(){ sndBtn.textContent = Snd.isEnabled() ? "SND:ON" : "SND:OFF"; }
sndBtn.addEventListener("click", function(){ Snd.setEnabled(!Snd.isEnabled()); paintSoundBtn(); if(!Snd.isEnabled()) toast("Sound OFF"); });
paintSoundBtn();

/* ---------------- router with wipe transition ---------------- */
var wipeEl = $("#wipe"), wipeFill = $("#wipeBarFill"), wipeText = $("#wipeText");
function goTo(page, silent){
  if(state.page === page){ window.scrollTo({top:0,behavior:"smooth"}); return; }
  var doSwap = function(){
    $$(".page").forEach(function(p){ p.classList.remove("is-active"); });
    var el = $("#page-" + page); if(el) el.classList.add("is-active");
    $$(".navbtn").forEach(function(b){ b.classList.toggle("is-active", b.dataset.nav === page); });
    state.page = page;
    if(page === "gallery") loadGallery();
    if(page === "models") loadModels();
    if(page === "server") loadServer();
    if(page === "home") replayLogo();
    window.scrollTo({top:0});
  };
  if(silent){ doSwap(); return; }
  Snd.nav();
  wipeText.textContent = "LEVEL " + page.toUpperCase() + "...";
  wipeEl.classList.add("is-on"); wipeFill.style.width = "30%";
  setTimeout(function(){ wipeFill.style.width = "100%"; }, 120);
  setTimeout(function(){ doSwap(); }, 240);
  setTimeout(function(){ wipeEl.classList.remove("is-on"); wipeFill.style.width = "0"; }, 480);
}
document.addEventListener("click", function(e){
  var b = e.target.closest ? e.target.closest("[data-nav]") : null;
  if(b) goTo(b.dataset.nav);
});

/* ---------------- hero logo replay ---------------- */
function replayLogo(){
  var svg = $("#heroLogo"); if(!svg) return;
  var clone = svg.cloneNode(true); clone.id = "heroLogo";
  svg.parentNode.replaceChild(clone, svg);
}
/* marquee: duplicate track content for seamless loop */
(function(){
  var t = $("#marqueeTrack"); if(t) t.innerHTML += t.innerHTML;
})();

/* ---------------- orientation toggle ---------------- */
$$("#orientationToggle .segbtn").forEach(function(btn){
  btn.addEventListener("click", function(){
    $$("#orientationToggle .segbtn").forEach(function(b){ b.classList.remove("is-on"); b.setAttribute("aria-checked","false"); });
    btn.classList.add("is-on"); btn.setAttribute("aria-checked","true");
    state.orientation = btn.dataset.orient; Snd.toggle(true);
    paintScreenOrientation();
  });
});
function paintScreenOrientation(){
  var box = $("#screenBox"), o = state.orientation;
  box.classList.toggle("is-portrait", o === "portrait");
  box.classList.toggle("is-square", o === "square");
  var c = $("#demoCanvas"); c.width = ORIENT[o].w; c.height = ORIENT[o].h;
  $("#stageLabel").textContent = "READY — " + ORIENT[o].label;
}

/* ---------------- style chips + dice ---------------- */
$("#styleChips").addEventListener("click", function(e){
  var chip = e.target.closest ? e.target.closest(".chip") : null; if(!chip) return;
  var ta = $("#promptInput");
  var suffix = chip.textContent.trim();
  if(ta.value.toLowerCase().indexOf(suffix.toLowerCase()) === -1){
    ta.value = (ta.value.replace(/[,\s]+$/,"") + ", " + suffix).slice(0,600);
  }
  Snd.coin();
});
$("#diceBtn").addEventListener("click", function(){
  $("#seedInput").value = Math.floor(Math.random()*999999999);
  Snd.powerup(); toast("SEED RE-ROLLED: " + $("#seedInput").value);
});

/* ---------------- progress rig ---------------- */
var SEG_N = 28, segEls = [];
(function buildSegs(){
  var wrap = $("#rigSegments");
  for(var i=0;i<SEG_N;i++){ var s=document.createElement("i"); wrap.appendChild(s); segEls.push(s); }
})();
var rigMsgIdx = 0, rigMsgTimer = null, rigStartAt = 0;
function rigShow(show){
  $("#progressRig").hidden = !show;
  if(show){
    rigStartAt = Date.now(); rigMsgIdx = 0; state.lastMilestone = -1;
    $("#rigStatus").textContent = STAGE_MSGS[0];
    rigMsgTimer = setInterval(function(){
      rigMsgIdx = (rigMsgIdx+1) % STAGE_MSGS.length;
      $("#rigStatus").textContent = STAGE_MSGS[rigMsgIdx]; Snd.tick();
    }, 2600);
  } else if(rigMsgTimer){ clearInterval(rigMsgTimer); rigMsgTimer = null; }
}
function rigSet(progress, stage, etaSec){
  progress = Math.max(0, Math.min(100, progress));
  $("#rigPct").textContent = Math.round(progress) + "%";
  $("#rigBarFill").style.width = progress + "%";
  var lit = Math.round(progress/100*SEG_N);
  segEls.forEach(function(s,i){
    s.classList.toggle("on", i < lit);
    s.classList.toggle("hot", i < lit && i >= SEG_N-6);
  });
  $("#rigSprite").style.left = "calc(" + progress + "% - " + (progress*0.52) + "px)";
  $$("#rigStages span").forEach(function(sp){
    var order = ["queued","loading","diffusing","decoding","exporting","done"];
    var si = order.indexOf(sp.dataset.stage), ci = order.indexOf(stage || "queued");
    sp.classList.toggle("is-done", si < ci || (stage === "done"));
    sp.classList.toggle("is-now", si === ci && stage !== "done");
  });
  if(etaSec != null) $("#rigEta").textContent = "ETA " + fmtETA(etaSec);
  else if(progress > 2 && rigStartAt){
    var elapsed = (Date.now()-rigStartAt)/1000;
    $("#rigEta").textContent = "ETA " + fmtETA(elapsed/progress*100 - elapsed);
  }
  var mile = Math.floor(progress/25);
  if(mile > state.lastMilestone && progress < 100){ state.lastMilestone = mile; Snd.coin(); }
}

/* ---------------- demo canvas preview (honest placeholder) ---------------- */
function startDemoCanvas(prompt){
  stopDemoCanvas();
  var cv = $("#demoCanvas"), video = $("#resultVideo");
  video.hidden = true; $("#screenEmpty").hidden = true; cv.hidden = false;
  var ctx = cv.getContext("2d"), t0 = Date.now();
  var words = (prompt || "VIDTIPID DEMO").toUpperCase().split(/\s+/).slice(0,8);
  function frame(){
    var W = cv.width, H = cv.height, t = (Date.now()-t0)/1000;
    var g = ctx.createLinearGradient(0,0,W,H);
    g.addColorStop(0,"#ff2e88"); g.addColorStop(.5,"#2a0066"); g.addColorStop(1,"#00e5ff");
    ctx.fillStyle = g; ctx.fillRect(0,0,W,H);
    ctx.fillStyle = "rgba(255,230,0,.16)";
    for(var i=0;i<8;i++){ ctx.fillRect(((t*60+i*140)%(W+120))-60, (i%3)*H/3+20, 70, 14); }
    ctx.fillStyle = "#ffe600";
    var bx = (t*90)%(W+160)-80, by = H*0.62 + Math.sin(t*3)*14;
    ctx.fillRect(bx, by, 64, 34); ctx.fillStyle = "#39ff14"; ctx.fillRect(bx+14, by-14, 26, 14);
    ctx.fillStyle = "#00e5ff"; ctx.fillRect(bx+8, by+34, 14, 12); ctx.fillRect(bx+42, by+34, 14, 12);
    ctx.fillStyle = "rgba(0,0,0,.55)"; ctx.fillRect(0,H-86,W,86);
    ctx.fillStyle = "#fff"; ctx.font = "bold " + Math.max(20, W/26) + "px monospace"; ctx.textAlign = "center";
    ctx.fillText("DEMO PREVIEW — NOT AI OUTPUT", W/2, H-48);
    ctx.font = Math.max(16, W/36) + "px monospace"; ctx.fillStyle = "#ffe600";
    ctx.fillText(words.join(" ").slice(0,52), W/2, H-16);
    state.demoAnim = requestAnimationFrame(frame);
  }
  frame();
}
function stopDemoCanvas(){
  if(state.demoAnim) cancelAnimationFrame(state.demoAnim);
  state.demoAnim = null;
}

/* ---------------- generate flow ---------------- */
function setGenerating(on){
  $("#genBtn").disabled = on;
  $("#genBtn").textContent = on ? "GENERATING… DO NOT TURN OFF!" : "▶ GENERATE VIDEO";
}
$("#genForm").addEventListener("submit", function(e){
  e.preventDefault();
  var prompt = $("#promptInput").value.trim();
  if(!prompt){ toast("PLAYER 1: type a prompt first!", true); Snd.error(); return; }
  var payload = {
    prompt: prompt,
    negative_prompt: $("#negInput").value.trim() || "blurry, distorted, watermark, low quality",
    orientation: state.orientation,
    duration: parseInt($("#durationSel").value,10),
    steps: QUALITY_STEPS[$("#qualitySel").value] || 24,
    seed: parseInt($("#seedInput").value,10) || 0
  };
  stopDemoCanvas();
  $("#resultVideo").hidden = true; $("#demoCanvas").hidden = true;
  $("#screenEmpty").hidden = false; $("#resultMeta").hidden = true;
  $("#stageLabel").textContent = "GENERATING — " + ORIENT[state.orientation].label;
  setGenerating(true); rigShow(true); rigSet(0, "queued", 0);
  addCredits(1); requestNotifyPermission();

  if(state.serverOnline){
    fetch("/api/generate", {method:"POST", headers:{"Content-Type":"application/json"}, body: JSON.stringify(payload)})
      .then(function(r){ if(!r.ok) throw new Error("server "+r.status); return r.json(); })
      .then(function(j){ state.currentJob = j.job_id; pollJob(j.job_id); })
      .catch(function(){ toast("Server hiccup — switching to offline demo.", true); localSimulate(payload); });
  } else {
    localSimulate(payload);
  }
});

function pollJob(id){
  clearInterval(state.pollTimer);
  var started = Date.now();
  state.pollTimer = setInterval(function(){
    fetch("/api/status/" + encodeURIComponent(id))
      .then(function(r){ return r.json(); })
      .then(function(st){
        var stage = st.stage || (st.progress>=100?"done":"diffusing");
        rigSet(st.progress||0, stage, null);
        if(st.message) $("#rigStatus").textContent = st.message.toUpperCase();
        if(st.status === "done"){ clearInterval(state.pollTimer); finishJob(st); }
        else if(st.status === "error"){
          clearInterval(state.pollTimer); setGenerating(false); rigShow(false);
          $("#stageLabel").textContent = "ERROR — GAME OVER";
          toast("Generation failed: " + (st.error||"unknown"), true); Snd.error();
        }
        void started;
      })
      .catch(function(){ /* keep polling through blips */ });
  }, 900);
}

/* Offline simulation — used only when server.py is not running. Clearly labelled. */
function localSimulate(payload){
  if(!state.serverOnline) showDemoBanner(true);
  var totalMs = (payload.steps/24) * (payload.duration===10?26000:payload.duration===3?9000:16000);
  var t0 = Date.now(), p = 0;
  clearInterval(state.localTimer);
  state.localTimer = setInterval(function(){
    p = Math.min(100, ((Date.now()-t0)/totalMs)*100);
    var stage = p<8?"queued":p<20?"loading":p<82?"diffusing":p<94?"decoding":"exporting";
    rigSet(p, stage, (totalMs-(Date.now()-t0))/1000);
    if(p >= 100){
      clearInterval(state.localTimer);
      finishJob({status:"done", demo:true, prompt:payload.prompt, orientation:payload.orientation,
                 width:ORIENT[payload.orientation].w, height:ORIENT[payload.orientation].h, seed:payload.seed});
    }
  }, 140);
}

function finishJob(st){
  setGenerating(false); rigSet(100, "done", 0);
  Snd.powerup(); addCredits(2);
  $("#stageLabel").textContent = "COMPLETE! ★ HIGH SCORE ★";
  $("#rigStatus").textContent = "VIDEO READY — DOWNLOAD YOUR KEEPER!";
  $("#stageMode").textContent = st.demo ? "DEMO STAGE" : "LIVE SERVER";
  setTimeout(function(){ rigShow(false); }, 1600);
  state.currentVideo = st;
  var meta = $("#resultMeta"); meta.hidden = false;
  $("#resultInfo").textContent =
    (st.demo ? "[DEMO] " : "") + (st.prompt||"") + "  ·  " + (st.width||"?") + "×" + (st.height||"?") +
    "  ·  SEED " + (st.seed!=null?st.seed:"?") + (st.size_bytes ? "  ·  " + fmtMB(st.size_bytes) : "");
  if(st.expires_at){
    $("#resultExpiry").textContent = expiryText(st.expires_at);
    $("#resultExpiry").hidden = false;
  } else { $("#resultExpiry").hidden = true; }

  var dl = $("#downloadBtn");
  if(st.video_url && !st.demo){
    var v = $("#resultVideo"); v.src = st.video_url; v.hidden = false;
    $("#screenEmpty").hidden = true; $("#demoCanvas").hidden = true; stopDemoCanvas();
    v.play && v.play().catch(function(){});
    dl.href = st.video_url + (st.video_url.indexOf("?") >= 0 ? "&" : "?") + "download=1"; dl.hidden = false;
    $("#copyLinkBtn").hidden = false; $("#deleteBtn").hidden = false;
  } else {
    dl.hidden = true; $("#copyLinkBtn").hidden = true; $("#deleteBtn").hidden = true;
    startDemoCanvas(st.prompt || "");
    toast("Demo preview shown. Run server.py + a model for real AI video.");
  }
  if(!st.demo){
    notifyBrowser("VidTipid video ready!", "Your video finished — open GALLERY to download it (7-day expiry).");
    if(st.filename){
      var ss = seenState();
      if(ss.list.indexOf(st.filename) < 0){ ss.list.push(st.filename); markSeen(ss.list); }
      if(state.knownVideos && state.knownVideos.indexOf(st.filename) < 0) state.knownVideos.push(st.filename);
    }
  }
  loadGallery(true);
}
$("#copyLinkBtn").addEventListener("click", function(){
  var u = state.currentVideo && state.currentVideo.video_url;
  if(!u) return;
  var full = location.origin + u;
  if(navigator.clipboard) navigator.clipboard.writeText(full).then(function(){ toast("Link copied!"); Snd.coin(); });
});
$("#deleteBtn").addEventListener("click", function(){
  var st = state.currentVideo; if(!st || !st.filename) return;
  fetch("/api/videos/" + encodeURIComponent(st.filename), {method:"DELETE"})
    .then(function(){ toast("Video deleted. Storage saved."); Snd.powerup();
      $("#resultMeta").hidden = true; $("#resultVideo").hidden = true; $("#screenEmpty").hidden = false;
      loadGallery(true); })
    .catch(function(){ toast("Could not reach server to delete.", true); });
});

/* ---------------- pickup / comeback tracking ----------------
   Videos persist on the server for 7 days. Track which filenames this
   browser has seen so returning users get a GALLERY badge + toast +
   browser notification when a finished render is waiting for pickup. */
function seenState(){
  var raw = localStorage.getItem("vidtipid_seen");
  if(raw === null) return {list: [], firstRun: true};
  try { return {list: JSON.parse(raw) || [], firstRun: false}; } catch(e){ return {list: [], firstRun: false}; }
}
function markSeen(names){
  try { localStorage.setItem("vidtipid_seen", JSON.stringify(names.slice(-200))); } catch(e){}
}
function paintGalleryBadge(n){
  var b = $("#galleryBadge"); if(!b) return;
  b.hidden = !(n > 0); b.textContent = n > 9 ? "9+" : String(n);
}
function notifyBrowser(title, body){
  try { if(window.Notification && Notification.permission === "granted") new Notification(title, {body: body}); } catch(e){}
}
function requestNotifyPermission(){
  try { if(window.Notification && Notification.permission === "default") Notification.requestPermission().catch(function(){}); } catch(e){}
}
function pickupCheck(){
  if(!state.serverOnline) return;
  fetch("/api/gallery").then(function(r){ return r.json(); }).then(function(g){
    var names = (g.videos||[]).map(function(v){ return v.filename; });
    var seen = seenState();
    if(seen.firstRun){ markSeen(names); state.knownVideos = names; paintGalleryBadge(0); return; }
    var fresh = names.filter(function(n){ return seen.list.indexOf(n) < 0; });
    paintGalleryBadge(fresh.length);
    if(state.knownVideos){
      var brandNew = fresh.filter(function(n){ return state.knownVideos.indexOf(n) < 0; });
      if(brandNew.length){
        toast("NEW VIDEO READY — open GALLERY to download it before it expires!");
        Snd.powerup();
        notifyBrowser("VidTipid video ready!", brandNew.length + " finished video(s) waiting in GALLERY (7-day expiry).");
      }
    }
    state.knownVideos = names;
  }).catch(function(){});
}

/* ---------------- gallery ---------------- */
function loadGallery(quiet){
  fetch("/api/gallery").then(function(r){ return r.json(); }).then(function(g){
    var grid = $("#galleryGrid"); grid.innerHTML = "";
    $("#galleryStats").textContent = g.count + " video(s) · " + fmtMB(g.total_bytes||0) + " on server · 7-day auto-delete ON · download keepers before expiry";
    var seenInfo = seenState();
    var freshNames = seenInfo.firstRun ? [] : (g.videos||[]).filter(function(v){ return seenInfo.list.indexOf(v.filename) < 0; }).map(function(v){ return v.filename; });
    if(!g.videos || !g.videos.length){
      paintGalleryBadge(0);
      grid.innerHTML = '<div class="empty-msg">NO VIDEOS YET<br><span class="hint">Hit GENERATE and become the first high score.</span></div>';
      return;
    }
    g.videos.forEach(function(v){
      var card = document.createElement("article");
      card.className = "vidcard" + (v.orientation==="portrait" ? " is-portrait" : "");
      var vid = document.createElement("video");
      vid.src = v.url; vid.controls = true; vid.loop = true; vid.muted = true; vid.playsInline = true; vid.preload = "metadata";
      var p = document.createElement("p"); p.textContent = v.prompt || v.filename;
      if(freshNames.indexOf(v.filename) >= 0){ var nt = document.createElement("span"); nt.className = "newtag"; nt.textContent = "NEW ★ READY"; p.appendChild(nt); }
      var ex = document.createElement("p"); ex.className = "expiry"; ex.textContent = expiryText(v.expires_at);
      var meta = document.createElement("p"); meta.className = "mono";
      meta.textContent = v.orientation + " · " + fmtMB(v.size_bytes||0) + " · seed " + (v.seed!=null?v.seed:"?");
      var row = document.createElement("div"); row.className = "result-actions";
      var a = document.createElement("a"); a.className = "btn btn-cyan btn-sm"; a.href = v.url + "?download=1"; a.setAttribute("download","");
      a.textContent = "▼ DOWNLOAD";
      var del = document.createElement("button"); del.className = "btn btn-danger btn-sm"; del.textContent = "DELETE";
      del.addEventListener("click", function(){
        fetch("/api/videos/" + encodeURIComponent(v.filename), {method:"DELETE"})
          .then(function(){ toast("Deleted. Bye, pixels."); loadGallery(true); });
      });
      row.appendChild(a); row.appendChild(del);
      card.appendChild(vid); card.appendChild(p); card.appendChild(ex); card.appendChild(meta); card.appendChild(row);
      grid.appendChild(card);
    });
    paintGalleryBadge(freshNames.length);
    state.knownVideos = g.videos.map(function(v){ return v.filename; });
    if(state.page === "gallery"){
      markSeen(state.knownVideos);
      setTimeout(function(){ paintGalleryBadge(0); }, 800);
    }
  }).catch(function(){
    if(!quiet) $("#galleryStats").textContent = "Server offline. Start server.py to see real videos.";
    var grid = $("#galleryGrid");
    if(grid && !grid.children.length) grid.innerHTML = '<div class="empty-msg">CABINET OFFLINE<br><span class="hint">Run python server.py on your server, then refresh.</span></div>';
  });
}
$("#refreshGalleryBtn").addEventListener("click", function(){ loadGallery(); toast("Gallery refreshed."); });

/* ---------------- models page ---------------- */
var MODEL_CARDS = [
  {name:"WAN2.2 TI2V-5B TURBO — GGUF Q3_K_S SET", badge:"★ RECOMMENDED", rec:true,
   specs:["Complete set: 6.76 GB — under 7 GB ✓","Transformer Turbo Q3_K_S 2.30 GB + text encoder Q3_K_M 3.06 GB + Wan2.2 VAE 1.41 GB","Text + image-to-video · distilled 4 steps, CFG 1 · 720p-class on GPU, 480p-class in CPU/RAM mode","License: Apache-2.0 — free, commercial, self-host, no revenue cap"],
   verdict:"GOOD — best quality verified under 7GB, and Turbo makes it fast. The default pick for VidTipid."},
  {name:"WAN2.1 T2V 1.3B — GGUF Q5 BALANCED SET", badge:"LIGHTER PICK",
   specs:["Complete set: 4.84 GB (4.51 GiB) — under 5 GB ✓","Transformer Q5_K_M 1.09 GB + text encoder Q4_K_S 3.50 GB + VAE 0.25 GB","480p class · 5s/81 frames · lightest VRAM load of the picks","License: Apache-2.0 — free, commercial, self-host, no revenue cap"],
   verdict:"GOOD — smallest download and lightest server. Pick if your GPU/disk is small."},
  {name:"LTX-VIDEO 2B DISTILLED FP8", badge:"FASTEST", bad:true,
   specs:["Checkpoint file alone: 4.46 GB","Complete runnable set: ~11 GB (needs separate T5 encoder)","Distilled few-step: fastest drafts of the three","License: Lightricks — free only under $10M annual revenue"],
   verdict:"MIXED — great speed, but breaks your under-5GB-complete rule and has a revenue-gated license. Not the default."},
  {name:"SEEDANCE 1.0 / 1.5 PRO — BYTEDANCE", badge:"API ONLY", bad:true,
   specs:["Weights: not publicly downloadable","Access: paid API per video (Volcengine / fal / Replicate)","Self-host on your server: impossible","Quality: the ceiling everything else chases"],
   verdict:"REJECTED for self-hosting — cannot be downloaded or run free on your own server."}
];
function renderModelCards(){
  var grid = $("#modelGrid"); grid.innerHTML = "";
  MODEL_CARDS.forEach(function(m){
    var c = document.createElement("article");
    c.className = "model-card" + (m.rec ? " is-rec" : "");
    c.innerHTML = '<span class="model-badge'+(m.bad?" bad":"")+'">'+m.badge+'</span>'+
      '<h3></h3><ul class="specs"></ul><div class="model-verdict"></div>';
    c.querySelector("h3").textContent = m.name;
    var ul = c.querySelector(".specs");
    m.specs.forEach(function(s){ var li=document.createElement("li"); li.textContent=s; ul.appendChild(li); });
    c.querySelector(".model-verdict").textContent = "VERDICT: " + m.verdict;
    grid.appendChild(c);
  });
}
renderModelCards();

function loadModels(){
  fetch("/api/models").then(function(r){ return r.json(); }).then(function(m){
    var list = $("#modelFileList"); list.innerHTML = "";
    (m.files||[]).forEach(function(f){
      var row = document.createElement("div"); row.className = "mfile";
      var left = document.createElement("span"); left.textContent = f.relpath + "  ·  " + fmtGB(f.size_bytes);
      var right = document.createElement("span");
      right.className = f.present ? "have" : "missing";
      right.textContent = f.present ? "DOWNLOADED ✓" : "MISSING";
      row.appendChild(left); row.appendChild(right); list.appendChild(row);
    });
    $("#modelDlSummary").textContent =
      "Preset “" + (m.preset||"balanced") + "” — expected total " + fmtGB(m.total_expected_bytes||0) +
      " · present on server " + fmtGB(m.total_present_bytes||0) +
      ((m.total_expected_bytes||0) > 0 && (m.total_present_bytes||0) >= m.total_expected_bytes ? " · DOWNLOAD COMPLETE ★" : " · download pending");
    $("#copyDlCmd").textContent = "COPY: python download_model.py --preset " + (m.preset||"balanced");
  }).catch(function(){
    $("#modelDlSummary").textContent = "Server offline — file check unavailable. Preset sizes above are verified from Hugging Face.";
  });
}
$("#copyDlCmd").addEventListener("click", function(){
  var cmd = this.textContent.replace(/^COPY:\s*/,"");
  if(navigator.clipboard) navigator.clipboard.writeText(cmd).then(function(){ toast("Download command copied."); Snd.coin(); });
});

/* ---------------- server page ---------------- */
function loadServer(){
  fetch("/api/server-status").then(function(r){ return r.json(); }).then(function(s){
    $("#srvEngine").textContent =
      "MODE: " + (s.engine||"?").toUpperCase() + "  ·  " + (s.comfy_reachable ? "ComfyUI ONLINE" : (s.engine==="comfyui" ? "ComfyUI OFFLINE" : "built-in demo engine")) +
      "\nDEVICE: " + ((s.device||"gpu").toUpperCase()) + (s.device==="cpu" ? " (RAM/CPU generation)" : "") +
      "\nRAM: " + (s.ram_total_bytes ? fmtGB(s.ram_total_bytes) + (s.ram_ok ? " OK" : " (!) UNDER 8GB — model may not load") : "unknown") +
      (s.engine==="comfyui" && !s.comfy_reachable && s.comfy_launch ? "\nSTART COMFYUI: " + s.comfy_launch : "");
    $("#srvModel").textContent =
      "Preset: " + (s.model_preset||"?") + "\nPresent: " + fmtGB(s.model_present_bytes||0) + " / " + fmtGB(s.model_expected_bytes||0);
    $("#srvVideos").textContent =
      s.outputs_count + " video(s) · " + fmtMB(s.outputs_bytes||0) + "\nAuto-delete after " + (s.retention_days||7) + " days: ON";
    $("#srvDisk").textContent =
      "Free: " + fmtGB(s.disk_free||0) + "\nTotal: " + fmtGB(s.disk_total||0);
    var log = $("#cleanupLog");
    log.textContent = (s.cleanup_log && s.cleanup_log.length) ? s.cleanup_log.join("\n") :
      "No cleanup events yet. Hourly sweep deletes videos older than " + (s.retention_days||7) + " days.";
  }).catch(function(){
    $("#srvEngine").textContent = "SERVER OFFLINE\nstart: python server.py";
    $("#srvModel").textContent = "—"; $("#srvVideos").textContent = "—"; $("#srvDisk").textContent = "—";
  });
}
$("#refreshServerBtn").addEventListener("click", function(){
  fetch("/api/cleanup", {method:"POST"}).then(function(r){ return r.json(); }).then(function(c){
    toast("Cleanup sweep: deleted " + c.deleted + " file(s), freed " + fmtMB(c.freed_bytes||0) + ".");
    loadServer();
  }).catch(function(){ toast("Server offline — no sweep ran.", true); loadServer(); });
});

/* ---------------- health / mode ---------------- */
function showDemoBanner(show){ $("#demoBanner").hidden = !show; }
function checkHealth(){
  fetch("/api/health").then(function(r){ return r.json(); }).then(function(h){
    state.serverOnline = true; state.engine = h.engine || "demo";
    showDemoBanner(false); pickupCheck();
    $("#stageMode").textContent = h.engine === "comfyui" ? "LIVE SERVER" : "DEMO STAGE";
    $("#engineNote").textContent = "Engine: " + (h.engine==="comfyui" ? "ComfyUI (your model)" : "demo engine — install a model for real AI video") + " · Developer: RTBRT Studios";
  }).catch(function(){
    state.serverOnline = false; showDemoBanner(true);
    $("#stageMode").textContent = "DEMO STAGE";
    $("#engineNote").textContent = "Engine: OFFLINE DEMO (static preview) · Start server.py for live generation · Developer: RTBRT Studios";
  });
}

/* ---------------- init ---------------- */
(function init(){
  var hash = (location.hash||"").replace("#","");
  var pages = ["home","create","gallery","models","server"];
  paintScreenOrientation();
  checkHealth();
  if(pages.indexOf(hash) >= 0 && hash !== "home") goTo(hash, true);
  window.addEventListener("hashchange", function(){
    var h = (location.hash||"").replace("#",""); if(pages.indexOf(h)>=0) goTo(h, true);
  });
  setInterval(function(){ if(state.page==="server") loadServer(); if(state.page==="models") loadModels(); pickupCheck(); }, 8000);
  // live expiry ticking on gallery
  setInterval(function(){ if(state.page==="gallery") loadGallery(true); }, 60000);
})();
})();
