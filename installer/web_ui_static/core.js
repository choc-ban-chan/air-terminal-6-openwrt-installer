const $=id=>document.getElementById(id);
let lang=document.documentElement.lang||'en',mode='home',step=1,config=null,ports=[],image=null,busy=false,currentJob=null,cursor=0,folderState=null,folderReq=0,folderTarget='backup',folderMode='new',folderPrefix='backup',activeAction=null,lastDoneAction=null,lastDoneJob=null,toastTimer=null,inspectStale=false,lastRunContext=null;
const frag=new URLSearchParams(location.hash.slice(1)),nt=frag.get('token');
if(nt){sessionStorage.setItem('air6-key',nt);history.replaceState(null,'',location.pathname+location.search)}
const key=sessionStorage.getItem('air6-key')||'';
window.addEventListener('hashchange',()=>{if(new URLSearchParams(location.hash.slice(1)).has('token'))location.reload()});
window.addEventListener('beforeunload',e=>{if(busy){e.preventDefault();e.returnValue=''}});
const detectedOs=/Win/i.test(navigator.platform||navigator.userAgent)?'win':/Mac/i.test(navigator.platform||navigator.userAgent)?'mac':'linux';
const t=k=>{const s=I18N[lang][k]??k;return detectedOs==='mac'?s.replace(/\bPC\b/g,'Mac'):s};

function el(tag,attrs,...children){
  const node=document.createElement(tag);
  if(attrs){
    for(const [k,v] of Object.entries(attrs)){
      if(v===undefined||v===null||v===false)continue;
      if(k==='className')node.className=v;
      else if(k==='textContent')node.textContent=v;
      else if(k==='dataset'){for(const [dk,dv] of Object.entries(v))node.dataset[dk]=dv}
      else if(k.startsWith('on')&&typeof v==='function')node[k]=v;
      else if(k in node&&typeof node[k]==='boolean')node[k]=Boolean(v);
      else node.setAttribute(k,String(v));
    }
  }
  for(const ch of children){
    if(ch===undefined||ch===null||ch===false)continue;
    node.append(typeof ch==='string'||typeof ch==='number'?document.createTextNode(String(ch)):ch);
  }
  return node;
}

function toast(msg){
  const box=$('toast');
  if(!box)return;
  box.textContent=msg;
  box.hidden=false;
  clearTimeout(toastTimer);
  toastTimer=setTimeout(()=>{box.hidden=true},3400);
}

class FetchError extends Error {}
async function api(path,data){
  let r;
  try{r=await fetch('/api/'+path,{method:data===undefined?'GET':'POST',headers:{'X-Air6-Token':key,...(data===undefined?{}:{'Content-Type':'application/json'})},body:data===undefined?undefined:JSON.stringify(data),cache:'no-store'})}
  catch{throw new FetchError(t('connect_error'))}
  if(r.status>=500||r.status===408||r.status===429)throw new FetchError(t('connect_error'));
  let v;
  try{v=await r.json()}
  catch(e){if(e instanceof TypeError)throw new FetchError(t('connect_error'));throw e}
  if(!r.ok){
    const err=Error(r.status===403?t('auth_error'):(v.error||'Request failed'));
    if(v&&v.failure)err.failure=v.failure;
    err.status=r.status;
    throw err;
  }
  return v;
}
function showErr(e){
  const box=$('alert');
  box.replaceChildren();
  const f=e&&e.failure;
  if(f&&typeof f==='object'){
    const catKey='err_cat_'+(f.category||'device_error');
    const head=I18N[lang][catKey]?t(catKey):f.category;
    if(head)box.append(el('div',{className:'alert-head',textContent:head}));
    box.append(el('div',{className:'alert-msg',textContent:f.message||e.message||String(e)}));
    const hintText=f.code==='write_uncertain'?t('err_write_uncertain_guide'):(f.recovery_hint||f.recovery||'');
    if(hintText)box.append(el('div',{className:'alert-hint',textContent:hintText}));
    if(f.recovery_hint&&f.recovery_hint!==hintText)
      box.append(el('div',{className:'alert-hint',textContent:f.recovery_hint}));
    if(f.last_write){
      const describe=w=>w.target+(w.offset!=null?' +'+w.offset+' ('+w.length+' B)':'');
      const lines=[t('err_last_op_lbl')+': '+f.last_write.operation+' '+describe(f.last_write)];
      if(f.readbacks?.length)lines.push((lang==='ja'?'照合済み範囲':'Verified extents')+': '+f.readbacks.map(describe).join(', '));
      box.append(el('div',{className:'alert-hint',textContent:lines.join('\n')}));
    }
    const ctx=e.context||lastRunContext;
    if(ctx&&(f.code==='write_uncertain'||ctx.backupPath||ctx.lastStage)){
      const details=[];
      if(ctx.targetLabel)details.push(t('err_last_op_lbl')+': '+ctx.targetLabel);
      if(ctx.lastStage)details.push(t('err_last_stage_lbl')+': '+ctx.lastStage+(ctx.lastTarget?' ('+ctx.lastTarget+')':''));
      if(ctx.backupPath)details.push(t('err_backup_path_lbl')+': '+ctx.backupPath);
      if(details.length)box.append(el('div',{className:'alert-hint',textContent:details.join('\n')}));
    }
  }else{
    box.textContent=e&&e.message?e.message:String(e);
  }
  box.hidden=false;
}
function clearErr(){const box=$('alert');box.hidden=true;box.replaceChildren()}
function size(b){if(b<1024)return b+' B';if(b<1048576)return (b/1024).toFixed(1)+' KiB';return b>=1073741824?(b/1073741824).toFixed(2)+' GiB':(b/1048576).toFixed(b%1048576?1:0)+' MiB'}
function inspection(){return inspectStale?null:(config?.snapshot?.inspection||null)}
function fotaSnapshot(){return inspectStale?null:(config?.snapshot?.fota||null)}
function verified(imgObj,trustedInput){
  const target=imgObj!==undefined?imgObj:image;
  if(!target)return false;
  const raw=trustedInput!==undefined?trustedInput:($('trusted')?$('trusted').value:'');
  const ent=String(raw||'').trim().toLowerCase();
  if(!ent)return true;
  return /^[a-f0-9]{64}$/.test(ent)&&target.sha256===ent;
}
function effectiveSha256(imgObj,trustedInput){
  const raw=String(trustedInput||'').trim().toLowerCase();
  if(raw)return raw;
  return imgObj?imgObj.sha256:'';
}

function uartValue(){
  const v=$('uart-select').value;
  if(v==='__omit__')return '';
  return v==='__manual__'?$('uart-manual').value.trim():v;
}
function ipValue(){return $('address').value==='manual'?$('manual-address').value.trim():$('address').value}
function connParams(){
  const p={listen:ipValue(),port:0};
  if(config?.advertise)p.advertise=config.advertise;
  const u=uartValue();
  if(u)p.uart=u;
  return p;
}

async function poll(id,action,opts){
  let bootStart=null;
  const isPreview=!!(opts&&opts.preview);
  const isDryRun=!!(opts&&opts.dryRun);
  const isStatus=!!(opts&&opts.statusOnly);
  try{
    for(;;){
      let job;
      try{
        job=await api('jobs/'+id+'?after='+cursor);
      }catch(e){
        if(!(e instanceof FetchError))throw e;
        busy=true;
        $('reconnecting').textContent=t('reconnecting');
        $('reconnecting').hidden=false;
        await new Promise(r=>setTimeout(r,1500));
        continue;
      }
      $('reconnecting').hidden=true;
      currentJob=job;
      for(const ev of job.events){
        cursor=Math.max(cursor,ev.sequence);
      }
      $('manual-cmd-box').hidden=!job.bootstrap;
      if(job.bootstrap)$('bootstrap').value=job.bootstrap;
      $('run-cancel-wrap').hidden=!job.can_cancel;
      if(job.progress&&typeof lastRunContext!=='undefined'&&lastRunContext){
        if(job.progress.stage)lastRunContext.lastStage=String(job.progress.stage);
        lastRunContext.lastTarget=job.progress.target||'';
        if(job.last_write&&job.last_write_stage){
          lastRunContext.lastStage=job.last_write_stage;
          lastRunContext.lastTarget=job.last_write.target;
        }
      }
      if(action==='setup'&&job.steps){
        const order=['backup','fota','install','slot'];
        const labels={fota:'step_fota',backup:'step_backup',install:'step_install',slot:'step_slot'};
        $('setup-checklist').replaceChildren(...order.map(k=>{
          const li=document.createElement('li');
          if(!(k in job.steps)){
            li.className='done';
            li.textContent='– '+t(k==='fota'?'step_fota_skipped':labels[k]);
            return li;
          }
          const done=!!job.steps[k];
          if(done)li.className='done';
          li.textContent=(done?'✓ ':'○ ')+t(labels[k]);
          return li;
        }));
      }
      if(action==='inspect'||isPreview||isDryRun||isStatus){
        const booting=job.phase==='booting'||job.phase==='running'||job.phase==='finishing';
        $('run-spinner').hidden=!booting;
        if(action==='inspect'){
          $('run-title').textContent=t(booting?'booting_title':'connecting');
          $('run-sub').textContent=t(booting?'booting_hint':'connecting_hint');
        }else if(booting){
          $('run-title').textContent=t(isPreview?'preview_running_title':'running_title');
          $('run-sub').textContent=t(isPreview?'preview_running_sub':'do_not_turn_off');
        }else{
          $('run-title').textContent=t('connecting');
          $('run-sub').textContent=t('connecting_hint');
        }
        if(booting){
          if(!bootStart)bootStart=Date.now();
          const sec=Math.floor((Date.now()-bootStart)/1000);
          const stg=job.progress&&job.progress.stage?' · '+job.progress.stage+(job.progress.target?' ('+job.progress.target+')':''):'';
          $('progress-label').textContent=sec+t('elapsed_unit')+stg;
        }else{
          $('progress-label').textContent='';
        }
      }else{
        const waiting=job.phase==='wait_power'||job.phase==='waiting';
        $('run-spinner').hidden=waiting;
        if(waiting){
          $('run-title').textContent=t('connecting');
          $('run-sub').textContent=t('connecting_hint');
          $('progress-label').textContent='';
        }else{
          $('run-title').textContent=t(action==='setup'?'installing_title':'running_title');
          $('run-sub').textContent=t('do_not_turn_off');
          if(!bootStart)bootStart=Date.now();
          const sec=Math.floor((Date.now()-bootStart)/1000);
          const stg=job.progress&&job.progress.stage?' · '+job.progress.stage+(job.progress.target?' ('+job.progress.target+')':''):'';
          $('progress-label').textContent=sec+t('elapsed_unit')+stg;
        }
      }
      if(job.status==='complete'||job.status==='failed'){
        busy=false;
        $('run-cancel-wrap').hidden=true;
        if(isPreview||isDryRun||isStatus){
          await loadConfig();
          if(job.status==='failed'){
            step=3;
            renderView();
            const err=Error(job.error||'Failed');
            if(job.failure)err.failure=job.failure;
            if(typeof lastRunContext!=='undefined'&&lastRunContext)err.context=lastRunContext;
            showErr(err);
            return job;
          }
          if(opts&&typeof opts.onComplete==='function')opts.onComplete(job);
          step=3;
          renderView();
          return job;
        }
        if(action==='inspect'&&typeof inspectStale!=='undefined'){
          inspectStale=job.status==='failed';
        }
        await loadConfig();
        if(job.status==='failed'){
          if(action==='inspect')step=2;
          else if(action==='setup')step=5;
          else step=3;
          renderView();
          const err=Error(job.error||'Failed');
          if(job.failure)err.failure=job.failure;
          if(typeof lastRunContext!=='undefined'&&lastRunContext)err.context=lastRunContext;
          showErr(err);
          return job;
        }
        if(action==='inspect'){step=3;renderView();return job}
        if(action==='setup'){
          step=7;
          $('done-title').dataset.i18n='done_title';
          $('done-sub').dataset.i18n='done_sub';
          $('done-title').textContent=t('done_title');
          $('done-sub').textContent=t('done_sub');
          $('btn-done-actions').hidden=true;
          $('btn-done-reinspect').hidden=true;
          if(typeof renderDoneExtra==='function')renderDoneExtra(action,job);
          renderView();
          return job;
        }
        step=4;
        $('done-title').dataset.i18n='rec_done_title';
        $('done-sub').dataset.i18n='rec_done_sub';
        $('done-title').textContent=t('rec_done_title');
        $('done-sub').textContent=t('rec_done_sub');
        $('btn-done-actions').hidden=false;
        if(typeof renderDoneExtra==='function')renderDoneExtra(action,job);
        renderView();
        return job;
      }
      await new Promise(r=>setTimeout(r,450));
    }
  }catch(e){$('reconnecting').hidden=true;$('run-cancel-wrap').hidden=true;busy=false;renderView();showErr(e)}
}

// A path edit, even before Check is pressed, supersedes every earlier request
// for this picker. Boot and rootfs can be checked independently.
function bindImageInput(target,fileIn,pathIn,drop,progress,onChange){
  let revision=0;
  function invalidate(path){
    revision++;
    clearErr();
    progress.hidden=true;
    fileIn.value='';
    pathIn.value=path;
    onChange(null,path);
  }
  async function check(file){
    if(busy)return;
    const path=file?'':pathIn.value.trim();
    invalidate(path);
    if(!file&&!path)return;
    const request=revision;
    const current=()=>request===revision&&fileIn.isConnected!==false;
    progress.hidden=!file;
    progress.value=0;
    try{
      const info=file
        ?await uploadBinary(file,target,pct=>{if(current())progress.value=pct})
        :await api('image',{image:path,target});
      if(current())onChange(info,path,file?.name||info.name||path);
    }catch(err){
      if(current())showErr(err);
    }finally{
      if(current())progress.hidden=true;
    }
  }
  pathIn.oninput=()=>invalidate(pathIn.value);
  fileIn.onchange=()=>{const file=fileIn.files[0];if(file)return check(file)};
  drop.ondragover=e=>{e.preventDefault();drop.classList.add('drag')};
  drop.ondragleave=()=>drop.classList.remove('drag');
  drop.ondrop=e=>{
    e.preventDefault();drop.classList.remove('drag');
    const file=e.dataTransfer.files[0];
    if(file)return check(file);
  };
  return check;
}

function uploadBinary(file,target,onProgress){
  return new Promise((resolve,reject)=>{
    const x=new XMLHttpRequest();
    const url=target&&target!=='openwrt'?'/api/upload?target='+encodeURIComponent(target):'/api/upload';
    x.open('POST',url);
    x.setRequestHeader('X-Air6-Token',key);
    x.setRequestHeader('Content-Type','application/octet-stream');
    x.upload.onprogress=e=>{if(e.lengthComputable&&onProgress)onProgress(e.loaded/e.total*100)};
    x.onload=()=>{
      try{
        const d=JSON.parse(x.responseText);
        if(x.status===200){resolve(d);return}
        const err=Error(x.status===403?t('auth_error'):(d.error||'Upload failed'));
        if(d.failure)err.failure=d.failure;
        reject(err);
      }catch(e){reject(e)}
    };
    x.onerror=()=>reject(Error(t('connect_error')));
    x.send(file);
  });
}

async function browse(root,rel=''){
  const r=++folderReq;folderState=null;$('folder-use').disabled=true;$('folder-up').disabled=true;$('folder-error').hidden=true;$('folder-list').replaceChildren();
  try{
    const res=await api('folders',{root,relative:rel});
    if(r!==folderReq)return;
    folderState=res;$('folder-use').disabled=false;$('folder-path').textContent=res.path;$('folder-up').disabled=res.parent===null;
    for(const d of res.directories){
      const b=el('button',{type:'button',textContent:'📁 '+d.name,onclick:()=>browse(root,d.relative)});
      $('folder-list').append(b);
    }
  }catch{if(r===folderReq){$('folder-error').hidden=false;$('folder-error').textContent=t('folder_error')}}
}

function makeFolderStamp(prefix){
  const d=new Date(),p=v=>String(v).padStart(2,'0');
  const stamp=''+d.getFullYear()+p(d.getMonth()+1)+p(d.getDate())+'-'+p(d.getHours())+p(d.getMinutes())+p(d.getSeconds());
  return (prefix||'backup')+'-'+stamp;
}

function applyFolderPath(target,picked,modeKind,prefix,onChange){
  const sep=picked.includes('\\')?'\\':'/';
  const finalPath=modeKind==='existing'?picked:picked.replace(/[\\/]+$/,'')+sep+makeFolderStamp(prefix);
  const input=typeof target==='string'?$(target):target;
  if(input)input.value=finalPath;
  if(typeof onChange==='function')onChange(finalPath);
  syncButtons();
}

let folderOnChange=null;
async function openFolders(target,modeKind='new',prefix='backup',onChange=null){
  folderTarget=target;folderMode=modeKind;folderPrefix=prefix;folderOnChange=onChange;
  const input=typeof target==='string'?$(target):target;
  const initial=input?input.value.trim():'';
  const promptKey=modeKind==='existing'?'folder_help_existing':'folder_help_new';
  try{
    const res=await api('pick-folder',{initial,prompt:t(promptKey)});
    if(res.available){
      if(!res.cancelled&&res.path)applyFolderPath(target,res.path,modeKind,prefix,onChange);
      return;
    }
  }catch{}
  if(!config||!config.roots)return;
  $('folder-root').replaceChildren(...config.roots.map(r=>new Option(r.id==='home'?t('home_root'):r.id==='files'?t('files_root'):r.label,r.id)));
  $('folder-help').textContent=t(promptKey);
  $('folders').showModal();
  if($('folder-root').value)browse($('folder-root').value);
}

async function refreshPorts(){
  try{ports=(await api('serial-ports')).ports||[];renderPorts()}catch(e){showErr(e)}
}
async function loadConfig(){
  config=await api('config');
  renderAddresses();renderStorage();renderRecoveryState();
}
