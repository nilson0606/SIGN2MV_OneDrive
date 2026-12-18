// Temporary A/B renders share a source-time interval. They never write to the archive.
import {reverbSpaces,reverbSpacePresets,specialFxPresets,specialFxGroups,vocalEffects} from './recording-soften.mjs';
import {recordingEmotionLabel,recordingEmotions,matchingRecordingEmotion} from './recording-scenes.mjs';
import {recordingVolume} from './recording-mix.mjs';
import {wavBlob} from './recording-process.mjs';
const $=id=>document.getElementById('post-audition-'+id);
const unit=suffix=>value=>`${value}${suffix}`;
const signed=suffix=>value=>`${value>0?'+':''}${value}${suffix}`;
const strength=value=>({off:'關閉',light:'輕度',medium:'中度',strong:'強穩'})[value]??value;
const strengthOptions=[['off','關閉'],['light','輕度'],['medium','中度'],['strong','強穩']];
const activeSpaces=['studio','room','plate','hall','church','dream'];

function ensureEffects(s){return (s.effects??={});}
function ensureCleanup(s){const fx=ensureEffects(s);return (fx.cleanup??={noise:0,deess:0,deessHz:6000,breath:0});}
function ensureRescue(s){const fx=ensureEffects(s);return (fx.rescue??={});}
function ensurePitch(s){const fx=ensureEffects(s);return (fx.pitchCorrection??={amount:0,target:'chromatic',speedMs:120,preserveVibrato:true});}
function ensureEq(s){const fx=ensureEffects(s);return (fx.eq??={low:0,mid:0,high:0});}
function ensureReverbOptions(s){const fx=ensureEffects(s);return (fx.reverbOptions??={space:'classic',decay:.8,preDelayMs:15});}
function ensureReverbTone(s){const fx=ensureEffects(s);return (fx.reverbTone??={brightness:0,width:100});}
function ensureEcho(s){const fx=ensureEffects(s);return (fx.echo??={amount:0,timeMs:300,repeats:3,feedback:40,pingPong:false});}

// Declarative parameter catalog backing both settingDifferences() and the inline editable A/B table.
const DIFF_FIELDS=[
  {key:'specialFxBypass',label:'暫停創意特效',read:s=>!!s.effects?.specialFxBypass,
    format:v=>v?'暫停':'正常',editor:{kind:'checkbox'},write:(s,v)=>{ensureEffects(s).specialFxBypass=Boolean(v);}},
  {
    key:'volume.voice',label:'歌唱者音量',
    read:s=>s.volume?.voice??100,format:unit('%'),
    editor:{kind:'range',min:0,max:300,step:5},
    write:(s,v)=>{(s.volume??={}).voice=v;},
  },
  {
    key:'volume.backing',label:'配樂／和音音量',
    include:({includeBacking})=>includeBacking,
    read:s=>s.volume?.backing??100,format:unit('%'),
    editor:{kind:'range',min:0,max:300,step:5},
    write:(s,v)=>{(s.volume??={}).backing=v;},
  },
  {
    key:'delayMs',label:'歌聲延時校正',
    read:s=>s.delayMs??0,format:signed(' ms'),
    editor:{kind:'number',min:-2000,max:2000,step:10},
    write:(s,v)=>{s.delayMs=v;},
  },
  {
    key:'softening',label:'歌聲柔化',
    read:s=>s.softening??'off',format:strength,
    editor:{kind:'select',options:strengthOptions},
    write:(s,v)=>{s.softening=v;},
  },
  {
    key:'emotion',label:'人聲情緒',
    read:s=>matchingRecordingEmotion(s),
    diffValue:s=>recordingEmotionLabel(s),
    format:(_v,s)=>s?recordingEmotionLabel(s):'自訂音色',
    editor:{
      kind:'select',
      options:()=>[['custom','自訂音色',true],...Object.entries(recordingEmotions).map(([k,p])=>[k,p.label,false])],
    },
    write:(s,v)=>{
      const preset=recordingEmotions[v];if(!preset)return;
      s.softening=preset.softening;
      const fx=ensureEffects(s);
      fx.eq={...preset.eq};
      fx.compression=preset.compression;
    },
  },
  {
    key:'hpfHz',label:'低切濾波 (HPF)',
    read:s=>s.effects?.hpfHz??0,format:v=>v?`${v} Hz`:'關閉',
    editor:{kind:'range',min:0,max:180,step:5},
    write:(s,v)=>{
      const fx=ensureEffects(s),prev=fx.hpfHz??0;
      // vocalEffects allows 0 or 50-180 Hz; snap slider motion across 1-49 cleanly.
      fx.hpfHz=v>0&&v<50?(prev===0?50:0):v;
    },
  },
  {
    key:'clarity',label:'清亮通透／消悶激勵',
    read:s=>s.effects?.clarity??0,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:5},
    write:(s,v)=>{ensureEffects(s).clarity=v;},
  },
  {
    key:'warmth',label:'真空管磁厚／去刺耳',
    read:s=>s.effects?.warmth??0,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:5},
    write:(s,v)=>{ensureEffects(s).warmth=v;},
  },
  {
    key:'deharsh',label:'絲滑去刺耳／高音柔順',
    read:s=>s.effects?.deharsh??0,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:5},
    write:(s,v)=>{ensureEffects(s).deharsh=v;},
  },
  {
    key:'punch',label:'平行壓縮／微立體貼耳',
    read:s=>s.effects?.punch??0,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:5},
    write:(s,v)=>{ensureEffects(s).punch=v;},
  },
  {
    key:'air',label:'空氣感／光澤',
    read:s=>s.effects?.air??0,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:5},
    write:(s,v)=>{ensureEffects(s).air=v;},
  },
  {
    key:'doubler',label:'雙軌立體加厚',
    read:s=>s.effects?.doubler??0,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:5},
    write:(s,v)=>{ensureEffects(s).doubler=v;},
  },
  {
    key:'ducking',label:'伴奏人聲讓位',
    read:s=>s.effects?.ducking??0,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:5},
    write:(s,v)=>{ensureEffects(s).ducking=v;},
  },
  {
    key:'specialFx',label:'人聲特殊效果',
    read:s=>s.effects?.specialFx?.type??'off',
    format:t=>specialFxPresets[t??'off']?.label??t,
    editor:{kind:'select-grouped'},
    write:(s,v)=>{
      const fx=ensureEffects(s);
      if(v==='off'){delete fx.specialFx;return;}
      const prevAmt=fx.specialFx?.amount??0;
      fx.specialFx={type:v,amount:prevAmt>0?prevAmt:75};
    },
  },
  {
    key:'specialFxAmount',label:'特殊效果強度',
    read:s=>(s.effects?.specialFx?.type??'off')==='off'?0:(s.effects?.specialFx?.amount??0),
    format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:5},
    disabled:s=>(s.effects?.specialFx?.type??'off')==='off',
    write:(s,v)=>{
      const fx=ensureEffects(s),type=fx.specialFx?.type??'off';
      if(type==='off'||v<=0){delete fx.specialFx;return;}
      fx.specialFx={type,amount:v};
    },
  },
  {
    key:'normalize',label:'響度標準化',
    read:s=>s.effects?.normalize??false,format:v=>v?'開啟':'關閉',
    editor:{kind:'checkbox'},
    write:(s,v)=>{ensureEffects(s).normalize=Boolean(v);},
  },
  {
    key:'cleanup.noise',label:'降噪強度',
    read:s=>s.effects?.cleanup?.noise??0,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:5},
    write:(s,v)=>{ensureCleanup(s).noise=v;},
  },
  {
    key:'cleanup.deess',label:'齒音抑制',
    read:s=>s.effects?.cleanup?.deess??0,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:5},
    write:(s,v)=>{ensureCleanup(s).deess=v;},
  },
  {
    key:'cleanup.deessHz',label:'齒音偵測頻率',
    read:s=>s.effects?.cleanup?.deessHz??6000,format:unit(' Hz'),
    editor:{kind:'range',min:3000,max:10000,step:250},
    write:(s,v)=>{ensureCleanup(s).deessHz=v;},
  },
  {
    key:'cleanup.breath',label:'呼吸聲降低',
    read:s=>s.effects?.cleanup?.breath??0,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:5},
    write:(s,v)=>{ensureCleanup(s).breath=v;},
  },
  ...[
    ['harshHighs','高音刺耳緊繃自動消刺'],
    ['loudPeaks','高音爆大聲自動壓穩'],
    ['weakNotes','小聲句尾／氣虛自動補亮'],
    ['muddyBoxy','鼻音／胸悶混濁自動消悶'],
    ['plosives','低頻噴麥／噗噗聲自動消除'],
    ['hfPlosives','高頻噴麥／氣爆聲自動消除'],
    ['phlegmClean','卡痰／喉嚨呼嚕聲自動淨化'],
    ['pitchDrift','走音／偏音自動微調修正'],
  ].map(([k,label])=>({
    key:`rescue.${k}`,label,
    read:s=>s.effects?.rescue?.[k]??false,format:v=>v?'開啟':'關閉',
    editor:{kind:'checkbox'},
    write:(s,v)=>{ensureRescue(s)[k]=Boolean(v);},
  })),
  {
    key:'pitch.amount',label:'音準修正強度',
    read:s=>s.effects?.pitchCorrection?.amount??0,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:5},
    write:(s,v)=>{ensurePitch(s).amount=v;},
  },
  {
    key:'pitch.target',label:'音準修正目標',
    read:s=>s.effects?.pitchCorrection?.target??'chromatic',
    format:v=>v==='reference'?'原唱基準（保留八度）':'最近半音',
    editor:{kind:'select',options:[['chromatic','最近半音'],['reference','原唱基準（保留八度）']]},
    write:(s,v)=>{ensurePitch(s).target=v;},
  },
  {
    key:'pitch.speedMs',label:'音準修正速度',
    read:s=>s.effects?.pitchCorrection?.speedMs??120,format:unit(' ms'),
    editor:{kind:'range',min:20,max:500,step:10},
    write:(s,v)=>{ensurePitch(s).speedMs=v;},
  },
  {
    key:'pitch.preserveVibrato',label:'保留顫音',
    read:s=>(s.effects?.pitchCorrection?.preserveVibrato??true)?'on':'off',
    diffValue:s=>s.effects?.pitchCorrection?.preserveVibrato??true,
    format:v=>(v===true||v==='on')?'開啟':'關閉',
    editor:{kind:'select',options:[['on','開啟'],['off','關閉']]},
    write:(s,v)=>{ensurePitch(s).preserveVibrato=(v==='on'||v===true);},
  },
  ...[
    ['low','EQ 低頻'],['mid','EQ 中頻'],['high','EQ 高頻'],
  ].map(([band,label])=>({
    key:`eq.${band}`,label,
    read:s=>s.effects?.eq?.[band]??0,format:signed(' dB'),
    editor:{kind:'range',min:-12,max:12,step:1},
    write:(s,v)=>{ensureEq(s)[band]=v;},
  })),
  {
    key:'compression',label:'動態壓縮',
    read:s=>s.effects?.compression??'off',format:strength,
    editor:{kind:'select',options:strengthOptions},
    write:(s,v)=>{ensureEffects(s).compression=v;},
  },
  {
    key:'reverb',label:'殘響音量',
    read:s=>s.effects?.reverb??0,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:1},
    write:(s,v)=>{ensureEffects(s).reverb=v;},
  },
  {
    key:'reverbOptions.space',label:'殘響空間',
    read:s=>s.effects?.reverbOptions?.space??'classic',
    format:value=>reverbSpaces[value]??value,
    editor:{kind:'select',options:()=>activeSpaces.map(k=>[k,reverbSpaces[k]??k,false]),allowLegacy:true},
    write:(s,v)=>{
      const ro=ensureReverbOptions(s);
      ro.space=v;
      const preset=reverbSpacePresets[v];
      if(preset){ro.decay=preset.decay;ro.preDelayMs=preset.preDelayMs;}
    },
  },
  {
    key:'reverbOptions.decay',label:'尾音長度',
    read:s=>s.effects?.reverbOptions?.decay??.8,format:unit(' 秒'),
    editor:{kind:'range',min:.2,max:10,step:.05},
    write:(s,v)=>{ensureReverbOptions(s).decay=v;},
  },
  {
    key:'reverbOptions.preDelayMs',label:'預延遲',
    read:s=>s.effects?.reverbOptions?.preDelayMs??15,format:unit(' ms'),
    editor:{kind:'range',min:0,max:500,step:1},
    write:(s,v)=>{ensureReverbOptions(s).preDelayMs=v;},
  },
  {
    key:'reverbTone.brightness',label:'殘響明亮度',
    read:s=>s.effects?.reverbTone?.brightness??0,format:signed(''),
    editor:{kind:'range',min:-100,max:100,step:1},
    write:(s,v)=>{ensureReverbTone(s).brightness=v;},
  },
  {
    key:'reverbTone.width',label:'殘響立體寬度',
    read:s=>s.effects?.reverbTone?.width??100,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:5},
    write:(s,v)=>{ensureReverbTone(s).width=v;},
  },
  {
    key:'echo.amount',label:'回聲音量',
    read:s=>s.effects?.echo?.amount??0,format:unit('%'),
    editor:{kind:'range',min:0,max:100,step:1},
    write:(s,v)=>{ensureEcho(s).amount=v;},
  },
  {
    key:'echo.timeMs',label:'回聲重複間隔',
    read:s=>s.effects?.echo?.timeMs??300,format:unit(' ms'),
    editor:{kind:'range',min:80,max:1000,step:10},
    write:(s,v)=>{ensureEcho(s).timeMs=v;},
  },
  {
    key:'echo.repeats',label:'回聲重複次數',
    read:s=>s.effects?.echo?.repeats??3,format:unit(' 次'),
    editor:{kind:'range',min:1,max:8,step:1},
    write:(s,v)=>{ensureEcho(s).repeats=v;},
  },
  {
    key:'echo.feedback',label:'回聲每次保留音量',
    read:s=>s.effects?.echo?.feedback??40,format:unit('%'),
    editor:{kind:'range',min:0,max:80,step:5},
    write:(s,v)=>{ensureEcho(s).feedback=v;},
  },
  {
    key:'echo.pingPong',label:'回聲位置',
    read:s=>(s.effects?.echo?.pingPong??false)?'on':'off',
    diffValue:s=>s.effects?.echo?.pingPong??false,
    format:v=>(v===true||v==='on')?'左右交替':'中央',
    editor:{kind:'select',options:[['off','中央'],['on','左右交替']]},
    write:(s,v)=>{ensureEcho(s).pingPong=(v==='on'||v===true);},
  },
];

// Compare displayed settings, including pinned matched rows when edited inline, without touching audio.
export function settingDifferences(a,b,{includeBacking=true,pinnedKeys=null}={}){
  const rows=[];
  for(const field of DIFF_FIELDS){
    if(field.include&&!field.include({includeBacking}))continue;
    const leftVal=field.diffValue?field.diffValue(a):field.read(a);
    const rightVal=field.diffValue?field.diffValue(b):field.read(b);
    const same=leftVal===rightVal;
    if(same&&!(pinnedKeys&&pinnedKeys.has(field.key)))continue;
    rows.push({
      key:field.key,
      label:field.label,
      a:field.format(field.read(a),a),
      b:field.format(field.read(b),b),
      same,
      field,
    });
  }
  const x=a.effects??{},y=b.effects??{};
  const regionFxLabel=v=>v==='inherit'?'跟隨全曲':(specialFxPresets[v??'inherit']?.shortLabel??v);
  for(const [key,label,fields] of [
    ['regions','局部音量',[['start','開始',' 秒'],['end','結束',' 秒'],['volume','音量','%']]],
    ['effectRegions','局部效果',[['start','開始',' 秒'],['end','結束',' 秒'],['reverb','殘響','%'],['decay','尾音',' 秒'],['echo','回聲','%'],['specialFx','特殊效果',regionFxLabel],['specialFxAmount','特效強度',v=>v==null?'跟隨':'%'+v]]],
    ['fades','人聲淡出／淡入',[['start','開始',' 秒'],['end','結束',' 秒'],['type','類型',value=>({out:'淡出至 0',in:'從 0 淡入'})[value]??value]]]
  ]){
    const left=[...(x[key]??[])].sort((p,q)=>p.start-q.start),right=[...(y[key]??[])].sort((p,q)=>p.start-q.start);
    for(let i=0;i<Math.max(left.length,right.length);i++)for(const [field,title,suffix] of fields){
      const lv=left[i]?.[field],rv=right[i]?.[field];
      if(lv===rv)continue;
      const fmt=typeof suffix==='function'?suffix:unit(suffix);
      rows.push({
        key:`${key}.${i}.${field}`,
        label:`${label} 第 ${i+1} 段 · ${title}`,
        a:lv==null?'未設定':fmt(lv),
        b:rv==null?'未設定':fmt(rv),
        same:false,
        field:null,
      });
    }
  }
  return rows;
}
function kWeightCoeffs(sr){
  const stage=(type,f0,Q,gainDb=0)=>{
    const w0=2*Math.PI*f0/sr,cw=Math.cos(w0),sw=Math.sin(w0),alpha=sw/(2*Q),A=10**(gainDb/40);
    if(type==='highpass'){const b0=(1+cw)/2,b1=-(1+cw),a0=1+alpha;return {b0:b0/a0,b1:b1/a0,b2:b0/a0,a1:(-2*cw)/a0,a2:(1-alpha)/a0};}
    const sqA=Math.sqrt(A),alS=(sw/2)*Math.sqrt((A+1/A)*(1/.7071-1)+2),s2=2*sqA*alS;
    const b0=A*((A+1)+(A-1)*cw+s2),b1=-2*A*((A-1)+(A+1)*cw),b2=A*((A+1)+(A-1)*cw-s2);
    const a0=(A+1)-(A-1)*cw+s2,a1=2*((A-1)-(A+1)*cw),a2=(A+1)-(A-1)*cw-s2;
    return {b0:b0/a0,b1:b1/a0,b2:b2/a0,a1:a1/a0,a2:a2/a0};
  };
  return [stage('highshelf',Math.min(1682,sr*.42),.7071,4),stage('highpass',Math.min(60,sr*.25),.5)];
}
// ITU-R BS.1770 K-weighted gated loudness so A/B comparisons match human ear loudness even after EQ/de-harshing.
export function comparisonLevels(buffers,matched=true){
  if(!matched)return buffers.map(()=>1);
  const loudness=buffers.map(b=>{
    const sr=b.sampleRate||48000,win=Math.max(1,Math.round(sr*.1)),nCh=b.numberOfChannels,len=b.length;
    if(!len)return 0;
    const [shelf,rlb]=kWeightCoeffs(sr),blocks=Math.ceil(len/win),blockPow=new Float64Array(blocks);
    for(let c=0;c<nCh;c++){
      const data=b.getChannelData(c);
      let s1=0,s2=0,r1=0,r2=0;
      for(let i=0;i<len;i++){
        const x=data[i],y=shelf.b0*x+s1;
        s1=shelf.b1*x-shelf.a1*y+s2;s2=shelf.b2*x-shelf.a2*y;
        const z=rlb.b0*y+r1;
        r1=rlb.b1*y-rlb.a1*z+r2;r2=rlb.b2*y-rlb.a2*z;
        blockPow[Math.floor(i/win)]+=z*z/nCh;
      }
    }
    let absSum=0,absCnt=0,allSum=0;
    for(let bi=0;bi<blocks;bi++){
      const count=Math.min(win,len-bi*win),meanPow=blockPow[bi]/count;
      blockPow[bi]=meanPow;allSum+=meanPow;
      if(meanPow>1e-6){absSum+=meanPow;absCnt++;}
    }
    if(!absCnt)return Math.sqrt(allSum/blocks);
    const relThresh=(absSum/absCnt)*.1;
    let relSum=0,relCnt=0;
    for(let bi=0;bi<blocks;bi++)if(blockPow[bi]>=relThresh){relSum+=blockPow[bi];relCnt++;}
    return Math.sqrt(relCnt?relSum/relCnt:absSum/absCnt);
  });
  const audible=loudness.filter(x=>x>1e-6),target=audible.length?Math.min(...audible):0;
  return loudness.map(x=>x>1e-6&&target?Math.min(1,target/x):1);
}
export function createRecordingAudition({read,defaults,apply,render,run,beforePlay,onEditor=()=>{},onManualEdit=()=>{},getPosition=()=>0,initialB=(_,settings)=>settings}){
  let row=null,slots={},defaultSlots={},cache={},editor='b',busy=false,active=null,timer=null,generation=0,loading=null,url=null,isEnabled=false;
  const pinnedKeys=new Set(),renderedRows=new Map();
  const player=new Audio();player.loop=true;
  const say=text=>$('status').textContent=text;
  function clearRenderedDiffs(){renderedRows.clear();$('differences-body').replaceChildren();$('differences-table').hidden=true;const prune=$('differences-prune');if(prune)prune.hidden=true;}
  function applyDiffEdit(field,slotName,nextVal){
    if(busy||!slots.a||!slots.b)return;
    try{remember();}catch(error){say(error.message);refreshDifferences();return;}
    const target=structuredClone(slots[slotName]);
    field.write(target,nextVal);
    target.volume=recordingVolume(target.volume);
    target.effects=vocalEffects(target.effects);
    pinnedKeys.add(field.key);
    if(active)stop();
    delete cache[slotName];
    slots[slotName]=target;
    onManualEdit(slotName,field.key);
    describe(slotName);
    if(slotName===editor)apply(structuredClone(target));
    refreshDifferences();
  }
  function createSlotCell(field,slotName){
    const td=document.createElement('td');
    td.className='audition-slot-'+slotName;
    if(!field)return {td,control:null,sync(text){td.textContent=text;}};
    const ed=field.editor;
    if(ed.kind==='range'){
      const wrap=document.createElement('div');wrap.className='audition-diff-control';
      const input=document.createElement('input');
      input.className='audition-diff-range';input.type='range';
      input.min=ed.min;input.max=ed.max;input.step=ed.step;
      input.setAttribute('aria-label',`${field.label} (${slotName.toUpperCase()})`);
      const out=document.createElement('output');out.className='audition-diff-value';
      input.addEventListener('input',()=>applyDiffEdit(field,slotName,Number(input.value)));
      wrap.append(input,out);td.append(wrap);
      return {
        td,control:input,
        sync(text,s,disabled){
          const v=String(field.read(s));
          if(input.value!==v)input.value=v;
          out.textContent=text;
          input.disabled=disabled;
        },
      };
    }
    if(ed.kind==='number'){
      const wrap=document.createElement('div');wrap.className='audition-diff-control';
      const input=document.createElement('input');
      input.className='audition-diff-number';input.type='number';
      input.min=ed.min;input.max=ed.max;input.step=ed.step;
      input.setAttribute('aria-label',`${field.label} (${slotName.toUpperCase()})`);
      const out=document.createElement('span');out.className='audition-diff-value';
      const commit=()=>{
        if(input.value==='')return;
        const n=Number(input.value);
        if(!Number.isFinite(n)||n<ed.min||n>ed.max)return;
        applyDiffEdit(field,slotName,n);
      };
      input.addEventListener('input',commit);
      input.addEventListener('change',commit);
      wrap.append(input,out);td.append(wrap);
      return {
        td,control:input,
        sync(text,s,disabled){
          const v=String(field.read(s));
          if(input.value!==v)input.value=v;
          out.textContent=text;
          input.disabled=disabled;
        },
      };
    }
    if(ed.kind==='checkbox'){
      const wrap=document.createElement('label');wrap.className='audition-diff-toggle';
      const input=document.createElement('input');input.type='checkbox';
      const span=document.createElement('span');
      input.addEventListener('change',()=>applyDiffEdit(field,slotName,input.checked));
      wrap.append(input,span);td.append(wrap);
      return {
        td,control:input,
        sync(text,s,disabled){
          const checked=Boolean(field.read(s));
          if(input.checked!==checked)input.checked=checked;
          span.textContent=text;
          input.disabled=disabled;
        },
      };
    }
    const select=document.createElement('select');
    select.className='audition-diff-select';
    select.setAttribute('aria-label',`${field.label} (${slotName.toUpperCase()})`);
    if(ed.kind==='select-grouped'){
      const offOpt=document.createElement('option');offOpt.value='off';offOpt.textContent=specialFxPresets.off.label;
      select.append(offOpt);
      for(const grp of specialFxGroups){
        const og=document.createElement('optgroup');og.label=grp.label;
        for(const id of grp.items){
          const opt=document.createElement('option');opt.value=id;opt.textContent=specialFxPresets[id].label;og.append(opt);
        }
        select.append(og);
      }
    }else{
      const opts=typeof ed.options==='function'?ed.options():ed.options;
      for(const [val,label,isDisabled] of opts){
        const opt=document.createElement('option');opt.value=val;opt.textContent=label;if(isDisabled)opt.disabled=true;
        select.append(opt);
      }
    }
    select.addEventListener('change',()=>applyDiffEdit(field,slotName,select.value));
    td.append(select);
    return {
      td,control:select,
      sync(_text,s,disabled){
        const v=String(field.read(s));
        if(ed.allowLegacy){
          select.querySelectorAll('option[data-legacy="1"]').forEach(o=>{if(o.value!==v)o.remove();});
          if(!Array.from(select.options).some(o=>o.value===v)){
            const opt=document.createElement('option');opt.value=v;opt.dataset.legacy='1';
            opt.textContent=reverbSpaces[v]??v;
            select.append(opt);
          }
        }
        if(select.value!==v)select.value=v;
        select.disabled=disabled;
      },
    };
  }
  function createDiffRow(diff){
    const tr=document.createElement('tr');
    const th=document.createElement('th');th.scope='row';
    const labelWrap=document.createElement('div');labelWrap.className='audition-diff-label-wrap';
    const labelText=document.createElement('span');labelText.textContent=diff.label;
    const sameBadge=document.createElement('span');sameBadge.className='audition-diff-same-badge';sameBadge.textContent='已相同';sameBadge.hidden=true;
    labelWrap.append(labelText,sameBadge);th.append(labelWrap);tr.append(th);
    const a=createSlotCell(diff.field,'a'),b=createSlotCell(diff.field,'b');
    tr.append(a.td,b.td);
    return {tr,sameBadge,cells:{a,b},field:diff.field};
  }
  function showTab(name){editor=name;for(const key of ['a','b']){const current=key===name;$(key+'-tab').setAttribute('aria-selected',String(current));$(key+'-tab').tabIndex=current?0:-1;$(key+'-pane').hidden=!current;$(key+'-edit').setAttribute('aria-pressed',String(current));}$('reset').textContent=`還原 ${name.toUpperCase()} 預設設定`;onEditor(name);refreshDifferences();}
  function refreshDifferences(){
    const tbody=$('differences-body'),pruneBtn=$('differences-prune');
    if(!slots.a||!slots.b){clearRenderedDiffs();$('differences-count').textContent='選取錄音後顯示差異。';return;}
    try{
      const drafts={...slots,[editor]:read()},rows=settingDifferences(drafts.a,drafts.b,{includeBacking:row.mode!=='voice',pinnedKeys});
      const diffCount=rows.filter(r=>!r.same).length,hasSame=rows.some(r=>r.same);
      $('differences-count').textContent=diffCount?`${diffCount} 項不同`:'目前 A／B 設定相同';
      if(pruneBtn)pruneBtn.hidden=!hasSame;
      const keepKeys=new Set(rows.map(r=>r.key));
      for(const [k,entry] of renderedRows){if(!keepKeys.has(k)){entry.tr.remove();renderedRows.delete(k);}}
      for(let i=0;i<rows.length;i++){
        const diff=rows[i];
        let entry=renderedRows.get(diff.key);
        if(!entry){entry=createDiffRow(diff);renderedRows.set(diff.key,entry);}
        const currentAtIdx=tbody.children[i]??null;
        if(entry.tr!==currentAtIdx)tbody.insertBefore(entry.tr,currentAtIdx);
        entry.tr.classList.toggle('is-same',!!diff.same);
        entry.sameBadge.hidden=!diff.same;
        for(const slotName of ['a','b']){
          const slotDisabled=busy||!isEnabled||!!(diff.field?.disabled?.(drafts[slotName]));
          entry.cells[slotName].sync(diff[slotName],drafts[slotName],slotDisabled);
        }
      }
      $('differences-table').hidden=!rows.length;
    }catch(error){clearRenderedDiffs();$('differences-count').textContent=`${editor.toUpperCase()} 組欄位尚未完成：${error.message} 補齊後會繼續顯示差異。`;}
  }
  // Read before switching so even dynamically added regions belong to their own draft.
  // Invalid fields must stay visible instead of being silently lost on a tab change.
  function remember(){if(!slots[editor])return;const next=structuredClone(read());if(JSON.stringify(next)!==JSON.stringify(slots[editor])){if(active)stop();delete cache[editor];slots[editor]=next;describe(editor);}}
  function selectTab(name){remember();if(slots[name])apply(structuredClone(slots[name]));showTab(name);}
  function switchEditor(name){try{selectTab(name);say(`正在調整 ${name.toUpperCase()}，兩組設定各自保留；按試聽才會播放新效果。`);return true;}catch(e){say(e.message);return false;}}
  function stop(){generation++;player.pause();player.removeAttribute('src');player.load();if(url)URL.revokeObjectURL(url);url=null;active=null;clearInterval(timer);timer=null;$('position').textContent='';controls(busy);}
  function invalidate(){stop();cache={};}
  function controls(value=busy){busy=value;const enabled=!!(row?.complete&&row.rawBytes&&row.post?.segments?.length);isEnabled=enabled;$('fields').disabled=busy||!enabled;
    for(const name of ['a','b'])$(name+'-edit').disabled=busy||!enabled;
    $('reset').disabled=busy||!enabled;
    for(const name of ['a','b'])for(const action of ['play','apply'])$(name+'-'+action).disabled=busy||!enabled||!slots[name];
    for(const name of ['a','b']){const button=$(name+'-play');button.setAttribute('aria-pressed',String(active===name));button.textContent=loading===name?`準備 ${name.toUpperCase()}…`:active===name?`● 正在聽 ${name.toUpperCase()}`:`▶ 試聽 ${name.toUpperCase()}`;}
    $('stop').disabled=!active&&!busy;$('mode').disabled=busy||!enabled||row?.mode==='voice';
    if(slots.a&&slots.b){
      for(const entry of renderedRows.values()){
        if(!entry.field)continue;
        for(const slotName of ['a','b']){
          const ctrl=entry.cells[slotName].control;
          if(ctrl)ctrl.disabled=busy||!enabled||!!(entry.field.disabled?.(slots[slotName]));
        }
      }
    }
  }
  function describe(name){const s=slots[name];if(!s){$(name+'-info').textContent='尚未記住設定';return;}const rCount=Object.values(s.effects.rescue??{}).filter(Boolean).length,sfx=s.effects.specialFxBypass?' · 特效暫停':s.effects.specialFx?.type&&s.effects.specialFx.type!=='off'?` · 特效 ${specialFxPresets[s.effects.specialFx.type]?.shortLabel??s.effects.specialFx.type} ${s.effects.specialFx.amount}%`:'';$(name+'-info').textContent=`情緒 ${recordingEmotionLabel(s)} · 低切 ${s.effects.hpfHz??0} Hz · 清亮 ${s.effects.clarity??0}% · 暖厚 ${s.effects.warmth??0}% · 絲滑 ${s.effects.deharsh??0}% · 貼耳 ${s.effects.punch??0}% · 空氣 ${s.effects.air??0}% · 加厚 ${s.effects.doubler??0}% · 讓位 ${s.effects.ducking??0}%${rCount?` · 補救 ${rCount} 項`:''}${sfx} · 殘響 ${s.effects.reverb}% · 回聲 ${s.effects.echo?.amount??0}% · 校正 ${s.delayMs} ms`;}
  function reset(value,{preserve=false}={}){
    // A remix retains the same raw source and timeline: keep the editing session.
    const continuing=preserve&&value?.parentId===row?.id&&slots.a&&slots.b;
    invalidate();row=value;
    if(continuing){apply(structuredClone(slots[editor]));showTab(editor);say('已另存成品，A／B 設定與比較片段保留；還原會回到系統預設。');controls();return;}
    pinnedKeys.clear();
    const settings=value?read():null,base=value?defaults(value):null;
    const slotB=value?structuredClone(initialB(value,settings)):null;
    const presetApplied=!!(value&&JSON.stringify(slotB)!==JSON.stringify(settings));
    slots=value?{a:structuredClone(settings),b:slotB}:{};
    defaultSlots=value?{a:structuredClone(base),b:structuredClone(base)}:{};
    if(presetApplied)apply(structuredClone(slots.b));
    for(const name of ['a','b'])describe(name);showTab('b');$('start').value=0;$('end').value=Math.min(10,value?.sourceSeconds??value?.seconds??10).toFixed(2);$('mode').value=value?.mode==='voice'?'voice':'mix';say(value?(presetApplied?'A 為原始錄音、B 已預設套用「🎧 貼近清唱自然」，可直接按 A／B 比較；滿意後按「重新合成」另存。':'A、B 已帶入相同的錄音設定，可各自調整後比較。預設調整 B；還原按鈕回到系統預設。'):'選取錄音後即可比較。');controls();
  }
  function restoreEditor(){
    if(busy||!defaultSlots[editor])return;
    // Skip reading the draft: restoring must also recover incomplete/invalid fields.
    stop();delete cache[editor];pinnedKeys.clear();slots[editor]=structuredClone(defaultSlots[editor]);
    apply(structuredClone(slots[editor]));describe(editor);showTab(editor);controls();
    say(`已還原 ${editor.toUpperCase()} 系統預設：原音、殘響 0%、回聲 0%、音量 100%、校正 ${slots[editor].delayMs} ms，清理與音準修正關閉；另一組保留。按試聽即可重新比較。`);
  }
  function range(){const start=$('start').value===''?NaN:Number($('start').value),end=$('end').value===''?NaN:Number($('end').value);
    if(!Number.isFinite(start)||!Number.isFinite(end)||start<0||end<=start||end>3600||end-start>30)throw Error('試聽需設定有效起訖，每段最多 30 秒。');return {start,end};}
  function matchGain(){const names=Object.keys(cache),levels=comparisonLevels(names.map(n=>cache[n]),$('match').checked);return levels[names.indexOf(active)]??1;}
  function loadAudio(name,offset){
    active=name;
    // Bake volume matching into the file too; playback has no DSP graph.
    const buffer=cache[name],level=matchGain();
    let output=buffer;
    if(level!==1){output=new AudioBuffer({numberOfChannels:buffer.numberOfChannels,length:buffer.length,sampleRate:buffer.sampleRate});for(let c=0;c<buffer.numberOfChannels;c++){const input=buffer.getChannelData(c),data=output.getChannelData(c);for(let i=0;i<data.length;i++)data[i]=input[i]*level;}}
    const next=URL.createObjectURL(wavBlob(output)),previous=url;url=next;
    player.src=next;player.currentTime=offset%buffer.duration;
    if(previous)URL.revokeObjectURL(previous);
  }
  function play(name){return run(async selected=>{
    if(!slots[name])throw Error('請先記住這組設定。');
    selectTab(name);
    const interval=range(),token=generation,solo=$('mode').value==='voice';
    if(!cache[name]){say(`正在準備 ${name.toUpperCase()} 片段…`);loading=name;controls();try{const audio=await render(selected,slots[name],interval,solo);if(token!==generation)return;cache[name]=audio;}finally{loading=null;controls();}}
    const other=name==='a'?'b':'a';
    if($('match').checked&&slots[other]&&!cache[other]){say(`正在準備 ${other.toUpperCase()} 以對齊 A／B 音量…`);loading=other;controls();try{const audio=await render(selected,slots[other],interval,solo);if(token!==generation)return;cache[other]=audio;}finally{loading=null;controls();}}
    beforePlay();
    if(token!==generation)return;
    const offset=active?player.currentTime:0;
    loadAudio(name,offset);
    try{await player.play();}catch(error){if(token!==generation||error.name==='AbortError')return;stop();throw error;}
    if(token!==generation)return;
    clearInterval(timer);timer=setInterval(()=>{if(active)$('position').textContent=`${active.toUpperCase()} · 原始錄音 ${(interval.start+player.currentTime).toFixed(2)} 秒 · 循環試聽中`;},100);
    say(`正在比較 ${name.toUpperCase()}：${interval.start}～${interval.end} 秒${$('match').checked?' · 近似音量匹配':''}。試聽不另存錄音。`);controls();
  },'post-audition-status');}
  for(const name of ['a','b']){
    $(name+'-tab').addEventListener('click',()=>switchEditor(name));
    $(name+'-edit').addEventListener('click',()=>switchEditor(name));
    $(name+'-tab').addEventListener('keydown',event=>{if(!['ArrowLeft','ArrowRight','Home','End'].includes(event.key))return;event.preventDefault();const next=event.key==='Home'?'a':event.key==='End'?'b':name==='a'?'b':'a';if(switchEditor(next))$(next+'-tab').focus();});
    $(name+'-play').addEventListener('click',()=>play(name));
    $(name+'-apply').addEventListener('click',()=>{if(switchEditor(name))document.getElementById('post-ab-editor').scrollIntoView({block:'start'});});
  }
  $('differences-prune')?.addEventListener('click',()=>{
    if(!slots.a||!slots.b)return;
    for(const [k,entry] of renderedRows){if(entry.sameBadge&&!entry.sameBadge.hidden)pinnedKeys.delete(k);}
    refreshDifferences();
  });
  $('from-playhead').addEventListener('click',()=>{const limit=row.sourceSeconds??row.seconds,start=Math.max(0,Math.min(getPosition(),limit-.1));invalidate();$('start').value=start.toFixed(2);$('end').value=Math.min(limit,start+10).toFixed(2);say(`已選 ${$('start').value}～${$('end').value} 秒，可按 A／B 試聽。`);});
  $('stop').addEventListener('click',()=>{stop();say('比較已停止，A／B 設定仍保留。');});
  $('reset').addEventListener('click',restoreEditor);
  for(const id of ['start','end','mode'])$(id).addEventListener('change',invalidate);
  $('match').addEventListener('change',()=>{
    if(!active)return;
    const other=active==='a'?'b':'a';
    if($('match').checked&&slots[other]&&!cache[other]){void play(active);return;}
    loadAudio(active,player.currentTime);void player.play().catch(error=>{if(error.name!=='AbortError'){stop();say(error.message);}});
  });
  // Delegation includes added/removed regions and preset/reset buttons. Reading drafts
  // here must not invalidate a playing buffer or overwrite the other group's settings.
  for(const event of ['input','change','click'])document.getElementById('post-ab-editor').addEventListener(event,refreshDifferences);
  document.getElementById('post-delay').addEventListener('input',refreshDifferences);
  window.addEventListener('pagehide',stop);
  return {reset,remember,stop,controls,playCurrent:()=>play(editor),playing:()=>!!active,position:()=>active?Number($('start').value)+player.currentTime:null};
}
