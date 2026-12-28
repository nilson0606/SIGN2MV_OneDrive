// Editing starting points, never effects applied during capture or archive migration.
// Still written with each capture; it no longer selects a starting point (see initialRecordingEffects).
export const recordingSceneDefaultsVersion='hall-echo-v1';
const sceneFilenameLabels={intimate:'貼近耳邊',acoustic:'木吉他',hall:'大廳一般流行',pop:'明亮流行',ballad:'大廳慢板抒情',sacred:'教堂',concert:'演唱會舞台',dream:'夢幻',custom:'自訂'};
export function recordingSceneSuffix(meta){
  // Only explicitly saved new metadata opts in; old names are never inferred retroactively.
  // 'none' (no reverb, no echo) is deliberately absent: a dry copy gets no scene in its name.
  const saved=meta.postScene;
  return saved?.version===1&&Object.hasOwn(sceneFilenameLabels,saved.id)?`情境_${sceneFilenameLabels[saved.id]}`:'';
}
const echo=(amount=0,timeMs=300,repeats=3,feedback=40,pingPong=false)=>({amount,timeMs,repeats,feedback,pingPong});
const scene=(label,space,reverb,decay,preDelayMs,brightness,width,delay=echo())=>({label,effects:{reverb,reverbOptions:{space,decay,preDelayMs},reverbTone:{brightness,width},echo:delay}});
export const recordingScenes={
  // The default: reverb and echo off. The hall shape stays so raising the slider gives the hall sound.
  none:scene('不加殘響與回聲（預設）','hall',0,1.8,25,0,100),
  intimate:scene('錄音室 · 貼近乾爽','studio',12,.4,8,-5,65),
  acoustic:scene('房間 · 自然木吉他','room',16,.6,12,0,80),
  pop:scene('板式 · 明亮流行（推薦）','plate',20,1.2,20,12,95,echo(8,320,2,35,false)),
  hall:scene('大廳 · 溫暖抒情','hall',24,2.0,28,-8,100,echo(10,360,2,35,true)),
  sacred:scene('教堂 · 莊嚴長尾','church',26,4.2,55,-15,100),
  dream:scene('夢幻 · 空靈回聲','dream',30,3.6,75,5,100,echo(12,520,3,30,true)),
};
export function defaultRecordingEffects(){return {...structuredClone(recordingScenes.none.effects),levelMatch:true};}
export function initialRecordingEffects(row){
  // Saved settings win; every recording without them, new or old, starts dry.
  return row?.vocalEffects?structuredClone(row.vocalEffects):defaultRecordingEffects();
}
export function matchingRecordingScene(value){
  return Object.entries(recordingScenes).find(([,s])=>{
    const p=s.effects;
    return value.reverb===p.reverb
      &&['space','decay','preDelayMs'].every(k=>value.reverbOptions?.[k]===p.reverbOptions[k])
      &&(value.reverbTone?.brightness??0)===p.reverbTone.brightness
      &&(value.reverbTone?.width??100)===p.reverbTone.width
      &&Object.entries(p.echo).every(([k,v])=>(value.echo?.[k]??echo()[k])===v);
  })?.[0]??'';
}

// Curated tonal presets with clearly audible separation; legacy emotion names stay supported in saved files.
const emotion=(label,help,low,mid,high,compression='off',softening='off')=>({label,help,eq:{low,mid,high},compression,softening});
export const recordingEmotions={
  original:emotion('原音','不額外調整音色：EQ 歸零與壓縮關閉；其餘效果保留。',0,0,0),
  warm:emotion('溫暖厚實','加強低頻厚度並輕度穩住人聲，減緩單薄與刺耳感。',3,0,-2,'light'),
  bright:emotion('清新明亮','提升清晰度與高頻空氣透亮，讓聲音從伴奏裡浮出來。',-1,2,3,'light'),
  pop:emotion('流行突出（推薦）','增強存在感並中度穩定大小聲，最接近商發流行人聲比例。',1,3,2,'medium'),
  dreamy:emotion('夢幻柔和','柔和收斂中高頻銳度，搭配夢幻／大廳殘響特別耐聽。',0,-2,-3,'light','light'),
  live:emotion('現場強烈','強穩壓縮與咬字亮度，副歌飆高音不破音、小聲字句也清楚。',2,3,2,'strong'),
};
const legacyEmotionLabels={
  intimate:'溫柔親密',sweet:'甜蜜幸福',sincere:'深情真摯',nostalgic:'思念懷舊',
  lonely:'孤單落寞',fragile:'悲傷脆弱',calm:'釋懷平靜',resolute:'堅定振奮',passionate:'激昂奔放',
};
export function matchingRecordingEmotion({effects={},softening='off'}={}){
  return Object.entries(recordingEmotions).find(([,p])=>p.softening===softening
    &&p.compression===(effects.compression??'off')
    &&['low','mid','high'].every(k=>p.eq[k]===(effects.eq?.[k]??0)))?.[0]??'custom';
}
export function recordingEmotionLabel(settings){
  const id=matchingRecordingEmotion(settings);
  return recordingEmotions[id]?.label??legacyEmotionLabels[id]??'自訂音色';
}
export function recordingEmotionSuffix(meta){
  const saved=meta.postEmotion;
  if(saved?.version!==1||saved.id==='original')return '';
  const label=saved.id==='custom'?'自訂音色':(recordingEmotions[saved.id]?.label??legacyEmotionLabels[saved.id]);
  return label?`情緒_${label}`:'';
}

// One-click complete studio chains built from real tested DSP modules.
export const studioMasterPresets={
  original:{
    label:'原音還原（全部關閉）',
    help:'關閉所有清理、低切、空氣感、加厚、讓位、EQ、壓縮、殘響與響度標準化，回到乾淨原始收音。',
    effects:{
      hpfHz:0,cleanup:{noise:0,deess:0,deessHz:6000,breath:0},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:0,mid:0,high:0},air:0,compression:'off',doubler:0,ducking:0,
      reverb:0,reverbOptions:{space:'hall',decay:1.8,preDelayMs:25},reverbTone:{brightness:0,width:100},
      echo:echo(),normalize:false,
    },
    softening:'off',
  },
  intimate_clean:{
    label:'🎧 貼近清唱自然（預設）',
    help:'保留最大自然動態與原音色，只做 80 Hz 低切、輕微清理底噪與短尾錄音室空間，不加多餘修飾。',
    effects:{
      hpfHz:80,cleanup:{noise:30,deess:25,deessHz:6000,breath:15},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:1,mid:0,high:1},air:20,compression:'light',doubler:0,ducking:0,
      reverb:10,reverbOptions:{space:'studio',decay:.4,preDelayMs:8},reverbTone:{brightness:-5,width:65},
      echo:echo(),normalize:true,
    },
    softening:'off',
  },
  studio_pop:{
    label:'✨ 錄音室清晰流行（推薦）',
    help:'90 Hz 低切＋有效去噪與齒音＋中度穩態壓縮＋高頻空氣感＋板式殘響與響度標準化，一鍵最有感。',
    effects:{
      hpfHz:90,cleanup:{noise:35,deess:35,deessHz:6000,breath:25},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:1,mid:2,high:2},air:40,compression:'medium',doubler:15,ducking:0,
      reverb:18,reverbOptions:{space:'plate',decay:1.2,preDelayMs:18},reverbTone:{brightness:10,width:95},
      echo:echo(8,320,2,35,false),normalize:true,
    },
    softening:'off',
  },
  studio_pop_dry:{
    label:'🎙️ 錄音室清晰乾爽（低殘響／微回聲）',
    help:'沿用「錄音室清晰流行」的人聲清理、低切、空氣感、中度壓縮與響度標準化，但把殘響收斂至 9%／0.7 秒、回聲降至 3%（1 次），聽起來更貼耳乾爽。',
    effects:{
      hpfHz:90,cleanup:{noise:35,deess:35,deessHz:6000,breath:25},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:1,mid:2,high:2},air:40,compression:'medium',doubler:10,ducking:0,
      reverb:9,reverbOptions:{space:'plate',decay:.7,preDelayMs:14},reverbTone:{brightness:6,width:85},
      echo:echo(3,300,1,30,false),normalize:true,
    },
    softening:'off',
  },
  studio_bright_gemini:{
    label:'💎 錄音室清亮（Gemini · 消悶通透＋高頻激勵）',
    help:'110 Hz 低切＋280 Hz 消悶去桶音＋3.6 kHz 臨場咬字提亮＋高頻專屬諧波激勵（清亮 80%）＋7.5 kHz 分頻齒音保護＋50% 空氣感＋短板式亮澤殘響，明顯打開悶音、通透不刺耳。',
    effects:{
      hpfHz:110,cleanup:{noise:40,deess:25,deessHz:7500,breath:25},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:-1,mid:2,high:4},clarity:80,air:50,compression:'medium',doubler:0,ducking:0,
      reverb:10,reverbOptions:{space:'plate',decay:.8,preDelayMs:18},reverbTone:{brightness:25,width:90},
      echo:echo(4,300,1,30,false),normalize:true,
    },
    softening:'off',
  },
  studio_warm_gemini:{
    label:'🔥 錄音室磁厚溫暖（Gemini · 真空管暖厚／極乾爽）',
    help:'85 Hz 低切＋185 Hz 貼耳胸腔共鳴＋偶次諧波真空管暖飽＋2.9 kHz 去鼻音尖刺（暖厚 80%）＋極短 5% 錄音室空間、零回聲，單薄或偏尖人聲立刻變磁性耐聽。',
    effects:{
      hpfHz:85,cleanup:{noise:35,deess:30,deessHz:6500,breath:25},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:1,mid:1,high:0},warmth:80,air:20,compression:'medium',doubler:0,ducking:0,
      reverb:5,reverbOptions:{space:'studio',decay:.4,preDelayMs:8},reverbTone:{brightness:-10,width:75},
      echo:echo(),normalize:true,
    },
    softening:'off',
  },
  studio_punch_gemini:{
    label:'⚡ 現代貼耳流行（Gemini · 平行壓縮＋隱形微立體）',
    help:'100 Hz 低切＋NY 平行重壓提細節＋19／29 ms 隱形微立體寬度（貼耳 75%）＋輕度清亮 35%＋極短 6% 房間反射、零回聲，小聲氣音與轉音清楚浮在最前排。',
    effects:{
      hpfHz:100,cleanup:{noise:35,deess:30,deessHz:7000,breath:20},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:0,mid:2,high:2},clarity:35,punch:75,air:35,compression:'light',doubler:0,ducking:0,
      reverb:6,reverbOptions:{space:'room',decay:.45,preDelayMs:12},reverbTone:{brightness:10,width:85},
      echo:echo(),normalize:true,
    },
    softening:'off',
  },
  studio_silky_gemini:{
    label:'🫧 絲滑耐聽高音（Gemini · 去刺耳絲絨／零回聲）',
    help:'95 Hz 低切＋3.1 kHz 動態消刺柔化（絲滑 80%）＋220 Hz 絲絨厚度＋11 kHz 細膩高音空氣感（空氣 40%）＋去齒音 40%＋極短 5% 房間反射、零回聲，尖亮高音不刺耳、長時間聽更滑順。',
    effects:{
      hpfHz:95,cleanup:{noise:35,deess:40,deessHz:7250,breath:25},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:1,mid:-1,high:1},warmth:25,deharsh:80,air:40,compression:'light',doubler:0,ducking:0,
      reverb:5,reverbOptions:{space:'room',decay:.45,preDelayMs:10},reverbTone:{brightness:-5,width:65},
      echo:echo(),normalize:true,
    },
    softening:'off',
  },
  warm_ballad:{
    label:'🌙 溫暖抒情大廳',
    help:'80 Hz 低切＋低頻微增厚＋輕度溫潤壓縮＋250 Hz 潔淨大廳長尾＋左右細微回聲，適合慢歌翻唱。',
    effects:{
      hpfHz:80,cleanup:{noise:35,deess:30,deessHz:6000,breath:20},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:2,mid:1,high:0},air:25,compression:'light',doubler:10,ducking:0,
      reverb:24,reverbOptions:{space:'hall',decay:2.0,preDelayMs:28},reverbTone:{brightness:-8,width:100},
      echo:echo(10,360,2,35,true),normalize:true,
    },
    softening:'off',
  },
  wide_chorus:{
    label:'🎤 副歌寬廣立體',
    help:'100 Hz 低切＋強穩壓縮＋雙軌立體加厚＋高空氣感，副歌與高音段落特別飽滿開闊。',
    effects:{
      hpfHz:100,cleanup:{noise:35,deess:40,deessHz:6000,breath:30},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:0,mid:3,high:2},air:45,compression:'strong',doubler:40,ducking:0,
      reverb:22,reverbOptions:{space:'hall',decay:2.2,preDelayMs:30},reverbTone:{brightness:5,width:100},
      echo:echo(12,350,3,35,true),normalize:true,
    },
    softening:'off',
  },  // [2026-12-10] Claude: ten more one-click chains, by genre and venue (same controls as above, no special FX).
  acoustic_folk:{
    label:'🪕 木吉他民謠（自然溫暖房間）',
    help:'80 Hz 低切＋輕度去噪並保留換氣聲＋磁厚 30% 與 25% 空氣感＋輕度壓縮＋0.6 秒自然房間殘響、零回聲，像在溫暖小房間裡抱著木吉他自彈自唱。',
    effects:{
      hpfHz:80,cleanup:{noise:30,deess:25,deessHz:6000,breath:5},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:1,mid:0,high:1},warmth:30,air:25,compression:'light',doubler:0,ducking:0,
      reverb:14,reverbOptions:{space:'room',decay:.6,preDelayMs:12},reverbTone:{brightness:0,width:80},
      echo:echo(),normalize:true,
    },
    softening:'off',
  },
  rnb_smooth:{
    label:'🍷 R&B 絲滑慵懶（轉音細膩）',
    help:'90 Hz 低切＋低頻 +2 dB＋絲滑去刺耳 40%＋磁厚 35%＋平行壓縮 40% 讓轉音細節浮出＋40% 空氣感＋中度壓縮＋1.4 秒板式殘響與左右細微回聲，慵懶滑順又清楚。',
    effects:{
      hpfHz:90,cleanup:{noise:35,deess:35,deessHz:7000,breath:10},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:2,mid:-1,high:2},warmth:35,deharsh:40,punch:40,air:40,compression:'medium',doubler:10,ducking:0,
      reverb:16,reverbOptions:{space:'plate',decay:1.4,preDelayMs:22},reverbTone:{brightness:-5,width:90},
      echo:echo(6,380,2,30,true),normalize:true,
    },
    softening:'off',
  },
  rock_power:{
    label:'🤘 搖滾力度（中頻咬字＋強壓）',
    help:'110 Hz 低切＋中頻 +4 dB 咬字存在感＋清亮 40%＋平行壓縮 50%＋強穩壓縮＋25% 雙軌加厚＋短房間反射與 140 ms 單次回彈，樂團伴奏再大聲也站得出來。',
    effects:{
      hpfHz:110,cleanup:{noise:35,deess:30,deessHz:6500,breath:30},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:0,mid:4,high:2},clarity:40,punch:50,air:20,compression:'strong',doubler:25,ducking:0,
      reverb:12,reverbOptions:{space:'room',decay:.8,preDelayMs:10},reverbTone:{brightness:10,width:90},
      echo:echo(5,140,1,20,false),normalize:true,
    },
    softening:'off',
  },
  jazz_lounge:{
    label:'🎷 爵士酒館（溫潤低調）',
    help:'75 Hz 低切＋低頻 +2 dB、高頻 -1 dB 收斂亮度＋磁厚 50%＋絲滑 30%＋輕度壓縮保留大小聲起伏＋1.0 秒偏暗房間殘響、零回聲，像在昏黃小酒館貼著麥克風輕唱。',
    effects:{
      hpfHz:75,cleanup:{noise:30,deess:25,deessHz:6000,breath:5},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:2,mid:0,high:-1},warmth:50,deharsh:30,air:15,compression:'light',doubler:0,ducking:0,
      reverb:16,reverbOptions:{space:'room',decay:1,preDelayMs:15},reverbTone:{brightness:-15,width:80},
      echo:echo(),normalize:true,
    },
    softening:'off',
  },
  kpop_bright:{
    label:'🌟 韓系偶像亮麗（高光澤＋厚雙軌）',
    help:'120 Hz 低切＋高頻 +4 dB＋清亮 60%＋60% 空氣感＋強穩壓縮＋35% 雙軌加厚＋明亮短板式殘響與左右回聲，乾淨閃亮、副歌厚實的偶像流行聲線。',
    effects:{
      hpfHz:120,cleanup:{noise:40,deess:40,deessHz:7500,breath:30},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:-1,mid:2,high:4},clarity:60,air:60,compression:'strong',doubler:35,ducking:0,
      reverb:14,reverbOptions:{space:'plate',decay:1,preDelayMs:16},reverbTone:{brightness:20,width:100},
      echo:echo(6,280,2,30,true),normalize:true,
    },
    softening:'off',
  },
  late_night:{
    label:'🕯️ 深夜情歌（近距離氣音）',
    help:'85 Hz 低切＋保留氣音與換氣聲＋磁厚 40%＋絲滑去刺耳 50%＋中度壓縮讓小聲字句清楚＋2.4 秒偏暗大廳長尾與左右細微回聲，像在耳邊輕聲唱。',
    effects:{
      hpfHz:85,cleanup:{noise:35,deess:35,deessHz:6500,breath:0},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:2,mid:-1,high:1},warmth:40,deharsh:50,air:35,compression:'medium',doubler:0,ducking:0,
      reverb:18,reverbOptions:{space:'hall',decay:2.4,preDelayMs:35},reverbTone:{brightness:-12,width:100},
      echo:echo(6,420,2,30,true),normalize:true,
    },
    softening:'off',
  },
  classic_oldies:{
    label:'📼 經典老歌（懷舊溫潤＋老式回音）',
    help:'90 Hz 低切＋中頻 +2 dB、高頻 -2 dB 的老唱片頻響＋磁厚 45%＋中度壓縮＋1.6 秒偏暗板式殘響＋280 ms 三次老式回音，重現八〇年代錄音室與 KTV 經典味道。',
    effects:{
      hpfHz:90,cleanup:{noise:30,deess:30,deessHz:6000,breath:20},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:1,mid:2,high:-2},warmth:45,air:10,compression:'medium',doubler:0,ducking:0,
      reverb:22,reverbOptions:{space:'plate',decay:1.6,preDelayMs:30},reverbTone:{brightness:-20,width:85},
      echo:echo(10,280,3,35,false),normalize:true,
    },
    softening:'off',
  },
  live_concert:{
    label:'🏟️ 演唱會現場（大舞台）',
    help:'100 Hz 低切＋中頻 +3 dB＋清亮 30%＋平行壓縮 30%＋強穩壓縮＋15% 雙軌＋2.8 秒大廳長尾與 380 ms 左右回聲，像站在大舞台上對著全場唱。',
    effects:{
      hpfHz:100,cleanup:{noise:35,deess:35,deessHz:6500,breath:25},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:1,mid:3,high:2},clarity:30,punch:30,air:35,compression:'strong',doubler:15,ducking:0,
      reverb:28,reverbOptions:{space:'hall',decay:2.8,preDelayMs:40},reverbTone:{brightness:0,width:100},
      echo:echo(10,380,2,30,true),normalize:true,
    },
    softening:'off',
  },
  church_choir:{
    label:'⛪ 聖詩詩班（教堂長尾）',
    help:'90 Hz 低切＋絲滑 30% 柔化高音＋30% 空氣感＋輕度壓縮＋20% 雙軌加厚＋4.5 秒教堂長尾、60 ms 預延遲保留咬字，適合詩歌與莊嚴抒情。',
    effects:{
      hpfHz:90,cleanup:{noise:30,deess:30,deessHz:6000,breath:20},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:0,mid:1,high:1},deharsh:30,air:30,compression:'light',doubler:20,ducking:0,
      reverb:30,reverbOptions:{space:'church',decay:4.5,preDelayMs:60},reverbTone:{brightness:-10,width:100},
      echo:echo(),normalize:true,
    },
    softening:'off',
  },
  dream_pop:{
    label:'☁️ 夢幻流行（空靈漂浮）',
    help:'100 Hz 低切＋中頻 -1 dB、高頻 +3 dB＋55% 空氣感＋絲滑 40%＋中度壓縮＋30% 雙軌加厚＋3.6 秒夢幻空間與 520 ms 左右三次回聲，歌聲輕飄飄地浮在伴奏上。',
    effects:{
      hpfHz:100,cleanup:{noise:35,deess:35,deessHz:7000,breath:20},
      pitchCorrection:{amount:0,target:'chromatic',speedMs:120,preserveVibrato:true},
      eq:{low:0,mid:-1,high:3},deharsh:40,air:55,compression:'medium',doubler:30,ducking:0,
      reverb:30,reverbOptions:{space:'dream',decay:3.6,preDelayMs:70},reverbTone:{brightness:10,width:100},
      echo:echo(12,520,3,30,true),normalize:true,
    },
    softening:'off',
  },
};
