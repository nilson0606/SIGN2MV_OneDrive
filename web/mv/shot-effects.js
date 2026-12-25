// One effect stack per uninterrupted source image. The lyric clock may change under it.
const shotFX = (() => {
  const $ = id => document.getElementById('fx' + id);
  const T = (zh,en) => document.documentElement.lang === 'en' ? en : zh;
  const groups = [
    ['光影與鏡頭','Light and lens', [['light_drift','動態光影','Moving light'],['bloom','高光柔暈','Highlight bloom'],['lens_breath','鏡頭呼吸','Lens breathing']]],
    ['空氣與粒子','Particles', [['rain','雨絲','Rain'],['snow','飄雪','Snow'],['petals','花瓣','Petals'],['leaves','落葉','Falling leaves'],['dust','浮塵','Dust'],['meteor','流星','Meteors']]],
    ['環境微動','Environment', [['water','水面波紋','Ripples'],['mist','雲霧','Mist'],['curtain','窗簾','Curtain'],['foliage','樹葉搖曳','Foliage']]],
    ['天空','Sky', [['aurora','極光','Aurora'],['lightning','閃電','Lightning'],['starlight','星光閃爍','Twinkling stars'],['fireworks','煙火','Fireworks'],['rainbow','彩虹','Rainbow'],['sky_lanterns','天燈','Sky lanterns']]],
    ['漂浮點綴','Floating accents', [['fireflies','螢火蟲','Fireflies'],['embers','火星','Embers'],['bubbles','泡泡','Bubbles'],['bokeh_lights','散景光斑','Bokeh lights'],['smoke','煙霧','Smoke'],['confetti','彩紙','Confetti'],['hearts','愛心','Hearts'],['dandelion','蒲公英','Dandelion seeds']]],
    ['氛圍與質感','Atmosphere', [['candlelight','燭火光','Candlelight'],['caustics','水光波影','Water caustics'],['heat_haze','熱浪','Heat haze'],['lens_flare','鏡頭眩光','Lens flare'],['passing_light','掠過車燈','Passing headlights'],['neon_glow','霓虹光','Neon glow'],['glass_rain','玻璃雨珠','Rain on glass'],['old_film','老電影','Old film']]],
    ['前景與空間','Space', [['foreground','前景遮擋','Foreground'],['spatial','空間運鏡','Spatial camera']]],
    ['人物微動','Portrait', [['breathing','人物呼吸','Breathing'],['hair','髮絲','Hair'],['gaze','眼神微動','Gaze']]]
  ];
  const keys = groups.flatMap(g => g[2]);
  const regionKeys = groups.slice(1,6).flatMap(g => g[2].map(k => k[0]));
  const undirected = ['bloom','lens_breath','breathing','gaze','lightning','starlight','fireworks','rainbow','candlelight','caustics','heat_haze','lens_flare','neon_glow','old_film'];
  const tips = {
    meteor: ['流星只出現在遠景夜空，人物與近景不受影響。建議框出天空；速度越快越頻繁，方向決定往左或往右劃過。','Meteors appear only in the distant sky and spare people and the near scene. Mark the sky; higher speed means more frequent meteors, direction sets left or right travel.'],
    foreground: ['方向決定遮擋出現的畫面邊緣。','Direction selects the occupied edge.'],
    lens_flare: ['光圈從分鏡的 light_xy 光源點排開，未指定時由程式判斷光源。','The flare starts at the light_xy of the shot, or at the light found in the picture.'],
    candlelight: ['框選火焰周圍，光會以框的中心搖曳。未框選時以畫面的主要光源為準。','Mark the area around the flame: the light flickers from its centre. Without a region it uses the main light in the picture.'],
    glass_rain: ['框出窗戶時雨珠貼在窗上。未框選時像拍攝鏡頭前的玻璃。','Mark a window to put the drops on it. Without a region the glass is in front of the lens.'],
    heat_haze: ['只扭動遠景，人物與近景保持穩定。','Bends the distance only. People and near objects hold still.'],
    passing_light: ['約每 5 秒掃過一次，方向決定燈光行進方向。','One pass about every 5 seconds. Direction sets its travel.'],
    lightning: ['約每 4 秒一次，只打在遠景天空。建議框出天空。','About one strike every 4 seconds, in the distant sky only. Mark the sky.'],
    smoke: ['煙從框選範圍的底部升起，往上變淡。','Smoke rises from the bottom of the region and thins out.'],
    old_film: ['可框出畫面中的電視或銀幕，只讓那裡變成老電影。','Mark a TV or screen in the picture to age only that part.']
  };
  for (const k of ['aurora','starlight','fireworks','rainbow','sky_lanterns'])
    tips[k] = ['只出現在遠景天空，人物與近景不受影響。建議框出天空。','Appears only in the distant sky and spares people and the near scene. Mark the sky.'];
  // Same lists as SIZE, DENSITY and COLOR in shot_effects.py.
  const sizeable = ['rain','snow','petals','leaves','dust','starlight','fireworks','sky_lanterns','fireflies','embers','bubbles','bokeh_lights','smoke','confetti','hearts','dandelion','caustics','glass_rain'];
  const countable = sizeable.filter(k => k!=='smoke' && k!=='caustics');
  const colorable = ['petals','leaves','aurora','lightning','starlight','fireworks','sky_lanterns','fireflies','embers','bokeh_lights','smoke','confetti','hearts','candlelight','caustics','lens_flare','passing_light','neon_glow'];
  const oneColor = ['lightning','smoke','candlelight','caustics','passing_light'];
  const partners = {
    glass_rain:['neon_glow','bokeh_lights','passing_light'], neon_glow:['glass_rain','bokeh_lights','rain'], bokeh_lights:['glass_rain','hearts'],
    passing_light:['bokeh_lights','dust'], starlight:['meteor','mist'], meteor:['starlight','mist'], fireflies:['starlight','foliage'],
    sky_lanterns:['starlight','water'], fireworks:['confetti','bloom'], confetti:['fireworks','bloom'], hearts:['bokeh_lights','bloom'],
    bubbles:['light_drift','foliage'], dandelion:['light_drift','hair'], leaves:['mist','hair'], petals:['light_drift','hair'],
    candlelight:['smoke','dust'], embers:['smoke','lightning'], smoke:['candlelight','embers'], lightning:['rain','mist'], rain:['lightning','mist'],
    lens_flare:['dust','light_drift'], heat_haze:['lens_flare'], caustics:['bubbles','water'], aurora:['starlight','mist'],
    old_film:['dust','light_drift'], rainbow:['light_drift','foliage'], snow:['mist','hair']
  };
  const label = k => {const row = keys.find(a => a[0] === k); return row ? T(row[1],row[2]) : k};
  const strength = v => typeof v === 'object' ? v.amount : v;
  const pct = v => Math.round(100*v);
  let projectKey, runs = [], region, drag;
  // Colour, size and density controls, built here so both languages stay together.
  const look = (() => {
    const box = document.createElement('div');
    box.className = 'fx-grid fx-look';
    const slider = min => {
      const row = document.createElement('label'), head = document.createElement('span'), name = document.createElement('span');
      const out = document.createElement('output'), input = document.createElement('input');
      Object.assign(input, {type:'range', min, max:200, step:5, value:100});
      input.oninput = () => {out.textContent = (input.value/100).toFixed(2)+'×'};
      head.append(name,' ',out); row.append(head,input); box.append(row);
      return {row, name, input, set: v => {input.value = Math.round(v*100); input.oninput()}};
    };
    const size = slider(50), density = slider(25);
    const row = document.createElement('div'), title = document.createElement('label'), name = document.createElement('span');
    const count = document.createElement('select'), wells = document.createElement('div');
    row.className = 'fx-colors'; wells.className = 'fx-wells';
    const starters = ['#ff5c8a','#ffb84d','#5ab4ff'];
    const pickers = starters.map(value => {
      const input = document.createElement('input');
      Object.assign(input, {type:'color', value});
      wells.append(input);
      return input;
    });
    const show = () => pickers.forEach((p,i) => {p.hidden = i >= Number(count.value)});
    count.onchange = show;
    title.append(name,count); row.append(title,wells); box.append(row);
    $('Params').children[0].after(box);
    return {
      text(k) {
        size.name.textContent = T('大小','Size');
        density.name.textContent = T('密度','Density');
        name.textContent = T('顏色','Colours');
        const kept = count.value;
        const most = oneColor.includes(k) ? 1 : k==='neon_glow' ? 2 : 3;
        count.replaceChildren(new Option(T('原本配色','Built-in'),'0'),
          ...[1,2,3].slice(0,most).map(n => new Option(T(`自選 ${n} 色`,`${n} of my own`),n)));
        count.value = Math.min(kept,most);
        pickers.forEach((p,i) => p.setAttribute('aria-label',T('顏色 ','Colour ')+(i+1)));
        show();
      },
      options(k) {
        this.text(k);
        size.row.hidden = !sizeable.includes(k);
        density.row.hidden = !countable.includes(k);
        row.hidden = !colorable.includes(k);
        box.hidden = size.row.hidden && row.hidden;
      },
      load(k,spec) {
        this.text(k);
        size.set(spec.size ?? 1); density.set(spec.density ?? 1);
        const colors = [].concat(spec.color ?? []);
        count.value = colors.length;
        if (count.selectedIndex<0) count.value = count.options.length-1;
        pickers.forEach((p,i) => {p.value = colors[i] || starters[i]});
        show();
      },
      // Untouched controls stay out of the project, so the built-in look is kept.
      store(k,spec) {
        if (sizeable.includes(k) && size.input.value!=='100') spec.size = size.input.value/100;
        if (countable.includes(k) && density.input.value!=='100') spec.density = density.input.value/100;
        const n = Number(count.value);
        if (colorable.includes(k) && n) spec.color = pickers.slice(0,n).map(p => p.value);
      }
    };
  })();
  function context() {
    const p = currentProject;
    const run = runs.find(r => String(r.first) === $('Target').value);
    const seg = run ? p.timeline[run.first] : null;
    const print = seg ? segPhotoPrint(seg) : '';
    const own = seg ? (!seg.fx_print || seg.fx_print === print ? seg.fx_manual : null) : p.cinema_fx_manual;
    const cues = run?.shot?.effects || {};
    const base = {...cues,...(seg ? p.cinema_fx_manual : {})};
    return {p, seg, run, print, own:own||{}, base, all:{...base,...own}};
  }
  function showRegion(r) {
    region = r;
    const box = $('Image').lastElementChild;
    box.hidden = !r;
    if (r) Object.assign(box.style, {left:r[0]*100+'%',top:r[1]*100+'%',width:(r[2]-r[0])*100+'%',height:(r[3]-r[1])*100+'%'});
  }
  function values() {
    $('Level').value = $('Amp').value+'%';
    $('RateValue').value = (Number($('Rate').value)/100).toFixed(2)+'×';
  }
  function options() {
    const k=$('Choice').value;
    const {p,seg,run,own} = context();
    const custom = $('Policy').value==='set';
    $('Save').disabled = $('Policy').value==='follow' && !Object.hasOwn(own,k);
    $('Params').hidden = !custom;
    $('RateBox').hidden = ['bloom','lens_breath','spatial','gaze'].includes(k);
    $('DirBox').hidden = undirected.includes(k);
    look.options(k);
    const url = seg && segPhotoUrl(seg);
    $('Crop').hidden = !custom || !regionKeys.includes(k) || !url;
    if (!$('Crop').hidden) $('Image').firstElementChild.src = url;
    let tip = p.director_plan
      ? T('可疊加多項，單鏡優先於全片，手動優先於導演。完整效果於 GPU 輸出時呈現。','Stack effects. Shot overrides take priority, then global settings, then the director. Visible in GPU output.')
      : T('可疊加多項，單鏡設定優先於全片設定。完整效果於 GPU 輸出時呈現。','Stack effects. Shot settings take priority over global settings. Render with GPU to see the result.');
    if (custom) {
      tip = T('起迄百分比依同圖連續播放的全長計算，按「套用這項」後於 GPU 輸出呈現。','Timing covers the whole photo. Apply the effect and render with GPU to see it.');
      if (k==='curtain' || (k==='water' && !run?.shot?.waterline))
        tip = T('請選單鏡，在照片框出實際材質，避開人物與固定物。','Select a shot and mark the material, avoiding people and fixed objects.');
      if (k==='lens_breath') tip = T('鏡頭呼吸隨實際景深轉焦變動。定焦時畫面維持穩定。','Lens breathing follows focus changes. A held focus stays steady.');
      if (k==='spatial') tip = T('需要景深模型與可分辨的前後景。','Requires a depth model and distinct depth layers.');
      if (['hair','gaze','breathing'].includes(k)) tip = T('人物定位或材質辨識不足時自動略過，避免拉扯五官。','Skipped when the face or required material cannot be identified.');
      if (tips[k]) tip = T(...tips[k]);
      if (partners[k]) tip += T(' 適合搭配：',' Goes well with: ')+partners[k].map(label).join(T('、',', '))+T('。','.');
    }
    $('Hint').textContent=tip;
  }
  function select() {
    if(!currentProject) return;
    const {own,all,p,run,seg} = context();
    const k=$('Choice').value;
    $('Chips').replaceChildren();
    for (const [name,v] of Object.entries(all)) {
      const b=document.createElement('button');
      b.type='button';
      const who=Object.hasOwn(own,name)?T('手動','Manual'):seg&&Object.hasOwn(p.cinema_fx_manual||{},name)?T('全片','Global'):T('導演','Director');
      b.textContent=who+' · '+label(name)+' '+pct(strength(v))+'%';
      b.setAttribute('aria-pressed',String(k===name));
      b.onclick=()=>{$('Choice').value=name;select()};
      $('Chips').append(b);
    }
    if (!Object.keys(all).length) {
      $('Chips').textContent = run ? T('這鏡尚未指定特效','No cues for this shot')
        : p.director_plan ? T('逐鏡查看導演安排','Select a shot to view director cues')
        : T('尚未設定全片特效','No global effects set');
    }
    $('Reset').disabled=!Object.keys(own).length;
    const v=all[k], spec=typeof v==='object'?v:{};
    $('Policy').value=v===undefined?'set':!Object.hasOwn(own,k)?'follow':strength(v)>0?'set':'off';
    $('Amp').value=pct(strength(v)||.5);
    $('On').value=pct(spec.on||0);
    $('Off').value=pct(spec.off??1);
    $('Rate').value=pct(spec.speed||1);
    $('Dir').value=String(spec.direction||1);
    showRegion(spec.region || null);
    look.load(k,spec);
    values(); options();
  }
  function refresh() {
    const p=currentProject;
    if(!p) return;
    const director=!!p.director_plan;
    const mode=p.cinema_fx_mode;
    $('Mode').replaceChildren(
      director ? new Option(T('依導演劇本','Director cues'),'director')
               : new Option(T('手動設定','Manual'),'manual'),
      new Option(director ? T('導演＋本機自動補選','Director + auto') : T('本機自動補選','Local auto'),'auto'),
      new Option(T(`關閉這 ${keys.length} 項特效`,`Disable all ${keys.length} effects`),'off')
    );
    if (mode==='auto'||mode==='off') $('Mode').value=mode;
    $('Edit').hidden=mode==='off';
    const board=p.slug+'|'+p.storyboard_rev+'|'+director;
    const prev=board===projectKey?$('Target').value:'';
    projectKey=board;
    const choice=$('Choice').value;
    $('Choice').replaceChildren();
    for(const [zh,en,items] of groups) {
      const group=document.createElement('optgroup');
      group.label=T(zh,en);
      for(const [key] of items) group.append(new Option(label(key),key));
      $('Choice').append(group);
    }
    if (choice) $('Choice').value=choice;
    const tl=p.timeline||[], shots=boundDirectorShots(p,tl);
    runs=[];
    $('Target').replaceChildren(new Option(T('全片共用','All shots'),'all'));
    tl.forEach((s,i)=>{
      const url=segPhotoUrl(s), last=runs.at(-1);
      if (last&&(url?url===last.url:!last.url&&last.scene===s.scene)) {last.end=i;return}
      runs.push({first:i,end:i,url,scene:s.scene,shot:shots[i]});
    });
    let assigned=0;
    for(const r of runs) {
      const s=tl[r.first];
      const has=Object.keys(r.shot?.effects||{}).length || (s.fx_manual && (!s.fx_print||s.fx_print===segPhotoPrint(s)));
      if(has) assigned++;
      const ids=(r.first+1)+(r.end>r.first?'–'+(r.end+1):'');
      $('Target').append(new Option((has?'✦ ':'')+'#'+ids+' · '+Number(s.start).toFixed(1)+'s · '+String(s.text||'Scene '+s.scene).slice(0,24),r.first));
    }
    $('Target').value=prev==='all'||runs.some(r=>String(r.first)===prev)?prev:String(runs.find(r=>r.shot?.effects)?.first??runs[0]?.first??'all');
    const enabled=p.gpu_render!==false&&p.cinema_mode&&mode!=='off';
    const globalCount=Object.keys(p.cinema_fx_manual||{}).length;
    const counts=T('全片 '+globalCount+' 項 · 逐鏡 '+assigned+' 鏡',globalCount+' global · '+assigned+' per shot');
    $('Status').textContent=enabled?$('Mode').selectedOptions[0].text+' · '+counts:T('未啟用','Inactive');
    select();
  }
  function enable() {
    if ($('Mode').value!=='off') {
      document.getElementById('chkCinemaMode').checked=true;
      currentProject.gpu_render=true;
    }
    onCinemaSettingChanged();
  }
  function save(reset=false) {
    const {p,seg,run,print,own}=context();
    const edited=reset?{}:{...own};
    const k=$('Choice').value;
    if(!reset) {
      const policy=$('Policy').value;
      if(policy==='follow') delete edited[k];
      else if(policy==='off') edited[k]=0;
      else {
        const on=$('On').valueAsNumber/100, off=$('Off').valueAsNumber/100;
        if (!(on>=0&&on<off&&off<=1)) return showToast(T('起點需要小於終點，範圍為 0 到 100%。','Start must precede end within 0–100%.'),true);
        const spec={amount:$('Amp').valueAsNumber/100,on,off};
        if(!$('RateBox').hidden) spec.speed=$('Rate').valueAsNumber/100;
        if(!$('DirBox').hidden) spec.direction=Number($('Dir').value);
        if(!$('Crop').hidden&&region) spec.region=region;
        look.store(k,spec);
        if((k==='curtain'||(k==='water'&&!(run?.shot?.waterline>0)))&&!spec.region)
          return showToast(T('請先選單鏡並框出作用範圍。','Select a shot and draw its region first.'),true);
        edited[k]=spec;
      }
    }
    if(!seg) p.cinema_fx_manual=edited;
    else for(let i=run.first;i<=run.end;i++) {
      const row=p.timeline[i];
      if(Object.keys(edited).length) {row.fx_manual={...edited};row.fx_print=print}
      else {delete row.fx_manual;delete row.fx_print}
    }
    if (!reset && $('Policy').value==='set') enable();
    else scheduleAutoSave();
    refresh();
    $('Hint').textContent=T('已套用。可再選其他特效疊加，完整效果於 GPU 輸出時呈現。','Applied. Choose another effect to layer it. Render with GPU to see the result.');
  }
  function report(rows) {
    const skipped=(rows||[]).filter(r=>r.skipped?.length);
    $('Report').textContent=skipped.length?T('上次渲染因條件不足略過 ','Skipped in last render ')+skipped.map(r=>'#'+r.row+' '+r.skipped.map(label).join(' · ')).join(' / '):'';
  }
  document.getElementById('btnFxStudio').onclick=()=>{
    const studio=$('Studio');
    studio.open=true;
    studio.scrollIntoView({block:'start'});
    ($('Edit').hidden ? $('Mode') : $('Choice')).focus({preventScroll:true});
  };
  $('Choice').onchange=$('Target').onchange=select;
  $('Mode').onchange=()=>{
    if (!currentProject) return;
    const mode=$('Mode').value;
    // The saved default uses only supplied cues. On a simple board these are all manual.
    currentProject.cinema_fx_mode=mode==='manual'?'director':mode;
    enable();
    refresh();
  };
  $('Policy').onchange=options;
  $('Rate').oninput=$('Amp').oninput=values;
  $('Reset').onclick=()=>save(true);
  $('Save').onclick=()=>save();
  $('ClearBox').onclick=()=>showRegion(null);
  const img=$('Image');
  function xy(e) {
    const b=img.getBoundingClientRect();
    return [(e.clientX-b.left)/b.width,(e.clientY-b.top)/b.height].map(x=>Math.round(Math.min(1,Math.max(0,x))*1000)/1000);
  }
  img.onpointerdown=e=>{if(e.button!==0)return;img.setPointerCapture(e.pointerId);drag=xy(e)};
  img.onpointermove=e=>{
    if(!drag)return;
    const [x,y]=xy(e),[a,b]=drag;
    showRegion([Math.min(a,x),Math.min(b,y),Math.max(a,x),Math.max(b,y)]);
  };
  img.onpointerup=e=>{if(!drag)return;img.onpointermove(e);drag=null;if(region[2]-region[0]<.01||region[3]-region[1]<.01)showRegion(null)};
  img.onpointercancel=()=>{drag=null;showRegion(null)};
  return {refresh,report};
})();
