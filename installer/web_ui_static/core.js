const $=id=>document.getElementById(id);
let lang=document.documentElement.lang||'en',mode='home',step=1,config=null,ports=[],image=null,busy=false,currentJob=null,cursor=0,folderState=null,folderReq=0,folderTarget='backup',folderMode='new',folderPrefix='backup',activeAction=null,lastDoneAction=null,lastDoneJob=null,toastTimer=null,inspectStale=false,lastRunContext=null,lastShownErr=null;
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

async function copyText(text,msgKey){
  if(!text)return;
  try{
    if(navigator.clipboard&&navigator.clipboard.writeText){
      await navigator.clipboard.writeText(text);
      toast(t(msgKey||'copied'));
      return;
    }
  }catch{}
  toast(t(msgKey||'copied'));
}

function syncPathBar(input,bar,codeEl){
  if(!input)return;
  const val=String(input.value||'');
  input.title=val;
  if(!bar||!codeEl)return;
  const trimmed=val.trim();
  bar.hidden=!trimmed;
  codeEl.textContent=trimmed;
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
const ERR_MSG_JA={
  'Select a pre-install stock backup. A maintenance snapshot cannot restore stock.':'導入前の純正バックアップ（pre-install-stock）を選択してください。導入後のメンテナンスバックアップからは純正復元できません。',
  'Select a valid backup folder containing manifest.json.':'manifest.json を含む有効なバックアップフォルダーを選択してください。',
  'The backup folder already exists. Choose a new folder.':'指定したバックアップフォルダーはすでに存在します。新しいフォルダー名を指定してください。',
  'Choose an existing parent folder for the new backup':'新しいバックアップの保存先には、存在する親フォルダーを指定してください。',
  'Choose a backup folder':'バックアップフォルダーを指定してください。',
  'Choose a valid image path':'有効なイメージファイルのパスを指定してください。',
  'Select the image again':'イメージファイルを選び直してください。',
  'Choose a supported stock partition':'対応している純正パーティションを選択してください。',
  'Invalid image size for the selected partition':'選択したパーティションに対してイメージのサイズが不正です。',
  'The image changed while checking it; select it again':'確認中にイメージファイルが変更されました。ファイルを選び直してください。',
  'Choose an image and verify its trusted SHA-256 first':'イメージを選択し、必要に応じて SHA-256 を確認してください。',
  'Cannot overwrite the confirmed recovery slot':'保護対象として選択した復旧スロットには書き込めません。別の領域または復旧スロットを選択してください。',
  'Select a backup and confirm the healthy recovery slot':'バックアップフォルダーと保護する正常な復旧スロットを選択してください。',
  'Supply exactly the selected images':'選択した対象に必要なイメージファイルをすべて指定してください。',
  'Supply each image and its trusted SHA-256':'各イメージファイルと有効な SHA-256 を指定してください。',
  'Confirm that stock Slot A is a working independent recovery path':'純正 Slot A が独立した復旧経路として機能することを確認し、チェックを入れてください。',
  'Slot A repair requires a verified Slot B backup':'Slot A からの修復には、検証済みの Slot B バックアップが必要です。',
  'Expected the Slot A recovery shell':'Slot A の復旧シェルでの実行が必要です。',
  'Select a Slot B recovery backup':'検証済みの Slot B 復旧用バックアップを選択してください。',
  'Preview both loader versions before applying':'更新を実行する前に「現在の起動ローダーを確認」でローダーを比較してください。',
  'Review the live plan before confirming':'確認チェックを入れる前に「実機で事前確認を実行」を行ってください。',
  'Run a live preview with these inputs in this session':'現在の入力内容で「実機で事前確認を実行」をやり直してください。',
  'Inspect boot control before confirming':'確認前に端末を再検査して起動制御（BCAB）の状態を取得してください。',
  'Inspect FOTA or review a live plan first':'現在の FOTA 状態を確認するか、実機で事前確認を実行してください。',
  'Check a stock device first':'先に純正状態の端末を接続・検査してください。',
  'Check the device first':'先に端末を接続・検査してください。',
  'Inspect qualified stock Slot B and review boot-slot separately':'条件を満たす純正 Slot B 端末を検査してください。起動制御の調整が必要な場合は「起動スロットを変更」で別途確認してください。',
  'Slot B boot-control profile is not qualified. Review boot-slot separately.':'Slot B の起動制御状態が初回導入の条件を満たしていません。「起動スロットを変更」で別途確認してください。',
  'Boot state changed since inspection. Inspect again before confirming.':'検査後から起動状態が変化しています。再検査してから確認してください。',
  'FOTA state changed since confirmation. Inspect again.':'確認後から FOTA 状態が変化しています。再検査してください。',
  'Device or inputs changed. Review the live plan again.':'端末の状態または入力内容が変化しました。実機で事前確認をやり直してください。',
  'Plan changed. Review it again before confirming.':'実行プランが変化しました。内容を確認し直してから再度チェックしてください。',
  'Confirm this exact operation before continuing':'この操作の確認期限が切れたか無効です。再度確認チェックを入れてください。',
  'Wait for the current operation to finish':'別の操作が実行中です。完了するまでお待ちください。',
  'Waiting was stopped before connecting':'接続待機を中止しました。',
  'Timed out waiting for stock startup; power-cycle the router and try again':'端末の起動検出がタイムアウトしました。電源ケーブルを抜き差ししてやり直してください。',
  'Device response deadline expired':'端末からの応答がタイムアウトしました。',
  'No changes to confirm':'変更点がないため実行不要です。',
  'Select the PC Ethernet IPv4 address':'PC の有線 LAN IPv4 アドレスを選択してください。',
  'Use a specific PC Ethernet IPv4 address':'PC の有線 LAN に割り当てた具体的な IPv4 アドレスを指定してください。',
  'Enter an IPv4 address':'有効な IPv4 アドレスを入力してください。',
  'Select a UART port':'UART ポートを選択してください。',
  'Select a serial terminal device':'有効なシリアル（UART）デバイスを選択してください。',
  'A stock device is required':'初回インストールには純正状態の端末が必要です。',
  'A stock layout without an existing loader is required':'起動ローダー未導入の純正パーティション構成が必要です。',
  'Unsupported Slot A firmware':'対応していない Slot A ファームウェアです。',
  'A new stock backup is required':'新しい純正バックアップの作成が必要です。',
  'Complete a new backup in this folder first':'先にこのフォルダーへ新しいバックアップを完了してください。',
  'An attached operation cannot be interrupted':'端末と接続済みの処理は中断できません。',
  'invalid standard backup manifest':'標準バックアップの manifest.json が不正です。',
  'invalid backup metadata':'バックアップのメタデータ（manifest.json）が不正です。',
  'backup metadata integrity failure':'バックアップのメタデータ整合性チェック（SHA256SUMS）に失敗しました。',
  'backup payload or prefix differs':'バックアップデータの整合性チェックに失敗しました。',
  'backup GPT or protection records differ':'バックアップの GPT または保護領域の記録が一致しません。',
  'backup type or identity differs':'バックアップの種別または端末情報が一致しません。',
  'device/PC stream digest differs':'端末と PC 間の転送データ照合（SHA-256）に失敗しました。',
  'BCAB changed since planning':'計画作成後に起動制御（BCAB）が変化しました。',
  'GPT changed since planning':'計画作成後にパーティションテーブル（GPT）が変化しました。',
  'BCAB readback differs from plan':'起動制御（BCAB）の書き込み後の照合結果が計画と一致しませんでした。'
};

function localizeBackendMessage(raw){
  const text=String(raw||'');
  if(lang!=='ja'||!text)return {text,translated:false};
  if(Object.prototype.hasOwnProperty.call(ERR_MSG_JA,text)){
    return {text:ERR_MSG_JA[text],translated:true};
  }
  return {text,translated:false};
}

function localizeRecoveryHints(f,isWriteUncertain){
  const rawHint=String(f.recovery_hint||f.recovery||'').trim();
  const hints=[];
  let rawDiffers=false;
  if(isWriteUncertain){
    hints.push(t('err_write_uncertain_guide'));
    if(lang==='ja'){
      if(f.last_write&&f.last_write.operation==='loader-update')hints.push(t('err_hint_loader_p39'));
      else if(f.last_write&&['p25','p26','p38','p39','p44','p45'].includes(f.last_write.target))hints.push(t('err_hint_keep_slot'));
      if(f.last_write&&f.last_write.target==='GPT')hints.push(t('err_hint_gpt_compare'));
      if(rawHint)rawDiffers=true;
    }else if(rawHint&&rawHint!==t('err_write_uncertain_guide')){
      hints.push(rawHint);
    }
    return {hints,rawDiffers};
  }
  if(!rawHint)return {hints,rawDiffers};
  if(lang==='ja'){
    if(rawHint==='Correct the cause and inspect again before retrying.'){
      hints.push(t('err_hint_default'));
      rawDiffers=true;
    }else if(rawHint==='Keep power on and preserve the original backup. Do not reboot or start rollback.'){
      hints.push(t('err_hint_gpt_keep'));
      rawDiffers=true;
    }else if(rawHint==='Keep power on and preserve the original backup. Do not reboot or start rollback. Compare both GPT copies. If inconsistent, use dedicated GPT recovery.'){
      hints.push(t('err_hint_gpt_keep')+' '+t('err_hint_gpt_compare'));
      rawDiffers=true;
    }else{
      hints.push(rawHint);
    }
  }else{
    hints.push(rawHint);
  }
  return {hints,rawDiffers};
}

function showErr(e){
  lastShownErr=e;
  const box=$('alert');
  box.replaceChildren();
  const f=e&&e.failure;
  if(f&&typeof f==='object'){
    const isWriteUncertain=f.code==='write_uncertain'||f.category==='write_or_readback_failed'||f.retryable===false;
    const catKey='err_cat_'+(f.category||(isWriteUncertain?'write_or_readback_failed':'device_error'));
    const head=I18N[lang][catKey]?t(catKey):f.category;
    if(head)box.append(el('div',{className:'alert-head',textContent:head}));
    const rawMsg=f.message||e.message||String(e);
    const locMsg=localizeBackendMessage(rawMsg);
    box.append(el('div',{className:'alert-msg',textContent:locMsg.text}));
    const {hints,rawDiffers}=localizeRecoveryHints(f,isWriteUncertain);
    for(const h of hints){
      if(h)box.append(el('div',{className:'alert-hint',textContent:h}));
    }
    if(f.reselected){
      const slot='Slot '+f.reselected.toUpperCase();
      const msg=lang==='ja'
        ? slot+' の再選択（p1）は書き込み・照合済みです。'+(f.restore_started?'復元の完了は確認できません。':'復元対象には書き込んでいません。')
        : slot+' reselection (p1) was written and verified. '+(f.restore_started?'Restore completion is unconfirmed.':'No restore write started.');
      box.append(el('div',{className:'alert-hint',textContent:msg}));
    }
    if(f.last_write){
      const describe=w=>w.target+(w.offset!=null?' +'+w.offset+' ('+w.length+' B)':'');
      const lines=[t('err_last_op_lbl')+': '+f.last_write.operation+' '+describe(f.last_write)];
      if(f.readbacks?.length)lines.push((lang==='ja'?'照合済み範囲':'Verified extents')+': '+f.readbacks.map(describe).join(', '));
      box.append(el('div',{className:'alert-hint',textContent:lines.join('\n')}));
    }
    const ctx=e.context||lastRunContext;
    if(ctx&&(isWriteUncertain||ctx.backupPath||ctx.lastStage)){
      const details=[];
      if(ctx.targetLabel)details.push(t('err_last_op_lbl')+': '+ctx.targetLabel);
      if(ctx.lastStage)details.push(t('err_last_stage_lbl')+': '+ctx.lastStage+(ctx.lastTarget?' ('+ctx.lastTarget+')':''));
      if(ctx.backupPath)details.push(t('err_backup_path_lbl')+': '+ctx.backupPath);
      if(details.length)box.append(el('div',{className:'alert-hint',textContent:details.join('\n')}));
    }
    if(lang==='ja'&&(locMsg.translated||rawDiffers)){
      const rawLines=[];
      if(f.code)rawLines.push('code: '+f.code+(f.category?' ('+f.category+')':''));
      if(rawMsg)rawLines.push('message: '+rawMsg);
      const rawHint=f.recovery_hint||f.recovery||'';
      if(rawHint)rawLines.push('recovery_hint: '+rawHint);
      if(rawLines.length){
        box.append(el('details',{className:'alert-tech'},
          el('summary',{textContent:t('err_raw_details')}),
          el('div',{className:'tech-mono',textContent:rawLines.join('\n')})
        ));
      }
    }
  }else{
    const rawMsg=e&&e.message?e.message:String(e);
    const locMsg=localizeBackendMessage(rawMsg);
    box.append(el('div',{className:'alert-msg',textContent:locMsg.text}));
    if(lang==='ja'&&locMsg.translated){
      box.append(el('details',{className:'alert-tech'},
        el('summary',{textContent:t('err_raw_details')}),
        el('div',{className:'tech-mono',textContent:rawMsg})
      ));
    }
  }
  box.hidden=false;
}
function clearErr(){lastShownErr=null;const box=$('alert');box.hidden=true;box.replaceChildren()}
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
  let waitPowerCount=0;
  let sawProbing=false;
  const isPreview=!!(opts&&opts.preview);
  const isDryRun=!!(opts&&opts.dryRun);
  const isStatus=!!(opts&&opts.statusOnly);

  function fmtBytes(b){
    if(typeof b!=='number'||!Number.isFinite(b)||b<0)return '';
    if(b<1024)return Math.round(b)+' B';
    if(b<1048576)return (b/1024).toFixed(1)+' KiB';
    return (b/1048576).toFixed(1)+' MiB';
  }
  function fmtPair(done,total){
    if(typeof total==='number'&&Number.isFinite(total)&&total>0){
      if(total>=1048576)return (done/1048576).toFixed(1)+' / '+(total/1048576).toFixed(1)+' MiB';
      if(total>=1024)return (done/1024).toFixed(1)+' / '+(total/1024).toFixed(1)+' KiB';
      return Math.round(done)+' / '+Math.round(total)+' B';
    }
    const single=fmtBytes(done);
    return single?single+' '+t('prog_unknown_total'):'';
  }
  function hideProgress(){
    const wrap=$('run-progress-wrap');
    if(wrap)wrap.hidden=true;
    const lbl=$('progress-label');
    if(lbl){lbl.textContent='';lbl.hidden=true;lbl.className='hint mt12 run-stall-note'}
  }
  function updateProgressUI(job,activeWork){
    const wrap=$('run-progress-wrap');
    if(!wrap)return;
    const p=job.progress;
    const finishing=job.phase==='finishing';
    const lbl=$('progress-label');
    if(!activeWork||(!p&&!finishing)){
      wrap.hidden=true;
      if(lbl){lbl.textContent='';lbl.hidden=true}
      return;
    }
    const stage=finishing?'finishing':String(p?.stage||'');
    const target=finishing?'':String(p?.target||'');
    const hasBytes=typeof p?.bytes==='number'&&Number.isFinite(p.bytes)&&p.bytes>=0;
    const hasTotal=typeof p?.total==='number'&&Number.isFinite(p.total)&&p.total>0;
    const backup=stage.startsWith('backup-');
    const bytes=hasBytes?p.bytes:0, total=hasTotal?p.total:0;
    const valid=backup&&hasBytes&&hasTotal&&bytes<=total;
    const showRatio=valid&&(stage==='backup-read'||stage==='backup-save')&&bytes<total;
    const age=Number.isFinite(job.progress_age_seconds)?Math.max(0,job.progress_age_seconds):null;
    const scopeEl=$('run-progress-scope'), pctEl=$('run-progress-pct');
    const barEl=$('run-progress-bar'), fillEl=$('run-progress-fill');
    const tgtEl=$('run-progress-target'), bytesEl=$('run-progress-bytes');
    wrap.hidden=false;
    const pct=showRatio?Math.floor(bytes/total*100):null;
    if(pctEl)pctEl.textContent=pct!==null?pct+'%':'';
    if(barEl){
      if(showRatio)barEl.value=bytes/total*100;
      else if(typeof barEl.removeAttribute==='function')barEl.removeAttribute('value');
    }
    if(fillEl&&fillEl.style){
      if(showRatio){
        fillEl.className='progress-fill';
        fillEl.style.width=Math.max(0,Math.min(100,bytes/total*100)).toFixed(1)+'%';
      }else{
        fillEl.className='progress-fill indeterminate';
        fillEl.style.width='';
      }
    }
    const stageMap={'backup-read':'prog_backup_read','backup-save':'prog_backup_save','backup-verify':'prog_backup_verify',read:'prog_stage_read','boot-read':'prog_stage_boot_read',hash:'prog_stage_hash',write:'prog_stage_write',readback:'prog_stage_readback',finishing:'prog_stage_finishing'};
    const stageLabel=stageMap[stage]?t(stageMap[stage]):t('prog_scope_activity');
    if(tgtEl)tgtEl.textContent=target?stageLabel+' · '+target:stageLabel;
    if(scopeEl){
      if(stage==='backup-verify')scopeEl.textContent=t('prog_scope_verify');
      else if(backup)scopeEl.textContent=t('prog_scope_backup');
      else scopeEl.textContent='';
    }
    if(bytesEl)bytesEl.textContent=backup&&hasBytes?fmtPair(bytes,valid?total:0):'';
    if(lbl){
      // Only surface silence elapsed time when there is a noticeable pause (>= 15s)
      // so normal active transfers stay calm and uncluttered.
      if(age!==null&&age>=15){
        lbl.textContent=t('prog_updated')+' '+age+t('elapsed_unit')+' '+t('prog_quiet_note');
        lbl.className='hint mt12 run-stall-note is-quiet';
        lbl.hidden=false;
      }else{
        lbl.textContent='';
        lbl.className='hint mt12 run-stall-note';
        lbl.hidden=true;
      }
    }
  }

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
      for(const ev of (job.events||[])){
        if(typeof ev.sequence==='number'&&ev.sequence<=cursor)continue;
        if(typeof ev.sequence==='number')cursor=ev.sequence;
        if(ev.kind==='phase'){
          if(ev.phase==='probing')sawProbing=true;
          if(ev.phase==='wait_power')waitPowerCount++;
        }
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
        let activeAssigned=false;
        $('setup-checklist').replaceChildren(...order.map(k=>{
          const li=document.createElement('li');
          const mark=document.createElement('span');
          mark.className='chk-mark';
          if(!(k in job.steps)){
            li.className='done';
            mark.textContent='–';
            li.append(mark,document.createTextNode(t(k==='fota'?'step_fota_skipped':labels[k])));
            return li;
          }
          const done=!!job.steps[k];
          if(done){
            li.className='done';
            mark.textContent='✓';
          }else if(!activeAssigned){
            activeAssigned=true;
            li.className='active';
            mark.textContent='›';
          }else{
            mark.textContent='○';
          }
          li.append(mark,document.createTextNode(t(labels[k])));
          return li;
        }));
      }
      const needsPowerCycle=job.phase==='wait_power'&&(sawProbing||waitPowerCount>=2);
      const waitingManual=job.phase==='waiting';
      const activeWork=job.phase==='booting'||job.phase==='running'||job.phase==='finishing';
      const checkingDevice=!activeWork&&!needsPowerCycle&&!waitingManual&&job.status==='running';

      if(checkingDevice){
        $('run-spinner').hidden=false;
        $('run-title').textContent=t('checking_device_title');
        $('run-sub').textContent=t('checking_device_hint');
        hideProgress();
      }else if(needsPowerCycle){
        $('run-spinner').hidden=true;
        $('run-title').textContent=t('connecting');
        $('run-sub').textContent=t('connecting_hint');
        hideProgress();
      }else if(waitingManual){
        $('run-spinner').hidden=false;
        $('run-title').textContent=t('waiting_manual_title');
        $('run-sub').textContent=t('waiting_manual_hint');
        hideProgress();
      }else{
        $('run-spinner').hidden=false;
        const readOnlyRun=action==='backup'||isPreview||isDryRun||isStatus;
        if(action==='inspect'){
          $('run-title').textContent=t('booting_title');
          $('run-sub').textContent=t('booting_hint');
        }else if(isPreview){
          $('run-title').textContent=t('preview_running_title');
          $('run-sub').textContent=t('preview_running_sub');
        }else if(isDryRun){
          $('run-title').textContent=t('run_title_loader_check');
          $('run-sub').textContent=t('run_sub_readonly');
        }else if(isStatus){
          $('run-title').textContent=t('run_title_fota_check');
          $('run-sub').textContent=t('run_sub_readonly');
        }else if(action==='setup'){
          $('run-title').textContent=t('installing_title');
          $('run-sub').textContent=t('do_not_turn_off');
        }else{
          const titleKey='run_title_'+action;
          $('run-title').textContent=I18N[lang][titleKey]?t(titleKey):t('running_title');
          $('run-sub').textContent=t(readOnlyRun?'run_sub_readonly':'do_not_turn_off');
        }
        if(!bootStart)bootStart=Date.now();
        updateProgressUI(job,activeWork);
        // Only show a calm boot expectation elapsed time when booting maintenance mode
        // and no progress payload is present yet.
        if(activeWork&&!job.progress&&job.phase!=='finishing'){
          const sec=Math.floor((Date.now()-bootStart)/1000);
          const lbl=$('progress-label');
          if(lbl&&sec>=10){
            lbl.textContent=t('booting_elapsed')+' '+sec+t('elapsed_unit');
            lbl.className='hint mt12 run-stall-note';
            lbl.hidden=false;
          }
        }
      }

      if(job.status==='complete'||job.status==='failed'){
        busy=false;
        hideProgress();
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
        const doneTitleKey=action==='backup'?'rec_done_backup_title':'rec_done_title';
        const isNoopDone=job.result&&job.result.status==='no-op';
        const doneSubKey=action==='backup'?'rec_done_backup_sub':isNoopDone?'rec_done_noop_sub':(action==='fota'?'rec_done_fota_sub':(action==='boot-slot'?'rec_done_bootslot_sub':'rec_done_sub'));
        $('done-title').dataset.i18n=doneTitleKey;
        $('done-sub').dataset.i18n=doneSubKey;
        $('done-title').textContent=t(doneTitleKey);
        $('done-sub').textContent=t(doneSubKey);
        $('btn-done-actions').hidden=false;
        if(typeof renderDoneExtra==='function')renderDoneExtra(action,job);
        renderView();
        return job;
      }
      await new Promise(r=>setTimeout(r,450));
    }
  }catch(e){hideProgress();$('reconnecting').hidden=true;$('run-cancel-wrap').hidden=true;busy=false;renderView();showErr(e)}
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
  if(input){input.value=finalPath;input.title=finalPath}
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
