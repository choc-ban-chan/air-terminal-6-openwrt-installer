// SPDX-License-Identifier: GPL-2.0-only
// Execute the shipped API/polling code with synthetic fetch responses and a small DOM.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const source = JSON.parse(fs.readFileSync(0, 'utf8'));
const api = source.slice(source.indexOf('class FetchError'), source.indexOf('function showErr'));
const poll = source.slice(source.indexOf('async function poll('), source.indexOf('async function chooseFile('));
const unload = source.split('\n').find(line => line.startsWith("window.addEventListener('beforeunload'"));

async function scenario(responses, expectedError) {
  const nodes = new Map(), requests = [], errors = [], delays = [], notices = [];
  let beforeunload, refreshes = 0;
  const context = vm.createContext({
    Error, TypeError,
    $: id => {
      if (!nodes.has(id)) nodes.set(id, {hidden:true, dataset:{}, replaceChildren(){}});
      return nodes.get(id);
    },
    t: key => key,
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
  return {context, requests, delays, notices, refreshes};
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
  console.log('PASS active-job reconnect, response-body failure, server failure, terminal states and unload guard');
}
main().catch(error => {console.error(error); process.exitCode = 1});
