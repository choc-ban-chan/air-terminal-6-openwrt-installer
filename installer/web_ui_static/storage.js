function renderBar(target,segments){
  const node=typeof target==='string'?$(target):target;
  if(!node)return;
  node.replaceChildren();
  const svg=document.createElementNS('http://www.w3.org/2000/svg','svg');
  svg.setAttribute('viewBox','0 0 1000 22');svg.setAttribute('aria-hidden','true');svg.classList.add('pbar');
  const total=segments.reduce((s,x)=>s+Math.max(0,x[1]),0)||1;
  let x=0;
  const leg=document.createElement('div');leg.className='legend';
  for(const [name,sec,col] of segments){
    if(sec<=0)continue;
    const w=sec/total*1000;
    const r=document.createElementNS(svg.namespaceURI,'rect');
    r.setAttribute('x',x.toFixed(1));r.setAttribute('width',(w+0.3).toFixed(1));r.setAttribute('height',22);r.setAttribute('class','storage-'+col);
    svg.append(r);x+=w;
    const sp=document.createElement('span'),ic=document.createElement('i');
    ic.className='storage-'+col;
    sp.append(ic,document.createTextNode(t(name)+' '+size(sec*512)));
    leg.append(sp);
  }
  node.append(svg,leg);
}

function exactCapacity(bytes){return bytes%1048576===0?(bytes/1048576)+' MiB':(bytes/1024).toLocaleString()+' KiB'}

function renderStorage(){
  const st=inspection(),parts=st?.partitions;
  const span=parts?Object.entries(parts).filter(([n])=>Number(n)>=43).reduce((s,[,p])=>s+p.size,0):6203264;
  const prot=parts?parts[43].start:1464384;
  const stock=Number($('stock-size').value)*2048;
  const four=document.querySelector('[name=layout]:checked').value==='four';
  const fit=image?.fit,field=$('kernel-size');
  if(fit&&field.dataset.image!==image.sha256){
    field.value=fit.recommended_bytes/1048576;field.dataset.image=image.sha256;
  }
  if(fit)field.min=fit.minimum_bytes/1048576;
  const boot=Number(field.value)*2048;
  const rootMinimum=Math.max(262144,(fit?.root_minimum_bytes||134217728)/512);
  const maxBoot=Math.floor((span-stock-(four?1048576+32768:rootMinimum))/8)*8;
  field.max=Math.max(0,maxBoot/2048);
  $('fit-payload-size').textContent=fit?fit.fit_bytes.toLocaleString()+' bytes ('+size(fit.fit_bytes)+')':'—';
  $('fit-minimum-size').textContent=fit?exactCapacity(fit.minimum_bytes):'—';
  $('fit-recommended-size').textContent=fit?exactCapacity(fit.recommended_bytes):'—';
  let kernelError=!fit?t('fit_choose'):!Number.isSafeInteger(boot)||boot<=0||boot%8?t('fit_alignment'):boot*512<fit.minimum_bytes?t('fit_too_small')+' '+exactCapacity(fit.minimum_bytes):boot>maxBoot?t('fit_too_large')+' '+exactCapacity(Math.max(0,maxBoot)*512):'';
  $('kernel-warning').hidden=!kernelError;$('kernel-warning').textContent=kernelError;
  const root=four?1048576:span-stock-boot;
  const data=span-stock-boot-root;
  renderBar('before-bar',[['protected',prot,'protected'],['stock_data',span,'stock']]);
  renderBar('after-bar',[['protected',prot,'protected'],['stock_data',stock,'stock'],['boot',Number.isFinite(boot)?boot:0,'boot'],['openwrt',root,'root'],['data',data,'data']]);
  const u=st?.p43_usage;
  $('usage-line').textContent=u?(t('usage')+': '+size(u.used_bytes)+' · '+t('minimum')+': '+size(u.estimated_minimum_bytes)):'';
  const over=u&&u.used_bytes>536870912;
  const layoutBad=!Number.isInteger(stock)||stock<65536||root<rootMinimum||data<0||(four&&data<32768)||(u&&stock*512<Math.max(u.used_bytes,u.estimated_minimum_bytes));
  const bad=!!kernelError||layoutBad;
  if(over)$('size-details').open=true;
  $('usage-warning').hidden=!over&&(!layoutBad||!!kernelError);
  $('usage-warning').textContent=[over?t('usage_warn'):'',layoutBad&&!kernelError?t('size_bad'):''].filter(Boolean).join(' ');
  $('btn-start-install').dataset.bad=String(bad);
  syncButtons();
}

function installedLoaderText(overlay){
  if(!overlay)return t('not_inspected');
  if(!overlay.installed)return t('loader_not_installed');
  if(overlay.loader_version_status==='available'&&overlay.loader_version)return overlay.loader_version;
  if(overlay.loader_version_status==='unversioned')return t('loader_unversioned');
  return t(overlay.loader_version_status==='invalid'?'loader_invalid':'loader_unreadable');
}

function renderRecoveryState(){
  const mount=$('status-mount');
  if(!mount)return;
  mount.replaceChildren();
  const st=inspection(),fota=fotaSnapshot();
  const panel=el('div',{className:'status-panel'});
  const top=el('div',{className:'status-top'});
  const meta=el('div',{className:'status-meta'});
  const acts=el('div',{className:'status-actions'},
    el('button',{type:'button',textContent:t('reinspect_btn'),disabled:busy,onclick:()=>{clearErr();runInspect()}}),
    el('button',{type:'button',textContent:t('conn_edit_btn'),disabled:busy,onclick:()=>{activeAction=null;step=2;clearErr();renderView()}})
  );
  if(!st){
    meta.append(el('span',null,el('strong',{textContent:t('not_inspected')})));
    top.append(meta,acts);
    panel.append(top,el('p',{className:'hint mt8',textContent:t('not_inspected_hint')}));
    mount.append(panel);
    return;
  }
  const inst=st.state==='installed';
  const layoutLabel=st.layout_kind==='openwrt_46'?t('layout_4'):st.layout_kind==='openwrt_45'?t('layout_3'):st.layout_kind==='stock_43'?t('layout_stock'):t('layout_custom');
  const bc=st.boot_control;
  const booted=bc?bc.booted_slot:(st.slot||'');
  const pref=bc?bc.preferred_slot:'';
  const fotaText=formatFotaSummary(fota);

  meta.append(
    el('span',null,el('strong',{textContent:t(inst?'installed_badge':st.state==='stock'?'stock_badge':'unknown')+' ('+layoutLabel+')'})),
    el('span',null,t('running_slot')+': ',el('strong',{textContent:booted?'Slot '+booted.toUpperCase()+(st.stock?' ('+st.stock+')':''):t('unknown')})),
    el('span',null,t('preferred_slot')+': ',el('strong',{textContent:pref?'Slot '+pref.toUpperCase():t('unknown')})),
    el('span',null,t('fota_status')+': ',el('strong',{textContent:fotaText}))
  );
  if(st.overlay){
    const loader=installedLoaderText(st.overlay)+(st.overlay.installed?' · '+t('loader_unchecked'):'');
    meta.append(el('span',null,(lang==='ja'?'ローダー':'Loader')+': ',el('strong',{textContent:loader})));
  }
  top.append(meta,acts);
  panel.append(top);

  if(bc&&bc.a&&bc.b){
    panel.append(buildSlotStrip(st,bc));
    panel.append(buildBcabPredictions(bc));
    if(bc.openwrt_action&&bc.openwrt_action!=='none'){
      const key='bcab_action_'+bc.openwrt_action;
      if(I18N[lang][key])panel.append(el('p',{className:'notice',textContent:t(key)}));
    }
  }
  if(st.partitions&&st.partitions[43]){
    const segs=[['protected',st.partitions[43].start,'protected']];
    for(const [n,k,c] of [[43,'stock_data','stock'],[44,'boot','boot'],[45,'openwrt','root'],[46,'data','data']])
      if(st.partitions[n])segs.push([k,st.partitions[n].size,c]);
    const diag=el('div',{className:'diagram'});
    renderBar(diag,segs);
    panel.append(diag);
  }
  mount.append(panel);
}

function formatFotaSummary(fota){
  if(!fota||!fota.slots)return t('unknown');
  const a=fota.slots.a?.enabled,b=fota.slots.b?.enabled;
  const fa=a===0?t('on'):a===1?t('off'):t('unknown');
  const fb=b===0?t('on'):b===1?t('off'):t('unknown');
  return 'A: '+fa+' / B: '+fb;
}

function slotContentLabel(slot,st){
  if(!st)return t('slot_unknown');
  if(slot==='a'){
    if(st.slot==='a'&&st.stock)return (lang==='ja'?'純正 ':'Stock ')+st.stock;
    return t('slot_stock_a');
  }
  if(st.state==='incomplete')return t('slot_unknown');
  if(st.state==='installed')return t('slot_openwrt_b');
  if(st.slot==='b'&&st.stock)return (lang==='ja'?'純正 ':'Stock ')+st.stock;
  return t('slot_stock_b');
}

function bcabPathText(pred){
  if(!pred)return t('bcab_path_unknown');
  const map={
    openwrt_if_loader_and_payload_valid:'bcab_path_openwrt',
    stock_a:'bcab_path_stock_a',
    stock_b:'bcab_path_stock_b',
    slot_switch_risk:'bcab_path_switch_risk',
    unknown:'bcab_path_unknown'
  };
  const label=t(map[pred.path]||'bcab_path_unknown');
  if(typeof pred.preferred_retry==='number'&&pred.path!=='unknown'){
    return label+' ('+t('bcab_retry_count_suffix')+': '+pred.preferred_retry+')';
  }
  return label;
}

function buildSlotStrip(st,bc){
  const strip=el('div',{className:'slot-strip'});
  for(const slot of ['a','b']){
    const info=bc[slot];
    const flags=[];
    if(bc.booted_slot===slot)flags.push(t('slot_flag_booted'));
    if(bc.preferred_slot===slot)flags.push(t('slot_flag_pref'));
    const box=el('div',{className:'slot-box'+(bc.booted_slot===slot?' is-booted':'')},
      el('div',{className:'slot-box-head'},
        el('span',{className:'slot-name',textContent:'Slot '+slot.toUpperCase()}),
        flags.length?el('span',{className:'slot-flags',textContent:flags.join(' · ')}):null
      ),
      el('div',{className:'slot-det'},t('detected')+': ',el('strong',{textContent:slotContentLabel(slot,st)})),
      el('div',{className:'slot-det'},
        t('bcab_retry_lbl')+': ',el('strong',{textContent:String(info.retry)})
      ),
      el('div',{className:'slot-det'},
        t('bcab_prio_lbl')+': ',el('strong',{textContent:String(info.priority)}),
        ' · '+t('bcab_succ_lbl')+': ',el('strong',{textContent:String(info.success)})
      )
    );
    strip.append(box);
  }
  return strip;
}

function buildBcabPredictions(bc){
  return el('div',{className:'bcab-grid'},
    el('div',null,t('bcab_cold_lbl')+': ',el('strong',{textContent:bcabPathText(bc.cold)})),
    el('div',null,t('bcab_warm_lbl')+': ',el('strong',{textContent:bcabPathText(bc.warm)}))
  );
}

function warningText(code){
  const k='warn_'+code;
  return I18N[lang][k]?t(k):code;
}

function renderWarnings(target,codes){
  const box=typeof target==='string'?$(target):target;
  if(!box)return;
  box.replaceChildren();
  const seen=new Set();
  for(const c of (codes||[])){
    if(!c||seen.has(c))continue;
    seen.add(c);
    box.append(el('p',{className:'notice',textContent:warningText(c)}));
  }
}

function renderVerifyBox(target,ver){
  const box=typeof target==='string'?$(target):target;
  if(!box)return;
  box.replaceChildren();
  const v=ver||{sha256:'pending',format:'pending',signature:'not_checked'};
  const shaMap={
    verified:[t('verify_verified'),'v-ok'],
    partially_matched:[t('verify_partially_matched'),''],
    matched_local:[t('verify_matched_local'),'v-ok'],
    computed_only:[t('verify_computed_only'),''],
    mismatch:[t('verify_mismatch'),'v-err'],
    not_applicable:[t('verify_not_applicable'),'v-unv'],
    pending:[t('verify_pending'),'v-unv']
  };
  const fmtMap={
    verified:[t('verify_verified'),'v-ok'],
    raw_size_only:[t('verify_raw_size_only'),''],
    mismatch:[t('verify_mismatch'),'v-err'],
    not_applicable:[t('verify_not_applicable'),'v-unv'],
    pending:[t('verify_pending'),'v-unv']
  };
  const sRow=shaMap[v.sha256]||[String(v.sha256),''];
  const fRow=fmtMap[v.format]||[String(v.format),''];
  const wrap=el('div',{className:'verify-box'},
    el('div',{className:'verify-title',textContent:t('verify_box_title')}),
    el('dl',{className:'verify-list'},
      el('div',{className:'verify-row'},el('dt',{textContent:t('verify_sha_lbl')}),el('dd',{className:sRow[1],textContent:sRow[0]})),
      v.inputRechecked?el('div',{className:'verify-row'},el('dt',{textContent:t('verify_input_lbl')}),el('dd',{textContent:t('verify_rechecked')})):null,
      el('div',{className:'verify-row'},el('dt',{textContent:t('verify_fmt_lbl')}),el('dd',{className:fRow[1],textContent:fRow[0]})),
      el('div',{className:'verify-row'},el('dt',{textContent:t('verify_sig_lbl')}),el('dd',{className:'v-unv',textContent:t('verify_sig_not_checked')}))
    )
  );
  box.append(wrap);
}

function renderImpactList(target,data){
  const dl=typeof target==='string'?$(target):target;
  if(!dl)return;
  dl.replaceChildren();
  const hasErase=data.erase&&data.erase!==t('imp_none');
  const rows=[
    [t('imp_change'),data.change,false],
    [t('imp_keep'),data.keep,false],
    [t('imp_erase'),data.erase||t('imp_none'),hasErase],
    [t('imp_reboot'),data.reboot,false],
    [t('imp_next'),data.next,false]
  ];
  for(const [k,v,isErase] of rows){
    dl.append(el('div',{className:'imp-item'+(isErase?' erase':'')},
      el('dt',{textContent:k}),
      el('dd',{textContent:v})
    ));
  }
}

function fotaChanges(slots){
  const label=v=>lang==='ja'?(v?'有効':'無効'):(v?'enabled':'disabled');
  return (lang==='ja'?'純正自動更新 ':'Stock auto-updates ')+Object.entries(slots).map(([k,v])=>
    'Slot '+k.toUpperCase()+' '+label(v.before)+' → '+label(v.after)).join(' / ');
}

function formatPlanTech(planObj,extraLines){
  const lines=[];
  if(extraLines&&extraLines.length)lines.push(...extraLines);
  if(planObj){
    if(planObj.fota)lines.push(fotaChanges(planObj.fota));
    if(planObj.loader_check)lines.push(planObj.loader_check);
    if(planObj.steps)lines.push('Steps: '+planObj.steps.join(' -> '));
    const scopeLabel=planObj.action==='setup'||planObj.action==='rollback'?'Scope (not execution order): ':'Targets: ';
    if(planObj.changes&&planObj.changes.length)lines.push(scopeLabel+planObj.changes.join(', '));
    else lines.push(scopeLabel+'(none)');
    if(planObj.boot_before&&planObj.boot_after){
      const b=planObj.boot_before,a=planObj.boot_after;
      lines.push('Booted: Slot '+b.booted_slot.toUpperCase()+' | Preferred: Slot '+b.preferred_slot.toUpperCase()+' -> Slot '+a.preferred_slot.toUpperCase());
      lines.push('Retry (0-based unfinished): A '+b.a.retry+'->'+a.a.retry+', B '+b.b.retry+'->'+a.b.retry);
      lines.push('Cold: '+a.cold.path+' (next='+a.cold.preferred_retry+') | Warm: '+a.warm.path+' (next='+a.warm.preferred_retry+')');
    }
    if(planObj.misc_write)lines.push('BCAB write: '+planObj.misc_write.partition+' +'+planObj.misc_write.offset+' ('+planObj.misc_write.bytes+' B, '+planObj.misc_write.reason+')');
    if(planObj.verification){
      lines.push('Verification: input_sha256='+planObj.verification.sha256+', format='+planObj.verification.format+', signature='+planObj.verification.signature);
    }
    if(planObj.plan_digest)lines.push('Plan digest: '+planObj.plan_digest.slice(0,16)+'...');
  }
  return lines.join('\n');
}
