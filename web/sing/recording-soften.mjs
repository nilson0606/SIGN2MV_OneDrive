import {recordingSceneSuffix,recordingEmotionSuffix} from './recording-scenes.mjs';
import {savedRepairSettings,repairSettings,rescueOptions} from './recording-repair.mjs';
import {specialFxPresets,specialFxOrder,specialFxGroups,normalizeSpecialFx,normalizeRegionSpecialFx,attachSpecialFxStage} from './recording-special-fx.mjs';
export {specialFxPresets,specialFxOrder,specialFxGroups,normalizeSpecialFx,normalizeRegionSpecialFx};
// Graded timbre effect on the singer bus: shelf + presence dip + high cut.
// This softens bright/breathy texture; it does not isolate or remove breath sounds.
const presets={off:{label:'關閉',maxDb:0},light:{label:'輕度',baseDb:2,maxDb:5,shelf:3500,presence:1,cutoff:12000},medium:{label:'中度',baseDb:5,maxDb:11,shelf:2800,presence:3,cutoff:7500},strong:{label:'強烈',baseDb:10,maxDb:18,shelf:2000,presence:6,cutoff:4500}};
export function softeningProfile(value='off') {
  if(!Object.hasOwn(presets,value))throw new Error('無效的歌聲柔化強度。');
  return {id:value,...presets[value]};
}
export function recordingSofteningSuffix(meta) {
  const id=meta?.vocalSoftening?.strength;
  return id&&id!=='off'&&Object.hasOwn(presets,id)?`_柔化${id==="strong"&&!(meta.vocalSoftening.version>=2)?"較強":presets[id].label}`:'';
}

// Derive labels from the saved recipe without changing the original song title.
export function recordingEffectsSuffix(meta) {
  const parts=[],effects=meta.vocalEffects||{},volume=meta.postVolume||{};
  const scene=recordingSceneSuffix(meta);if(scene)parts.push(scene);
  const emotion=recordingEmotionSuffix(meta);if(emotion)parts.push(emotion);
  const changed=x=>Number.isFinite(x)&&x!==0;
  const signed=x=>(x>0?'+':'')+x;
  if(Number.isFinite(volume.voice)&&volume.voice!==100)parts.push(`人聲${volume.voice}%`);
  if(meta.mode==='mix'&&Number.isFinite(volume.backing)&&volume.backing!==100)parts.push(`配樂${volume.backing}%`);
  const regions=Array.isArray(effects.regions)?effects.regions.filter(r=>Number.isFinite(r.volume)&&r.volume!==100):[];
  if(regions.length)parts.push(`局部音量${regions.length}段`);
  if(Array.isArray(effects.fades)&&effects.fades.length)parts.push(`淡出淡入${effects.fades.length}段`);
  if(Number.isFinite(effects.hpfHz)&&effects.hpfHz>0)parts.push(`低切${effects.hpfHz}Hz`);
  const eq=[['low','低'],['mid','中'],['high','高']].filter(([key])=>changed(effects.eq?.[key])).map(([key,label])=>label+signed(effects.eq[key])).join('');
  if(eq)parts.push('EQ'+eq);
  if(Number.isFinite(effects.clarity)&&effects.clarity>0)parts.push(`清亮${effects.clarity}%`);
  if(Number.isFinite(effects.warmth)&&effects.warmth>0)parts.push(`暖厚${effects.warmth}%`);
  if(Number.isFinite(effects.deharsh)&&effects.deharsh>0)parts.push(`絲滑${effects.deharsh}%`);
  if(Number.isFinite(effects.punch)&&effects.punch>0)parts.push(`貼耳${effects.punch}%`);
  if(Number.isFinite(effects.air)&&effects.air>0)parts.push(`空氣感${effects.air}%`);
  const compression={light:'輕度',medium:'中度',strong:'強穩'}[effects.compression];
  if(compression)parts.push('壓縮'+compression);
  if(Number.isFinite(effects.doubler)&&effects.doubler>0)parts.push(`加厚${effects.doubler}%`);
  if(Number.isFinite(effects.ducking)&&effects.ducking>0)parts.push(`讓位${effects.ducking}%`);
  if(effects.specialFxBypass)parts.push('特效暫停');
  else if(effects.specialFx?.type&&effects.specialFx.type!=='off'&&effects.specialFx.amount>0)parts.push(`特效_${specialFxPresets[effects.specialFx.type]?.shortLabel??effects.specialFx.type}${effects.specialFx.amount}%`);
  const repair=repairSettings(effects);
  for(const [key,label] of [['noise','降噪'],['deess','齒音'],['breath','呼吸降低']])if(repair.cleanup[key])parts.push(`${label}${repair.cleanup[key]}%`);
  if(repair.pitchCorrection.amount)parts.push(`音準修正${repair.pitchCorrection.amount}%_${repair.pitchCorrection.target==='reference'?'原唱基準':'最近半音'}`);
  const rescueTags=rescueOptions.filter(({key})=>repair.rescue[key]).map(({tag})=>tag);
  if(rescueTags.length)parts.push('補救_'+rescueTags.join('+'));
  if(Number.isFinite(effects.reverb)&&effects.reverb>0)parts.push(`殘響${effects.reverb}%`);
  if(effects.reverb>0&&effects.reverbOptions){const r=reverbProfile(effects.reverbOptions);parts.push(`${reverbSpaces[r.space]}${r.decay}s`, `預延遲${r.preDelayMs}ms`);}
  if(effects.reverbTone?.brightness)parts.push(`殘響明亮${signed(effects.reverbTone.brightness)}`);
  if(effects.reverbTone&&effects.reverbTone.width!==100)parts.push(`殘響寬度${effects.reverbTone.width}%`);
  if(effects.echo?.amount)parts.push(`回聲${effects.echo.amount}%_${effects.echo.timeMs}ms_${effects.echo.repeats}次${effects.echo.pingPong?'左右交替':''}`);
  if(effects.effectRegions?.length)parts.push(`局部效果${effects.effectRegions.length}段`);
  if(effects.normalize)parts.push('響度標準化');
  const edit=meta.postEdit;
  // [SIGN2MV] A fresh 分段合成 has no effects and spans the whole mix: say 未人聲後製／未剪輯 instead of a misleading full-range 剪輯 tag.
  if(meta.segmentComposition&&!meta.parentId){
    const full=meta.sourceSeconds??meta.seconds,trimmed=edit?.start>0||(edit?.end!=null&&!(Math.abs(edit.end-full)<0.001));
    const effectParts=parts.slice();
    if(edit?.fadeIn>0)effectParts.push(`淡入${edit.fadeIn}秒`);
    if(edit?.fadeOut>0)effectParts.push(`淡出${edit.fadeOut}秒`);
    const head=effectParts.length||recordingSofteningSuffix(meta)?'_人聲後製'+effectParts.map(part=>'_'+part).join(''):'_未人聲後製';
    return head+(trimmed?`_剪輯${edit.start||0}-${edit.end??'末尾'}秒`:'_未剪輯');
  }
  if(edit?.start>0||edit?.end!=null)parts.push(`剪輯${edit.start||0}-${edit.end??'末尾'}秒`);
  if(edit?.fadeIn>0)parts.push(`淡入${edit.fadeIn}秒`);
  if(edit?.fadeOut>0)parts.push(`淡出${edit.fadeOut}秒`);
  if(!meta.parentId&&!parts.length&&!recordingSofteningSuffix(meta))return '';
  return '_人聲後製'+parts.map(part=>'_'+part).join('');
}

// Versioned, repeatable recipe. Times refer to the rendered recording, not YouTube.
export function vocalEffects(value={},duration=3600) {
  if(value.version!==undefined&&value.version!==1)throw new Error('這筆人聲效果版本較新，請更新網頁後再編輯。');
  const number=(x,fallback,min,max,label)=>{
    const v=x===undefined?fallback:x;
    if(!Number.isFinite(v)||v<min||v>max)throw new Error(`${label}需介於 ${min} 與 ${max}。`);
    return v;
  };
  const hpfRaw=value.hpfHz===undefined?0:value.hpfHz;
  if(!Number.isFinite(hpfRaw)||(hpfRaw!==0&&(hpfRaw<50||hpfRaw>180)))throw new Error('低切頻率需為 0（關閉）或介於 50 與 180 Hz。');
  const hpfHz=hpfRaw;
  const clarity=number(value.clarity,0,0,100,'清亮通透／消悶激勵（%）');
  const warmth=number(value.warmth,0,0,100,'真空管磁厚／去刺耳（%）');
  const deharsh=number(value.deharsh,0,0,100,'絲滑去刺耳／高音柔順（%）');
  const punch=number(value.punch,0,0,100,'平行壓縮／微立體貼耳（%）');
  const air=number(value.air,0,0,100,'空氣感／臨場光澤（%）');
  const doubler=number(value.doubler,0,0,100,'雙軌加厚（%）');
  const ducking=number(value.ducking,0,0,100,'伴奏人聲讓位（%）');
  const normalize=Boolean(value.normalize??false);
  const eq=Object.fromEntries(['low','mid','high'].map(band=>[band,number(value.eq?.[band],0,-12,12,'EQ（dB）')]));
  const compression=value.compression??'off';
  if(!['off','light','medium','strong'].includes(compression))throw new Error('無效的動態壓縮強度。');
  const reverb=number(value.reverb,0,0,100,'殘響（%）');
  if(!Array.isArray(value.regions??[])||(value.regions?.length??0)>100)throw new Error('局部音量最多 100 個區段。');
  const regions=(value.regions??[]).map(r=>({start:number(r.start,NaN,0,duration,'區段開始秒數'),end:number(r.end,NaN,0,duration,'區段結束秒數'),volume:number(r.volume,100,0,300,'區段音量（%）')})).sort((a,b)=>a.start-b.start);
  for(let i=0;i<regions.length;i++){
    if(regions[i].end<=regions[i].start)throw new Error('局部音量的結束時間必須晚於開始時間。');
    if(i&&regions[i].start<regions[i-1].end)throw new Error('局部音量區段不可重疊，請調整開始／結束時間。');
  }
  // [SIGN2MV 2026-11-20] vocal fades: a fade-out takes the singer to 0 and keeps it there until the next fade-in;
  // a fade-in brings it back from 0. Any number of them; they alternate (a first fade-in starts the song at 0).
  if(!Array.isArray(value.fades??[])||(value.fades?.length??0)>1000)throw Error('人聲淡出／淡入的區間太多。');
  const fades=(value.fades??[]).map(f=>{
    if(!['out','in'].includes(f.type))throw Error('人聲淡出／淡入的類型無效。');
    return {start:number(f.start,NaN,0,duration,'淡出／淡入開始秒數'),end:number(f.end,NaN,0,duration,'淡出／淡入結束秒數'),type:f.type};
  }).sort((a,b)=>a.start-b.start);
  for(let i=0;i<fades.length;i++){
    if(fades[i].end<=fades[i].start)throw new Error('人聲淡出／淡入的結束時間必須晚於開始時間。');
    if(i&&fades[i].start<fades[i-1].end)throw Error('人聲淡出／淡入的區間不可重疊，請調整開始／結束時間。');
    if(i&&fades[i].type===fades[i-1].type)throw Error(fades[i].type==='out'?'人聲已經淡出到 0，下一個區間要用「從 0 淡入」。':'人聲已經淡入，下一個區間要用「淡出至 0」。');
  }
  const profile=reverbProfile(value.reverbOptions);
  const custom=profile.space!=='classic'||profile.decay!==.8||profile.preDelayMs!==15;
  const tone={brightness:number(value.reverbTone?.brightness,0,-100,100,'殘響明亮度'),width:number(value.reverbTone?.width,100,0,100,'殘響寬度（%）')};
  const echo={amount:number(value.echo?.amount,0,0,100,'回聲音量（%）'),timeMs:number(value.echo?.timeMs,300,80,1000,'回聲間隔（ms）'),repeats:number(value.echo?.repeats,3,1,8,'回聲次數'),feedback:number(value.echo?.feedback,40,0,80,'回聲保留比例（%）'),pingPong:value.echo?.pingPong??false};
  if(!Number.isInteger(echo.repeats)||typeof echo.pingPong!=='boolean')throw Error('回聲次數需為整數，左右交替需為開關。');
  const customEcho=echo.amount||echo.timeMs!==300||echo.repeats!==3||echo.feedback!==40||echo.pingPong;
  const specialFx=normalizeSpecialFx(value.specialFx);
  if(!Array.isArray(value.effectRegions??[])||(value.effectRegions?.length??0)>20)throw Error('局部效果最多 20 個區段。');
  const effectRegions=(value.effectRegions??[]).map(r=>({start:number(r.start,NaN,0,duration,'效果開始秒數'),end:number(r.end,NaN,0,duration,'效果結束秒數'),reverb:number(r.reverb,reverb,0,100,'區段殘響（%）'),echo:number(r.echo,echo.amount,0,100,'區段回聲（%）'),decay:number(r.decay,profile.decay,.2,10,'區段尾音（秒）'),...normalizeRegionSpecialFx(r)})).sort((a,b)=>a.start-b.start);
  for(let i=0;i<effectRegions.length;i++)if(effectRegions[i].end<=effectRegions[i].start||(i&&effectRegions[i].start<effectRegions[i-1].end))throw Error('局部效果結束需晚於開始，且區段不可重疊。');
  return {
    version:1,eq,compression,reverb,regions,...(value.specialFxBypass===true?{specialFxBypass:true}:{}),
    ...(hpfHz?{hpfHz}:{}),...(clarity?{clarity}:{}),...(warmth?{warmth}:{}),...(deharsh?{deharsh}:{}),...(punch?{punch}:{}),...(air?{air}:{}),...(doubler?{doubler}:{}),...(ducking?{ducking}:{}),...(specialFx.type!=='off'&&specialFx.amount>0?{specialFx}:{}),...(normalize?{normalize:true}:{}),...(value.levelMatch===true?{levelMatch:true}:{}),
    ...savedRepairSettings(value),...(custom?{reverbOptions:profile}:{}),...(tone.brightness||tone.width!==100?{reverbTone:tone}:{}),...(customEcho||effectRegions.some(r=>r.echo)?{echo}:{}),...(effectRegions.length?{effectRegions}:{}),...(fades.length?{fades}:{}),
  };
}
// Equal-power curve (sine/cosine): sounds even all the way down, unlike a straight line that seems to drop off at the end.
function fadeCurve(type,points=128){
  return Float32Array.from({length:points},(_,i)=>{const x=i/(points-1)*Math.PI/2;return type==='out'?Math.cos(x):Math.sin(x);});
}
export function fadeLevel(fades,time){
  let level=fades.length&&fades[0].type==='in'?0:1;
  for(const f of fades){
    if(time<f.start)break;
    if(time<f.end){const x=(time-f.start)/(f.end-f.start)*Math.PI/2;return f.type==='out'?Math.cos(x):Math.sin(x);}
    level=f.type==='out'?0:1;
  }
  return level;
}

export const vocalReverbTail=.8;
export const reverbSpacePresets={
  classic:{label:'原版',decay:.8,preDelayMs:15,damping:5000,help:'沿用舊版殘響，適合與既有成品比較。'},
  room:{label:'房間',decay:.6,preDelayMs:10,damping:6000,help:'緊密、短尾，帶少量近牆反射，增加自然空間感。'},
  hall:{label:'大廳',decay:1.8,preDelayMs:25,damping:4000,help:'寬廣、柔和，尾音逐漸鋪開，適合抒情歌。'},
  plate:{label:'板式',decay:1.2,preDelayMs:15,damping:7000,help:'明亮、密集，尾音較快出現，讓人聲多一層光澤。'},
  studio:{label:'錄音室',decay:.4,preDelayMs:4,damping:3800,attack:.002,reflections:[[.006,5],[.012,-3],[.019,2]],spread:.0007,help:'貼近、溫暖短尾，空間感收斂，保留清楚咬字。'},
  chamber:{label:'小室',decay:1.1,preDelayMs:12,damping:5200,attack:.012,reflections:[[.017,3],[.031,-2.4],[.053,1.8],[.071,-1]],spread:.002,help:'溫暖、緊湊，密集反射讓歌聲較厚實。'},
  church:{label:'教堂',decay:4.2,preDelayMs:45,damping:3400,attack:.09,reflections:[[.065,1.5],[.113,-1.2],[.19,.8]],spread:.007,help:'柔和、緩慢鋪開的長尾，適合拉長音與莊嚴感。'},
  arena:{label:'體育館',decay:3.2,preDelayMs:65,damping:4300,attack:.045,reflections:[[.06,4],[.12,-3],[.21,2.5],[.32,-1.8]],spread:.011,help:'開闊、遠距，較晚的反射群帶出大型場地感。'},
  tunnel:{label:'隧道',decay:2.6,preDelayMs:35,damping:4600,attack:.005,pulse:.11,reflections:[[.11,3],[.22,-2],[.33,1.4]],spread:.004,help:'規律的一波波反射，能聽到沿著長通道延伸的尾音。'},
  cave:{label:'洞穴',decay:3,preDelayMs:55,damping:2100,attack:.03,reflections:[[.035,3],[.098,-2.5],[.176,2],[.29,-1.6],[.42,1]],spread:.009,help:'低沉、幽暗，不規則反射帶出深處回應的感覺。'},
  bathroom:{label:'浴室',decay:.7,preDelayMs:5,damping:8500,attack:.001,reflections:[[.004,6],[.009,-5],[.016,4],[.022,-3],[.033,2]],spread:.0005,help:'明亮、貼近硬牆，短促反射密集，適合聽鮮明的空間效果。'},
  dream:{label:'夢幻空間',decay:3.6,preDelayMs:80,damping:5600,attack:.22,bloom:true,reflections:[],spread:0,help:'尾音慢慢浮起、綿長散開，營造漂浮感；不會改變音高。'}
};
export const curatedReverbSpaces=['studio','room','plate','hall','church','dream'];
export const reverbSpaces=Object.fromEntries(Object.entries(reverbSpacePresets).map(([key,value])=>[key,value.label]));
export function reverbProfile(value={}){
  const {space='classic',decay=.8,preDelayMs=15}=value;
  if(!Object.hasOwn(reverbSpaces,space))throw Error('無效的殘響空間類型。');
  if(!Number.isFinite(decay)||decay<.2||decay>10)throw Error('殘響尾音長度需介於 0.2 與 10 秒。');
  if(!Number.isFinite(preDelayMs)||preDelayMs<0||preDelayMs>500)throw Error('殘響預延遲需介於 0 與 500 ms。');
  return {space,decay,preDelayMs};
}
export function reverbDuration(recipe){const r=reverbProfile(recipe.reverbOptions);return recipe.reverb?(recipe.reverbOptions?r.decay+r.preDelayMs/1000:vocalReverbTail):0;}
export function effectsDuration(recipe){
  const echoes=recipe.echo;
  const echoTail=echoes&&(echoes.amount||recipe.effectRegions?.some(r=>r.echo))?echoes.timeMs/1000*echoes.repeats:0;
  const tails={stadium:3,cave:5,bathroom:2,ktv:2,slapback:1,space:1,choir:.1};
  const tail=recipe.specialFxBypass?0:Math.max(tails[recipe.specialFx?.type]||0,...(recipe.effectRegions??[]).map(r=>tails[r.specialFx]||0));
  return tail+Math.max(reverbDuration(recipe),echoTail,...(recipe.effectRegions??[]).map(r=>r.reverb?r.decay+reverbProfile(recipe.reverbOptions).preDelayMs/1000:0));
}
export function reverbImpulse(context,recipe){
  const r=reverbProfile(recipe.reverbOptions),legacy=!recipe.reverbOptions;
  const character=reverbSpacePresets[r.space],extended=character.attack!==undefined;
  const rate=context.sampleRate,impulse=context.createBuffer(2,Math.ceil(rate*reverbDuration(recipe)),rate);
  const first=Math.floor(rate*r.preDelayMs/1000),brightMul=2**((recipe.reverbTone?.brightness??0)/80);
  let seed=19237;
  for(let c=0;c<2;c++){
    const data=impulse.getChannelData(c);let energy=0,lp=0;
    for(let i=first;i<data.length;i++){
      seed=(Math.imul(seed,1664525)+1013904223)>>>0;
      const t=(i-first)/rate,frac=Math.min(1,t/Math.max(.2,r.decay));
      const attack=r.space==='hall'?1-Math.exp(-t/.025):r.space==='plate'?1-Math.exp(-t/.004):extended?1-Math.exp(-t/character.attack):1;
      const raw=(seed/2147483648-1)*Math.exp(character.bloom?-7*(t/r.decay)**1.5:legacy?-7*i/data.length:-7*t/r.decay)*attack;
      // Air absorption & wall damping: high frequencies decay smoothly faster than low-mid warmth.
      const cut=Math.min(rate*.42,Math.max(450,character.damping*brightMul*(1.35-.95*frac)));
      const a=1-Math.exp(-2*Math.PI*cut/rate);
      lp+=a*(raw-lp);
      data[i]=lp;
      if(character.pulse){const phase=t%(character.pulse+c*.006);data[i]*=.12+.88*Math.exp(-(((phase-.015)/.01)**2));}
    }
    if(r.space==='room')for(const [time,level] of [[.011,.65],[.027,-.4],[.043,.3]]){const at=first+Math.round((time+c*.002)*rate);if(at<data.length)data[at]+=level*Math.sqrt(rate/48000);}
    if(extended){
      for(const [time,level] of character.reflections){const offset=time+c*character.spread;if(offset>=r.decay)continue;const at=first+Math.round(offset*rate);if(at<data.length)data[at]+=level*Math.exp(-3*offset/r.decay)*Math.sqrt(rate/48000);}
      const fade=Math.max(1,Math.round(Math.min(.02,r.decay/10)*rate));
      for(let i=Math.max(first,data.length-fade);i<data.length;i++)data[i]*=Math.sin((data.length-1-i)/fade*Math.PI/2)**2;
    }
    for(const sample of data)energy+=sample*sample;
    // Perceptual decay compensation so long spaces (hall/church/dream) keep clear presence against short rooms.
    const scale=(.48*Math.pow(Math.max(.4,r.decay)/1.2,.35))/Math.sqrt(energy||1);
    for(let i=0;i<data.length;i++)data[i]*=scale;
  }
  const width=(recipe.reverbTone?.width??100)/100;
  if(width!==1){const left=impulse.getChannelData(0),right=impulse.getChannelData(1);for(let i=0;i<left.length;i++){const mid=(left[i]+right[i])/2,side=(left[i]-right[i])/2*width;left[i]=mid+side;right[i]=mid-side;}}
  return impulse;
}
function warmSaturationCurve(){
  return Float32Array.from({length:2049},(_,i)=>{const x=i/1024-1;return Math.tanh(1.6*x+.12*x*x)/Math.tanh(1.6);});
}
function brillianceExciterCurve(){
  return Float32Array.from({length:2049},(_,i)=>{const x=i/1024-1;return Math.tanh(2.4*x+.22*x*x)/Math.tanh(2.4);});
}
function tubeWarmthCurve(){
  const norm=Math.tanh(1.9);
  return Float32Array.from({length:2049},(_,i)=>{const x=i/1024-1;return Math.tanh(1.9*(x+.16*x*x))/norm;});
}
function velvetSoftCurve(){
  const norm=Math.tanh(1.25);
  return Float32Array.from({length:2049},(_,i)=>{const x=i/1024-1;return Math.tanh(1.25*x)/norm;});
}
export function processedVoiceDry(context,source,recipe,{timeOffset=0,endLimit=Infinity}={}){
  const nodes=[];let output=source;
  const append=node=>{output.connect(node);nodes.push(node);output=node;};
  if(recipe.hpfHz){
    const freq=Math.min(recipe.hpfHz,context.sampleRate*.45);
    for(let k=0;k<2;k++){const hpf=context.createBiquadFilter();hpf.type='highpass';hpf.frequency.value=freq;hpf.Q.value=Math.SQRT1_2;append(hpf);}
  }
  for(const [band,type,frequency,q] of [['low','lowshelf',180,.75],['mid','peaking',1800,.9],['high','highshelf',5500,.75]]){
    if(!recipe.eq[band])continue;
    const filter=context.createBiquadFilter();filter.type=type;filter.frequency.value=Math.min(frequency,context.sampleRate*.45);filter.Q.value=q;filter.gain.value=recipe.eq[band];append(filter);
  }
  if(recipe.clarity){
    const c=recipe.clarity/100;
    const mud=context.createBiquadFilter();mud.type='peaking';mud.frequency.value=280;mud.Q.value=1.15;mud.gain.value=-4.2*c;append(mud);
    const pres=context.createBiquadFilter();pres.type='peaking';pres.frequency.value=Math.min(3600,context.sampleRate*.44);pres.Q.value=.85;pres.gain.value=5.5*c;append(pres);
    // High-band isolated harmonic exciter: keep linear bleed modest (~0.14 max) to prevent 3-4 kHz phase notches while adding clean upper harmonics.
    const excHpIn=context.createBiquadFilter(),excDrive=context.createGain(),excShaper=context.createWaveShaper(),excHpOut=context.createBiquadFilter(),excLpOut=context.createBiquadFilter(),excWet=context.createGain(),excDry=context.createGain(),excSum=context.createGain(),sparkle=context.createBiquadFilter();
    excHpIn.type='highpass';excHpIn.frequency.value=Math.min(3000,context.sampleRate*.42);excHpIn.Q.value=Math.SQRT1_2;
    excDrive.gain.value=1.6;excShaper.curve=brillianceExciterCurve();excShaper.oversample='4x';
    excHpOut.type='highpass';excHpOut.frequency.value=Math.min(4800,context.sampleRate*.43);excHpOut.Q.value=Math.SQRT1_2;
    excLpOut.type='lowpass';excLpOut.frequency.value=Math.min(15000,context.sampleRate*.44);excLpOut.Q.value=Math.SQRT1_2;
    excWet.gain.value=.045*c;excDry.gain.value=1;
    sparkle.type='highshelf';sparkle.frequency.value=Math.min(8500,context.sampleRate*.44);sparkle.Q.value=.7;sparkle.gain.value=3.0*c;
    output.connect(excDry);excDry.connect(excSum);
    output.connect(excHpIn);excHpIn.connect(excDrive);excDrive.connect(excShaper);excShaper.connect(excHpOut);excHpOut.connect(excLpOut);excLpOut.connect(excWet);excWet.connect(excSum);
    excSum.connect(sparkle);
    nodes.push(excHpIn,excDrive,excShaper,excHpOut,excLpOut,excWet,excDry,excSum,sparkle);output=sparkle;
  }
  if(recipe.warmth){
    const w=recipe.warmth/100;
    const chest=context.createBiquadFilter();chest.type='peaking';chest.frequency.value=185;chest.Q.value=.9;chest.gain.value=3.6*w;append(chest);
    const nasal=context.createBiquadFilter();nasal.type='peaking';nasal.frequency.value=Math.min(2900,context.sampleRate*.44);nasal.Q.value=1.3;nasal.gain.value=-2.8*w;append(nasal);
    // Asymmetric even-harmonic tube saturation + 9.5 kHz silky smoothing for thin or harsh microphones.
    const tDry=context.createGain(),tShaper=context.createWaveShaper(),tDc=context.createBiquadFilter(),tLp=context.createBiquadFilter(),tWet=context.createGain(),tSum=context.createGain(),tSilk=context.createBiquadFilter();
    tDry.gain.value=1-.14*w;tShaper.curve=tubeWarmthCurve();tShaper.oversample='4x';
    tDc.type='highpass';tDc.frequency.value=35;tDc.Q.value=Math.SQRT1_2;
    tLp.type='lowpass';tLp.frequency.value=Math.min(4500,context.sampleRate*.44);tLp.Q.value=Math.SQRT1_2;
    tWet.gain.value=.18*w;
    tSilk.type='highshelf';tSilk.frequency.value=Math.min(9500,context.sampleRate*.44);tSilk.Q.value=.7;tSilk.gain.value=-1.5*w;
    output.connect(tDry);tDry.connect(tSum);
    output.connect(tShaper);tShaper.connect(tDc);tDc.connect(tLp);tLp.connect(tWet);tWet.connect(tSum);
    tSum.connect(tSilk);
    nodes.push(tDry,tShaper,tDc,tLp,tWet,tSum,tSilk);output=tSilk;
  }
  if(recipe.deharsh){
    const d=recipe.deharsh/100;
    const glare=context.createBiquadFilter();glare.type='peaking';glare.frequency.value=Math.min(3100,context.sampleRate*.44);glare.Q.value=1.35;glare.gain.value=-3.4*d;append(glare);
    const velvet=context.createBiquadFilter();velvet.type='peaking';velvet.frequency.value=220;velvet.Q.value=1.0;velvet.gain.value=1.5*d;append(velvet);
    // Symmetrical velvet tanh soft-clipper + 11 kHz air sheen smooths shrill highs without making vocals dull.
    const vDry=context.createGain(),vShaper=context.createWaveShaper(),vWet=context.createGain(),vSum=context.createGain(),silkyAir=context.createBiquadFilter();
    vDry.gain.value=1-.12*d;vShaper.curve=velvetSoftCurve();vShaper.oversample='4x';vWet.gain.value=.14*d;
    silkyAir.type='highshelf';silkyAir.frequency.value=Math.min(11000,context.sampleRate*.44);silkyAir.Q.value=.7;silkyAir.gain.value=3.2*d;
    output.connect(vDry);vDry.connect(vSum);
    output.connect(vShaper);vShaper.connect(vWet);vWet.connect(vSum);
    vSum.connect(silkyAir);
    nodes.push(vDry,vShaper,vWet,vSum,silkyAir);output=silkyAir;
  }
  if(recipe.air){
    const wetRatio=recipe.air/100;
    const sum=context.createGain(),dry=context.createGain(),shaper=context.createWaveShaper(),satGain=context.createGain(),dcBlock=context.createBiquadFilter(),shelf=context.createBiquadFilter();
    shaper.curve=warmSaturationCurve();shaper.oversample='4x';satGain.gain.value=.18*wetRatio;dry.gain.value=1-.06*wetRatio;
    dcBlock.type='highpass';dcBlock.frequency.value=25;dcBlock.Q.value=Math.SQRT1_2;
    shelf.type='highshelf';shelf.frequency.value=Math.min(10000,context.sampleRate*.44);shelf.gain.value=5.5*wetRatio;
    output.connect(dry);dry.connect(sum);output.connect(shaper);shaper.connect(satGain);satGain.connect(sum);sum.connect(dcBlock);dcBlock.connect(shelf);
    nodes.push(dry,shaper,satGain,sum,dcBlock,shelf);output=shelf;
  }
  if(recipe.compression!=='off'){
    const compPresets={light:{t:-24,r:2.5,m:2.5},medium:{t:-28,r:4,m:4.5},strong:{t:-32,r:6,m:6.5}};
    const cp=compPresets[recipe.compression]??compPresets.light;
    const compressor=context.createDynamicsCompressor();
    compressor.threshold.value=cp.t;compressor.knee.value=12;compressor.ratio.value=cp.r;compressor.attack.value=.012;compressor.release.value=.16;append(compressor);
    const makeup=context.createGain();makeup.gain.value=10**(cp.m/20);append(makeup);
  }
  if(recipe.punch){
    const p=recipe.punch/100;
    // NY Parallel Compression (lifts delicate breaths & vibrato) + invisible 19/29 ms micro-space stereo width.
    const pDry=context.createGain(),pHp=context.createBiquadFilter(),pComp=context.createDynamicsCompressor(),pPres=context.createBiquadFilter(),pWet=context.createGain(),pSum=context.createGain();
    pDry.gain.value=1-.18*p;
    pHp.type='highpass';pHp.frequency.value=180;pHp.Q.value=Math.SQRT1_2;
    pComp.threshold.value=-36;pComp.knee.value=8;pComp.ratio.value=10;pComp.attack.value=.004;pComp.release.value=.09;
    pPres.type='peaking';pPres.frequency.value=Math.min(3200,context.sampleRate*.44);pPres.Q.value=1.0;pPres.gain.value=2.6;
    pWet.gain.value=.36*p;
    output.connect(pDry);pDry.connect(pSum);
    output.connect(pHp);pHp.connect(pComp);pComp.connect(pPres);pPres.connect(pWet);pWet.connect(pSum);
    nodes.push(pDry,pHp,pComp,pPres,pWet,pSum);output=pSum;

    const msSum=context.createGain(),msHp=context.createBiquadFilter(),msLp=context.createBiquadFilter();
    msHp.type='highpass';msHp.frequency.value=350;msLp.type='lowpass';msLp.frequency.value=Math.min(5500,context.sampleRate*.44);
    output.connect(msSum);output.connect(msHp);msHp.connect(msLp);nodes.push(msSum,msHp,msLp);
    for(const [sec,panVal] of [[.019,-.70],[.029,.70]]){
      const del=context.createDelay(1),g=context.createGain(),pan=context.createStereoPanner();
      del.delayTime.value=sec;g.gain.value=.14*p;pan.pan.value=panVal;
      msLp.connect(del);del.connect(g);g.connect(pan);pan.connect(msSum);
      nodes.push(del,g,pan);
    }
    output=msSum;
  }
  if(recipe.doubler){
    const wetGain=.36*(recipe.doubler/100);
    const sum=context.createGain(),hp=context.createBiquadFilter(),lp=context.createBiquadFilter();
    hp.type='highpass';hp.frequency.value=300;lp.type='lowpass';lp.frequency.value=Math.min(6000,context.sampleRate*.44);
    output.connect(sum);output.connect(hp);hp.connect(lp);nodes.push(sum,hp,lp);
    for(const [sec,panVal] of [[.013,-.75],[.021,.75]]){
      const del=context.createDelay(1),g=context.createGain(),pan=context.createStereoPanner();
      del.delayTime.value=sec;g.gain.value=wetGain;pan.pan.value=panVal;
      lp.connect(del);del.connect(g);g.connect(pan);pan.connect(sum);
      nodes.push(del,g,pan);
    }
    output=sum;
  }
  const specialFxStage=attachSpecialFxStage(context,output,recipe,{timeOffset,endLimit});
  output=specialFxStage.output;
  if(recipe.regions.length){
    const local=context.createGain();
    const initial=recipe.regions.find(r=>timeOffset>=r.start&&timeOffset<r.end);
    local.gain.setValueAtTime(initial?initial.volume/100:1,0);
    for(let i=0;i<recipe.regions.length;i++){
      const r=recipe.regions[i];
      if(r.end<=timeOffset||r.start>=endLimit)continue;
      const rs=r.start-timeOffset,re=r.end-timeOffset,fade=Math.min(.01,(r.end-r.start)/3),target=r.volume/100;
      if(rs>=0){local.gain.setValueAtTime(i>0&&Math.abs(recipe.regions[i-1].end-r.start)<1e-6?recipe.regions[i-1].volume/100:1,rs);local.gain.linearRampToValueAtTime(target,rs+fade);}
      if(r.end<endLimit){const nxt=recipe.regions[i+1],touching=nxt&&Math.abs(nxt.start-r.end)<1e-6;if(!touching){local.gain.setValueAtTime(target,Math.max(0,re-fade));local.gain.linearRampToValueAtTime(1,re);}}
    }
    append(local);
  }
  if(recipe.fades?.length){
    const fade=context.createGain();
    fade.gain.setValueAtTime(fadeLevel(recipe.fades,timeOffset),0);
    for(const f of recipe.fades){
      if(f.end<=timeOffset||f.start>=endLimit)continue;
      if(f.start>=timeOffset){fade.gain.setValueCurveAtTime(fadeCurve(f.type),f.start-timeOffset,f.end-f.start);continue;}
      const sub=Float32Array.from({length:64},(_,i)=>fadeLevel([f],timeOffset+(f.end-timeOffset)*i/63));
      fade.gain.setValueCurveAtTime(sub,0,f.end-timeOffset);
    }
    append(fade);
  }
  return {output,disconnect(){specialFxStage.disconnect();source.disconnect();for(const node of nodes)node.disconnect();}};
}
export function attachSpatialEffects(context,source,destination,recipe,{timeOffset=0,endLimit=Infinity}={}){
  const nodes=[],sections=recipe.effectRegions??[];
  if(!recipe.reverb&&!recipe.echo?.amount&&!sections.some(r=>r.reverb||r.echo))return {disconnect(){}};
  // Abbey Road 250 Hz high-pass ahead of reverb removes vocal mud before spatial generation.
  function send(region){
    if(!sections.length)return source;
    const gain=context.createGain();
    const activeOutside=!region&&!sections.some(r=>timeOffset>=r.start&&timeOffset<r.end);
    const activeInside=region&&timeOffset>=region.start&&timeOffset<region.end;
    gain.gain.setValueAtTime((region?activeInside:activeOutside)?1:0,0);
    source.connect(gain);nodes.push(gain);
    for(const r of region?[region]:sections){
      if(r.end<=timeOffset||r.start>=endLimit)continue;
      const fade=Math.min(.01,(r.end-r.start)/3),inside=region?1:0,outside=1-inside,rs=r.start-timeOffset,re=r.end-timeOffset;
      if(rs>=0){gain.gain.setValueAtTime(outside,rs);gain.gain.linearRampToValueAtTime(inside,rs+fade);}
      if(r.end<endLimit){gain.gain.setValueAtTime(inside,Math.max(0,re-fade));gain.gain.linearRampToValueAtTime(outside,re);}
    }
    return gain;
  }
  function addEffects(input,settings){
    if(settings.reverb){
      const convolver=context.createConvolver(),hpf=context.createBiquadFilter(),wet=context.createGain(),damping=context.createBiquadFilter();
      hpf.type='highpass';hpf.frequency.value=250;hpf.Q.value=.707;
      convolver.normalize=false;convolver.buffer=reverbImpulse(context,settings);wet.gain.value=settings.reverb/100;
      const space=reverbProfile(settings.reverbOptions).space;
      damping.type='lowpass';damping.frequency.value=Math.min(reverbSpacePresets[space].damping*2**((settings.reverbTone?.brightness??0)/50),context.sampleRate*.45);
      input.connect(hpf);hpf.connect(convolver);convolver.connect(damping);damping.connect(wet);wet.connect(destination);
      nodes.push(hpf,convolver,damping,wet);
    }
    const echo=settings.echo;
    if(echo?.amount)for(let k=1;k<=echo.repeats;k++){
      const delay=context.createDelay(8),gain=context.createGain();delay.delayTime.value=k*echo.timeMs/1000;gain.gain.value=echo.amount/100*(echo.feedback/100)**(k-1);
      input.connect(delay);delay.connect(gain);nodes.push(delay,gain);
      if(echo.pingPong){const pan=context.createStereoPanner();pan.pan.value=k%2?-.8:.8;gain.connect(pan);pan.connect(destination);nodes.push(pan);}else gain.connect(destination);
    }
  }
  if(recipe.reverb||recipe.echo?.amount)addEffects(send(),recipe);
  for(const r of sections)if(r.reverb||r.echo)addEffects(send(r),{...recipe,reverb:r.reverb,reverbOptions:{...reverbProfile(recipe.reverbOptions),decay:r.decay},echo:{...recipe.echo,amount:r.echo}});
  return {disconnect(){for(const node of nodes)node.disconnect();}};
}
export function processedVoice(context,source,recipe){
  const dry=processedVoiceDry(context,source,recipe),sum=context.createGain();dry.output.connect(sum);
  const spatial=attachSpatialEffects(context,dry.output,sum,recipe);
  return {output:sum,disconnect(){dry.disconnect();spatial.disconnect();sum.disconnect();}};
}
export async function softenedVoice(context,source,raw,placement,strength='off') {
  const profile=softeningProfile(strength);
  if(!profile.maxDb)return source;
  const shelf=context.createBiquadFilter();shelf.type='highshelf';shelf.frequency.value=profile.shelf;shelf.gain.value=-profile.baseDb;source.connect(shelf);
  const presence=context.createBiquadFilter();presence.type='peaking';presence.frequency.value=2500;presence.Q.value=1.1;presence.gain.value=-profile.presence;shelf.connect(presence);
  const cutoff=context.createBiquadFilter();cutoff.type='lowpass';cutoff.frequency.value=Math.min(profile.cutoff,raw.sampleRate*.45);cutoff.Q.value=Math.SQRT1_2;presence.connect(cutoff);
  const rate=raw.sampleRate,hop=Math.max(1,Math.round(rate*.02));
  const channels=Array.from({length:raw.numberOfChannels},(_,c)=>raw.getChannelData(c));
  const low=new Float64Array(channels.length),alpha=1-Math.exp(-2*Math.PI*2500/rate);
  const first=Math.floor(placement.source*rate),end=Math.min(raw.length,Math.ceil((placement.source+placement.duration)*rate));
  let reduction=-profile.baseDb,block=0;
  for(let start=first;start<end;start+=hop){
    let total=0,high=0;const stop=Math.min(end,start+hop);
    for(let i=start;i<stop;i++)for(let c=0;c<channels.length;c++){
      const x=channels[c][i];low[c]+=alpha*(x-low[c]);const h=x-low[c];total+=x*x;high+=h*h;
    }
    const rms=Math.sqrt(total/Math.max(1,(stop-start)*channels.length));
    const ratio=Math.sqrt(high/Math.max(total,1e-20));
    // A fixed tonal change makes the option audible even when the old dynamic
    // detector would stay inactive; extra attenuation follows bright passages.
    const activity=Math.min(1,Math.max(0,(20*Math.log10(Math.max(rms,1e-10))+60)/18));
    const target=-profile.baseDb-(profile.maxDb-profile.baseDb)*Math.min(1,Math.max(0,(ratio-.12)/.35))*activity;
    const seconds=(stop-start)/rate,tau=target < reduction ? .025 : .15;
    reduction+=(target-reduction)*(1-Math.exp(-seconds/tau));
    shelf.gain.linearRampToValueAtTime(reduction,placement.when+(stop-first)/rate);
    if(++block%100===0)await new Promise(resolve=>setTimeout(resolve,0));
  }
  return cutoff;
}