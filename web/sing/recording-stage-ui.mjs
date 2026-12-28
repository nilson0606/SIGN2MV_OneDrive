import {stageNames,packages,packageSettings,applyPackage,portableSettings,packageLocks,effectWarnings} from './recording-stages.mjs';
import {rescueOptions} from './recording-repair.mjs';
import {recordingVolume} from './recording-mix.mjs';
import {softeningProfile} from './recording-soften.mjs';
import {getLanguage,translateMessage} from './i18n.mjs';

const $=id=>document.getElementById(id);
const storageKey='sign2mv.sing.personal.v1';
const english=()=>getLanguage()==='en';
const say=(zh,en)=>english()?en:zh;
function readLibrary(){
  try{
    const items=JSON.parse(localStorage.getItem(storageKey)||'[]');
    return items.flatMap(item=>{
      try{
        if(typeof item.name!=='string'||!item.name.trim()||typeof item.id!=='string'||!item.id.startsWith('user-'))return [];
        const p=portableSettings(item.settings);
        p.volume=recordingVolume(p.volume);
        p.softening=softeningProfile(p.softening).id;
        return [{name:item.name,id:item.id,settings:p}];
      }catch{return [];}
    });
  }catch{return [];}
}

const cautions={
  bright:['4','④ 清亮、空氣感與高頻 EQ 同時提高，齒音可能更突出。可先降低高頻 EQ。','④ Clarity, air and high EQ can emphasize sibilance. Try lowering high EQ.'],
  warm:['4','④ 暖厚和低頻 EQ 同時提高，低音可能混濁。可先降低低頻 EQ。','④ Warmth and low EQ can sound muddy. Try lowering low EQ.'],
  compression:['4','④ 動態壓縮與平行壓縮同時偏強，強弱起伏可能變小。可先降低貼耳強度。','④ Compression and parallel compression can flatten dynamics. Try reducing punch.'],
  pitch:['3 FX','③ 手動修音和電音會先後作用。若想保留自然轉音，可暫停 FX 比較。','③ Manual tuning and Auto-Tune run in sequence. Bypass FX to compare pitch slides.'],
  backing:['1 6','① 人聲已靜音，⑥ 響度標準化可能改變伴奏音量。要保留原音量，可關閉標準化。','① The vocal is muted. Disable normalization in step 6 to preserve the backing level.']
};

export function createPackageMenu({read,apply,stop}){
  const select=$('post-master-preset'),level=$('mix-intensity');
  const message=$('mix-message'),summary=$('post-master-status');
  const slot=()=>$('post-ab-editor').dataset.slot;
  const selection=new Map();
  const locks={a:packageLocks(),b:packageLocks()};
  const switches=[...$('mix-locks').querySelectorAll('input[data-lock]')];
  const warningLists=new Map();
  let currentRow=null,visibleSlot='b',warningKey='';
  for(const bar of document.querySelectorAll('.stage-tools')){
    const n=bar.dataset.stage;
    if(n!=='FX'){
      const label=document.createElement('label'),box=document.createElement('input');
      label.className='step-lock';box.type='checkbox';box.dataset.lock=n;
      label.append(box,say('套用套餐時保留','Preserve when applying presets')+' · '+translateMessage(switches[Number(n)-1].parentElement.textContent));
      bar.parentElement.prepend(label);switches.push(box);
    }
    const list=document.createElement('ul');
    list.className='step-caution';list.hidden=true;list.setAttribute('aria-live','polite');
    bar.before(list);warningLists.set(n,list);
  }
  function syncLocks(){
    for(const box of switches)box.checked=locks[visibleSlot][box.dataset.lock];
  }
  function setLock(name,n,value){
    if(!n)return;
    locks[name][n]=value;
    if(name===visibleSlot){
      syncLocks();$('mix-applied').textContent='';
    }
  }
  for(const box of switches)box.addEventListener('change',()=>setLock(visibleSlot,box.dataset.lock,box.checked));
  function manualEdit(name,key){
    const field=key.split('.')[0];
    const n=field==='volume'?1:key==='rescue.pitchDrift'||field==='pitch'?3:
      ['cleanup','rescue','hpfHz'].includes(field)?2:
      ['eq','emotion','compression','softening','clarity','warmth','deharsh','air','punch'].includes(field)?4:
      ['reverb','reverbOptions','reverbTone','echo','ducking','doubler'].includes(field)?5:
      field==='normalize'?6:null;
    setLock(name,n,true);
  }
  function updateWarnings(effects){
    const codes=currentRow&&effects?effectWarnings({
      effects,volume:{voice:Number($('post-voice-level').value),backing:Number($('post-backing-level').value)}
    },currentRow.mode==='mix',currentRow.sourceSeconds??currentRow.seconds):[];
    const key=getLanguage()+codes.join(',');
    if(key===warningKey)return;
    warningKey=key;
    const panel=$('mix-warnings'),all=panel.querySelector('ul');
    function fill(list,items){
      list.replaceChildren(...items.map(code=>{
        const li=document.createElement('li'),[,zh,en]=cautions[code];
        li.textContent=say(zh,en);return li;
      }));
      list.hidden=!items.length;
    }
    fill(all,codes);panel.hidden=!codes.length;
    for(const [n,list] of warningLists)fill(list,codes.filter(code=>cautions[code][0].split(' ').includes(n)));
  }
  let library=readLibrary(),editable=false;
  const chosen=()=>library.find(item=>item.id===select.value);
  function build(){
    select.length=1;
    const groups=new Map();
    function add(group,label,id){
      if(!groups.has(group)){
        const el=document.createElement('optgroup');el.label=translateMessage(group);
        groups.set(group,el);select.append(el);
      }
      groups.get(group).append(new Option(label,id));
    }
    for(const item of library)add('我的套餐',item.name,item.id);
    for(const [id,p] of Object.entries(packages)){
      const label=id==='original'?'原音基準':p.label.replace(/（Gemini · .+）/,'');
      add(p.group??'錄音室與曲風',translateMessage(label),id);
    }
  }
  function controls(enabled=editable){
    editable=enabled;
    for(const id of ['post-master-preset','mix-locks','mix-name','mix-save','mix-listen'])$(id).disabled=!enabled;
    for(const box of switches)box.disabled=!enabled;
    $('mix-remove').disabled=!enabled||!chosen();
    level.disabled=!enabled||!!chosen()||select.value==='original';
    $('mix-apply').disabled=!enabled||!select.value;
  }
  function reset(row){
    selection.clear();message.textContent='';$('mix-name').value='';
    currentRow=row;
    for(const key of ['a','b']){
      locks[key]=packageLocks(row?.postPackageLocks);
      if(row?.vocalEffects&&!row.postPackageLocks){
        const e=row.vocalEffects;
        locks[key][2]=!!(e.cleanup||e.hpfHz||Object.entries(e.rescue??{}).some(([k,v])=>k!=='pitchDrift'&&v));
        locks[key][3]=!!(e.pitchCorrection||e.rescue?.pitchDrift);
      }
    }
    if(row&&!row.vocalEffects&&(!row.vocalSoftening?.strength||row.vocalSoftening.strength==='off')){
      selection.set('b',{id:'intimate_clean',level:'standard'});
    }
  }
  function show(name){
    const s=selection.get(name);
    select.value=s?.id??'';level.value=s?.level??'standard';
    visibleSlot=name;syncLocks();$('mix-applied').textContent='';
    try{updateWarnings(read().effects);}catch{updateWarnings(null);}
    controls();
  }
  function describe(e){
    updateWarnings(e);
    const names=rescueOptions.filter(x=>e.rescue?.[x.key]).map(x=>translateMessage(x.tag));
    const vals=[e.cleanup?.noise,e.pitchCorrection?.amount,e.air,e.ducking,e.reverb,e.echo?.amount];
    const labels=english()?['Noise','Pitch','Air','Ducking','Reverb','Echo']:['降噪','修音','空氣','讓位','殘響','回聲'];
    summary.textContent=say('目前設定　','Current settings   ')+vals.map((v,i)=>labels[i]+' '+(v||0)+'%').concat(names).join(' · ');
  }
  function choose(){
    const id=select.value;
    if(!id){selection.delete(slot());$('mix-applied').textContent='';controls();return;}
    try{
      const p=chosen()?.settings??packageSettings(id,level.value);
      const current=read(),protectedSteps=locks[slot()];
      const next=applyPackage(current,p,protectedSteps);
      const upgraded=!current.effects.levelMatch&&!!next.effects.levelMatch;
      const volumeAdjusted=next.volume.voice!==100||(currentRow?.mode!=='voice'&&next.volume.backing!==100);
      stop();apply(next);
      selection.set(slot(),{id,level:level.value});
      const included=[1,2,3,4,5,6].filter(n=>!protectedSteps[n]&&(n!==1||p.volume));
      const marks=included.map(n=>'①②③④⑤⑥'[n-1]).join(' ');
      let note=marks?say('已帶入步驟　','Applied to steps   ')+marks:
        say('可套用的步驟都已鎖定，保留目前設定。','All applicable steps are protected. Current settings kept.');
      if(upgraded&&volumeAdjusted)note+='　'+say('新版套餐不再壓低配樂，建議把 ① 的音量調回 100% 後再試聽。','Updated presets no longer attenuate the backing track. Consider resetting step ① volumes to 100% before previewing.');
      $('mix-applied').textContent=note;
      controls();
      $('post-ab-editor').dispatchEvent(new Event('change',{bubbles:true}));
    }catch(e){summary.textContent=e.message;}
  }
  function persist(items){
    localStorage.setItem(storageKey,JSON.stringify(items));
    library=items;build();
  }
  select.addEventListener('change',choose);
  level.addEventListener('change',choose);
  $('mix-apply').addEventListener('click',choose);
  for(const n of [1,2,3,4,5,6]){
    const noteEdit=event=>{
      const input=event.target;
      if(!input.matches('input,select')||!input.id||input.id==='remix-delay'||input.id.startsWith('post-edit-'))return;
      setLock(slot(),n,true);
    };
    for(const event of ['input','change'])$('mix-step-'+n).addEventListener(event,noteEdit);
  }
  $('post-rescue-reset').addEventListener('click',()=>setLock(slot(),2,true));
  $('mix-save').addEventListener('click',()=>{
    try{
      const name=$('mix-name').value.trim();
      if(!name)throw Error(say('請先輸入套餐名稱。','Enter a preset name.'));
      const latest=readLibrary();
      if(latest.some(p=>p.name===name))throw Error(say('名稱已存在，請換一個名稱。','This name is already used.'));
      const item={id:'user-'+crypto.randomUUID(),name,settings:portableSettings(read())};
      persist([...latest,item]);
      selection.set(slot(),{id:item.id,level:'standard'});show(slot());
      $('mix-name').value='';message.textContent=say('已儲存套餐　','Saved   ')+name;
    }catch(e){message.textContent=e.message;}
  });
  $('mix-remove').addEventListener('click',()=>{
    const p=chosen();if(!p||!confirm(say('刪除個人套餐「','Delete preset “')+p.name+say('」？','”?')))return;
    try{
      persist(readLibrary().filter(i=>i.id!==p.id));
      for(const [k,s] of selection)if(s.id===p.id)selection.delete(k);
      show(slot());message.textContent=say('已刪除套餐，目前設定保留。','Preset removed. Current settings retained.');
    }catch(e){message.textContent=e.message;}
  });
  $('mix-back').addEventListener('click',()=>{
    select.scrollIntoView({block:'center'});select.focus({preventScroll:true});
  });
  $('mix-listen').addEventListener('click',()=>{
    const panel=$('mix-step-6'),tools=panel.querySelector('.stage-tools');
    panel.open=true;
    const mode=tools.querySelector('select');
    if(!mode.disabled)mode.value='mix';
    tools.scrollIntoView({block:'center'});
    tools.querySelector('[data-stage-play]').click();
  });
  build();controls();
  return {reset,show,describe,controls,manualEdit,updateWarnings,
    protectedSteps:()=>({...locks[slot()]}),
    clear(){selection.delete(slot());locks[slot()]=packageLocks();show(slot());}};
}

// The last rendered WAV can be downloaded without running the worker a second time.
export function createStagePlayer({run,settings,render,beforePlay}){
  const bars=[...document.querySelectorAll('.stage-tools')],audio=document.createElement('audio');
  audio.controls=true;audio.preload='metadata';
  audio.addEventListener('play',beforePlay);
  let last=null;
  $('post-ab-editor').addEventListener('input',event=>{
    if(last&&!event.target.closest('.stage-tools,.post-master-card,.step-lock')){
      audio.pause();
      $('stage-status-'+last.stage).textContent=say('設定已變更，按試聽更新音檔。','Settings changed. Preview again to update the audio.');
    }
  });
  function clear(){
    audio.pause();audio.removeAttribute('src');audio.load();audio.remove();
    if(last)URL.revokeObjectURL(last.url);
    last=null;
    for(const bar of bars)bar.querySelector('p').textContent='';
  }
  function controls(row,enabled){
    for(const bar of bars){
      const mode=bar.querySelector('select');
      if(row?.mode==='voice')mode.value='voice';
      mode.disabled=!enabled||row?.mode==='voice';
      for(const button of bar.querySelectorAll('button'))button.disabled=!enabled;
    }
  }
  function reset(row){
    clear();
    for(const bar of bars)bar.querySelector('select').value=row?.mode==='voice'?'voice':'mix';
  }
  for(const bar of bars){
    const stage=bar.dataset.stage,mode=bar.querySelector('select'),note=bar.querySelector('p');
    mode.addEventListener('change',()=>{if(last?.stage===stage)clear();});
    function output(download){
      return run(async row=>{
        beforePlay();audio.pause();
        const solo=mode.value==='voice',draft=settings(stage);
        const group=$('post-ab-editor').dataset.slot.toUpperCase();
        const key=JSON.stringify([row.id,stage,solo,draft]);
        const title=group+' · '+stage+' '+translateMessage(stageNames[stage])+' · '+mode.selectedOptions[0].textContent;
        if(last?.key!==key){
          clear();note.textContent=say('正在合成　','Rendering   ')+title;
          const {blob,duration}=await render(row,draft,solo,text=>note.textContent=text);
          last={key,stage,blob,duration,url:URL.createObjectURL(blob),start:draft.edit?.start??0};
          audio.src=last.url;bar.append(audio);
        }
        if(download){
          const a=document.createElement('a');
          a.href=URL.createObjectURL(last.blob);
          a.download=row.title.replace(/[\\/:*?"<>|]/g,'_').slice(0,90)+'-'+title.replaceAll(' · ','-')+'.wav';
          a.click();setTimeout(()=>URL.revokeObjectURL(a.href),60000);
          note.textContent=say('已開始下載　','Download started   ')+title;
        }else{
          note.textContent=say('試聽版本　','Preview   ')+title;
          audio.currentTime=0;await audio.play();
        }
      },'stage-status-'+stage);
    }
    bar.querySelector('[data-stage-play]').addEventListener('click',()=>output(false));
    bar.querySelector('[data-stage-wav]').addEventListener('click',()=>output(true));
  }
  window.addEventListener('pagehide',clear);
  function finalOutput(row,draft){
    const key=JSON.stringify([row.id,'6',row.mode==='voice',draft]);
    return last?.key===key?{blob:last.blob,duration:last.duration}:null;
  }
  return {controls,reset,clear,finalOutput,position:()=>last?last.start+audio.currentTime:null};
}
