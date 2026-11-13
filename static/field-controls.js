/* Shared, progressively enhanced controls. Original named inputs remain the form contract. */
(async () => {
  const root = document.getElementById('docForm') || document.getElementById('profileForm');
  if (!root) return;
  try {
    const [schema, regions] = await Promise.all(['/static/field-schema.json', '/static/regions.json'].map(async url => {
      const response = await fetch(url); if (!response.ok) throw new Error(url); return response.json();
    }));
    const element = (tag, text, cls) => { const el=document.createElement(tag); if(text)el.textContent=text;if(cls)el.className=cls;return el; };
    const select = (label, values) => { const el=element('select');el.setAttribute('aria-label',label);values.forEach(v=>{const opt=element('option',Array.isArray(v)?v[1]:v);opt.value=Array.isArray(v)?v[0]:v;el.append(opt);});return el; };
    const commit = (input,value) => {input.value=value;input.dispatchEvent(new Event('input',{bubbles:true}));};
    function shell(input) {
      input.dataset.fieldControl='true';input.hidden=true;
      const box=element('span',null,'field-control');input.after(box);return box;
    }
    function choice(input,kind) {
      const box=shell(input), options=schema.options[kind], picker=select(input.getAttribute('aria-label')||'选择内容',[['','未注明'],...options,['__custom','其他 / 自定义']]);
      const custom=element('input');custom.type='text';custom.placeholder='保留原文或填写其他内容';custom.setAttribute('aria-label','自定义内容');
      picker.value=options.includes(input.value)?input.value:input.value?'__custom':'';custom.value=input.value;custom.hidden=picker.value!=='__custom';
      picker.addEventListener('change',()=>{custom.hidden=picker.value!=='__custom';commit(input,custom.hidden?picker.value:custom.value);});
      custom.addEventListener('input',()=>commit(input,custom.value));box.append(picker,custom);
    }
    function date(input,allowPresent=false,birthday=false,longterm=false) {
      const box=shell(input), raw=input.value;
      const match=raw.match(/^(\d{4})(?:[.\-/年](\d{1,2})(?:[.\-/月](\d{1,2})日?)?月?)?$/);
      const choices=[['','未注明'],['year','仅年份'],['month','年月'],...(birthday?[['date','年月日']]:[]),...(allowPresent?[['present','至今']]:[]),...(longterm?[['longterm','长期有效']]:[]),['custom','保留原文 / 自定义']];
      const precision=select('日期精度',choices), value=element('input');value.setAttribute('aria-label','日期');
      precision.value=!raw?'':raw==='至今'&&allowPresent?'present':raw==='长期有效'&&longterm?'longterm':match?(match[3]?(birthday?'date':'custom'):match[2]?'month':'year'):'custom';
      function configure(initial=false){const mode=precision.value;value.hidden=!mode||mode==='present'||mode==='longterm';value.type=mode==='month'?'month':mode==='date'?'date':mode==='year'?'number':'text';value.removeAttribute('min');value.removeAttribute('max');if(mode==='year'){value.min='1900';value.max='2200';value.placeholder='年份';}if(initial)value.value=match&&mode!=='custom'?[match[1],...(match[2]?[match[2].padStart(2,'0')]:[]),...(match[3]?[match[3].padStart(2,'0')]:[])].join('-'):raw;}
      configure(true);
      precision.addEventListener('change',()=>{const old=value.value;configure();if(precision.value==='year')value.value=old.match(/^\d{4}/)?.[0]||'';else if(precision.value==='month'&&/^\d{4}-\d{2}/.test(old))value.value=old.slice(0,7);commit(input,precision.value==='present'?'至今':precision.value==='longterm'?'长期有效':precision.value?value.value:'');});
      value.addEventListener('input',()=>commit(input,value.value));box.classList.add('field-pair');box.append(precision,value);
    }
    function location(input) {
      const box=shell(input), province=select('省 / 自治区 / 直辖市',[['','未注明'],...Object.keys(regions),['__other','境外 / 其他地区']]);
      const city=select('城市',[]),custom=element('input');custom.type='text';custom.placeholder='填写城市或境外地区';custom.setAttribute('aria-label','地区原文 / 自定义城市');
      const strip=s=>s.replace(/[省市]$/,'');const raw=input.value;let initialCity='';
      const matches=[];
      for(const [p,cities] of Object.entries(regions)) {
        if(raw===p || raw===strip(p))matches.push([p,cities.includes(p)?p:'']);
        for(const c of cities)if(raw===c||raw===strip(c)||raw===p+' '+c||raw===p+c)matches.push([p,c]);
      }
      const unique=[...new Map(matches.map(m=>[m.join('|'),m])).values()];
      if(unique.length===1){province.value=unique[0][0];initialCity=unique[0][1];}else province.value=raw?'__other':'';
      custom.value=raw;
      function populate(){city.replaceChildren();[['','请选择城市'],...(regions[province.value]||[]),['__custom','其他城市 / 自定义']].forEach(v=>{const o=element('option',Array.isArray(v)?v[1]:v);o.value=Array.isArray(v)?v[0]:v;city.append(o);});city.hidden=!province.value||province.value==='__other';custom.hidden=province.value!=='__other';}
      function save(){custom.hidden=province.value!=='__other'&&city.value!=='__custom';const p=province.value;commit(input,!p?'':p==='__other'?custom.value:city.value==='__custom'?p+' '+custom.value:city.value===p?p:city.value?p+' '+city.value:p);}
      populate();city.value=initialCity;province.addEventListener('change',()=>{populate();custom.value='';save();});city.addEventListener('change',save);custom.addEventListener('input',save);box.classList.add('field-pair');box.append(province,city,custom);
    }
    function suggestions(input,values,tags=false,single=false) {
      input.dataset.fieldControl='true';const box=element('span',null,'field-suggestions');
      values.forEach(text=>{const button=element('button',text);button.type='button';button.addEventListener('click',()=>{const current=input.value.trim();if(!current.split(/[、,，;；\n]/).map(v=>v.trim()).includes(text))commit(input,single?text:current?current+'、'+text:text);});box.append(button);});input.after(box);
      if(tags){const chips=element('span',null,'field-tags');box.before(chips);const draw=()=>{chips.replaceChildren();input.value.split(/[、,，;；\n]/).map(v=>v.trim()).filter(Boolean).forEach((text,i,all)=>{const b=element('button',text+' ×');b.type='button';b.setAttribute('aria-label','移除 '+text);b.onclick=()=>commit(input,all.filter((_,j)=>j!==i).join('、'));chips.append(b);});};input.addEventListener('input',draw);draw();}
    }
    function enhance() {
      root.querySelectorAll('.item').forEach(item=>{
        const type=item.closest('section').querySelector('.sec-type')?.value,si=item.closest('.items').dataset.si,ii=item.dataset.ii;
        const row=item.querySelector('.row-item');
        row.querySelectorAll('input[name^="i:"]').forEach(input=>{
          const field=input.name.split(':').pop(),labels=schema.labels[type]||schema.labels.other;
          const text=field==='org'?labels[0]:field==='role'?labels[1]:field==='start'?'开始时间':'结束时间';
          input.setAttribute('aria-label',text);
          if(input.parentElement.tagName==='LABEL')input.parentElement.firstChild.textContent=text;
        });
        let grid=item.querySelector('.item-meta-grid');if(!grid){grid=element('div',null,'item-meta-grid');row.after(grid);}
        item.querySelectorAll('.meta-row').forEach(r=>{if(r.parentElement!==grid)grid.append(r);});
        (schema.meta[type]||[]).forEach(key=>{
          if([...item.querySelectorAll('.meta-k')].some(k=>k.value===key))return;
          const mi=Math.max(-1,...[...item.querySelectorAll('.meta-k')].map(k=>Number(k.name.split(':').pop())))+1;
          const group=element('div',null,'meta-row'),k=element('input'),v=element('input');
          k.className='meta-k';k.name=`ml:${si}:${ii}:${mi}`;k.value=key;v.className='grow';v.name=`m:${si}:${ii}:${mi}`;v.setAttribute('aria-label',key);group.append(k,v);grid.append(group);
        });
      });
      root.querySelectorAll('input[name],textarea[name]').forEach(input=>{
        if(input.dataset.fieldControl||input.type==='hidden')return;
        const name=input.name, item=input.closest('.item'),type=item?.closest('section')?.querySelector('.sec-type')?.value;
        let key='';if(name.startsWith('m:'))key=item?.querySelector(`[name="${name.replace(/^m:/,'ml:')}"]`)?.value||'';
        if(['p:location','city','hometown'].includes(name)){location(input);return;}
        const kind=name==='edu_degree'||(type==='education'&&name.endsWith(':role'))?'education':name==='edu_academic_degree'||key==='学位'?'degree':name==='edu_status'||key==='就读状态'?'status':key==='荣誉级别'?'level':type==='award'&&name.endsWith(':role')?'prize':name==='political_status'?'political':null;
        if(kind){choice(input,kind);return;}
        if(key==='有效期'){date(input,false,false,true);return;}
        if(name==='birthday'||/^edu_(start|end)$/.test(name)||/^i:\d+:\d+:(start|end)$/.test(name)){date(input,name.endsWith('end'),name==='birthday');return;}
        if(name==='skills'||key==='技术栈'){suggestions(input,['Python','Java','JavaScript','SQL','Git'],true);return;}
        if(name==='languages'){suggestions(input,['中文（普通话）','英语','日语','法语','德语']);return;}
        if(name==='certificates'||type==='cert'&&name.endsWith(':org')){suggestions(input,['英语四级（CET-4）','英语六级（CET-6）','雅思（IELTS）','托福（TOEFL）','普通话水平测试'],false,type==='cert');}
      });
      root.querySelectorAll('.meta-row').forEach(row=>{
        const key=row.querySelector('.meta-k');if(!key||row.dataset.labelled)return;
        const type=row.closest('section').querySelector('.sec-type')?.value;
        if(key.value){key.hidden=true;const label=element('span',key.value,'meta-label');row.prepend(label);row.dataset.labelled='true';}
      });
    }
    enhance();
    new MutationObserver(records=>{if(records.some(r=>[...r.addedNodes].some(n=>n.nodeType===1&&(n.matches('.item,.meta-row')||n.querySelector('.item,.meta-row')))))enhance();}).observe(root,{childList:true,subtree:true});
    root.addEventListener('change',e=>{
      if(e.target.matches('.sec-type,.meta-k')){
        const scope=e.target.closest('section');scope.querySelectorAll('.field-control,.field-suggestions,.field-tags,.meta-label').forEach(n=>n.remove());scope.querySelectorAll('[data-field-control]').forEach(input=>{delete input.dataset.fieldControl;input.hidden=false;});scope.querySelectorAll('[data-labelled]').forEach(row=>{delete row.dataset.labelled;row.querySelector('.meta-k').hidden=false;});enhance();
      }
    });
    window.JobPilotFields={enhance};
    root.dataset.fieldsReady='true';
  } catch(error) {
    const note=document.createElement('p');note.className='hint';note.textContent='选择控件暂时无法加载，可直接填写并保存原始内容。';root.prepend(note);
    console.error('Field controls unavailable',error);
  }
})();
