/* VidTipid arcade sound engine — pure WebAudio bleeps. Created by RTBRT Studios. */
(function(){
  "use strict";
  var ctx=null, master=null;
  var enabled = localStorage.getItem("vidtipid_sound") !== "off";

  function ensure(){
    if(!ctx){
      var AC = window.AudioContext || window.webkitAudioContext;
      if(!AC) return false;
      ctx = new AC();
      master = ctx.createGain(); master.gain.value = 0.16; master.connect(ctx.destination);
    }
    if(ctx.state === "suspended") ctx.resume();
    return true;
  }
  function tone(freq, t0, dur, type, vol, slideTo){
    if(!enabled || !ensure()) return;
    var o = ctx.createOscillator(), g = ctx.createGain();
    var start = ctx.currentTime + (t0||0);
    o.type = type || "square"; o.frequency.setValueAtTime(freq, start);
    if(slideTo) o.frequency.exponentialRampToValueAtTime(Math.max(30,slideTo), start + dur);
    g.gain.setValueAtTime(vol || 0.5, start);
    g.gain.exponentialRampToValueAtTime(0.001, start + dur);
    o.connect(g); g.connect(master);
    o.start(start); o.stop(start + dur + 0.02);
  }
  var S = {
    click:  function(){ tone(740, 0, .07, "square", .35, 520); },
    nav:    function(){ tone(440,0,.09,"square",.4); tone(880,.09,.12,"square",.4); },
    back:   function(){ tone(880,0,.09,"square",.35); tone(440,.09,.12,"square",.35); },
    coin:   function(){ tone(988,0,.09,"square",.45); tone(1319,.09,.34,"square",.45); },
    powerup:function(){ [523,659,784,1047,1319].forEach(function(f,i){ tone(f, i*.07, .13, "square", .4); }); },
    error:  function(){ tone(160,0,.22,"sawtooth",.4,80); },
    tick:   function(){ tone(1200,0,.04,"square",.18); },
    toggle: function(on){ if(on){ tone(660,0,.08,"square",.35); tone(990,.08,.12,"square",.35);} else tone(330,0,.14,"square",.3,180); },
    isEnabled: function(){ return enabled; },
    setEnabled: function(v){ enabled = !!v; localStorage.setItem("vidtipid_sound", v ? "on" : "off"); if(v) S.coin(); },
    unlock: function(){ ensure(); }
  };
  window.VT = window.VT || {}; VT.Sound = S;
  // Browsers require a user gesture before audio.
  document.addEventListener("pointerdown", function(){ ensure(); }, {once:true});
})();
