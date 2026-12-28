// Cumulative output boundaries. Never feed a mastered file back into the chain.
import {studioMasterPresets} from './recording-scenes.mjs';
import {vocalEffects} from './recording-soften.mjs';

export const stageNames={'1':'基礎校正','2':'人聲修復','3':'音準修正','4':'音色塑造',FX:'創意特效','5':'空間與混音','6':'成品製作'};
export function stageRecipe(stage,settings){
  const n=stage==='FX'?4.5:Number(stage);
  if(!Object.hasOwn(stageNames,stage))throw Error('無效的後製步驟');
  const src=settings.effects, fx={};
  if(n>=2){
    fx.cleanup=src.cleanup;
    fx.hpfHz=src.hpfHz;
    fx.rescue={...src.rescue};
    if(n<3)delete fx.rescue.pitchDrift;
  }
  if(n>=3)fx.pitchCorrection=src.pitchCorrection;
  if(n>=4)for(const k of ['eq','compression','clarity','warmth','deharsh','air','punch','levelMatch'])fx[k]=src[k];
  if(n>=4.5){
    fx.specialFx=src.specialFx;
    fx.specialFxBypass=src.specialFxBypass;
    fx.effectRegions=src.effectRegions?.map(r=>n>=5?r:{...r,reverb:0,echo:0});
  }
  if(n>=5)for(const k of ['reverb','reverbOptions','reverbTone','echo','doubler','ducking','regions','fades'])fx[k]=src[k];
  if(n===6)fx.normalize=src.normalize;
  return {...settings,effects:vocalEffects(fx),softening:n>=4?settings.softening:'off',edit:n===6?settings.edit:{}};
}

export function singerOnly(row){
  return {...row,post:{...row.post,originalVocals:null,originalAudio:null}};
}

// New recipes inherit spaces from the original library. Amounts match the 5% UI grid.
const extra=[
  ['baritone','男聲磁性厚實','studio_warm_gemini',{hpfHz:75,warmth:55,air:20,clarity:15,ducking:25,eq:{low:1,mid:1,high:0}},['muddyBoxy']],
  ['mature','成熟男聲自然','acoustic_folk',{hpfHz:75,warmth:20,air:15,clarity:15,ducking:20,reverb:10},['muddyBoxy','plosives']],
  ['rasp','沙啞嗓音淨化','intimate_clean',{deharsh:20,air:10,warmth:10,ducking:15},['phlegmClean']],
  ['relax','高音緊繃舒緩','studio_silky_gemini',{deharsh:40,air:20,warmth:15,ducking:25},['harshHighs','loudPeaks']],
  ['soft','氣虛弱音補強','intimate_clean',{punch:35,ducking:35,compression:'medium',cleanup:{breath:5}},['weakNotes']],
  ['open','悶聲通透明亮','studio_pop_dry',{clarity:40,air:20,ducking:25,eq:{low:-1,mid:1,high:1}},['muddyBoxy']],
  ['tune','音準自然修復','intimate_clean',{ducking:20},['pitchDrift']],
  ['taiwan','台語經典男聲','classic_oldies',{hpfHz:80,warmth:35,air:20,ducking:25,reverb:17,echo:{amount:7},eq:{low:1,mid:1,high:0}},['plosives']],
  ['soul','台語苦情滄桑','warm_ballad',{warmth:25,deharsh:20,air:15,ducking:20,cleanup:{breath:5},reverb:20},['loudPeaks']],
  ['mandarin','國語抒情金曲','studio_pop',{warmth:15,air:25,deharsh:20,ducking:30,doubler:10,reverb:16},['harshHighs']],
  ['folk','經典民歌','acoustic_folk',{warmth:15,air:15,reverb:9,ducking:15,cleanup:{noise:20,breath:0}},[]],
  ['ktv','KTV 精緻演唱','warm_ballad',{compression:'medium',punch:15,ducking:35,reverb:21,echo:{amount:13}},['loudPeaks','weakNotes']],
  ['master','專業錄音室成品','studio_pop_dry',{clarity:15,air:25,punch:15,ducking:30,reverb:12,echo:{amount:0}},['plosives','loudPeaks']]
];
export const packages=structuredClone(studioMasterPresets);
for(const [i,[id,label,base,overrides,rescues]] of extra.entries()){
  const p=structuredClone(packages[base]);
  for(const [key,value] of Object.entries(overrides)){
    p.effects[key]=typeof value==='object'?{...p.effects[key],...value}:value;
  }
  p.effects.rescue=Object.fromEntries(rescues.map(k=>[k,true]));
  packages[id]={...p,label,group:i<7?'人聲改善':'國台語歌曲'};
}
// Soften overlapping high shelves and parallel compression. Saved renders keep their own settings.
Object.assign(packages.studio_bright_gemini.effects,{clarity:50,air:30,eq:{low:-1,mid:2,high:2}});
Object.assign(packages.kpop_bright.effects,{clarity:40,air:35,eq:{low:-1,mid:2,high:2}});
Object.assign(packages.rock_power.effects,{punch:25,compression:'medium'});
Object.assign(packages.studio_punch_gemini.effects,{punch:55});
for(const k of ['studio_pop','studio_pop_dry','wide_chorus','rock_power','live_concert'])packages[k].effects.ducking=25;

export const intensityLevels={natural:.65,standard:1,strong:1.25};
export function packageSettings(id,level='standard'){
  if(!Object.hasOwn(packages,id)||!Object.hasOwn(intensityLevels,level))throw Error('無效的套餐');
  const p=structuredClone(packages[id]),e=p.effects,f=intensityLevels[level];
  const scaled=(x,step=5)=>Math.min(100,Math.round(x*f/step)*step);
  for(const k of ['clarity','warmth','air','deharsh','punch','doubler','ducking'])if(e[k])e[k]=scaled(e[k]);
  for(const k of ['noise','deess','breath'])if(e.cleanup?.[k])e.cleanup[k]=scaled(e.cleanup[k]);
  for(const k of Object.keys(e.eq))e.eq[k]=Math.round(e.eq[k]*f);
  e.reverb=scaled(e.reverb,1);
  if(e.echo)e.echo.amount=scaled(e.echo.amount,1);
  if(level==='natural'&&e.compression!=='off')e.compression=e.compression==='strong'?'medium':'light';
  e.levelMatch=true;
  return {effects:vocalEffects(e),softening:p.softening??'off'};
}
export function portableSettings(settings){
  const e={...settings.effects};
  for(const k of ['regions','fades','effectRegions','specialFx','specialFxBypass'])delete e[k];
  return {effects:vocalEffects(e),softening:settings.softening,volume:{...settings.volume}};
}
// These locks constrain preset changes only. Manual edits, including resets, stay available.
export function packageLocks(saved={}){
  return Object.fromEntries([1,2,3,4,5,6].map(n=>[n,typeof saved?.[n]==='boolean'?saved[n]:n===1||n===6]));
}
export function applyPackage(current,preset,locks=packageLocks()){
  const old=current.effects,e={...preset.effects};
  const keep=['specialFx','specialFxBypass','regions','fades','effectRegions'];
  if(locks[2])keep.push('cleanup','hpfHz');
  if(locks[3])keep.push('pitchCorrection');
  if(locks[4])keep.push('eq','compression','clarity','warmth','deharsh','punch','air','levelMatch');
  if(locks[5])keep.push('reverb','reverbOptions','reverbTone','echo','doubler','ducking');
  if(locks[6])keep.push('normalize');
  for(const k of keep)e[k]=old[k];
  // The drift toggle lives in rescue but belongs to pitch, independently of the seven repairs.
  e.rescue={...(locks[2]?old:e).rescue,pitchDrift:!!(locks[3]?old:e).rescue?.pitchDrift};
  return {...current,volume:locks[1]?current.volume:preset.volume??current.volume,
    softening:locks[4]?current.softening:preset.softening,effects:vocalEffects(e)};
}

// Advisory thresholds, not a measurement of distortion. Treat a local FX override as a replacement.
export function effectWarnings({effects:e,volume},mixed=true,duration=Infinity){
  const warnings=[];
  if(mixed&&volume?.voice===0&&volume?.backing!==0&&e.normalize)
    warnings.push('backing');
  if(volume?.voice===0)return warnings;
  if((e.clarity||0)>=40&&(e.air||0)>=35&&e.eq?.high>=2)warnings.push('bright');
  if((e.warmth||0)>=45&&e.eq?.low>=2)warnings.push('warm');
  if((e.compression==='strong'&&e.punch>=25)||(e.compression==='medium'&&e.punch>=50))
    warnings.push('compression');
  if(e.pitchCorrection?.amount>0&&!e.specialFxBypass){
    let covered=0,local=false;
    for(const r of e.effectRegions??[]){
      if(!r.specialFx||r.specialFx==='inherit'||r.start>=duration)continue;
      if(r.specialFx==='autotune')local=true;
      covered+=Math.min(r.end,duration)-r.start;
    }
    if(local||(e.specialFx?.type==='autotune'&&covered<duration-1e-6))warnings.push('pitch');
  }
  return warnings;
}
