const MAINT_GROUPS=[
  {id:'backup_restore',titleKey:'group_backup_restore',actions:['backup','rollback','selective-restore']},
  {id:'openwrt_maint',titleKey:'group_openwrt_maint',noteKey:'group_openwrt_note',actions:['loader-update','reflash']},
  {id:'boot_firmware',titleKey:'group_boot_firmware',actions:['boot-slot','image-write','fota']}
];

const ACTION_META={
  'backup':{nameKey:'act_backup_name',descKey:'act_backup_desc',danger:false,readOnly:true},
  'rollback':{nameKey:'act_rollback_name',descKey:'act_rollback_desc',danger:true},
  'selective-restore':{nameKey:'act_selective_name',descKey:'act_selective_desc',danger:true,needsLive:true},
  'loader-update':{nameKey:'act_loader_name',descKey:'act_loader_desc',danger:false},
  'reflash':{nameKey:'act_reflash_name',descKey:'act_reflash_desc',danger:true},
  'boot-slot':{nameKey:'act_bootslot_name',descKey:'act_bootslot_desc',danger:false},
  'image-write':{nameKey:'act_imgwrite_name',descKey:'act_imgwrite_desc',danger:true,needsLive:true},
  'fota':{nameKey:'act_fota_name',descKey:'act_fota_desc',danger:false}
};

const SELECTIVE_GROUPS=[
  {titleKey:'sel_grp_b',items:[
    {id:'slot-b',labelKey:'sel_slot_b',slot:'b'},
    {id:'p39',labelKey:'sel_p39',noteKey:'sel_p39_note',slot:'b'},
    {id:'p38',labelKey:'sel_p38',slot:'b'}
  ]},
  {titleKey:'sel_grp_a',items:[
    {id:'slot-a',labelKey:'sel_slot_a',slot:'a'},
    {id:'p26',labelKey:'sel_p26',slot:'a'},
    {id:'p25',labelKey:'sel_p25',slot:'a'}
  ]},
  {titleKey:'sel_grp_data',items:[
    {id:'p43',labelKey:'sel_p43',noteKey:'sel_p43_note',slot:null}
  ]}
];

const IMGWRITE_TARGETS=[
  {id:'openwrt',labelKey:'iw_openwrt',parts:[]},
  {id:'slot-b',labelKey:'iw_slot_b',parts:['p39','p38'],slot:'b'},
  {id:'p39',labelKey:'iw_p39',parts:['p39'],slot:'b'},
  {id:'p38',labelKey:'iw_p38',parts:['p38'],slot:'b'},
  {id:'slot-a',labelKey:'iw_slot_a',parts:['p26','p25'],slot:'a'},
  {id:'p26',labelKey:'iw_p26',parts:['p26'],slot:'a'},
  {id:'p25',labelKey:'iw_p25',parts:['p25'],slot:'a'}
];

const actState={
  backupDest:'',
  rollbackBackup:'',
  selBackup:'',
  selTarget:'slot-b',
  selRecoverySlot:'a',
  loaderBackup:'',
  loaderRecoveryBackup:'',
  loaderSlotAMode:false,
  loaderDryRun:null,
  reflashImage:null,
  reflashPath:'',
  reflashTrusted:'',
  reflashRecoveryBackup:'',
  reflashSlotAMode:false,
  bootSlot:'b',
  iwTarget:'openwrt',
  iwRecoverySlot:'a',
  iwOpenwrtAck:false,
  iwBackup:'',
  iwRecoveryBackup:'',
  iwSlotAMode:false,
  iwOpenwrtImage:null,
  iwOpenwrtPath:'',
  iwOpenwrtTrusted:'',
  iwParts:{
    p39:{info:null,path:'',trusted:''},
    p38:{info:null,path:'',trusted:''},
    p26:{info:null,path:'',trusted:''},
    p25:{info:null,path:'',trusted:''}
  },
  fotaMode:'disable',
  staticPlan:null,
  livePlan:null,
  livePlanKey:'',
  planError:'',
  pendingConfirm:null,
  confirmTimer:null,
  planReq:0
};

function clearConfirmTimer(){
  if(actState.confirmTimer){clearInterval(actState.confirmTimer);actState.confirmTimer=null}
}

function invalidateActionConfirm(keepLive){
  clearConfirmTimer();
  actState.pendingConfirm=null;
  if(!keepLive){
    actState.livePlan=null;
    actState.livePlanKey='';
  }
  const chk=$('act-check');
  if(chk)chk.checked=false;
}

function syncActionDefaults(id){
  const st=inspection(),bc=st?.boot_control,fota=fotaSnapshot();
  const runningSlot=bc?.booted_slot||st?.slot||'';
  if(config?.backup_done){
    if(!actState.rollbackBackup)actState.rollbackBackup=config.backup_done;
    if(!actState.selBackup)actState.selBackup=config.backup_done;
    if(!actState.iwBackup)actState.iwBackup=config.backup_done;
  }
  if(id==='selective-restore'){
    if(runningSlot==='a'){actState.selRecoverySlot='a';if(['slot-a','p26','p25'].includes(actState.selTarget))actState.selTarget='slot-b'}
    else if(runningSlot==='b'){actState.selRecoverySlot='b';if(['slot-b','p39','p38'].includes(actState.selTarget))actState.selTarget='slot-a'}
  }
  if(id==='image-write'){
    if(runningSlot==='a'){actState.iwSlotAMode=true;actState.iwRecoverySlot='a'}
    else if(runningSlot==='b'){actState.iwSlotAMode=false;actState.iwRecoverySlot='b'}
  }
  if(id==='loader-update'){
    actState.loaderSlotAMode=runningSlot==='a';
  }
  if(id==='reflash'){
    actState.reflashSlotAMode=runningSlot==='a';
  }
  if(id==='boot-slot'&&bc){
    if(bc.openwrt_action==='rearm_b')actState.bootSlot='b';
    else actState.bootSlot=bc.preferred_slot==='a'?'b':'a';
  }
  if(id==='fota'&&fota){
    actState.fotaMode=fota.status==='disabled'?'enable':'disable';
  }
}

function renderMaintenanceList(){
  const mount=$('maint-mount');
  if(!mount)return;
  mount.replaceChildren();
  for(const g of MAINT_GROUPS){
    const sec=el('section',{className:'maint-group'},
      el('h3',{textContent:t(g.titleKey)}),
      g.noteKey?el('p',{className:'group-note',textContent:t(g.noteKey)}):null
    );
    const rows=el('div',{className:'action-rows'});
    for(const id of g.actions){
      const m=ACTION_META[id];
      rows.append(el('div',{className:'action-row'},
        el('div',{className:'action-info'},
          el('div',{className:'action-name',textContent:t(m.nameKey)}),
          el('div',{className:'action-desc',textContent:t(m.descKey)})
        ),
        el('button',{type:'button',className:'action-btn',textContent:t('open_action'),disabled:busy,onclick:()=>openActionView(id)})
      ));
    }
    sec.append(rows);
    mount.append(sec);
  }
}

function openActionView(id){
  clearErr();
  activeAction=id;
  invalidateActionConfirm(false);
  actState.staticPlan=null;
  actState.planError='';
  syncActionDefaults(id);
  step=3;
  renderView();
  window.scrollTo(0,0);
}

function activeImageWriteTarget(){
  return IMGWRITE_TARGETS.find(x=>x.id===actState.iwTarget)||IMGWRITE_TARGETS[0];
}

function isLiveRequired(id){
  if(id==='fota')return !fotaSnapshot();
  if(id==='selective-restore'||id==='image-write')return true;
  if(id==='loader-update'&&actState.loaderSlotAMode)return true;
  if(id==='reflash'&&actState.reflashSlotAMode)return true;
  return false;
}

function buildActionParams(id,forPreview){
  const p={...connParams()};
  if(id==='backup'){
    p.backup=actState.backupDest.trim();
    return p;
  }
  if(id==='rollback'){
    p.backup=actState.rollbackBackup.trim();
  }else if(id==='selective-restore'){
    p.target=actState.selTarget;
    p.backup=actState.selBackup.trim();
    p.recovery_slot=actState.selRecoverySlot;
  }else if(id==='loader-update'){
    p.dry_run=false;
    p.backup=actState.loaderBackup.trim();
    if(actState.loaderDryRun){
      p.current_sha256=actState.loaderDryRun.current_sha256;
      p.target_sha256=actState.loaderDryRun.target_sha256;
    }
    if(actState.loaderSlotAMode&&actState.loaderRecoveryBackup.trim()){
      p.recovery_backup=actState.loaderRecoveryBackup.trim();
    }
  }else if(id==='reflash'){
    if(actState.reflashImage){
      p.image=actState.reflashImage.image;
      p.sha256=effectiveSha256(actState.reflashImage,actState.reflashTrusted);
    }
    if(actState.reflashSlotAMode&&actState.reflashRecoveryBackup.trim()){
      p.recovery_backup=actState.reflashRecoveryBackup.trim();
    }
  }else if(id==='boot-slot'){
    p.slot=actState.bootSlot;
  }else if(id==='image-write'){
    const wt=activeImageWriteTarget();
    p.target=wt.id;
    if(wt.id==='openwrt'){
      p.recovery_slot=actState.iwOpenwrtAck?'a':'';
      if(actState.iwOpenwrtImage){
        p.image=actState.iwOpenwrtImage.image;
        p.sha256=effectiveSha256(actState.iwOpenwrtImage,actState.iwOpenwrtTrusted);
      }
      if(actState.iwSlotAMode&&actState.iwRecoveryBackup.trim()){
        p.recovery_backup=actState.iwRecoveryBackup.trim();
      }
    }else{
      p.backup=actState.iwBackup.trim();
      p.recovery_slot=actState.iwRecoverySlot;
      p.images={};
      for(const part of wt.parts){
        const entry=actState.iwParts[part];
        if(entry&&entry.info){
          p.images[part]={image:entry.info.image,sha256:effectiveSha256(entry.info,entry.trusted)};
        }
      }
    }
  }else if(id==='fota'){
    p.mode=actState.fotaMode;
  }
  if(forPreview){
    p.preview=true;
  }else if(actState.livePlan&&actState.livePlanKey===paramsKeyFor(id,p)&&actState.livePlan.plan_digest){
    p.plan_digest=actState.livePlan.plan_digest;
  }
  return p;
}

function paramsKeyFor(id,params){
  const clean={};
  for(const [k,v] of Object.entries(params)){
    if(k==='preview'||k==='plan_digest')continue;
    clean[k]=v;
  }
  return JSON.stringify([id,clean]);
}

function checkActionReadyForPlan(id){
  if(!ipValue())return {ok:false,reason:lang==='ja'?'接続設定で PC の有線 LAN IP を指定してください。':'Set your PC Ethernet IP in connection settings first.'};
  if(id==='backup'){
    if(!actState.backupDest.trim())return {ok:false,reason:''};
    return {ok:true};
  }
  if(id==='rollback'){
    if(!actState.rollbackBackup.trim())return {ok:false,reason:''};
    return {ok:true};
  }
  if(id==='selective-restore'){
    if(!actState.selBackup.trim())return {ok:false,reason:''};
    return {ok:true};
  }
  if(id==='loader-update'){
    if(!actState.loaderDryRun)return {ok:false,reason:''};
    if(actState.loaderDryRun.current_sha256===actState.loaderDryRun.target_sha256)return {ok:false,noop:true,reason:t('loader_same_note')};
    if(actState.loaderSlotAMode&&!actState.loaderRecoveryBackup.trim())return {ok:false,reason:''};
    if(!actState.loaderBackup.trim())return {ok:false,reason:''};
    return {ok:true};
  }
  if(id==='reflash'){
    if(!actState.reflashImage)return {ok:false,reason:''};
    if(!verified(actState.reflashImage,actState.reflashTrusted))return {ok:false,reason:t('hash_mismatch')};
    if(actState.reflashSlotAMode&&!actState.reflashRecoveryBackup.trim())return {ok:false,reason:''};
    return {ok:true};
  }
  if(id==='boot-slot'){
    return {ok:true};
  }
  if(id==='image-write'){
    const wt=activeImageWriteTarget();
    if(wt.id==='openwrt'){
      if(!actState.iwOpenwrtImage)return {ok:false,reason:''};
      if(!verified(actState.iwOpenwrtImage,actState.iwOpenwrtTrusted))return {ok:false,reason:t('hash_mismatch')};
      if(!actState.iwOpenwrtAck)return {ok:false,reason:''};
      if(actState.iwSlotAMode&&!actState.iwRecoveryBackup.trim())return {ok:false,reason:''};
      return {ok:true};
    }
    if(!actState.iwBackup.trim())return {ok:false,reason:''};
    for(const part of wt.parts){
      const entry=actState.iwParts[part];
      if(!entry||!entry.info)return {ok:false,reason:''};
      if(!verified(entry.info,entry.trusted))return {ok:false,reason:part+': '+t('hash_mismatch')};
    }
    return {ok:true};
  }
  if(id==='fota'){
    const fota=fotaSnapshot();
    if(fota&&((actState.fotaMode==='disable'&&fota.status==='disabled')||(actState.fotaMode==='enable'&&fota.status==='enabled'))){
      return {ok:false,noop:true,reason:t('fota_noop_note')};
    }
    return {ok:true};
  }
  return {ok:true};
}

function currentActionPlan(id){
  const params=buildActionParams(id,false);
  if(actState.livePlan&&actState.livePlanKey===paramsKeyFor(id,params))return actState.livePlan;
  return actState.staticPlan;
}

function actionImpactData(id,planObj){
  const isJa=lang==='ja',st=inspection(),bc=planObj?.boot_before||st?.boot_control;
  const prefStr=bc?'Slot '+bc.preferred_slot.toUpperCase():t('unknown');
  if(id==='backup'){
    const isStock=!st||st.state==='stock';
    return {
      change:isJa
        ? '端末から読み取り、「'+(actState.backupDest.trim()||'（未指定）')+'」に標準 46 ファイルのバックアップを作成します。'
        : 'Reads from the router and saves the standard 46-file backup to "'+(actState.backupDest.trim()||'(not set)')+'".',
      keep:isJa
        ? '端末内のすべてのファームウェア・設定・データ（読み取りのみ）。p44〜p46 は対象外、p2 は構成情報のみ記録します。'
        : 'All firmware, settings, and data on the router (read-only). p44–p46 are excluded; p2 is inventory only.',
      erase:t('imp_none'),
      reboot:t('imp_reboot_no'),
      next:t('imp_unchanged')+' ('+prefStr+')'
    };
  }
  if(id==='rollback'){
    const hasP46=st&&st.partitions&&!!st.partitions[46];
    return {
      change:isJa
        ? '「'+(actState.rollbackBackup.trim()||'（未指定）')+'」から純正パーティション構成、p43、p39 オーバーレイ、導入前の FOTA 設定を復元し、OpenWrt と起動ローダーを削除します。健全な Slot A の無条件上書きは行いません。'
        : 'Restores the stock partition table, p43, p39 overlay, and pre-install FOTA state from "'+(actState.rollbackBackup.trim()||'(not set)')+'", removing OpenWrt and the boot loader. Does not unconditionally overwrite healthy Slot A.',
      keep:isJa
        ? '個体固有データ、校正領域、現在の純正 NV 更新、起動制御（p1）、PC 上のバックアップ。'
        : 'Device identity, calibration, current stock NV updates, boot control (p1), and backups on your PC.',
      erase:hasP46
        ? (isJa?'OpenWrt 本体（p44/p45）・全設定・起動ローダー・ユーザー領域 p46（現在の 4 分割構成に存在するため消去）・現在の p43 データ。':'OpenWrt (p44/p45), settings, boot loader, p46 user storage (present on 4-partition layout — will be erased), and current p43 data.')
        : (isJa?'OpenWrt 本体（p44/p45）・全設定・起動ローダー・現在の p43 データ（p46 が存在する場合はすべて消去）。':'OpenWrt (p44/p45), settings, boot loader, current p43 data (and p46 if present).'),
      reboot:t('imp_reboot_yes'),
      next:t('imp_unchanged')+' ('+prefStr+')'
    };
  }
  if(id==='selective-restore'){
    const targets=planObj?.changes?.length?planObj.changes.join(', '):actState.selTarget;
    return {
      change:isJa
        ? 'バックアップ「'+(actState.selBackup.trim()||'（未指定）')+'」から選択領域（'+targets+'）を書き戻します（変更不要な領域はスキップ）。'
        : 'Restores selected target ('+targets+') from "'+(actState.selBackup.trim()||'(not set)')+'" (unchanged partitions are skipped).',
      keep:isJa
        ? '未選択領域、個体固有データ、GPT、起動制御（p1）、保護対象の復旧スロット（Slot '+actState.selRecoverySlot.toUpperCase()+'）、OpenWrt（p44〜p46）。'
        : 'Unselected partitions, device identity, GPT, boot control (p1), protected recovery slot (Slot '+actState.selRecoverySlot.toUpperCase()+'), and OpenWrt (p44–p46).',
      erase:planObj&&planObj.changes&&!planObj.changes.length
        ? t('imp_none')
        : (isJa?'選択した領域（'+targets+'）の現在の内容。':'Current contents of '+targets+'.'),
      reboot:t('imp_reboot_rec'),
      next:t('imp_unchanged')+' ('+prefStr+')'
    };
  }
  if(id==='loader-update'){
    return {
      change:isJa
        ? '旧ローダーを「'+(actState.loaderBackup.trim()||'（未指定）')+'」に退避し、p39 オーバーレイ内の起動ローダーだけを同梱版へ差し替えます。'
        : 'Exports the current loader to "'+(actState.loaderBackup.trim()||'(not set)')+'" and replaces only the boot loader inside p39 overlay.',
      keep:isJa
        ? 'OpenWrt 本体（p44/p45）・設定・追加パッケージ・p46・純正 SquashFS 先頭領域・GPT・起動制御（p1）。'
        : 'OpenWrt OS (p44/p45), settings, packages, p46, stock SquashFS prefix, GPT, and boot control (p1).',
      erase:isJa?'差し替え前の旧起動ローダーファイルのみ。':'Only the previous boot loader files being replaced.',
      reboot:t('imp_reboot_rec'),
      next:t('imp_unchanged')+' ('+prefStr+')'
    };
  }
  if(id==='reflash'){
    const name=actState.reflashImage?(actState.reflashImage.name||'sysupgrade.bin'):(isJa?'（未選択）':'(not selected)');
    return {
      change:isJa
        ? '「'+name+'」を p44 / p45 へ書き込み、OpenWrt の設定領域を初期化します。'
        : 'Writes "'+name+'" to p44 / p45 and resets OpenWrt settings.',
      keep:isJa
        ? '純正 Slot A / B ベース、起動ローダー、純正データ（p43）、ユーザー領域（p46）、GPT、起動制御（p1）。'
        : 'Stock Slot A/B base, boot loader, stock data (p43), user storage (p46), GPT, and boot control (p1).',
      erase:isJa?'OpenWrt の全設定・パスワード・追加パッケージ。':'All OpenWrt settings, passwords, and installed packages.',
      reboot:t('imp_reboot_yes'),
      next:t('imp_unchanged')+' ('+prefStr+')'
    };
  }
  if(id==='boot-slot'){
    const targetName='Slot '+actState.bootSlot.toUpperCase();
    const samePref=bc&&bc.preferred_slot===actState.bootSlot;
    const targetRetry=bc&&bc[actState.bootSlot]?bc[actState.bootSlot].retry:0;
    const isNoop=planObj?.boot_before?!planObj.misc_write:(samePref&&targetRetry===0);
    const isRearm=planObj?.boot_before?(planObj.misc_write&&!planObj.changes_boot_slot):(samePref&&targetRetry>0);
    const resets=(planObj?.retry_reset||[]).map(s=>'Slot '+s.toUpperCase()).join(', ');
    const rearmLabel=resets||targetName;
    return {
      change:isNoop
        ? t('slot_noop_note')
        : isRearm
          ? (isJa?targetName+' を優先維持したまま、未完了起動回数（'+rearmLabel+'）を 0 にリセットします。':'Keeps '+targetName+' preferred and resets unfinished attempt counter(s) ('+rearmLabel+') to 0.')
          : (isJa?'次回優先スロットを '+prefStr+' から '+targetName+' へ変更します'+(resets?'（未完了起動回数リセット: '+resets+'）':'')+'。':'Changes preferred next boot slot from '+prefStr+' to '+targetName+(resets?' (resets attempts: '+resets+')':'')+'.'),
      keep:isJa?'すべてのファームウェア・設定・ユーザーデータ。':'All firmware, settings, and user data.',
      erase:t('imp_none'),
      reboot:isNoop?t('imp_reboot_no'):t('imp_reboot_yes'),
      next:isNoop?targetName+' ('+t('imp_unchanged')+')':targetName
    };
  }
  if(id==='image-write'){
    const wt=activeImageWriteTarget();
    const targets=planObj?.changes?.length?planObj.changes.join(', '):(wt.id==='openwrt'?'p44, p45':wt.parts.join(', '));
    return {
      change:wt.id==='openwrt'
        ? (isJa?'選択した OpenWrt イメージ（p44 / p45 ペア）を書き込み、OpenWrt 設定を初期化します。':'Writes the selected OpenWrt pair (p44 / p45) and resets OpenWrt settings.')
        : (isJa?'外部イメージを '+targets+' へ書き込みます（変更不要な領域はスキップ、boot は短イメージ時ゼロ埋め）。':'Writes external image(s) to '+targets+' (unchanged skipped; short boot images zero-padded).'),
      keep:wt.id==='openwrt'
        ? (isJa?'純正 Slot A / B ベース、起動ローダー、p43、p46、GPT、起動制御（p1）。':'Stock Slot A/B base, boot loader, p43, p46, GPT, and boot control (p1).')
        : (isJa?'未選択領域、個体情報、GPT、起動制御（p1）、保護スロット（Slot '+actState.iwRecoverySlot.toUpperCase()+'）。':'Unselected partitions, device identity, GPT, boot control (p1), and protected recovery slot (Slot '+actState.iwRecoverySlot.toUpperCase()+').'),
      erase:planObj&&planObj.changes&&!planObj.changes.length
        ? t('imp_none')
        : (wt.id==='openwrt'?(isJa?'OpenWrt 本体（p44/p45）と OpenWrt 全設定。':'OpenWrt OS (p44/p45) and all OpenWrt settings.'):(isJa?'書き込み対象領域（'+targets+'）の現在の内容。':'Current contents of '+targets+'.')),
      reboot:t('imp_reboot_rec'),
      next:t('imp_unchanged')+' ('+prefStr+')'
    };
  }
  if(id==='fota'){
    const modeLbl=actState.fotaMode==='disable'?t('on'):t('off');
    const fota=fotaSnapshot();
    const same=planObj?.fota?!planObj.changes.length:fota&&((actState.fotaMode==='disable'&&fota.status==='disabled')||(actState.fotaMode==='enable'&&fota.status==='enabled'));
    return {
      change:planObj?.fota?fotaChanges(planObj.fota):same
        ? t('fota_noop_note')
        : (isJa?'純正ファームウェア（Slot A / B）の自動更新設定を「'+modeLbl+'」に変更します。':'Sets stock firmware auto-updates (Slots A & B) to "'+modeLbl+'".'),
      keep:isJa?'OpenWrt 本体・設定・p46・純正データ（p43）・純正 SquashFS 先頭領域・起動制御（p1）。':'OpenWrt OS, settings, p46, stock data (p43), stock SquashFS prefix, and boot control (p1).',
      erase:t('imp_none'),
      reboot:t('imp_reboot_no'),
      next:t('imp_unchanged')+' ('+prefStr+')'
    };
  }
  return {change:'',keep:'',erase:t('imp_none'),reboot:t('imp_reboot_no'),next:prefStr};
}

async function fetchActionPlan(id){
  const req=++actState.planReq;
  actState.planError='';
  const ready=checkActionReadyForPlan(id);
  if(!ready.ok){
    actState.staticPlan=null;
    updateActionDynamic(id);
    return;
  }
  const params=buildActionParams(id,false);
  try{
    const res=await api('plan',{action:id,params});
    if(req!==actState.planReq)return;
    actState.staticPlan=res;
    actState.planError='';
  }catch(e){
    if(req!==actState.planReq)return;
    actState.staticPlan=null;
    actState.planError=e.message||String(e);
  }
  updateActionDynamic(id);
}

function buildFolderField(labelText,value,modeKind,prefix,onChange,hintText){
  const input=el('input',{type:'text',value:value||'',autocomplete:'off',placeholder:t('backup_placeholder'),oninput:e=>{
    onChange(e.target.value);
  }});
  const btn=el('button',{type:'button',textContent:t('browse'),onclick:()=>openFolders(input,modeKind,prefix,val=>onChange(val))});
  return el('div',{className:'field'},
    el('label',{textContent:labelText}),
    el('div',{className:'inline'},input,btn),
    hintText?el('p',{className:'hint',textContent:hintText}):null
  );
}

function buildOpenwrtImagePicker(stateObj,onUpdate){
  const dropLabel=el('p',{textContent:stateObj.info?(stateObj.info.name||'sysupgrade.bin')+' ('+size(stateObj.info.bytes)+')':t('drop')});
  const prog=el('progress',{max:100,hidden:true});
  const hashSpan=el('span',{className:'hash-val'+(stateObj.info?'':' empty'),textContent:stateObj.info?stateObj.info.sha256:t('hash_wait')});
  const badge=el('span',{className:'badge',hidden:true});
  const syncLocalHash=()=>{
    hashSpan.textContent=stateObj.info?stateObj.info.sha256:t('hash_wait');
    hashSpan.className='hash-val'+(stateObj.info?'':' empty');
    const ent=String(stateObj.trusted||'').trim().toLowerCase();
    if(!stateObj.info||!ent){badge.hidden=true;return}
    badge.hidden=false;
    const ok=verified(stateObj.info,ent);
    badge.textContent=t(ok?'hash_match':'hash_mismatch');
    badge.className='badge '+(ok?'ok':'err');
  };
  const fileIn=el('input',{type:'file',accept:'.bin,application/octet-stream',onchange:async e=>{
    const f=e.target.files[0];if(!f||busy)return;
    clearErr();prog.hidden=false;prog.value=0;
    try{
      const res=await uploadBinary(f,'openwrt',pct=>{prog.value=pct});
      stateObj.info=res;stateObj.path='';
      dropLabel.textContent=(f.name||res.name)+' ('+size(res.bytes)+')';
      syncLocalHash();
      onUpdate();
    }catch(err){showErr(err)}finally{prog.hidden=true}
  }});
  const drop=el('div',{className:'drop',ondragover:e=>{e.preventDefault();drop.classList.add('drag')},ondragleave:()=>drop.classList.remove('drag'),ondrop:e=>{
    e.preventDefault();drop.classList.remove('drag');
    const f=e.dataTransfer.files[0];
    if(f){const dt=new DataTransfer();dt.items.add(f);fileIn.files=dt.files;fileIn.onchange({target:fileIn})}
  }},dropLabel,el('strong',{textContent:t('choose_file')}),fileIn);

  const pathIn=el('input',{type:'text',value:stateObj.path||'',autocomplete:'off',spellcheck:false,oninput:e=>{stateObj.path=e.target.value}});
  const pathBtn=el('button',{type:'button',textContent:t('check_path'),onclick:async()=>{
    const p=pathIn.value.trim();if(!p||busy)return;clearErr();
    try{
      const res=await api('image',{image:p,target:'openwrt'});
      stateObj.info=res;stateObj.path=p;
      dropLabel.textContent=(res.name||p)+' ('+size(res.bytes)+')';
      syncLocalHash();
      onUpdate();
    }catch(err){showErr(err)}
  }});

  const trustedIn=el('input',{type:'text',value:stateObj.trusted||'',maxlength:64,spellcheck:false,autocomplete:'off',placeholder:t('trusted_placeholder'),oninput:e=>{
    stateObj.trusted=e.target.value;syncLocalHash();onUpdate();
  }});
  syncLocalHash();

  return el('div',{className:'stack-fields'},
    drop,prog,
    el('div',{className:'field'},
      el('label',{textContent:t('or_local_path')}),
      el('div',{className:'inline'},pathIn,pathBtn)
    ),
    el('div',{className:'field'},
      el('label',{textContent:t('computed')}),
      el('div',{className:'hash-row'},hashSpan,badge)
    ),
    el('div',{className:'field'},
      el('label',{textContent:t('trusted')}),
      trustedIn
    )
  );
}

function buildStockPartUploader(part,onUpdate){
  const entry=actState.iwParts[part];
  const dropLabel=el('p',{textContent:entry.info?(entry.info.name||part+'.bin')+' ('+size(entry.info.bytes)+')':(t('iw_part_file')+' '+part)});
  const prog=el('progress',{max:100,hidden:true});
  const hashSpan=el('span',{className:'hash-val'+(entry.info?'':' empty'),textContent:entry.info?entry.info.sha256:t('hash_wait')});
  const badge=el('span',{className:'badge',hidden:true});
  const syncPartHash=()=>{
    hashSpan.textContent=entry.info?entry.info.sha256:t('hash_wait');
    hashSpan.className='hash-val'+(entry.info?'':' empty');
    const ent=String(entry.trusted||'').trim().toLowerCase();
    if(!entry.info||!ent){badge.hidden=true;return}
    badge.hidden=false;
    const ok=verified(entry.info,ent);
    badge.textContent=t(ok?'hash_match':'hash_mismatch');
    badge.className='badge '+(ok?'ok':'err');
  };
  const fileIn=el('input',{type:'file',accept:'.bin,.img,application/octet-stream',onchange:async e=>{
    const f=e.target.files[0];if(!f||busy)return;
    clearErr();prog.hidden=false;prog.value=0;
    try{
      const res=await uploadBinary(f,part,pct=>{prog.value=pct});
      entry.info=res;entry.path='';
      dropLabel.textContent=(f.name||res.name)+' ('+size(res.bytes)+')';
      syncPartHash();
      onUpdate();
    }catch(err){showErr(err)}finally{prog.hidden=true}
  }});
  const drop=el('div',{className:'drop',ondragover:e=>{e.preventDefault();drop.classList.add('drag')},ondragleave:()=>drop.classList.remove('drag'),ondrop:e=>{
    e.preventDefault();drop.classList.remove('drag');
    const f=e.dataTransfer.files[0];
    if(f){const dt=new DataTransfer();dt.items.add(f);fileIn.files=dt.files;fileIn.onchange({target:fileIn})}
  }},dropLabel,el('strong',{textContent:t('choose_file')}),fileIn);

  const pathIn=el('input',{type:'text',value:entry.path||'',autocomplete:'off',spellcheck:false,oninput:e=>{entry.path=e.target.value}});
  const pathBtn=el('button',{type:'button',textContent:t('check_path'),onclick:async()=>{
    const p=pathIn.value.trim();if(!p||busy)return;clearErr();
    try{
      const res=await api('image',{image:p,target:part});
      entry.info=res;entry.path=p;
      dropLabel.textContent=(res.name||p)+' ('+size(res.bytes)+')';
      syncPartHash();
      onUpdate();
    }catch(err){showErr(err)}
  }});

  const trustedIn=el('input',{type:'text',value:entry.trusted||'',maxlength:64,spellcheck:false,autocomplete:'off',placeholder:t('trusted_placeholder'),oninput:e=>{
    entry.trusted=e.target.value;syncPartHash();onUpdate();
  }});
  syncPartHash();

  return el('div',{className:'part-upload-card'},
    el('div',{className:'part-upload-title',textContent:t('iw_part_file')+' '+part}),
    drop,prog,
    el('div',{className:'field'},
      el('label',{textContent:t('or_local_path')}),
      el('div',{className:'inline'},pathIn,pathBtn)
    ),
    el('div',{className:'field'},
      el('label',{textContent:t('computed')}),
      el('div',{className:'hash-row'},hashSpan,badge)
    ),
    el('div',{className:'field'},
      el('label',{textContent:t('iw_expected_sha')}),
      trustedIn
    )
  );
}

function buildActionSetupControls(id){
  const wrap=el('div',{className:'stack-fields'});
  const onEdit=()=>{invalidateActionConfirm(false);fetchActionPlan(id)};
  const st=inspection(),bc=st?.boot_control,fota=fotaSnapshot();

  if(id==='backup'){
    const prefix=!st||st.state==='stock'?'pre-install-stock':'maintenance';
    wrap.append(
      buildFolderField(t('backup_dest_lbl'),actState.backupDest,'new',prefix,v=>{actState.backupDest=v;onEdit()}),
      el('p',{className:'info-note',textContent:t('backup_scope_note')})
    );
    return wrap;
  }
  if(id==='rollback'){
    wrap.append(
      buildFolderField(t('backup_src_lbl'),actState.rollbackBackup,'existing','backup',v=>{actState.rollbackBackup=v;onEdit()},t('backup_pre_req'))
    );
    return wrap;
  }
  if(id==='selective-restore'){
    wrap.append(
      buildFolderField(t('backup_src_lbl'),actState.selBackup,'existing','backup',v=>{actState.selBackup=v;onEdit()})
    );
    const recRadios=el('div',{className:'radio-cards'});
    for(const slot of ['a','b']){
      recRadios.append(el('label',{className:'rcard'},
        el('input',{type:'radio',name:'sel-rec-slot',value:slot,checked:actState.selRecoverySlot===slot,onchange:()=>{actState.selRecoverySlot=slot;onEdit()}}),
        el('span',{className:'rcard-body'},el('strong',{textContent:t(slot==='a'?'recovery_slot_a':'recovery_slot_b')}))
      ));
    }
    wrap.append(el('div',{className:'field'},
      el('label',{textContent:t('recovery_slot_lbl')}),
      recRadios,
      el('p',{className:'hint',textContent:t('recovery_slot_hint')})
    ));

    const tgtField=el('div',{className:'field mt8'},el('label',{textContent:t('selective_target_lbl')}));
    for(const grp of SELECTIVE_GROUPS){
      const gDiv=el('div',{className:'part-group'},el('div',{className:'part-group-title',textContent:t(grp.titleKey)}));
      for(const item of grp.items){
        gDiv.append(el('label',{className:'rcard'},
          el('input',{type:'radio',name:'sel-target',value:item.id,checked:actState.selTarget===item.id,onchange:()=>{actState.selTarget=item.id;onEdit()}}),
          el('span',{className:'rcard-body'},
            el('strong',{textContent:t(item.labelKey)}),
            item.noteKey?el('small',{textContent:t(item.noteKey)}):null
          )
        ));
      }
      tgtField.append(gDiv);
    }
    wrap.append(tgtField);
    return wrap;
  }
  if(id==='loader-update'){
    wrap.append(el('p',{className:'info-note',textContent:t('loader_check_hint')}));
    wrap.append(el('label',{className:'check-line'},
      el('input',{type:'checkbox',checked:actState.loaderSlotAMode,onchange:e=>{
        actState.loaderSlotAMode=e.target.checked;actState.loaderDryRun=null;invalidateActionConfirm(false);renderActionView();
      }}),
      el('span',{className:'check-body',textContent:t('slot_a_repair_toggle')})
    ));
    if(actState.loaderSlotAMode){
      wrap.append(buildFolderField(t('backup_recovery_lbl'),actState.loaderRecoveryBackup,'existing','backup',v=>{
        actState.loaderRecoveryBackup=v;actState.loaderDryRun=null;onEdit();
      },t('backup_recovery_hint')));
    }
    const checkBtn=el('button',{type:'button',className:'primary',textContent:t('loader_check_btn'),disabled:busy||(actState.loaderSlotAMode&&!actState.loaderRecoveryBackup.trim()),onclick:()=>runLoaderDryRun()});
    wrap.append(el('div',null,checkBtn));

    if(actState.loaderDryRun){
      const dr=actState.loaderDryRun;
      const same=dr.current_sha256===dr.target_sha256;
      const diffText=['add','replace','remove'].map(k=>dr[k]&&dr[k].length?k+': '+dr[k].join(', '):'').filter(Boolean).join(' | ')||t('imp_none');
      const dl=el('dl',{className:'summary-dl'},
        el('dt',{textContent:t('loader_current_lbl')}),el('dd',{textContent:dr.current_sha256}),
        el('dt',{textContent:t('loader_target_lbl')}),el('dd',{textContent:dr.target_sha256}),
        el('dt',{textContent:t('loader_diff_lbl')}),el('dd',{textContent:diffText})
      );
      wrap.append(dl);
      if(same){
        wrap.append(el('p',{className:'info-note',textContent:t('loader_same_note')}));
      }else{
        wrap.append(buildFolderField(t('loader_backup_lbl'),actState.loaderBackup,'new','loader-backup',v=>{actState.loaderBackup=v;onEdit()}));
      }
    }else{
      wrap.append(el('p',{className:'hint',textContent:t('loader_unknown_hint')}));
    }
    return wrap;
  }
  if(id==='reflash'){
    wrap.append(el('p',{className:'info-note',textContent:t('reflash_diff_note')}));
    if(bc&&bc.openwrt_action&&bc.openwrt_action!=='none'){
      const k='bcab_action_'+bc.openwrt_action;
      if(I18N[lang][k]){
        wrap.append(el('p',{className:'notice',textContent:t(k)}));
        wrap.append(el('div',null,el('button',{type:'button',textContent:t('open_bootslot_btn'),onclick:()=>openActionView('boot-slot')})));
      }
    }
    const refProxy={
      get info(){return actState.reflashImage},
      set info(v){actState.reflashImage=v},
      get path(){return actState.reflashPath},
      set path(v){actState.reflashPath=v},
      get trusted(){return actState.reflashTrusted},
      set trusted(v){actState.reflashTrusted=v}
    };
    wrap.append(buildOpenwrtImagePicker(refProxy,onEdit));
    wrap.append(el('label',{className:'check-line'},
      el('input',{type:'checkbox',checked:actState.reflashSlotAMode,onchange:e=>{actState.reflashSlotAMode=e.target.checked;invalidateActionConfirm(false);renderActionView()}}),
      el('span',{className:'check-body',textContent:t('slot_a_repair_toggle')})
    ));
    if(actState.reflashSlotAMode){
      wrap.append(buildFolderField(t('backup_recovery_lbl'),actState.reflashRecoveryBackup,'existing','backup',v=>{actState.reflashRecoveryBackup=v;onEdit()},t('backup_recovery_hint')));
    }
    wrap.append(el('div',{id:'act-verify-mount'}));
    return wrap;
  }
  if(id==='boot-slot'){
    if(bc&&bc.a&&bc.b){
      wrap.append(buildSlotStrip(st,bc),buildBcabPredictions(bc),el('p',{className:'hint',textContent:t('bcab_note')}));
    }
    const radios=el('div',{className:'radio-cards'});
    for(const slot of ['a','b']){
      const flags=[];
      if(bc&&bc.booted_slot===slot)flags.push(t('slot_flag_booted'));
      if(bc&&bc.preferred_slot===slot)flags.push(t('slot_flag_pref'));
      const retryTxt=bc&&bc[slot]?t('bcab_retry_lbl')+': '+bc[slot].retry:'';
      radios.append(el('label',{className:'rcard'},
        el('input',{type:'radio',name:'act-boot-slot',value:slot,checked:actState.bootSlot===slot,onchange:()=>{actState.bootSlot=slot;onEdit()}}),
        el('div',{className:'rcard-body'},
          el('div',{className:'rcard-head'},
            el('strong',{textContent:'Slot '+slot.toUpperCase()}),
            flags.length?el('span',{className:'rcard-flags',textContent:flags.join(' · ')}):null
          ),
          el('div',{className:'rcard-det'},t('detected')+': ',el('span',{textContent:slotContentLabel(slot,st)})),
          retryTxt?el('small',{textContent:retryTxt}):null
        )
      ));
    }
    wrap.append(el('div',{className:'field'},el('label',{textContent:t('slot_select_lbl')}),radios));
    wrap.append(el('div',{id:'slot-mode-note'}));
    return wrap;
  }
  if(id==='image-write'){
    const sel=el('select',{onchange:e=>{actState.iwTarget=e.target.value;invalidateActionConfirm(false);renderActionView()}});
    for(const item of IMGWRITE_TARGETS)sel.add(new Option(t(item.labelKey),item.id,false,actState.iwTarget===item.id));
    wrap.append(el('div',{className:'field'},
      el('label',{textContent:t('imgwrite_target_lbl')}),
      sel
    ));
    const wt=activeImageWriteTarget();
    if(wt.id==='openwrt'){
      const owProxy={
        get info(){return actState.iwOpenwrtImage},
        set info(v){actState.iwOpenwrtImage=v},
        get path(){return actState.iwOpenwrtPath},
        set path(v){actState.iwOpenwrtPath=v},
        get trusted(){return actState.iwOpenwrtTrusted},
        set trusted(v){actState.iwOpenwrtTrusted=v}
      };
      wrap.append(buildOpenwrtImagePicker(owProxy,onEdit));
      wrap.append(el('label',{className:'check-line'},
        el('input',{type:'checkbox',checked:actState.iwOpenwrtAck,onchange:e=>{actState.iwOpenwrtAck=e.target.checked;onEdit()}}),
        el('span',{className:'check-body',textContent:t('iw_openwrt_ack')})
      ));
      wrap.append(el('label',{className:'check-line'},
        el('input',{type:'checkbox',checked:actState.iwSlotAMode,onchange:e=>{actState.iwSlotAMode=e.target.checked;invalidateActionConfirm(false);renderActionView()}}),
        el('span',{className:'check-body',textContent:t('slot_a_repair_toggle')})
      ));
      if(actState.iwSlotAMode){
        wrap.append(buildFolderField(t('backup_recovery_lbl'),actState.iwRecoveryBackup,'existing','backup',v=>{actState.iwRecoveryBackup=v;onEdit()},t('backup_recovery_hint')));
      }
    }else{
      wrap.append(el('p',{className:'info-note',textContent:t('iw_boot_note')}));
      wrap.append(buildFolderField(t('backup_src_lbl'),actState.iwBackup,'existing','backup',v=>{actState.iwBackup=v;onEdit()}));
      const recRadios=el('div',{className:'radio-cards'});
      for(const slot of ['a','b']){
        recRadios.append(el('label',{className:'rcard'},
          el('input',{type:'radio',name:'iw-rec-slot',value:slot,checked:actState.iwRecoverySlot===slot,onchange:()=>{actState.iwRecoverySlot=slot;onEdit()}}),
          el('span',{className:'rcard-body'},el('strong',{textContent:t(slot==='a'?'recovery_slot_a':'recovery_slot_b')}))
        ));
      }
      wrap.append(el('div',{className:'field'},
        el('label',{textContent:t('recovery_slot_lbl')}),
        recRadios,
        el('p',{className:'hint',textContent:t('recovery_slot_hint')})
      ));
      for(const part of wt.parts){
        wrap.append(buildStockPartUploader(part,onEdit));
      }
      wrap.append(el('p',{className:'hint',textContent:t('iw_upload_limit_hint')}));
    }
    wrap.append(el('div',{id:'act-verify-mount'}));
    return wrap;
  }
  if(id==='fota'){
    const aTxt=fota?.slots?.a?t(fota.slots.a.enabled===0?'on':'off'):t('unknown');
    const bTxt=fota?.slots?.b?t(fota.slots.b.enabled===0?'on':'off'):t('unknown');
    wrap.append(
      el('dl',{className:'summary-dl'},
        el('dt',{textContent:t('fota_cur_a')}),el('dd',{textContent:aTxt}),
        el('dt',{textContent:t('fota_cur_b')}),el('dd',{textContent:bTxt})
      ),
      el('div',null,el('button',{type:'button',textContent:t('fota_refresh_btn'),disabled:busy,onclick:()=>runFotaStatus()})),
      el('div',{className:'radio-cards'},
        el('label',{className:'rcard'},
          el('input',{type:'radio',name:'act-fota',value:'disable',checked:actState.fotaMode==='disable',onchange:()=>{actState.fotaMode='disable';onEdit()}}),
          el('div',{className:'rcard-body'},el('strong',{textContent:t('fota_block_t')}),el('small',{textContent:t('fota_block_d')}))
        ),
        el('label',{className:'rcard'},
          el('input',{type:'radio',name:'act-fota',value:'enable',checked:actState.fotaMode==='enable',onchange:()=>{actState.fotaMode='enable';onEdit()}}),
          el('div',{className:'rcard-body'},el('strong',{textContent:t('fota_allow_t')}),el('small',{textContent:t('fota_allow_d')}))
        )
      ),
      el('p',{className:'info-note',textContent:t('fota_policy_note')}),
      el('div',{id:'fota-mode-note'})
    );
    return wrap;
  }
  return wrap;
}

function computeActionVerification(id,planObj){
  if(planObj&&planObj.verification&&planObj.verification.sha256==='verified'){
    return planObj.verification;
  }
  if(id==='reflash'){
    if(!actState.reflashImage)return {sha256:'pending',format:'pending',signature:'not_checked'};
    const ent=actState.reflashTrusted.trim().toLowerCase();
    const sha=!ent?'computed_only':verified(actState.reflashImage,ent)?'matched_local':'mismatch';
    return {sha256:sha,format:actState.reflashImage.verification?.format||'verified',signature:'not_checked'};
  }
  if(id==='image-write'){
    const wt=activeImageWriteTarget();
    if(wt.id==='openwrt'){
      if(!actState.iwOpenwrtImage)return {sha256:'pending',format:'pending',signature:'not_checked'};
      const ent=actState.iwOpenwrtTrusted.trim().toLowerCase();
      const sha=!ent?'computed_only':verified(actState.iwOpenwrtImage,ent)?'matched_local':'mismatch';
      return {sha256:sha,format:actState.iwOpenwrtImage.verification?.format||'verified',signature:'not_checked'};
    }
    const entries=wt.parts.map(p=>actState.iwParts[p]);
    if(entries.some(e=>!e||!e.info))return {sha256:'pending',format:'pending',signature:'not_checked'};
    if(entries.some(e=>!verified(e.info,e.trusted)))return {sha256:'mismatch',format:'raw_size_only',signature:'not_checked'};
    const anyTrusted=entries.some(e=>e.trusted.trim());
    return {sha256:anyTrusted?'matched_local':'computed_only',format:'raw_size_only',signature:'not_checked'};
  }
  return null;
}

function updateActionDynamic(id){
  if(activeAction!==id)return;
  const planObj=currentActionPlan(id);
  const ready=checkActionReadyForPlan(id);
  const meta=ACTION_META[id];
  const hasLive=!!(actState.livePlan&&actState.livePlanKey===paramsKeyFor(id,buildActionParams(id,false)));
  const needLive=isLiveRequired(id)||(planObj&&planObj.live_plan_required);

  renderImpactList('act-impact',actionImpactData(id,planObj));
  const extraTech=[];
  if(id==='image-write'){
    const wt=activeImageWriteTarget();
    if(wt.id==='openwrt'&&actState.iwOpenwrtImage){
      extraTech.push('OpenWrt image: '+(actState.iwOpenwrtImage.name||'sysupgrade.bin')+' | SHA-256: '+effectiveSha256(actState.iwOpenwrtImage,actState.iwOpenwrtTrusted));
    }else{
      for(const part of wt.parts){
        const entry=actState.iwParts[part];
        if(entry&&entry.info){
          extraTech.push(part+': '+(entry.info.name||part+'.bin')+' | Expected SHA-256: '+effectiveSha256(entry.info,entry.trusted));
        }
      }
    }
  }else if(id==='reflash'&&actState.reflashImage){
    extraTech.push('OpenWrt image: '+(actState.reflashImage.name||'sysupgrade.bin')+' | SHA-256: '+effectiveSha256(actState.reflashImage,actState.reflashTrusted));
  }
  const tech=$('act-tech');
  if(tech)tech.textContent=formatPlanTech(planObj,extraTech);

  // Verification box (reflash & image-write)
  const verMount=$('act-verify-mount');
  if(verMount){
    const ver=computeActionVerification(id,planObj);
    if(ver)renderVerifyBox(verMount,ver);
  }

  // Live partition comparison (selective-restore & stock image-write)
  const partBox=$('act-part-status');
  if(partBox){
    partBox.replaceChildren();
    if(hasLive&&planObj&&planObj.partition_status&&Object.keys(planObj.partition_status).length){
      const dl=el('dl',{className:'summary-dl'});
      for(const [k,v] of Object.entries(planObj.partition_status)){
        dl.append(el('dt',{textContent:k}),el('dd',{textContent:t(v==='unchanged'?'part_status_unchanged':'part_status_replace')}));
      }
      partBox.append(el('div',{className:'act-sec-title mt12',textContent:t('part_status_title')}),dl);
    }
  }

  // Warnings
  const warnCodes=[];
  if(planObj&&planObj.warnings){
    for(const c of planObj.warnings){
      if(c==='REPLACES_B_OVERLAY_AND_LOADER'&&hasLive&&planObj.partition_status&&planObj.partition_status.p39==='unchanged')continue;
      warnCodes.push(c);
    }
  }
  if(id==='image-write'&&activeImageWriteTarget().id!=='openwrt'&&!planObj){
    warnCodes.push('IMAGE_COMPATIBILITY_NOT_CHECKED');
    if(activeImageWriteTarget().parts.some(p=>p==='p25'||p==='p38'))warnCodes.push('SHORT_BOOT_IMAGES_ZERO_PADDED');
    warnCodes.push('SIGNATURE_NOT_CHECKED');
  }
  renderWarnings('act-warnings',warnCodes);

  // Mode-specific inline notes
  const slotNote=$('slot-mode-note');
  if(slotNote&&id==='boot-slot'){
    slotNote.replaceChildren();
    if(planObj&&planObj.boot_before){
      const txt=!planObj.misc_write?t('slot_noop_note'):!planObj.changes_boot_slot?t('slot_rearm_note'):t('slot_switch_note');
      slotNote.append(el('p',{className:'info-note',textContent:txt}));
      if(planObj.boot_after){
        slotNote.append(buildBcabPredictions(planObj.boot_after));
      }
    }
  }
  const fotaNote=$('fota-mode-note');
  if(fotaNote&&id==='fota'){
    fotaNote.replaceChildren();
    if(ready.noop)fotaNote.append(el('p',{className:'info-note',textContent:t('fota_noop_note')}));
  }

  // Error or no-op state
  let noopBlocked=!!ready.noop;
  let noopMsg=ready.noop?ready.reason:'';
  if(id==='boot-slot'&&planObj&&planObj.boot_before&&!planObj.misc_write){
    noopBlocked=true;noopMsg=t('slot_noop_note');
  }
  if(id==='fota'&&planObj?.fota&&!planObj.changes.length){
    noopBlocked=true;noopMsg=t('fota_noop_note');
  }
  if(hasLive&&planObj&&planObj.changes&&planObj.changes.length===0&&['selective-restore','image-write'].includes(id)){
    noopBlocked=true;noopMsg=t('preview_unchanged_all');
  }

  const errEl=$('act-error');
  const errMsg=actState.planError||(!ready.ok&&!ready.noop?ready.reason:'');
  if(errEl){
    errEl.hidden=!errMsg;
    errEl.textContent=errMsg;
  }

  const noopEl=$('act-noop');
  if(noopEl){
    noopEl.hidden=!noopBlocked||!noopMsg;
    noopEl.textContent=noopMsg;
  }

  // Live preview bar
  const previewBtn=$('act-preview-btn');
  const previewBadge=$('act-preview-badge');
  const previewNote=$('act-preview-note');
  if(previewBtn){
    const supportsPreview=!meta.readOnly&&!(id==='loader-update'&&!actState.loaderDryRun);
    const wrap=$('act-preview-wrap');
    if(wrap)wrap.hidden=!supportsPreview;
    previewBtn.disabled=busy||!ready.ok||noopBlocked;
    if(previewBadge)previewBadge.hidden=!hasLive;
    if(previewNote){
      previewNote.hidden=!needLive||hasLive;
      previewNote.textContent=t('preview_required_note');
    }
  }

  // Power warning
  const pWarn=$('act-warn');
  if(pWarn){
    const showPow=planObj?!!planObj.power_warning:!meta.readOnly&&id!=='boot-slot'&&id!=='fota';
    pWarn.hidden=!showPow||noopBlocked||!!errMsg;
  }

  // Confirmation checkbox & Run button
  const canConfirm=ready.ok&&!noopBlocked&&!errMsg&&(!needLive||hasLive);
  const chk=$('act-check');
  if(chk){
    chk.disabled=busy||!canConfirm;
    if(!canConfirm&&chk.checked){chk.checked=false;invalidateActionConfirm(true)}
  }
  const runBtn=$('act-run');
  if(runBtn){
    const runKey=id==='fota'?'run_fota_'+actState.fotaMode:'run_'+id;
    runBtn.textContent=t(runKey);
    runBtn.className=meta.danger?'danger solid':'primary';
    const hasToken=meta.readOnly||!!actState.pendingConfirm;
    runBtn.disabled=busy||!canConfirm||!(chk&&chk.checked)||!hasToken;
  }
}

async function handleActionAckToggle(id){
  const chk=$('act-check');
  if(!chk)return;
  const meta=ACTION_META[id];
  if(!chk.checked){
    invalidateActionConfirm(true);
    updateActionDynamic(id);
    return;
  }
  if(meta.readOnly){
    updateActionDynamic(id);
    return;
  }
  clearErr();
  const params=buildActionParams(id,false);
  const pKey=paramsKeyFor(id,params);
  const displayedDigest=currentActionPlan(id)?.plan_digest||'';
  chk.disabled=true;
  try{
    const review=await api('confirm',{action:id,params});
    if(displayedDigest&&review.plan&&review.plan.plan_digest&&review.plan.plan_digest!==displayedDigest){
      actState.staticPlan=review.plan;
      invalidateActionConfirm(true);
      chk.checked=false;
      showErr(Error(t('confirm_changed')));
      updateActionDynamic(id);
      return;
    }
    const expiresAt=Date.now()+Math.max(10,(review.expires_in||120)-5)*1000;
    actState.pendingConfirm={
      token:review.confirmation,
      action:id,
      params,
      paramsKey:pKey,
      planDigest:review.plan?.plan_digest||'',
      expiresAt
    };
    clearConfirmTimer();
    actState.confirmTimer=setInterval(()=>{
      if(actState.pendingConfirm&&Date.now()>=actState.pendingConfirm.expiresAt){
        invalidateActionConfirm(true);
        showErr(Error(t('confirm_expired')));
        updateActionDynamic(id);
      }
    },1000);
  }catch(e){
    invalidateActionConfirm(e&&e.status!==409);
    chk.checked=false;
    showErr(e);
  }finally{
    chk.disabled=false;
    updateActionDynamic(id);
  }
}

async function runActionLivePreview(id){
  if(busy)return;clearErr();
  invalidateActionConfirm(false);
  const params=buildActionParams(id,true);
  const pKey=paramsKeyFor(id,params);
  try{
    await startJobUI(id,params,null,{
      preview:true,
      onComplete:job=>{
        if(job.result&&job.result.plan){
          actState.livePlan=job.result.plan;
          actState.livePlanKey=pKey;
          actState.staticPlan=job.result.plan;
          toast(t('preview_done_badge'));
        }
      }
    });
  }catch(e){
    busy=false;step=3;renderView();showErr(e);
  }
}

async function runLoaderDryRun(){
  if(busy)return;clearErr();
  invalidateActionConfirm(false);
  const params={...connParams(),dry_run:true};
  if(actState.loaderSlotAMode&&actState.loaderRecoveryBackup.trim()){
    params.recovery_backup=actState.loaderRecoveryBackup.trim();
  }
  try{
    await startJobUI('loader-update',params,null,{
      dryRun:true,
      onComplete:job=>{
        actState.loaderDryRun=job.result||null;
      }
    });
  }catch(e){
    busy=false;step=3;renderView();showErr(e);
  }
}

async function runFotaStatus(){
  if(busy)return;clearErr();
  invalidateActionConfirm(false);
  try{
    await startJobUI('fota',{...connParams(),mode:'status'},null,{
      statusOnly:true,
      onComplete:()=>{}
    });
  }catch(e){
    busy=false;step=3;renderView();showErr(e);
  }
}

async function executeAction(id){
  if(busy)return;clearErr();
  const meta=ACTION_META[id];
  try{
    const params=buildActionParams(id,false);
    let token=null;
    if(!meta.readOnly){
      const pc=actState.pendingConfirm;
      if(!pc||pc.action!==id||pc.paramsKey!==paramsKeyFor(id,params)||Date.now()>=pc.expiresAt){
        invalidateActionConfirm(true);
        showErr(Error(t('confirm_expired')));
        updateActionDynamic(id);
        return;
      }
      token=pc.token;
      invalidateActionConfirm(false);
    }
    await startJobUI(id,params,token);
  }catch(e){
    busy=false;step=3;renderView();showErr(e);
  }
}

function renderActionView(){
  const mount=$('act-mount');
  if(!mount)return;
  mount.replaceChildren();
  const id=activeAction;
  if(!id||!ACTION_META[id])return;
  const meta=ACTION_META[id];

  // 1. Operation name & summary
  mount.append(
    el('div',{className:'action-head'},
      el('h2',{textContent:t(meta.nameKey)}),
      el('p',{className:'sub',textContent:t(meta.descKey)})
    )
  );

  // 2. What this operation does + collapsible tech details
  mount.append(
    el('div',{className:'act-section'},
      el('h3',{className:'act-sec-title',textContent:t('sec_impact')}),
      el('dl',{className:'impact-list',id:'act-impact'}),
      el('details',{className:'tech-details',id:'act-tech-wrap'},
        el('summary',{textContent:t('tech_summary')}),
        el('div',{className:'tech-mono',id:'act-tech'})
      )
    )
  );

  // 3. Setup & input files
  const setupSec=el('div',{className:'act-section'},
    el('h3',{className:'act-sec-title',textContent:t('sec_setup')}),
    buildActionSetupControls(id),
    el('div',{id:'act-preview-wrap',className:'mt14'},
      el('div',{className:'btn-row'},
        el('button',{type:'button',id:'act-preview-btn',textContent:t('preview_btn'),onclick:()=>runActionLivePreview(id)}),
        el('span',{id:'act-preview-badge',className:'badge ok',textContent:t('preview_done_badge'),hidden:true})
      ),
      el('p',{id:'act-preview-note',className:'hint mt8',hidden:true})
    ),
    el('div',{id:'act-part-status'}),
    el('p',{id:'act-error',className:'field-error',role:'alert',hidden:true}),
    el('p',{id:'act-noop',className:'info-note mt12',hidden:true})
  );
  mount.append(setupSec);

  // 4 & 5. Review, warnings, confirmation & run button
  mount.append(
    el('div',{className:'act-section'},
      el('h3',{className:'act-sec-title',textContent:t('sec_confirm')}),
      el('div',{id:'act-warnings',className:'warn-list'}),
      el('p',{id:'act-warn',className:'notice',textContent:t('power_warn'),hidden:true}),
      el('label',{className:'check-line mt12'},
        el('input',{type:'checkbox',id:'act-check',onchange:()=>handleActionAckToggle(id)}),
        el('span',{className:'check-body',textContent:t('confirm_ack')})
      ),
      el('div',{className:'act-footer'},
        el('button',{type:'button',textContent:t('back_rec'),onclick:()=>{invalidateActionConfirm(false);activeAction=null;clearErr();renderView();window.scrollTo(0,0)}}),
        el('button',{type:'button',id:'act-run',disabled:true,onclick:()=>executeAction(id)})
      )
    )
  );

  fetchActionPlan(id);
}
