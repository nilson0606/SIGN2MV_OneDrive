// Live and sample lyrics. The picture clock stays in liveRenderAt.
const lyricMotion = (() => {
  const $ = id => document.getElementById(id);
  const eng = () => document.documentElement.lang === 'en';
  const mode = p => ['pulse','wave','trail'].includes(p.lyric_animation) ? p.lyric_animation : 'off';
  const role = p => p.karaoke_enabled === false ? 'lyric' : 'karaoke';
  const active = (p,r) => mode(p)!=='off' && r===role(p);
  const DEFAULT_LEAD = 0.5;
  const lead = p => {
    if (!p?.director_plan) return 0;
    const raw = p.director_subtitle_lead;
    const v = (raw === undefined || raw === null || raw === '') ? DEFAULT_LEAD : Number(raw);
    return Math.max(0, Math.min(2, Number.isFinite(v) ? v : DEFAULT_LEAD));
  };
  const hasCharTimes = p => Array.isArray(p?.director_plan?.shots) && p.director_plan.shots.some(s => s && Array.isArray(s.char_times) && s.char_times.length);
  const separate = p => lead(p)>0 || mode(p)!=='off' || hasCharTimes(p);
  function setLead(input) {
    if (!currentProject?.director_plan) return;
    const val = Number.isFinite(input.valueAsNumber) ? input.valueAsNumber : 0;
    currentProject.director_subtitle_lead = +Math.max(0, Math.min(2, val)).toFixed(2);
    input.value = lead(currentProject).toFixed(2);
    $('subtitleLeadNotice').hidden = true;
    $('lyricStyleNotice').hidden = false;
    refreshTextOverlay();
    liveRefreshKaraoke(0);
  }
  function notice(p, rows) {
    const el = $('subtitleLeadNotice');
    if (rows.some(row=>row && row.show==null)) {
      el.hidden = false;
      el.textContent = eng() ? 'Restart SIGN2MV to update live subtitle timing.' : '請重新啟動 SIGN2MV，讓即時預覽套用新版字幕時間。';
      return;
    }
    const count = rows.filter((row,i) => row && i && row.show > Number(p.timeline[i].start)-lead(p)+.001).length;
    el.hidden = !lead(p);
    el.textContent = eng()
      ? 'Only lyrics move. Picture timing stays fixed.' + (count ? ' Shortened the lead on '+count+' lines to keep the preceding words visible.' : '')
      : '只提前歌詞，分鏡時間不變。' + (count ? '有 '+count+' 句為保留上一句尾字，已縮短提前量。' : '');
  }
  function change() {
    if (!currentProject) return;
    currentProject.lyric_animation = $('selLyricAnimation').value;
    currentProject.lyric_animation_speed = $('lyricSpeed').valueAsNumber/100;
    currentProject.lyric_animation_depth = $('lyricDepth').valueAsNumber/100;
    lyricPaintChanged();
  }
  // Keep punctuation with the preceding character, as in core.karaoke_steps.
  function paint(layer, p, row, t) {
    const ink = layer.querySelector('.motion-ink');
    if (!ink || !row) return;
    if (!ink.children.length) {
      const chars = Array.from(row.text);
      let onset = row.times.find(v=>v!=null) ?? row.show;
      chars.forEach((c,i)=>{
        const span = document.createElement('span');
        span.textContent = c;
        onset = row.times[i] ?? onset;
        span.dataset.onset = onset;
        ink.append(span);
      });
    }
    const which=mode(p), speed=p.lyric_animation_speed??1, depth=p.lyric_animation_depth??1;
    const phase=2*Math.PI*(t-(row.show??row.times.find(v=>v!=null)??0))*speed/3.6;
    const a=lyricColor(p,role(p),false), b=lyricColor(p,role(p),true);
    for (let i=0; i<ink.children.length; i++) {
      const glyph=ink.children[i], age=t-Number(glyph.dataset.onset);
      if (p.karaoke_enabled!==false && age < -1e-6) {
        glyph.style.color='transparent';
        continue;
      }
      const weight=which==='trail'
        ? (age < -1e-6 ? 0 : .5+.5*Math.cos(Math.PI*Math.min(1,Math.max(0,age)*speed/1.18)))
        : .5+.5*Math.cos(phase-(which==='wave' ? .82*i : 0));
      const mix=(1-weight)*depth;
      const rgb=[1,3,5].map(k=>{
        const x=parseInt(a.slice(k,k+2),16), y=parseInt(b.slice(k,k+2),16);
        return Math.round(x+(y-x)*mix);
      });
      glyph.style.color='rgb('+rgb.join(',')+')';
    }
  }
  function live(el, out, k, t) {
    const p=currentProject, timeline=p.timeline;
    const next=out[k+1];
    if (next && liveKara[next.i]?.show!=null &&
        t >= next.from + liveKara[next.i].show - Number(timeline[next.i].start) - 1e-6) k++;
    const slot=out[k], i=slot.i;
    const key=i+'|'+JSON.stringify(timeline[i]);
    if (liveLayerKeys[3]!==key) {
      liveFillLayer(el,i,'subtitle');
      liveLayerKeys[3]=key;
    }
    const clock=Number(timeline[i].start)+(t-slot.from);
    if (mode(p)==='off') liveUpdateKaraoke(el,i,clock);
    else paint(el,p,liveKara[i],clock);
  }
  let sampleRequest=0;
  function controls(p,label) {
    cancelAnimationFrame(sampleRequest);
    $('selLyricAnimation').value=mode(p);
    $('lyricSpeed').value=Math.round((p.lyric_animation_speed??1)*100);
    $('lyricDepth').value=Math.round((p.lyric_animation_depth??1)*100);
    $('lyricSpeedText').value=($('lyricSpeed').value/100).toFixed(2)+'×';
    $('lyricDepthText').value=$('lyricDepth').value+'%';
    $('lyricMotionParams').hidden=$('lyricMotionHint').hidden=mode(p)==='off';
    if (mode(p)==='off') return;
    const tips={
      pulse:'整句在淺色與深色間緩慢變化。',
      wave:'光帶由左向右流動。',
      trail:'字亮起後逐漸轉為深色。'
    };
    $('lyricMotionHint').textContent=tips[mode(p)] + (p.karaoke_enabled===false?'':'未唱的字維持原色。');
    const sample=$('lyricSample');
    const row={text:label, show:0, times:Array.from(label,(_,i)=>i*3/label.length)};
    const start=performance.now();
    let last=-100;
    function animate(now) {
      if (now-last>=40 && sample.getClientRects().length) {
        paint(sample,p,row,((now-start)/1000+1.8)%5);
        last=now;
      }
      sampleRequest=requestAnimationFrame(animate);
    }
    animate(start);
  }
  return {active,lead,separate,setLead,notice,change,live,controls};
})();
