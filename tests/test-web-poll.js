// SPDX-License-Identifier: GPL-2.0-only
// Execute the shipped API/polling code with synthetic fetch responses and a small DOM.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = JSON.parse(fs.readFileSync(0, 'utf8'));
const api = source.slice(source.indexOf('class FetchError'), source.indexOf('function showErr'));
const poll = source.slice(source.indexOf('async function poll('), source.indexOf('function bindImageInput('));
const unload = source.split('\n').find(line => line.startsWith("window.addEventListener('beforeunload'"));

async function scenario(responses, expectedError, translations={}) {
  const nodes = new Map(), requests = [], errors = [], delays = [], notices = [];
  let beforeunload, refreshes = 0;
  const snapshots=[];
  const context = vm.createContext({
    Error, TypeError,
    $: id => {
      if (!nodes.has(id)) nodes.set(id, {hidden:true, dataset:{}, replaceChildren(){}, removeAttribute(name){if(name==='value')delete this.value}, setAttribute(name,value){this[name]=value}});
      return nodes.get(id);
    },
    t: key => translations[key] || key,
    window: {addEventListener(name, callback){beforeunload = callback}},
    document: {createElement(){return {}}},
    renderView(){}, showErr(error){errors.push(error.message)},
    async loadConfig(){refreshes++},
    setTimeout(callback, delay) {
      delays.push(delay);
      assert.equal(vm.runInContext('busy', context), true);
      const event = {preventDefault(){this.prevented = true}};
      beforeunload(event);
      assert.equal(event.prevented, true);
      assert.equal(event.returnValue, '');
      callback();
    },
    async fetch(url, options) {
      snapshots.push(Object.fromEntries(['run-progress-scope','run-progress-pct','run-progress-bar','run-progress-target','run-progress-bytes','progress-label'].map(id=>[id,{...(nodes.get(id)||{})}])));
      requests.push([url, options.method]);
      notices.push(nodes.get('reconnecting')?.hidden === false);
      assert.equal(vm.runInContext('busy', context), true);
      assert.ok(responses.length, 'Unexpected extra polling request');
      const next = responses.shift();
      if (next === 'offline') throw new TypeError('synthetic fetch failure');
      if (next === 'body-lost') return {status:200, ok:true, json:async()=>{throw new TypeError('synthetic read failure')}};
      if (typeof next === 'number') return {status:next, ok:false, json:async()=>({error:'synthetic refusal'})};
      return {status:200, ok:true, json:async()=>next};
    },
  });
  vm.runInContext("let busy=true,currentJob=null,cursor=0,step=6; const key='synthetic';\n" + api + unload + '\n' + poll, context);
  await vm.runInContext("poll('synthetic-job','setup')", context);
  assert.equal(responses.length, 0);
  assert.equal(vm.runInContext('busy', context), false);
  assert.equal(nodes.get('reconnecting').hidden, true);
  assert.deepEqual(errors, expectedError ? [expectedError] : []);
  assert.ok(requests.every(([url, method]) => url.startsWith('/api/jobs/synthetic-job?after=') && method === 'GET'));
  const event = {preventDefault(){this.prevented = true}};
  beforeunload(event);
  assert.equal(event.prevented, undefined);
  return {context, requests, delays, notices, refreshes, snapshots};
}

async function main() {
  const running = {status:'running', phase:'running', events:[{sequence:7}], bootstrap:''};
  const complete = {status:'complete', phase:'complete', events:[], bootstrap:''};
  const result = await scenario([running, 'offline', 'body-lost', 503, complete]);
  assert.deepEqual(result.requests.map(([url]) => url), [
    '/api/jobs/synthetic-job?after=0', ...Array(4).fill('/api/jobs/synthetic-job?after=7'),
  ]);
  assert.deepEqual(result.delays, [450,1500,1500,1500]);
  assert.deepEqual(result.notices, [false,false,true,true,true]);
  assert.equal(result.refreshes, 1);
  assert.equal(vm.runInContext('step', result.context), 7);

  const failed = await scenario(['offline', {...complete,status:'failed',error:'synthetic job failure'}], 'synthetic job failure');
  assert.equal(vm.runInContext('step', failed.context), 5);
  const refused = await scenario([403], 'auth_error');
  assert.deepEqual(refused.delays, []);
  assert.equal(refused.refreshes, 0);
  for(const [language,translations] of Object.entries({en:{prog_scope_backup:'Total backup received',prog_scope_verify:'Verifying and saving',prog_backup_read:'Reading',prog_updated:'No update for',prog_quiet_note:'Large partitions and verification can take time. Keep power on and wait.'},ja:{prog_scope_backup:'バックアップ全体の受信量',prog_scope_verify:'検証・保存中',prog_backup_read:'読み取り中',prog_updated:'前回の更新から',prog_quiet_note:'経っています。大きな領域や検証は時間がかかることがあります。電源を切らずにお待ちください。'}})){
    const base={status:'running',phase:'running',events:[],bootstrap:'',progress_age_seconds:4};
    const responses=[
      {...base,progress:{stage:'backup-read',target:'p1',bytes:25,total:100}},
      {...base,progress:{stage:'backup-read',target:'p2',bytes:55,total:100}},
      {...base,progress:{stage:'backup-save',target:'p2',bytes:100,total:100}},
      {...base,progress:{stage:'backup-verify',bytes:100,total:100},progress_age_seconds:18},
      {...base,progress:{stage:'read',target:'p3',bytes:20,total:40}},
      {...base,progress:{stage:'backup-read',bytes:20}},
      {...base,phase:'finishing'},complete];
    const r=await scenario(responses,null,translations), s=r.snapshots;
    assert.equal(s[1]['run-progress-pct'].textContent,'25%');
    assert.equal(s[2]['run-progress-pct'].textContent,'55%');
    assert.equal(s[3]['run-progress-pct'].textContent,'');
    assert.equal(s[4]['run-progress-pct'].textContent,'');
    assert.equal(s[5]['run-progress-pct'].textContent,'');
    assert.equal(s[6]['run-progress-pct'].textContent,'');
    assert.equal(s[1]['run-progress-scope'].textContent,translations.prog_scope_backup);
    assert.equal(s[4]['run-progress-scope'].textContent,translations.prog_scope_verify);
    assert.equal(s[1]['progress-label'].textContent,'');
    assert.equal(s[1]['progress-label'].hidden,true);
    assert.ok(s[4]['progress-label'].textContent.startsWith(translations.prog_updated));
    assert.equal(s[4]['progress-label'].hidden,false);
    const retried=await scenario([{...base,progress:{stage:'backup-read',bytes:70,total:100}},{...base,progress:{stage:'backup-read',bytes:5,total:100}},{...complete,status:'failed',error:'synthetic job failure'}], 'synthetic job failure', translations);
    assert.equal(retried.snapshots[2]['run-progress-pct'].textContent,'5%');
  }
  console.log('PASS active-job reconnect, response-body failure, server failure, terminal states and unload guard');
}
main().catch(error => {console.error(error); process.exitCode = 1});
