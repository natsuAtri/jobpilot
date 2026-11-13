(() => {
  const form=document.getElementById('modelSettings'),key=document.getElementById('apiKey'),toggle=document.getElementById('toggleKey'),message=document.getElementById('settingsMessage');
  let busy=false,dirty=false;
  toggle.addEventListener('click',()=>{const visible=key.type==='password';key.type=visible?'text':'password';toggle.textContent=visible?'隐藏':'显示';toggle.setAttribute('aria-pressed',String(visible));toggle.setAttribute('aria-label',visible?'隐藏输入的 API Key':'显示输入的 API Key');});
  form.addEventListener('input',()=>{dirty=true;message.textContent='有未保存的修改';message.classList.remove('settings-error');});
  window.addEventListener('beforeunload',event=>{if(dirty){event.preventDefault();event.returnValue='';}});
  async function submit(action){
    if(busy||!form.reportValidity())return;
    busy=true;const payload=new FormData(form);form.querySelectorAll('button,input').forEach(el=>el.disabled=true);
    message.classList.remove('settings-error');message.textContent=action==='test'?'正在测试连接…':'正在保存…';
    try{
      const response=await fetch('/settings/'+action,{method:'POST',body:payload});
      const result=await response.json();
      message.textContent=result.message||'操作未完成，请重试。';message.classList.toggle('settings-error',!result.ok);
      if(result.ok&&action==='save'){
        dirty=false;key.value='';key.type='password';key.placeholder='已配置；留空保留当前 Key';toggle.textContent='显示';toggle.setAttribute('aria-pressed','false');toggle.setAttribute('aria-label','显示输入的 API Key');
        document.getElementById('configStatus').textContent='已配置';document.getElementById('configSource').textContent='当前使用页面配置';
      }
    }catch(error){message.textContent='无法完成请求，请检查本地服务是否正常运行后重试。';message.classList.add('settings-error');}
    finally{busy=false;form.querySelectorAll('button,input').forEach(el=>el.disabled=false);}
  }
  form.addEventListener('submit',event=>{event.preventDefault();submit('save');});
  document.getElementById('testConnection').addEventListener('click',()=>submit('test'));
})();
