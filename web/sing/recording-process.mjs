import { softenedVoice, vocalEffects, processedVoiceDry, attachSpatialEffects, effectsDuration } from './recording-soften.mjs';
import {fadeLevel} from './recording-soften.mjs';
import { ScoringTake, validateReference } from './scoring.mjs';
import { balanceGains, createRecordingMix, recordingVolume } from './recording-mix.mjs';
import {repairAudio} from './recording-repair-client.mjs';
// Describe the audio that was actually rendered, never a pending score correction.
export function recordingDelaySuffix(meta) {
  const ms=meta.appliedDelayMs ?? (meta.parentId ? meta.delayMs : undefined);
  return Number.isFinite(ms) ? `${ms>=0?'+':''}${ms}ms` : '';
}
export function delaySeconds(ms) {
  if(!Number.isFinite(ms)||Math.abs(ms)>2000)throw new Error('延時需介於 −2000 與 +2000 ms。');
  return ms/1000;
}
// Ranges use the song clock, independent of microphone latency correction.
export function originalVocalRanges(value=[],duration) {
  if(!Array.isArray(value)||value.length>200)throw Error('原唱區間最多 200 段。');
  if(value.length&&(!Number.isFinite(duration)||duration<=0))throw Error('缺少原唱區間的歌曲長度。');
  const ranges=value.map(r=>({start:r.start,end:r.end,mode:r.mode})).sort((a,b)=>a.start-b.start);
  for(let i=0;i<ranges.length;i++){
    const r=ranges[i];
    if(!Number.isFinite(r.start)||!Number.isFinite(r.end)||r.start<0||r.end-r.start<.1||r.end>duration||!['duet','original'].includes(r.mode))throw Error('原唱區間需在歌曲內，至少 0.1 秒，並選擇播放方式。');
    if(i&&r.start<ranges[i-1].end)throw Error('原唱區間不可重疊，請調整起訖時間。');
  }
  return ranges;
}
export function originalAudioRanges(value=[],duration) {
  if(!Array.isArray(value)||value.length>200)throw Error('原音檔段落最多 200 段。');
  if(value.length&&(!Number.isFinite(duration)||duration<=0))throw Error('缺少原音檔段落的歌曲長度。');
  const ranges=value.map(r=>({start:r.start,end:r.end})).sort((a,b)=>a.start-b.start);
  for(let i=0;i<ranges.length;i++){
    const r=ranges[i];
    if(!Number.isFinite(r.start)||!Number.isFinite(r.end)||r.start<0||r.end-r.start<.1||r.end>duration)throw Error('原音檔段落需在歌曲內且至少 0.1 秒。');
    if(i&&r.start<ranges[i-1].end)throw Error('原音檔段落不可重疊。');
  }
  return ranges;
}
export function originalVocalWindows(ranges,segments) {
  const windows=[];
  for(const s of segments)for(const r of ranges){
    const start=Math.max(s.songTime,r.start),end=Math.min(s.songTime+s.duration,r.end);
    if(end<=start)continue;
    const fade=Math.min(.012,(r.end-r.start)/2);
    const points=[start,...[r.start+fade,r.end-fade].filter(t=>t>start&&t<end),end];
    windows.push({source:start,when:s.offset+start-s.songTime,duration:end-start,mode:r.mode,
      envelope:points.map(t=>({time:s.offset+t-s.songTime,gain:Math.max(0,Math.min(1,(t-r.start)/fade,(r.end-t)/fade))}))});
  }
  return windows.sort((a,b)=>a.when-b.when);
}
export function recordedSongTime(segments, offset) {
  const segment=segments.find(s=>offset>=s.offset&&offset<s.offset+s.duration);
  return segment ? segment.songTime+offset-segment.offset : null;
}
// [SIGN2MV] segment mixes saved before 2026-11-04 stored no scoring settings (scoring:{}), so a rescore ran
// without 「允許高／低八度」 and an octave-down voice scored 0 for pitch and rhythm. A missing octave choice is
// taken from the 音域比對 setting shown now; everything else the take stored is kept.
export function scoringForRescore(scoring) {
  const result={...(scoring||{})};
  if(typeof result.allowOctave!=='boolean'){const mode=globalThis.document?.getElementById('pitch-mode')?.value;result.allowOctave=mode?mode==='octave':true;}
  return result;
}
export function referenceForRescore(post, current) {
  if (!current) throw new Error('請先載入這首歌的新基準；只更改音高選項還不算載入。');
  const original=post.reference;
  validateReference(current);
  if(current.videoId!==original.videoId)throw new Error('目前載入的是另一支影片，不能用來重評這筆錄音。');
  if((current.pitchShift||0)!==(original.pitchShift||0))throw new Error('請載入與這筆錄音相同 Key 的基準，避免用不同調重評。');
  const duration=ref=>ref.duration??ref.frames.length*ref.step;
  if((original.rangeSeconds!=null&&current.rangeSeconds!=null&&original.rangeSeconds!==current.rangeSeconds)||
    Math.abs(duration(current)-duration(original))>.15||Math.abs(current.frames.length*current.step-original.frames.length*original.step)>.15)
    throw new Error('請載入與錄音當時相同分析範圍的基準，避免改變計分範圍。');
  // Change only the melody. Preserve this take's masks and remix stem identity.
  const selected=structuredClone({...current,masks:original.masks||[]});
  validateReference(selected);
  return selected;
}
export function rescoreRecording(post, ms) {
  const shift=delaySeconds(ms), take=new ScoringTake(post.reference,post.scoring);
  take.begin(0);
  for(const segment of post.segments)take.advance(segment.songTime+segment.duration);
  const end=take.endIndex;
  if(post.audioAnalysis?.source==='decoded-voice-v1') {
    // Move the audio first, then map to the accompaniment timeline, just as remix does.
    for(const {offset,hz} of post.audioAnalysis.samples) {
      const time=recordedSongTime(post.segments,offset-shift);
      if(time!==null)take.sample(time,hz);
    }
  } else for(const {time,hz} of post.samples)take.sample(time-shift,hz);
  // Moving notes must not expand or shrink the performed interval denominator.
  take.endIndex=end;
  return take.result();
}
export function voicePlacement(duration, ms) {
  const shift=delaySeconds(ms), source=Math.max(0,shift), when=Math.max(0,-shift);
  return {source,when,duration:Math.max(0,duration-source)};
}
export function wavBlob(buffer) {
  const channels=buffer.numberOfChannels, frames=buffer.length, bytes=new ArrayBuffer(44+frames*channels*2), view=new DataView(bytes);
  const text=(offset,value)=>{for(let i=0;i<value.length;i++)view.setUint8(offset+i,value.charCodeAt(i));};
  text(0,'RIFF');view.setUint32(4,bytes.byteLength-8,true);text(8,'WAVEfmt ');view.setUint32(16,16,true);view.setUint16(20,1,true);view.setUint16(22,channels,true);view.setUint32(24,buffer.sampleRate,true);view.setUint32(28,buffer.sampleRate*channels*2,true);view.setUint16(32,channels*2,true);view.setUint16(34,16,true);text(36,'data');view.setUint32(40,bytes.byteLength-44,true);
  const data=Array.from({length:channels},(_,i)=>buffer.getChannelData(i));
  for(let i=0;i<frames;i++)for(let c=0;c<channels;c++){const x=Math.max(-1,Math.min(1,data[c][i]));view.setInt16(44+2*(i*channels+c),Math.round(x*(x<0?32768:32767)),true);}
  return new Blob([bytes],{type:'audio/wav'});
}
export function recordingEdit(value={},duration=3600){
  if(value.version!==undefined&&value.version!==1)throw Error('剪輯設定版本不支援。');
  const {start=0,end=null,fadeIn=0,fadeOut=0}=value;
  if(!Number.isFinite(duration)||duration<=0||!Number.isFinite(start)||start<0||start>=duration||
    (end!==null&&(!Number.isFinite(end)||end<=start||end>duration)))throw Error('剪輯起訖需在原始錄音範圍內，結束必須晚於開始。');
  const length=(end??duration)-start;
  if(![fadeIn,fadeOut].every(n=>Number.isFinite(n)&&n>=0&&n<=30)||fadeIn+fadeOut>length+1e-9)throw Error('淡入淡出各需介於 0 與 30 秒，合計不可超過保留長度。');
  return {version:1,start,end,fadeIn,fadeOut};
}
export function editRecordingAudio(buffer,value={}){
  const edit=recordingEdit(value,buffer.duration),rate=buffer.sampleRate;
  const start=Math.round(edit.start*rate),end=edit.end===null?buffer.length:Math.min(buffer.length,Math.round(edit.end*rate)),frames=end-start;
  if(frames<1)throw Error('剪輯範圍太短，至少需保留一個音訊取樣。');
  if(start===0&&end===buffer.length&&!edit.fadeIn&&!edit.fadeOut)return buffer;
  const result=new AudioBuffer({numberOfChannels:buffer.numberOfChannels,length:frames,sampleRate:rate});
  for(let c=0;c<buffer.numberOfChannels;c++){
    const source=buffer.getChannelData(c),out=result.getChannelData(c);
    for(let i=0;i<frames;i++)out[i]=source[start+i]*Math.min(1,edit.fadeIn?i/(edit.fadeIn*rate):1,edit.fadeOut?(frames-1-i)/(edit.fadeOut*rate):1);
  }
  return result;
}
export function normalizeAudioBuffer(buffer,targetDbfs=-14){
  const rate=buffer.sampleRate,win=Math.max(1,Math.round(rate*.05)),silence=10**(-45/20);
  let activePow=0,activeCount=0,allPow=0;
  for(let i=0;i<buffer.length;i+=win){
    const stop=Math.min(buffer.length,i+win),len=stop-i;let p=0;
    for(let c=0;c<buffer.numberOfChannels;c++){const ch=buffer.getChannelData(c);for(let k=i;k<stop;k++)p+=ch[k]*ch[k];}
    p/=len*buffer.numberOfChannels;allPow+=p;
    if(Math.sqrt(p)>silence){activePow+=p;activeCount++;}
  }
  const windows=Math.max(1,Math.ceil(buffer.length/win));
  const refRms=Math.sqrt(activeCount?activePow/activeCount:allPow/windows);
  if(refRms<=1e-6)return buffer;
  const gain=Math.max(10**(-24/20),Math.min(10**(14/20),10**(targetDbfs/20)/refRms));
  const ceiling=.944,knee=.78,span=ceiling-knee;
  const out=new AudioBuffer({numberOfChannels:buffer.numberOfChannels,length:buffer.length,sampleRate:rate});
  for(let c=0;c<buffer.numberOfChannels;c++){
    const src=buffer.getChannelData(c),dst=out.getChannelData(c);
    for(let i=0;i<src.length;i++){
      const v=src[i]*gain,a=Math.abs(v);
      dst[i]=a<=knee?v:Math.sign(v)*(knee+span*Math.tanh((a-knee)/span));
    }
  }
  return out;
}
export function softLimitAudioBuffer(buffer,{knee=.85,ceiling=.98}={}){
  let peak=0;
  for(let c=0;c<buffer.numberOfChannels;c++){
    const src=buffer.getChannelData(c);
    for(let i=0;i<src.length;i++){const a=Math.abs(src[i]);if(a>peak)peak=a;}
  }
  if(peak<=knee)return buffer;
  const span=ceiling-knee,out=new AudioBuffer({numberOfChannels:buffer.numberOfChannels,length:buffer.length,sampleRate:buffer.sampleRate});
  for(let c=0;c<buffer.numberOfChannels;c++){
    const src=buffer.getChannelData(c),dst=out.getChannelData(c);
    for(let i=0;i<src.length;i++){
      const v=src[i],a=Math.abs(v);
      dst[i]=a<=knee?v:Math.sign(v)*(knee+span*Math.tanh((a-knee)/span));
    }
  }
  return out;
}
function fixedRecordingMix(context,voice,meta,volume,{offline=false}={}){
  const fixed=meta.fixedMixGains,trim=recordingVolume(volume);
  if(fixed.version!==1||![fixed.voice,fixed.backing].every(n=>Number.isFinite(n)&&n>=0&&n<=16))throw Error('保存的混音音量無效。');
  const input=context.createGain(),v=context.createGain(),b=context.createGain();
  v.gain.value=fixed.voice*trim.voice/100;b.gain.value=meta.mode==='mix'?fixed.backing*trim.backing/100:0;
  let bus;
  if(offline){bus=context.createGain();}
  else{bus=context.createWaveShaper();bus.curve=Float32Array.from({length:4097},(_,i)=>Math.max(-.98,Math.min(.98,i/2048-1)));}
  voice.connect(v);input.connect(b);v.connect(bus);b.connect(bus);bus.connect(context.destination);
  return {input,postVoice:v,bus,disconnect(){for(const node of [input,v,b,bus])node.disconnect();}};
}
export function nextDuckingState(state = { env: 0, hold: 0 }, { rms = 0, voiced = false, active = true, dt = 0.1 } = {}) {
  const db = 20 * Math.log10(Math.max(1e-6, rms));
  const x = Math.max(0, Math.min(1, (db + 38) / 24));
  const target = active && voiced ? x * x * (3 - 2 * x) : 0;
  let { env = 0, hold = 0 } = state;
  if (target > env) {
    hold = 0.3;
    env += (target - env) * (1 - Math.exp(-dt / 0.28));
  } else if (target >= 0.08) {
    hold = 0.3;
    env += (target - env) * (1 - Math.exp(-dt / 0.45));
  } else if (hold > 0) {
    hold = Math.max(0, hold - dt);
  } else {
    env += (0 - env) * (1 - Math.exp(-dt / 0.65));
  }
  return { env, hold, gainDb: -1.0 * env, eqDb: -3.0 * env };
}
const rawMatchCache=new WeakMap(),matchCache=new WeakMap();
function dryToneForMatch(recipe){
  return {
    hpfHz:recipe.hpfHz??0,
    eq:{low:recipe.eq?.low??0,mid:recipe.eq?.mid??0,high:recipe.eq?.high??0},
    clarity:recipe.clarity??0,warmth:recipe.warmth??0,deharsh:recipe.deharsh??0,
    air:recipe.air??0,compression:recipe.compression??'off',punch:recipe.punch??0,doubler:recipe.doubler??0,
  };
}
function hasDryTone(t){
  return !!(t.hpfHz||t.eq.low||t.eq.mid||t.eq.high||t.clarity||t.warmth||t.deharsh||t.air||t.compression!=='off'||t.punch||t.doubler);
}
export async function voiceMatchGain(raw,repaired,recipe,softening='off'){
  const tone=dryToneForMatch(recipe);
  if(repaired===raw&&softening==='off'&&!hasDryTone(tone))return 1;
  const key=JSON.stringify([tone,softening]);
  let saved=matchCache.get(repaired);if(!saved){saved=new Map();matchCache.set(repaired,saved);}
  if(saved.has(key))return saved.get(key);
  const rate=raw.sampleRate,length=Math.min(raw.length,repaired.length);
  if(!length){saved.set(key,1);return 1;}
  const hop=Math.max(1,Math.round(rate*.1));
  // K-weighted copy of one signal; `chain` inserts the tone chain when given.
  async function weighted(buffer,chain){
    const context=new OfflineAudioContext(2,length,rate),source=context.createBufferSource();source.buffer=buffer;
    let node=source,singer=null,processed=null;
    if(chain){
      singer=await softenedVoice(context,source,buffer,{source:0,when:0,duration:buffer.duration},softening);
      processed=processedVoiceDry(context,singer,vocalEffects(tone));
      node=processed.output;
    }
    const shelf=context.createBiquadFilter(),low=context.createBiquadFilter();
    shelf.type='highshelf';shelf.frequency.value=1681;shelf.gain.value=4;
    low.type='highpass';low.frequency.value=38;low.Q.value=-6;
    node.connect(shelf);shelf.connect(low);low.connect(context.destination);source.start();
    const rendered=await context.startRendering();
    shelf.disconnect();low.disconnect();
    if(processed)processed.disconnect();
    else source.disconnect();
    if(singer&&singer!==source)source.disconnect();
    return rendered;
  }
  let base=rawMatchCache.get(raw);
  if(!base){
    const before=await weighted(raw,false);
    const chCount=raw.numberOfChannels,rawCh=Array.from({length:chCount},(_,c)=>raw.getChannelData(c));
    const frames=Math.floor(length/hop),gate=new Uint8Array(frames);
    let a=0,aLow=0;
    for(let f=0;f<frames;f++){
      const i=f*hop;let p=0;
      for(let c=0;c<chCount;c++){const ch=rawCh[c];for(let k=i;k<i+hop;k++)p+=ch[k]*ch[k];}
      const r=Math.sqrt(p/(hop*chCount));
      if(r<=.003)continue;
      const lvl=r>.018?2:1;gate[f]=lvl;
      let e=0;
      for(let c=0;c<2;c++){const x=before.getChannelData(c);for(let k=i;k<i+hop;k++)e+=x[k]*x[k];}
      aLow+=e;if(lvl===2)a+=e;
    }
    base={length,hop,frames,gate,a,aLow};
    rawMatchCache.set(raw,base);
  }
  const usePrimary=base.a>0,refEnergy=usePrimary?base.a:base.aLow;
  if(!(refEnergy>0)){saved.set(key,1);return 1;}
  const after=await weighted(repaired,true);
  const minLvl=usePrimary?2:1,frames=Math.min(base.frames,Math.floor(after.length/base.hop));
  let b=0;
  for(let f=0;f<frames;f++){
    if(base.gate[f]<minLvl)continue;
    const i=f*base.hop;
    for(let c=0;c<2;c++){const y=after.getChannelData(c);for(let k=i;k<i+base.hop;k++)b+=y[k]*y[k];}
  }
  const gain=b>0?Math.max(10**(-24/20),Math.min(10**(12/20),Math.sqrt(refEnergy/b))):1;
  saved.set(key,gain);return gain;
}
export async function remixRecording(raw, tracks, meta, ms, {softening='off',volume,effects,edit=meta.postEdit,progress,previewWindow=null}={}) {
  const shift=delaySeconds(ms), rate=raw.sampleRate;
  const sourceDuration=Math.max(raw.duration+Math.max(0,-shift),meta.sourceSeconds??meta.seconds);
  const recipe=vocalEffects(effects,sourceDuration);
  // Resolve bypass before both the PCM worker and the Web Audio graph. Preserve local spatial sends.
  if(recipe.specialFxBypass){
    delete recipe.specialFx;
    for(const r of recipe.effectRegions??[]){delete r.specialFx;delete r.specialFxAmount;}
  }
  const fullDuration=sourceDuration+effectsDuration(recipe);
  const cuts=previewWindow?null:recordingEdit(edit,fullDuration);
  if(fullDuration>3600)throw new Error('後處理一次最多一小時。');
  // Analyze dry samples against raw time; placement and backing remain on their clocks.
  const repaired=await repairAudio(raw,recipe,meta,shift,progress);
  const winStart=previewWindow?Math.max(0,previewWindow.start-Math.max(2.5,effectsDuration(recipe))):0;
  const winEnd=previewWindow?Math.min(fullDuration,previewWindow.end+Math.min(4,Math.max(.4,effectsDuration(recipe)+.4))):fullDuration;
  if(previewWindow&&previewWindow.start>=fullDuration)throw Error('試聽起點超過錄音長度。');
  const renderDur=Math.max(.05,winEnd-winStart);
  const context=new OfflineAudioContext(2,Math.ceil(renderDur*rate),rate), voice=context.createBufferSource();voice.buffer=repaired;
  const p=voicePlacement(raw.duration,ms);
  const vpStart=Math.max(winStart,p.when),vpEnd=Math.min(winEnd,p.when+p.duration);
  const vp={source:p.source+Math.max(0,vpStart-p.when),when:vpStart-winStart,duration:Math.max(0,vpEnd-vpStart)};
  const singer=await softenedVoice(context,voice,voice.buffer,vp,softening);
  const processed=processedVoiceDry(context,singer,recipe,{timeOffset:winStart,endLimit:winEnd});
  const original=meta.mode==='mix'?meta.post.originalVocals:null;
  const ranges=original?originalVocalRanges(original.ranges,meta.post.reference.duration):[];
  const originalIndex=original?meta.stems?.indexOf(original.stem):-1;
  if(original&&(!['vocals','lead'].includes(original.stem)||originalIndex<0||!tracks[originalIndex]))throw Error('缺少指定區間的原唱音軌，請補建歌曲音軌後重新試合。');
  const fullAudio=meta.mode==='mix'?meta.post.originalAudio:null;
  const fullRanges=fullAudio?originalAudioRanges(fullAudio.ranges,meta.post.reference.duration):[];
  const fullAudioIndex=fullAudio?meta.stems?.indexOf(fullAudio.stem):-1;
  if(fullAudio&&(!['original','vocals','lead'].includes(fullAudio.stem)||fullAudioIndex<0||!tracks[fullAudioIndex]))throw Error('缺少指定段落的原音檔，請重新確認歌曲音軌後再試合。');
  const windows=originalVocalWindows(ranges,meta.post.segments);
  const fullWindows=originalVocalWindows(fullRanges.map(r=>({...r,mode:'original'})),meta.post.segments);
  const muteWindows=[...windows.filter(w=>w.mode==='original'),...fullWindows].sort((a,b)=>a.when-b.when);
  const gateLevel=(list,t)=>{const hit=list.find(w=>t>=w.when&&t<=w.when+w.duration);if(!hit)return 1;const f=Math.min(.012,hit.duration/2);return 1-Math.max(0,Math.min(1,(t-hit.when)/f,(hit.when+hit.duration-t)/f));};
  const voiceGate=context.createGain(),matchGain=context.createGain();
  matchGain.gain.value=recipe.levelMatch?await voiceMatchGain(raw,repaired,recipe,softening):1;
  processed.output.connect(matchGain);matchGain.connect(voiceGate);
  voiceGate.gain.setValueAtTime(gateLevel(muteWindows,winStart),0);
  for(const w of muteWindows){
    if(w.when+w.duration<=winStart||w.when>=winEnd)continue;
    w.envelope.forEach((pt,i)=>{if(pt.time>=winStart&&pt.time<=winEnd)voiceGate.gain[i&&pt.time>winStart?'linearRampToValueAtTime':'setValueAtTime'](1-pt.gain,pt.time-winStart);});
    if(w.when+w.duration<=winEnd)voiceGate.gain.setValueAtTime(1,w.when+w.duration-winStart);
  }
  const mix=meta.fixedMixGains?fixedRecordingMix(context,voiceGate,meta,volume,{offline:true}):createRecordingMix(context,voiceGate,context.destination,{mode:meta.mode,settings:meta.balance,voiced:()=>false,volume,offline:true});
  // Attach Reverb & Echo POST-voiceGain so phrase-ending reverb tails never pump when auto-balance moves.
  const spatial=attachSpatialEffects(context,mix.postVoice,mix.bus,recipe,{timeOffset:winStart,endLimit:winEnd});
  const duckAmount=meta.mode==='mix'?(recipe.ducking||0):0;
  const duckGain=context.createGain(),duckEq=context.createBiquadFilter();
  duckEq.type='peaking';duckEq.frequency.value=1800;duckEq.Q.value=0.9;
  const backingTarget=duckAmount?duckEq:mix.input;
  if(duckAmount){duckEq.connect(duckGain);duckGain.connect(mix.input);}
  const backingGate=context.createGain();backingGate.connect(backingTarget);
  const gateBackingStem=Boolean(fullAudio&&(fullAudio.stem==='original'||fullAudio.stem==='vocals'));
  const gateAllNonFull=fullAudio?.stem==='original';
  const backingIndex=meta.stems?.indexOf('backing')??-1;
  backingGate.gain.setValueAtTime(gateBackingStem?gateLevel(fullWindows,winStart):1,0);
  if(gateBackingStem){
    for(const w of fullWindows){
      if(w.when+w.duration<=winStart||w.when>=winEnd)continue;
      w.envelope.forEach((pt,i)=>{if(pt.time>=winStart&&pt.time<=winEnd)backingGate.gain[i&&pt.time>winStart?'linearRampToValueAtTime':'setValueAtTime'](1-pt.gain,pt.time-winStart);});
      if(w.when+w.duration<=winEnd)backingGate.gain.setValueAtTime(1,w.when+w.duration-winStart);
    }
  }
  if(vp.duration>0)voice.start(vp.when,vp.source,vp.duration);
  const rms=(buffer,time)=>{
    const a=buffer.getChannelData(0),start=Math.max(0,Math.floor(time*rate)),end=Math.min(a.length,start+Math.floor(.1*rate));
    if(time<0||end<=start)return 0;let sum=0;for(let i=start;i<end;i++)sum+=a[i]*a[i];return Math.sqrt(sum/(end-start));
  };
  for(const w of windows){
    if(w.when+w.duration<=winStart||w.when>=winEnd)continue;
    const node=context.createBufferSource(),gain=context.createGain();node.buffer=tracks[originalIndex];
    if(node.buffer.duration<w.source+w.duration-.001)throw Error('原唱音軌長度不足，請補建完整音軌。');
    node.connect(gain);gain.connect(gateAllNonFull?backingGate:backingTarget);
    const sAt=Math.max(w.when,winStart),eAt=Math.min(w.when+w.duration,winEnd);
    gain.gain.setValueAtTime(1-gateLevel([w],sAt),sAt-winStart);
    w.envelope.forEach(pt=>{if(pt.time>sAt&&pt.time<eAt)gain.gain.linearRampToValueAtTime(pt.gain,pt.time-winStart);});
    gain.gain.setValueAtTime(1-gateLevel([w],eAt),eAt-winStart);
    node.start(sAt-winStart,w.source+(sAt-w.when),eAt-sAt);
  }
  for(const w of fullWindows){
    if(w.when+w.duration<=winStart||w.when>=winEnd)continue;
    const node=context.createBufferSource(),gain=context.createGain();node.buffer=tracks[fullAudioIndex];
    if(node.buffer.duration<w.source+w.duration-.001)throw Error('原音檔長度不足，請重新確認歌曲音檔。');
    node.connect(gain);gain.connect(mix.input);
    const sAt=Math.max(w.when,winStart),eAt=Math.min(w.when+w.duration,winEnd);
    gain.gain.setValueAtTime(1-gateLevel([w],sAt),sAt-winStart);
    w.envelope.forEach(pt=>{if(pt.time>sAt&&pt.time<eAt)gain.gain.linearRampToValueAtTime(pt.gain,pt.time-winStart);});
    gain.gain.setValueAtTime(1-gateLevel([w],eAt),eAt-winStart);
    node.start(sAt-winStart,w.source+(sAt-w.when),eAt-sAt);
  }
  for(const segment of meta.post.segments)for(const [index,buffer] of tracks.entries()){
    if(index===originalIndex||index===fullAudioIndex)continue;
    const length=Math.min(segment.duration,buffer.duration-segment.songTime);
    if(length<=0||segment.songTime<0)continue;
    const sAt=Math.max(segment.offset,winStart),eAt=Math.min(segment.offset+length,winEnd);
    if(eAt<=sAt)continue;
    const node=context.createBufferSource();node.buffer=buffer;
    node.connect((gateAllNonFull||(gateBackingStem&&index===backingIndex))?backingGate:backingTarget);
    node.start(sAt-winStart,segment.songTime+(sAt-segment.offset),eAt-sAt);
  }
  // Automate the same two buses offline + smooth backing pocket ducking when the singer is active.
  let sampleIndex=0,duckState={env:0,hold:0},stepIdx=0;
  for(let t=winStart;t<winEnd;t+=.1){
    const sourceTime=t+shift, segment=meta.post.segments.find(s=>t>=s.offset&&t<s.offset+s.duration);
    while(sampleIndex+1<meta.post.samples.length&&meta.post.samples[sampleIndex+1].offset<=sourceTime)sampleIndex++;
    const sample=meta.post.samples[sampleIndex];
    const vRms=rms(raw,sourceTime);
    const voiced=Boolean((sample?.hz&&Math.abs(sample.offset-sourceTime)<.2)||vRms>.018);
    const inOrig=windows.some(w=>t>=w.when&&t<w.when+w.duration);
    const inFull=fullWindows.some(w=>t>=w.when&&t<w.when+w.duration);
    const inOrigOnly=inFull||windows.some(w=>w.mode==='original'&&t>=w.when&&t<w.when+w.duration);
    if(duckAmount){
      const local=recipe.regions.find(r=>t>=r.start&&t<r.end);
      const fade=fadeLevel(recipe.fades??[],t)*(local?.volume??100)/100*(volume?.voice??100)/100;
      duckState=nextDuckingState(duckState,{rms:vRms*fade,voiced,active:!inOrigOnly&&fade>.05,dt:.1});
      const scale=duckAmount/100;
      duckGain.gain.setTargetAtTime(10**((duckState.gainDb*scale)/20),t-winStart,.14);
      duckEq.gain.setTargetAtTime(duckState.eqDb*scale,t-winStart,.14);
    }
    if(!meta.fixedMixGains){
      const songAt=segment?segment.songTime+t-segment.offset:0;
      const backingRms=!segment?0
        :(inFull&&fullAudio?.stem==='original')?rms(tracks[fullAudioIndex],songAt)
        :Math.hypot(...tracks.map((b,i)=>{
          if(i===fullAudioIndex)return inFull?rms(b,songAt):0;
          if(i===originalIndex)return inOrig?rms(b,songAt):0;
          if(i===backingIndex&&inFull&&fullAudio?.stem==='vocals')return 0;
          return rms(b,songAt);
        }));
      mix.setLevels(balanceGains({mode:meta.mode,settings:meta.balance,voiceRms:vRms,backingRms,voiced}),t-winStart);
    }
    if(++stepIdx%100===0)await new Promise(resolve=>setTimeout(resolve,0));
  }
  const rendered=await context.startRendering();
  mix.disconnect();spatial.disconnect();duckGain.disconnect();duckEq.disconnect();backingGate.disconnect();voiceGate.disconnect();matchGain.disconnect();processed.disconnect();singer.disconnect();
  let result=rendered;
  if(previewWindow){
    const cStart=Math.max(0,Math.round((previewWindow.start-winStart)*rate));
    const cEnd=Math.min(rendered.length,Math.max(cStart+1,Math.round((previewWindow.end-winStart)*rate)));
    const cropped=new AudioBuffer({numberOfChannels:rendered.numberOfChannels,length:cEnd-cStart,sampleRate:rate});
    for(let c=0;c<rendered.numberOfChannels;c++)cropped.copyToChannel(rendered.getChannelData(c).subarray(cStart,cEnd),c);
    result=editRecordingAudio(cropped,{start:0,end:null,fadeIn:Math.min(Math.max(0,edit?.fadeIn??0),cropped.duration/2),fadeOut:Math.min(Math.max(0,edit?.fadeOut??0),cropped.duration/2)});
  }else{
    result=editRecordingAudio(rendered,cuts);
  }
  return recipe.normalize?normalizeAudioBuffer(result,-14):softLimitAudioBuffer(result);
}
