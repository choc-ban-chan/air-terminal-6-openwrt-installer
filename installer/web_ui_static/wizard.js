function renderOsGuide(){
  if(!$('os-guide'))return;
  $('os-guide').textContent=t(detectedOs+'_guide');
  $('os-fields').textContent=t(detectedOs+'_fields');
  $('network-doc').href={
    mac:'https://support.apple.com/guide/mac-help/mh14129/mac',
    win:'https://support.microsoft.com/en-us/windows/experience/connectivity-networking/essential-network-settings-and-tasks-in-windows',
    linux:'https://help.gnome.org/gnome-help/net-fixed-ip-address.html.en'
  }[detectedOs];
}

function renderPorts(){
  const sel=$('uart-select');
  if(!sel)return;
  const prev=sel.value;
  sel.replaceChildren();
  if(ports.length){
    for(const p of ports)sel.add(new Option(p,p));
  }else{
    sel.add(new Option(t('serial_none'),''));
  }
  sel.add(new Option(t('serial_manual'),'__manual__'));
  sel.add(new Option(t('serial_omit'),'__omit__'));
  if(prev&&(ports.includes(prev)||prev==='__manual__'||prev==='__omit__'))sel.value=prev;
  else if(ports.length)sel.value=ports[0];
  else sel.value='';
  $('uart-manual-wrap').hidden=sel.value!=='__manual__';
  syncButtons();
}

function renderAddresses(){
  if(!config||!$('address'))return;
  const sel=$('address'),prev=sel.value;
  sel.replaceChildren();
  const list=config.addresses.filter(a=>!a.loopback).sort((a,b)=>(b.address==='192.168.3.250')-(a.address==='192.168.3.250'));
  for(const r of list){
    const tag=r.link_up===false?' ['+t('link_down_tag')+']':'';
    sel.add(new Option(r.address+' ('+r.interface+tag+')',r.address));
  }
  sel.add(new Option(t('manual'),'manual'));
  if(prev&&(list.some(a=>a.address===prev)||prev==='manual'))sel.value=prev;
  else sel.value=list[0]?.address||'manual';
  $('manual-ip-wrap').hidden=sel.value!=='manual';
  syncButtons();
}

function renderWizDeviceSummary(){
  const box=$('wiz-device-summary');
  if(!box)return;
  box.replaceChildren();
  const st=inspection();
  if(!st)return;
  const bc=st.boot_control;
  const parts=[
    (lang==='ja'?'検出: ':'Detected: ')+t('stock_badge')+(st.stock?' '+st.stock:''),
    'Slot '+(st.slot||'?').toUpperCase(),
    bc?t('preferred_slot')+': Slot '+bc.preferred_slot.toUpperCase():''
  ].filter(Boolean);
  box.append(el('p',{className:'info-note',textContent:parts.join(' · ')}));
}

function renderHash(){
  if(!$('trusted'))return;
  $('trusted').placeholder=t('trusted_placeholder');
  if(!image){
    $('hash').textContent=t('hash_wait');
    $('hash').className='hash-val empty';
  }else{
    $('hash').textContent=image.sha256;
    $('hash').className='hash-val';
  }
  const b=$('hash-badge'),ent=$('trusted').value.trim().toLowerCase();
  let shaStatus='pending',fmtStatus='pending';
  if(image){
    fmtStatus=image.verification?.format||'verified';
    if(!ent){
      b.hidden=true;
      shaStatus='computed_only';
    }else{
      b.hidden=false;
      const ok=verified(image,ent);
      b.textContent=t(ok?'hash_match':'hash_mismatch');
      b.className='badge '+(ok?'ok':'err');
      shaStatus=ok?'matched_local':'mismatch';
    }
  }else{
    b.hidden=true;
  }
  renderVerifyBox('wiz-verify-mount',{sha256:shaStatus,format:fmtStatus,signature:'not_checked'});
  syncButtons();
}

let setupRevision=0;
function invalidateSetupReview(){
  setupRevision++;
  $('confirm-cancel').onclick?.();
  for(const id of ['wiz-backup-warnings','wiz-review-summary','wiz-review-impact','wiz-review-warnings']){
    $(id).replaceChildren();
  }
}
const checkWizardImage=bindImageInput('openwrt',$('file'),$('image-local-path'),$('drop'),$('upload-progress'),
  (info,path,name)=>{
    image=info;
    if(!info)invalidateSetupReview();
    $('drop-label').textContent=info?name:t('drop');
    syncPathBar($('image-local-path'),$('image-local-path-bar'),$('image-local-path-full'));
    renderHash();renderStorage();
  });

function checkLocalOpenwrtImage(){
  return checkWizardImage();
}

function buildSetupParams(){
  if(!verified())throw Error(t('hash_mismatch'));
  const four=document.querySelector('[name=layout]:checked').value==='four';
  return {
    ...connParams(),
    backup:$('backup').value.trim(),
    image:image.image,
    sha256:effectiveSha256(image,$('trusted').value),
    prevent_updates:$('prevent-updates').checked,
    p43_sectors:Number($('stock-size').value)*2048,
    p44_sectors:Number($('kernel-size').value)*2048,
    p45_sectors:four?1048576:null
  };
}

function setupImpactData(params,planObj){
  const isJa=lang==='ja';
  const four=params.p45_sectors!==null;
  const lay=four?t('layout_4'):t('layout_3');
  const fotaNote=params.prevent_updates?(isJa?'、純正自動更新のブロック':' and stock auto-update blocking'):'';
  return {
    change:isJa
      ? '導入前の標準バックアップを「'+params.backup+'」へ保存した後'+fotaNote+'、'+lay+'構成で OpenWrt と起動ローダーを導入し、Slot B を次回起動先に設定します。'
      : 'Saves the pre-install stock backup to "'+params.backup+'"'+fotaNote+', installs OpenWrt and the boot loader ('+lay+'), and prepares Slot B for next boot.',
    keep:isJa
      ? '純正ファームウェア保護部（Slot A・boot0/1・校正データ）、個体情報、PC に保存したバックアップ。'
      : 'Protected stock firmware (Slot A, boot0/1, calibration), device identity, and the backup saved on your PC.',
    erase:isJa
      ? '既存の p43 空き領域を再構成して OpenWrt 用パーティションを作成します。'
      : 'Shrinks p43 and repartitions its remaining space for OpenWrt.',
    reboot:t('imp_reboot_yes'),
    next:isJa?'Slot B（導入後の OpenWrt）':'Slot B (OpenWrt after install)'
  };
}

let wizBackupPlanTimer=null;
async function refreshWizBackupWarnings(){
  const revision=setupRevision;
  const box=$('wiz-backup-warnings');
  if(!box)return;
  const folder=$('backup').value.trim();
  if(!folder||!image||!verified()){box.replaceChildren();return}
  try{
    const params=buildSetupParams();
    const p=await api('plan',{action:'setup',params});
    if(revision!==setupRevision)return;
    const w=(p.warnings||[]).filter(c=>c==='KEEP_BACKUP_PRIVATE'||c==='BACKUP_INSIDE_INSTALLER');
    renderWarnings(box,w);
  }catch{
    if(revision===setupRevision)box.replaceChildren();
  }
}

async function renderWizReview(){
  const revision=setupRevision;
  const sum=$('wiz-review-summary'),imp=$('wiz-review-impact'),warns=$('wiz-review-warnings');
  if(!sum)return;
  sum.replaceChildren();imp.replaceChildren();warns.replaceChildren();
  let params;
  try{params=buildSetupParams()}catch{return}
  const four=params.p45_sectors!==null;
  const rows=[
    [t('review_image'),(image.name||'sysupgrade.bin')+' ('+size(image.bytes)+')'],
    [t('verify_sha_lbl'),t($('trusted').value.trim()?'verify_matched_local':'verify_computed_only')],
    [t('review_layout'),four?t('four'):t('three')],
    [t('review_kernel'),exactCapacity(params.p44_sectors*512)],
    [t('review_stock_p43'),exactCapacity(params.p43_sectors*512)],
    [t('review_backup'),params.backup],
    [t('review_fota'),params.prevent_updates?t('fota_opt_block'):t('fota_opt_keep')]
  ];
  for(const [k,v] of rows){
    sum.append(el('dt',{textContent:k}),el('dd',{textContent:v}));
  }
  try{
    const p=await api('plan',{action:'setup',params});
    if(revision!==setupRevision)return;
    renderImpactList(imp,setupImpactData(params,p));
    renderWarnings(warns,p.warnings);
  }catch(e){
    if(revision!==setupRevision)return;
    renderImpactList(imp,setupImpactData(params,null));
    showErr(e);
  }
}

function confirmSetupModal(params,review){
  return new Promise(res=>{
    const d=$('confirm');
    const expiresAt=Date.now()+Math.max(10,(review.expires_in||120)-5)*1000;
    $('confirm-title').textContent=t('confirm_title');
    $('confirm-sub').textContent=t('confirm_sub');
    renderImpactList('confirm-impact',setupImpactData(params,review.plan));
    renderWarnings('confirm-warnings',review.plan?.warnings||[]);
    const techText=formatPlanTech(review.plan,[
      'Execution order: backup -> '+(params.prevent_updates?'fota -> ':'')+'install -> slot',
      'Backup: '+params.backup,
      'Layout: '+(params.p45_sectors===null?'3 partitions':'4 partitions'),
      'p43: '+exactCapacity(params.p43_sectors*512)+' | p44: '+exactCapacity(params.p44_sectors*512),
      'Block FOTA: '+(params.prevent_updates?'yes':'no'),
      'Image SHA-256: '+params.sha256.slice(0,16)+'...',
      t('verify_sha_lbl')+': '+t($('trusted').value.trim()?'verify_matched_local':'verify_computed_only')
    ]);
    $('confirm-tech').textContent=techText;
    $('confirm-tech-wrap').hidden=!techText.trim();
    $('confirm-tech-wrap').open=false;
    $('confirm-power').hidden=!review.plan?.power_warning;
    $('confirm-check').checked=false;
    $('confirm-run').textContent=t('run_setup');
    $('confirm-run').className='danger solid';
    $('confirm-run').disabled=true;

    const timer=setInterval(()=>{
      if(Date.now()>=expiresAt){
        done(false);
        showErr(Error(t('confirm_expired')));
      }
    },1000);

    const done=v=>{
      clearInterval(timer);
      d.close();
      d.oncancel=null;
      $('confirm-run').onclick=null;
      $('confirm-cancel').onclick=null;
      $('confirm-check').onchange=null;
      res(v);
    };
    $('confirm-check').onchange=()=>{$('confirm-run').disabled=!$('confirm-check').checked};
    $('confirm-run').onclick=()=>{
      if(Date.now()>=expiresAt){done(false);showErr(Error(t('confirm_expired')));return}
      done(true);
    };
    $('confirm-cancel').onclick=()=>done(false);
    d.oncancel=e=>{e.preventDefault();done(false)};
    d.showModal();
  });
}

async function startJobUI(action,params,confirmation,opts){
  busy=true;cursor=0;
  if(action==='inspect'||(action==='loader-update'&&!params.preview))actState.loaderDryRun=null;
  const targetDesc=params.target?action+' ('+params.target+')':params.slot?action+' (Slot '+params.slot.toUpperCase()+')':params.mode?action+' ('+params.mode+')':action;
  lastRunContext={
    action,
    targetLabel:targetDesc,
    backupPath:params.backup||params.recovery_backup||config?.backup_done||'',
    lastStage:'',
    lastTarget:''
  };
  $('reconnecting').hidden=true;
  $('run-cancel-wrap').hidden=true;
  $('setup-checklist').hidden=action!=='setup';
  $('manual-cmd-box').hidden=true;
  if($('run-progress-wrap'))$('run-progress-wrap').hidden=true;
  $('progress-label').textContent='';
  const isPreview=!!(opts&&opts.preview);
  const isDryRun=!!(opts&&opts.dryRun);
  $('run-spinner').hidden=false;
  $('run-title').textContent=t('checking_device_title');
  $('run-sub').textContent=t('checking_device_hint');
  if(action==='setup')step=6;
  else if(mode==='recovery'&&action!=='inspect'&&!isPreview&&!isDryRun&&!(opts&&opts.statusOnly))step=4;
  renderView();
  const payload={action,params};
  if(confirmation)payload.confirmation=confirmation;
  const job=await api('jobs',payload);
  return poll(job.id,action,opts);
}

async function runInspect(){
  if(busy)return;clearErr();
  inspectStale=true;
  try{
    await startJobUI('inspect',connParams(),null);
  }catch(e){
    busy=false;
    if(mode==='install'||!inspection())step=2;
    renderView();showErr(e);
  }
}

async function runWizardSetup(){
  if(busy)return;clearErr();
  const revision=setupRevision;
  try{
    const params=buildSetupParams();
    const review=await api('confirm',{action:'setup',params});
    if(revision!==setupRevision||mode!=='install'||step!==6)return;
    if(!await confirmSetupModal(params,review)||revision!==setupRevision)return;
    await startJobUI('setup',params,review.confirmation);
  }catch(e){
    if(revision!==setupRevision)return;
    busy=false;renderView();showErr(e);
  }
}

function renderDoneExtra(action,job){
  lastDoneAction=action;
  lastDoneJob=job;
  const box=$('done-extra');
  if(!box)return;
  box.replaceChildren();
  const r=job&&job.result;

  const buildPathDd=pathStr=>el('dd',{className:'path-dd'},
    el('code',{className:'path-full',textContent:pathStr}),
    el('button',{type:'button',className:'link-btn',textContent:t('copy_path'),onclick:()=>copyText(pathStr,'path_copied')})
  );

  if(action==='setup'){
    const savedPath=config?.backup_done||lastRunContext?.backupPath||'';
    if(savedPath){
      box.append(el('dl',{className:'summary-dl'},
        el('dt',{textContent:t('result_backup_path')}),buildPathDd(savedPath)
      ));
    }
    box.append(
      el('p',{className:'info-note'+(savedPath?' mt12':''),textContent:t('done_backup_keep')}),
      el('p',{className:'notice',textContent:t('done_recovery_note')})
    );
    return;
  }

  const dl=el('dl',{className:'summary-dl'});
  let hasRows=false;
  if(action==='backup'&&r){
    hasRows=true;
    const savedPath=r.path||config?.backup_done||lastRunContext?.backupPath||'';
    if(savedPath){
      dl.append(el('dt',{textContent:t('result_backup_path')}),buildPathDd(savedPath));
    }
    dl.append(
      el('dt',{textContent:t('result_files')}),el('dd',{textContent:String(r.files??'-')}),
      el('dt',{textContent:t('result_kind')}),el('dd',{textContent:r.kind==='pre-install-stock'?t('result_kind_stock'):t('result_kind_snapshot')})
    );
    const compBytes=typeof r.stored_bytes==='number'?r.stored_bytes:(typeof r.total_bytes==='number'?r.total_bytes:null);
    if(compBytes!==null&&Number.isFinite(compBytes)&&compBytes>=0){
      dl.append(el('dt',{textContent:t('result_compressed_size')}),el('dd',{textContent:size(compBytes)}));
    }
  }
  if(action==='fota'&&r){
    hasRows=true;
    const stKey=r.status==='disabled'?'result_fota_disabled':r.status==='enabled'?'result_fota_enabled':'result_fota_mixed';
    dl.append(
      el('dt',{textContent:t('result_status')}),el('dd',{textContent:t(stKey)}),
      el('dt',{textContent:t('fota_cur_a')}),el('dd',{textContent:r.slots?.a?.enabled===0?t('on'):t('off')}),
      el('dt',{textContent:t('fota_cur_b')}),el('dd',{textContent:r.slots?.b?.enabled===0?t('on'):t('off')})
    );
  }
  if(action==='boot-slot'&&r){
    hasRows=true;
    dl.append(
      el('dt',{textContent:t('result_status')}),el('dd',{textContent:r.status==='no-op'?t('result_noop'):t('result_updated')}),
      el('dt',{textContent:t('preferred_slot')}),el('dd',{textContent:'Slot '+String(r.slot||'').toUpperCase()})
    );
  }
  if(action==='loader-update'&&r){
    hasRows=true;
    dl.append(
      el('dt',{textContent:t('result_status')}),el('dd',{textContent:r.status==='no-op'?t('result_noop'):t('result_updated')}),
      el('dt',{textContent:t('loader_installed')}),el('dd',{textContent:r.target_version||t('loader_unversioned')})
    );
  }
  if((action==='selective-restore'||action==='image-write')&&r&&r.partitions){
    hasRows=true;
    for(const [part,st] of Object.entries(r.partitions)){
      dl.append(
        el('dt',{textContent:part}),
        el('dd',{textContent:st==='unchanged'?t('result_unchanged'):t('result_restored')})
      );
    }
  }
  if(hasRows)box.append(dl);

  // If snapshot was cleared after write, offer quick re-inspect
  $('btn-done-reinspect').hidden=!!inspection();

  // D1: After reflash / image-write / loader-update, surface boot-slot guidance if needed
  const after=r?.plan?.boot_after||r?.boot_after;
  if(after&&after.openwrt_action&&after.openwrt_action!=='none'){
    const k='bcab_action_'+after.openwrt_action;
    if(I18N[lang][k]){
      box.append(el('p',{className:'notice',textContent:t(k)}));
      box.append(el('div',{className:'mt10'},
        el('button',{type:'button',textContent:t('open_bootslot_btn'),onclick:()=>{
          clearErr();step=3;openActionView('boot-slot');
        }})
      ));
    }
  }
  if(action==='backup'){
    box.append(el('p',{className:'info-note mt12',textContent:t('warn_KEEP_BACKUP_PRIVATE')}));
  }
}
