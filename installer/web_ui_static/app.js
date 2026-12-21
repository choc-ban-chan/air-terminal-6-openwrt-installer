function renderStepper(){
  const elBox=$('stepper');
  if(!elBox)return;
  elBox.replaceChildren();
  if(mode==='install'){
    const keys=['step_prepare','step_connect','step_image','step_layout','step_backup_opt','step_review'];
    const cur=busy?7:step;
    keys.forEach((k,i)=>{
      const n=i+1;
      const cls=cur>6?'done':(cur===n?'active':cur>n?'done':'');
      elBox.append(el('span',{className:'step-pill'+(cls?' '+cls:''),textContent:(cur>n?'✓ ':n+'. ')+t(k)}));
    });
  }else{
    const keys=['step_prepare','step_connect','rec_step_choose','rec_step_action','rec_step_run'];
    const cur=busy?5:step===4?6:step===3&&activeAction?4:step;
    keys.forEach((k,i)=>{
      const n=i+1;
      const cls=cur>n?'done':cur===n?'active':'';
      elBox.append(el('span',{className:'step-pill'+(cls?' '+cls:''),textContent:(cur>n?'✓ ':n+'. ')+t(k)}));
    });
  }
}

function maxPartitionNum(st){
  if(!st||!st.partitions)return 0;
  return Object.keys(st.partitions).map(Number).reduce((a,b)=>Math.max(a,b),0);
}

function isStock43SlotB(st){
  if(!st)return false;
  if(st.state!=='stock')return false;
  if((st.layout_kind&&st.layout_kind!=='stock_43')||maxPartitionNum(st)!==43)return false;
  return st.slot === 'b' && typeof st.kernel === 'string' && st.kernel.length <= 64 &&
    /^5\.4\.[0-9]+(?:\+|[-._+][a-zA-Z0-9][-._+a-zA-Z0-9]*)?$/.test(st.kernel);
}

function isQualifiedStockForSetup(st){
  if(typeof st?.setup_allowed==='boolean')return st.setup_allowed;
  if(!isStock43SlotB(st))return false;
  const bc=st.boot_control;
  return !!(bc&&bc.supported&&bc.warm&&bc.warm.s00_bcab_ok);
}

function renderView(){
  $('view-home').hidden=mode!=='home';
  $('view-flow').hidden=mode==='home';
  if(mode==='home')return;
  renderStepper();
  $('step-prepare').hidden=step!==1||busy;
  $('step-connect').hidden=step!==2||busy;
  $('rec-direct-wrap').hidden=mode!=='recovery';
  $('step-install-image').hidden=!(mode==='install'&&step===3&&!busy);
  $('step-install-layout').hidden=!(mode==='install'&&step===4&&!busy);
  $('step-install-backup').hidden=!(mode==='install'&&step===5&&!busy);
  $('step-install-review').hidden=!(mode==='install'&&step===6&&!busy);
  $('step-recovery-choose').hidden=!(mode==='recovery'&&step===3&&!activeAction&&!busy);
  $('step-recovery-action').hidden=!(mode==='recovery'&&step===3&&!!activeAction&&!busy);
  $('step-running').hidden=!busy;
  $('step-done').hidden=!(!busy&&((mode==='install'&&step===7)||(mode==='recovery'&&step===4)));

  if(mode==='install'&&step===3&&!busy){
    const st=inspection();
    const installed=st&&st.state==='installed';
    const needsBcabReset=isStock43SlotB(st)&&st.boot_control&&st.boot_control.supported&&!st.boot_control.warm?.s00_bcab_ok;
    const qualified=isQualifiedStockForSetup(st);
    const blocked=!!st&&!qualified;
    $('already-installed-box').hidden=!blocked;
    $('already-installed-msg').textContent=t(installed?'already_installed':needsBcabReset?'stock_bcab_needs_reset':'stock_not_qualified');
    $('switch-to-rec').textContent=t(needsBcabReset?'open_bootslot_from_wiz':'go_recovery');
    $('switch-to-rec').dataset.openBootSlot=needsBcabReset?'true':'false';
    $('install-image-body').hidden=blocked;
    if(!blocked){renderWizDeviceSummary();renderHash()}
  }
  if(mode==='install'&&step===4&&!busy)renderStorage();
  if(mode==='install'&&step===5&&!busy)refreshWizBackupWarnings();
  if(mode==='install'&&step===6&&!busy)renderWizReview();
  if(mode==='recovery'&&step===3&&!activeAction&&!busy){renderRecoveryState();renderMaintenanceList()}
  if(mode==='recovery'&&step===3&&activeAction&&!busy)renderActionView();
  syncButtons();
}

function syncButtons(){
  const hasIp=!!ipValue();
  const uartSel=$('uart-select')?.value;
  const hasUart=uartSel==='__omit__'||!!uartValue();
  if($('btn-connect'))$('btn-connect').disabled=busy||!hasIp||!hasUart;
  if($('btn-rec-direct'))$('btn-rec-direct').disabled=busy||!hasIp;
  if($('btn-img-next'))$('btn-img-next').disabled=busy||!verified();
  const layoutBad=$('btn-start-install')?.dataset.bad==='true';
  if($('btn-layout-next'))$('btn-layout-next').disabled=busy||layoutBad;
  if($('btn-backup-next'))$('btn-backup-next').disabled=busy||!$('backup')?.value.trim();
  if($('btn-start-install'))$('btn-start-install').disabled=busy||!verified()||layoutBad||!$('backup')?.value.trim();
}

function translate(){
  document.documentElement.lang=lang;
  for(const l of ['en','ja']){
    const b=$('lang-'+l);
    if(b)b.setAttribute('aria-pressed',String(l===lang));
  }
  document.querySelectorAll('[data-i18n]').forEach(node=>{
    if(node.id==='drop-label'&&image)return;
    if(I18N[lang][node.dataset.i18n])node.textContent=t(node.dataset.i18n);
  });
  if($('backup'))$('backup').placeholder=t('backup_placeholder');
  if($('done-title')?.dataset.i18n)$('done-title').textContent=t($('done-title').dataset.i18n);
  if($('done-sub')?.dataset.i18n)$('done-sub').textContent=t($('done-sub').dataset.i18n);
  renderOsGuide();renderPorts();renderAddresses();renderHash();renderStorage();
  syncPathBar($('backup'),$('backup-path-bar'),$('backup-path-full'));
  syncPathBar($('image-local-path'),$('image-local-path-bar'),$('image-local-path-full'));
  if(lastShownErr&&!$('alert')?.hidden)showErr(lastShownErr);
  if(lastDoneAction&&lastDoneJob&&!busy&&((mode==='install'&&step===7)||(mode==='recovery'&&step===4))){
    renderDoneExtra(lastDoneAction,lastDoneJob);
  }
  renderView();
}

async function restoreActiveJobIfAny(){
  if(!config||!config.active_job||busy)return;
  const jobId=config.active_job;
  try{
    const job=await api('jobs/'+jobId+'?after=0');
    const act=job.action||'inspect';
    mode=act==='setup'?'install':'recovery';
    step=act==='setup'?6:4;
    activeAction=null;
    busy=true;
    cursor=0;
    $('setup-checklist').hidden=act!=='setup';
    if($('run-progress-wrap'))$('run-progress-wrap').hidden=true;
    $('run-spinner').hidden=false;
    $('run-title').textContent=t('checking_device_title');
    $('run-sub').textContent=t('checking_device_hint');
    renderView();
    await poll(jobId,act);
  }catch(e){
    busy=false;renderView();showErr(e);
  }
}

// Wire events
document.querySelectorAll('[data-lang]').forEach(b=>b.onclick=()=>{lang=b.dataset.lang;translate()});

const goHome=async()=>{
  if(busy){
    if(!currentJob?.can_cancel)return;
    try{await api('cancel',{id:currentJob.id})}catch{}
    busy=false;
  }
  invalidateActionConfirm(false);
  activeAction=null;mode='home';step=1;clearErr();renderView();
};
$('brand-home').onclick=$('btn-home').onclick=$('btn-done-home').onclick=goHome;

$('go-install').onclick=()=>{activeAction=null;mode='install';step=1;clearErr();renderView()};
$('go-recovery').onclick=()=>{
  activeAction=null;mode='recovery';
  step=inspection()?3:1;
  clearErr();renderView();
};
$('switch-to-rec').onclick=()=>{
  const openSlot=$('switch-to-rec').dataset.openBootSlot==='true';
  mode='recovery';
  step=inspection()?3:1;
  clearErr();
  if(openSlot&&inspection()){openActionView('boot-slot')}
  else{activeAction=null;renderView()}
};
$('btn-prep-next').onclick=()=>{step=2;clearErr();renderView();Promise.all([refreshPorts(),loadConfig()]).catch(showErr)};
$('btn-conn-back').onclick=()=>{step=1;clearErr();renderView()};
$('btn-connect').onclick=()=>runInspect();
$('btn-rec-direct').onclick=()=>{activeAction=null;step=3;clearErr();renderView()};
$('btn-img-back').onclick=$('btn-rec-back').onclick=()=>{activeAction=null;step=2;clearErr();renderView()};
$('btn-img-next').onclick=()=>{step=4;clearErr();renderView()};
$('btn-layout-back').onclick=()=>{step=3;clearErr();renderView()};
$('btn-layout-next').onclick=()=>{step=5;clearErr();renderView()};
$('btn-backup-back').onclick=()=>{step=4;clearErr();renderView()};
$('btn-backup-next').onclick=()=>{step=6;clearErr();renderView()};
$('btn-review-back').onclick=()=>{step=5;clearErr();renderView()};
$('btn-start-install').onclick=()=>runWizardSetup();
$('btn-done-actions').onclick=()=>{activeAction=null;mode='recovery';step=3;clearErr();renderView()};
$('btn-done-reinspect').onclick=()=>{activeAction=null;mode='recovery';clearErr();runInspect()};
$('btn-cancel-wait').onclick=async()=>{
  if(!currentJob?.can_cancel)return;
  try{await api('cancel',{id:currentJob.id})}catch(e){showErr(e)}
};

$('uart-refresh').onclick=refreshPorts;
$('ip-refresh').onclick=loadConfig;
$('uart-select').onchange=()=>{$('uart-manual-wrap').hidden=$('uart-select').value!=='__manual__';syncButtons()};
$('uart-manual').oninput=$('manual-address').oninput=syncButtons;
$('backup').oninput=()=>{
  syncPathBar($('backup'),$('backup-path-bar'),$('backup-path-full'));
  syncButtons();
  clearTimeout(wizBackupPlanTimer);
  wizBackupPlanTimer=setTimeout(refreshWizBackupWarnings,250);
};
if($('backup-path-copy'))$('backup-path-copy').onclick=()=>copyText($('backup').value.trim(),'path_copied');
if($('image-local-path-copy'))$('image-local-path-copy').onclick=()=>copyText($('image-local-path').value.trim(),'path_copied');
$('address').onchange=()=>{$('manual-ip-wrap').hidden=$('address').value!=='manual';syncButtons()};
$('trusted').oninput=()=>{invalidateSetupReview();renderHash()};
$('btn-check-local-image').onclick=checkLocalOpenwrtImage;
$('stock-size').oninput=renderStorage;
$('kernel-size').oninput=renderStorage;
document.querySelectorAll('[name=layout]').forEach(el=>el.onchange=renderStorage);
$('copy').onclick=async()=>{try{await navigator.clipboard.writeText($('bootstrap').value);$('copy').textContent=t('copied')}catch{$('bootstrap').select()}};
$('browse').onclick=()=>openFolders('backup','new','pre-install-stock',()=>{syncPathBar($('backup'),$('backup-path-bar'),$('backup-path-full'));refreshWizBackupWarnings()});
$('folder-root').onchange=()=>browse($('folder-root').value);
$('folder-up').onclick=()=>browse(folderState.root,folderState.parent||'');
$('folder-cancel').onclick=()=>$('folders').close();
$('folder-use').onclick=()=>{
  if(!folderState)return;
  applyFolderPath(folderTarget,folderState.path,folderMode,folderPrefix,folderOnChange);
  $('folders').close();
};

translate();
renderView();
if(key){
  Promise.all([loadConfig(),refreshPorts()])
    .then(()=>restoreActiveJobIfAny())
    .catch(showErr);
}
