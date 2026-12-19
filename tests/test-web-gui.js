// SPDX-License-Identifier: GPL-2.0-only
// Full production GUI regression test: DOM construction (zero innerHTML),
// bilingual JA/EN switching, D1 zero-based retry & 4-element BCAB display,
// 6-step wizard, 3-group 8-action maintenance flows, live preview -> plan_digest ->
// 120s confirm token lifecycle, warning codes, structured errors, and reconnect.
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');

const payload = JSON.parse(fs.readFileSync(0, 'utf8'));
const { script, body, css, text } = payload;

// 1. Static security & hygiene checks
assert.ok(!script.includes('innerHTML'), 'innerHTML must not appear in ui.js');
assert.ok(!script.includes('outerHTML'), 'outerHTML must not appear in ui.js');
assert.ok(!script.includes('insertAdjacentHTML'), 'insertAdjacentHTML must not appear in ui.js');
assert.ok(!/\bstyle\s*=/.test(body), 'No inline style attributes allowed in ui.html');
assert.ok(!/\bonclick\s*=/.test(body), 'No inline onclick attributes allowed in ui.html');
assert.ok(!body.includes('skip-backup'), 'Backup skip UI must not exist');
assert.ok(!body.includes('format-data'), 'format-data must not appear in GUI navigation');
assert.ok(!css.includes('http://') && !css.includes('https://'), 'CSS must contain no remote URLs');
assert.ok(!script.includes('alignment check with current device_reflash'), 'Mockup notes must be removed');
assert.ok(!text.ja.fota_policy_note.includes('ハッシュ'), 'Old Slot A hash note must be removed');
assert.ok(!text.en.fota_policy_note.toLowerCase().includes('full-partition hash'), 'Old Slot A hash note must be removed');

// Minimal DOM harness supporting createElement, textContent, replaceChildren, querySelectorAll, etc.
class FakeElement {
  constructor(tag, doc) {
    this.tagName = tag.toUpperCase();
    this.ownerDocument = doc;
    this.children = [];
    this.attributes = new Map();
    this.dataset = {};
    this.className = '';
    this.classList = {
      add: (...cls) => {
        const set = new Set(this.className.split(/\s+/).filter(Boolean));
        cls.forEach(c => set.add(c));
        this.className = [...set].join(' ');
      },
      remove: (...cls) => {
        const set = new Set(this.className.split(/\s+/).filter(Boolean));
        cls.forEach(c => set.delete(c));
        this.className = [...set].join(' ');
      },
      contains: c => this.className.split(/\s+/).includes(c),
    };
    this.hidden = false;
    this.disabled = false;
    this.checked = false;
    this.open = false;
    this.value = '';
    this.placeholder = '';
    this.options = [];
    this.files = [];
    this._text = '';
    this.parentNode = null;
    this.namespaceURI = 'http://www.w3.org/1999/xhtml';
  }
  get id() { return this.attributes.get('id') || ''; }
  set id(v) { this.attributes.set('id', String(v)); this.ownerDocument._byId.set(String(v), this); }
  get textContent() {
    if (this.children.length === 0) return this._text;
    return this.children.map(c => c.textContent).join('');
  }
  set textContent(v) {
    this.children = [];
    this._text = String(v ?? '');
  }
  setAttribute(k, v) {
    this.attributes.set(k, String(v));
    if (k === 'id') this.ownerDocument._byId.set(String(v), this);
    if (k === 'class') this.className = String(v);
    if (k === 'hidden') this.hidden = true;
    if (k.startsWith('data-')) {
      const camel = k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
      this.dataset[camel] = String(v);
    }
    if (k === 'value') this.value = String(v);
    if (k === 'name') this.name = String(v);
    if (k === 'type') this.type = String(v);
  }
  getAttribute(k) { return this.attributes.get(k) ?? null; }
  append(...nodes) {
    for (const n of nodes) {
      if (n == null) continue;
      if (typeof n === 'string') {
        this.children.push({ textContent: n, children: [], attributes: new Map(), dataset: {}, className: '' });
      } else {
        n.parentNode = this;
        this.children.push(n);
      }
    }
  }
  replaceChildren(...nodes) {
    this.children = [];
    this._text = '';
    this.append(...nodes);
  }
  add(opt) {
    this.options.push(opt);
    this.append(opt);
    if (opt.selected || this.options.length === 1) this.value = opt.value;
  }
  showModal() { this.open = true; }
  close() { this.open = false; }
  select() {}
  _walk(fn) {
    fn(this);
    for (const c of this.children) {
      if (c instanceof FakeElement) c._walk(fn);
    }
  }
  querySelectorAll(sel) {
    const out = [];
    this._walk(el => { if (matches(el, sel)) out.push(el); });
    return out;
  }
  querySelector(sel) {
    return this.querySelectorAll(sel)[0] || null;
  }
}

function matches(el, sel) {
  if (sel === '[data-lang]') return el.attributes.has('data-lang') || 'lang' in el.dataset;
  if (sel === '[data-i18n]') return el.attributes.has('data-i18n') || 'i18n' in el.dataset;
  if (sel === '[name=layout]') return el.name === 'layout';
  if (sel === '[name=layout]:checked') return el.name === 'layout' && el.checked;
  if (sel.startsWith('.')) return el.className.split(/\s+/).includes(sel.slice(1));
  if (sel.startsWith('#')) return el.id === sel.slice(1);
  return el.tagName === sel.toUpperCase();
}

function parseMiniHtml(htmlStr) {
  const doc = {
    _byId: new Map(),
    documentElement: { lang: 'en' },
    createElement(tag) { return new FakeElement(tag, doc); },
    createElementNS(ns, tag) { const e = new FakeElement(tag, doc); e.namespaceURI = ns; return e; },
    createTextNode(s) { return { textContent: String(s), children: [], attributes: new Map(), dataset: {}, className: '' }; },
    getElementById(id) { return doc._byId.get(id) || null; },
    querySelectorAll(sel) { return root.querySelectorAll(sel); },
    querySelector(sel) { return root.querySelector(sel); },
  };
  const root = new FakeElement('body', doc);
  const stack = [root];
  const voidTags = new Set(['input', 'progress', 'br', 'hr', 'img', 'meta', 'link']);
  const tagRe = /<!--[\s\S]*?-->|<\/([a-zA-Z0-9-]+)\s*>|<([a-zA-Z0-9-]+)([^>]*)>/g;
  let m;
  while ((m = tagRe.exec(htmlStr)) !== null) {
    if (m[0].startsWith('<!--')) continue;
    if (m[1]) {
      if (stack.length > 1) stack.pop();
      continue;
    }
    const tag = m[2].toLowerCase();
    const attrs = m[3] || '';
    const el = new FakeElement(tag, doc);
    const attrRe = /([a-zA-Z0-9_-]+)(?:="([^"]*)")?/g;
    let a;
    while ((a = attrRe.exec(attrs)) !== null) {
      const k = a[1], v = a[2];
      if (k === 'hidden') el.hidden = true;
      else if (k === 'checked') el.checked = true;
      else if (k === 'disabled') el.disabled = true;
      else if (v !== undefined) el.setAttribute(k, v);
    }
    stack[stack.length - 1].append(el);
    if (!voidTags.has(tag) && !attrs.trim().endsWith('/')) stack.push(el);
  }
  return { doc, root };
}

function createHarness(apiHandler, opts = {}) {
  const { doc, root } = parseMiniHtml(body);
  const calls = [];
  const store = new Map([['air6-key', 'synthetic-token']]);
  const timers = [];
  const context = vm.createContext({
    Error, TypeError, Date, Math, JSON, Object, Array, Set, Map, RegExp, Number, String, Boolean, Promise, URLSearchParams, encodeURIComponent,
    Option: function(label, value, defSel, sel) {
      const o = new FakeElement('option', doc);
      o.textContent = label; o.value = value ?? ''; o.selected = !!sel;
      return o;
    },
    document: doc,
    window: {
      addEventListener() {},
      scrollTo() {},
    },
    navigator: { platform: 'Linux', userAgent: 'Linux', clipboard: { writeText: async () => {} } },
    location: { hash: '', pathname: '/', search: '', reload() {} },
    history: { replaceState() {} },
    sessionStorage: { getItem: k => store.get(k) || '', setItem: (k, v) => store.set(k, v) },
    setTimeout(fn, ms) {
      const id = timers.length + 1;
      timers.push({ id, fn, ms });
      if (ms <= 500 && opts.autoTick) fn();
      return id;
    },
    clearTimeout() {},
    setInterval(fn, ms) { return 1; },
    clearInterval() {},
    fetch: async (url, options = {}) => {
      const parsedBody = options.body ? JSON.parse(options.body) : undefined;
      calls.push({ url, method: options.method || 'GET', body: parsedBody });
      const res = await apiHandler(url, options.method || 'GET', parsedBody);
      return {
        status: res.status || 200,
        ok: (res.status || 200) >= 200 && (res.status || 200) < 300,
        json: async () => res.body,
      };
    },
  });
  vm.runInContext(script, context);
  return { context, doc, root, calls, timers };
}

function flush() { return new Promise(r => setImmediate(r)); }

async function testHomeAndBilingualAndWarnings() {
  const { context, doc } = createHarness(async (url) => {
    if (url === '/api/config') return { body: { addresses: [{ address: '192.168.3.250', interface: 'eth0' }], roots: [], snapshot: null, backup_done: null, active_job: null } };
    if (url === '/api/serial-ports') return { body: { ports: ['/dev/ttyUSB0'] } };
    return { body: {} };
  });
  await flush();

  // Strictly 2 home cards
  const homeCards = doc.getElementById('view-home').querySelectorAll('.home-card');
  assert.equal(homeCards.length, 2);
  assert.equal(homeCards[0].id, 'go-install');
  assert.equal(homeCards[1].id, 'go-recovery');

  // All 12 warning codes translated cleanly in both EN and JA
  const codes = [
    'KEEP_BACKUP_PRIVATE', 'BACKUP_INSIDE_INSTALLER', 'P46_WILL_BE_ERASED_IF_PRESENT',
    'REPLACES_B_OVERLAY_AND_LOADER', 'MIXED_SLOT_VERSION_RISK', 'SIGNATURE_NOT_CHECKED',
    'IMAGE_COMPATIBILITY_NOT_CHECKED', 'SHORT_BOOT_IMAGES_ZERO_PADDED', 'MAY_RESET_BOTH_RETRIES',
    'WARM_SLOT_SWITCH_RISK', 'OPENWRT_NEEDS_EXPLICIT_BOOT_SLOT_B', 'WARM_RETRY_AT_LIMIT',
  ];
  for (const l of ['en', 'ja']) {
    doc.getElementById('lang-' + l).onclick();
    assert.equal(doc.documentElement.lang, l);
    for (const c of codes) {
      const msg = vm.runInContext(`warningText(${JSON.stringify(c)})`, context);
      assert.notEqual(msg, c, `Warning ${c} fell back to raw code in ${l}`);
      assert.ok(msg.length > 10, `Warning ${c} too short in ${l}`);
    }
  }
  console.log('PASS Home 2-entry layout, bilingual switch, and all 12 warning codes');
}

async function testBcabSevenStatesAndZeroBasedRetry() {
  const states = [
    { name: 'clean-b', bc: { booted_slot: 'b', preferred_slot: 'b', supported: true, a: { priority: 14, retry: 0, success: 1 }, b: { priority: 15, retry: 0, success: 1 }, cold: { path: 'openwrt_if_loader_and_payload_valid', preferred_retry: 0, s00_bcab_ok: true }, warm: { path: 'openwrt_if_loader_and_payload_valid', preferred_retry: 1, s00_bcab_ok: true }, openwrt_action: 'none' } },
    { name: 'b-retry-1', bc: { booted_slot: 'b', preferred_slot: 'b', supported: true, a: { priority: 14, retry: 0, success: 1 }, b: { priority: 15, retry: 1, success: 1 }, cold: { path: 'openwrt_if_loader_and_payload_valid', preferred_retry: 1, s00_bcab_ok: true }, warm: { path: 'openwrt_if_loader_and_payload_valid', preferred_retry: 2, s00_bcab_ok: true }, openwrt_action: 'none' } },
    { name: 'b-retry-2', bc: { booted_slot: 'b', preferred_slot: 'b', supported: true, a: { priority: 14, retry: 0, success: 1 }, b: { priority: 15, retry: 2, success: 1 }, cold: { path: 'openwrt_if_loader_and_payload_valid', preferred_retry: 2, s00_bcab_ok: true }, warm: { path: 'stock_b', preferred_retry: 3, s00_bcab_ok: false }, openwrt_action: 'rearm_b' } },
    { name: 'b-retry-3', bc: { booted_slot: 'b', preferred_slot: 'b', supported: true, a: { priority: 14, retry: 0, success: 1 }, b: { priority: 15, retry: 3, success: 1 }, cold: { path: 'stock_b', preferred_retry: 3, s00_bcab_ok: false }, warm: { path: 'slot_switch_risk', preferred_retry: 4, s00_bcab_ok: false }, openwrt_action: 'rearm_b' } },
    { name: 'a-retry-nonzero', bc: { booted_slot: 'b', preferred_slot: 'b', supported: true, a: { priority: 14, retry: 1, success: 1 }, b: { priority: 15, retry: 0, success: 1 }, cold: { path: 'stock_b', preferred_retry: 0, s00_bcab_ok: false }, warm: { path: 'stock_b', preferred_retry: 1, s00_bcab_ok: false }, openwrt_action: 'rearm_b' } },
    { name: 'a-preferred', bc: { booted_slot: 'a', preferred_slot: 'a', supported: true, a: { priority: 15, retry: 0, success: 1 }, b: { priority: 14, retry: 0, success: 1 }, cold: { path: 'stock_a', preferred_retry: 0, s00_bcab_ok: false }, warm: { path: 'stock_a', preferred_retry: 1, s00_bcab_ok: false }, openwrt_action: 'select_b' } },
    { name: 'unsupported', bc: { booted_slot: 'b', preferred_slot: 'b', supported: false, a: { priority: 14, retry: 0, success: 0 }, b: { priority: 15, retry: 0, success: 1 }, cold: { path: 'unknown', preferred_retry: 0, s00_bcab_ok: false }, warm: { path: 'unknown', preferred_retry: 1, s00_bcab_ok: false }, openwrt_action: 'inspect' } },
  ];
  let currentBc = states[0].bc;
  const { context, doc } = createHarness(async (url) => {
    if (url === '/api/config') {
      return {
        body: {
          addresses: [{ address: '192.168.3.250', interface: 'eth0' }],
          roots: [],
          snapshot: {
            inspection: {
              state: 'installed', layout_kind: 'openwrt_46', slot: currentBc.booted_slot,
              stock: currentBc.booted_slot === 'a' ? '1.01.52' : '1.01.46', kernel: '5.4.238',
              partitions: { 43: { start: 1464384, size: 1048576 }, 44: { size: 131072 }, 45: { size: 1048576 }, 46: { size: 3975040 } },
              boot_control: currentBc,
            },
            fota: { status: 'disabled', slots: { a: { enabled: 0 }, b: { enabled: 0 } } },
          },
          backup_done: null, active_job: null,
        },
      };
    }
    if (url === '/api/serial-ports') return { body: { ports: ['/dev/ttyUSB0'] } };
    return { body: {} };
  });
  await flush();

  doc.getElementById('lang-ja').onclick();
  doc.getElementById('go-recovery').onclick();

  for (const s of states) {
    currentBc = s.bc;
    await vm.runInContext('loadConfig()', context);
    const txt = doc.getElementById('status-mount').textContent;
    assert.ok(txt.includes('未完了起動回数'), `Missing 0-based retry label for ${s.name}`);
    assert.ok(!txt.includes('残り'), `Must never display remaining tries wording (${s.name})`);
    assert.ok(txt.includes('冷間起動'), `Missing cold boot prediction (${s.name})`);
    assert.ok(txt.includes('温間再起動'), `Missing warm reboot prediction (${s.name})`);
    if (s.name === 'b-retry-3') assert.ok(txt.includes('スロット切替'), 'Missing slot-switch risk on B retry 3');
    if (s.name === 'a-preferred') assert.ok(txt.includes('Slot A が優先'), 'Missing select_b guidance on A preferred');
    if (s.name === 'unsupported') assert.ok(txt.includes('非対応'), 'Missing unsupported BCAB guidance');
  }
  console.log('PASS D1 0-based retry & 4-element BCAB rendering across all 7 states');
}

async function testMaintenanceEightActionsAndLivePreviewFlow() {
  const digestPin = 'b'.repeat(64);
  const shaA = 'a'.repeat(64);
  const shaC = 'c'.repeat(64);
  const jobs = new Map();
  let jobSeq = 0;

  const { context, doc, calls } = createHarness(async (url, method, reqBody) => {
    if (url === '/api/config') {
      return {
        body: {
          addresses: [{ address: '192.168.3.250', interface: 'eth0' }],
          roots: [],
          snapshot: {
            inspection: {
              state: 'installed', layout_kind: 'openwrt_46', slot: 'a', stock: '1.01.52', kernel: '5.4.238',
              partitions: { 43: { start: 1464384, size: 1048576 }, 44: { size: 131072 }, 45: { size: 1048576 }, 46: { size: 3975040 } },
              boot_control: {
                booted_slot: 'a', preferred_slot: 'a', supported: true,
                a: { priority: 15, retry: 0, success: 1 }, b: { priority: 14, retry: 2, success: 1 },
                cold: { path: 'stock_a', preferred_retry: 0, s00_bcab_ok: false },
                warm: { path: 'stock_a', preferred_retry: 1, s00_bcab_ok: false },
                openwrt_action: 'select_b',
              },
            },
            fota: { status: 'disabled', slots: { a: { enabled: 0 }, b: { enabled: 0 } } },
          },
          backup_done: '/tmp/pre-install-stock',
          active_job: null,
        },
      };
    }
    if (url === '/api/serial-ports') return { body: { ports: ['/dev/ttyUSB0'] } };
    if (url === '/api/plan') {
      const act = reqBody.action, p = reqBody.params;
      if (act === 'selective-restore') {
        return {
          body: {
            action: act, enabled: true, live_plan_required: true, changes: ['p39', 'p38'],
            warnings: ['REPLACES_B_OVERLAY_AND_LOADER', 'SIGNATURE_NOT_CHECKED'],
            power_warning: true, verification: { sha256: 'not_applicable', format: 'not_applicable', signature: 'not_checked' },
            plan_digest: '1'.repeat(64),
          },
        };
      }
      if (act === 'image-write') {
        return {
          body: {
            action: act, enabled: true, live_plan_required: true, changes: ['p38'],
            warnings: ['IMAGE_COMPATIBILITY_NOT_CHECKED', 'SHORT_BOOT_IMAGES_ZERO_PADDED', 'MIXED_SLOT_VERSION_RISK', 'SIGNATURE_NOT_CHECKED'],
            power_warning: true, verification: { sha256: 'not_applicable', format: 'not_applicable', signature: 'not_checked' },
            plan_digest: '2'.repeat(64),
          },
        };
      }
      if (act === 'boot-slot') {
        const isA = p.slot === 'a';
        return {
          body: {
            action: act, enabled: true, live_plan_required: false,
            changes: isA ? ['p1 BCAB'] : ['p1 BCAB'],
            changes_boot_slot: !isA,
            retry_reset: ['b'],
            misc_write: { partition: 'p1', offset: 2048, bytes: 512, reason: isA ? 'rearm' : 'select' },
            boot_before: { booted_slot: 'a', preferred_slot: 'a', supported: true, a: { priority: 15, retry: 0, success: 1 }, b: { priority: 14, retry: 2, success: 1 }, cold: { path: 'stock_a', preferred_retry: 0 }, warm: { path: 'stock_a', preferred_retry: 1 } },
            boot_after: { booted_slot: 'a', preferred_slot: p.slot, supported: true, a: { priority: isA ? 15 : 14, retry: 0, success: 1 }, b: { priority: isA ? 14 : 15, retry: 0, success: 1 }, cold: { path: isA ? 'stock_a' : 'openwrt_if_loader_and_payload_valid', preferred_retry: 0 }, warm: { path: isA ? 'stock_a' : 'openwrt_if_loader_and_payload_valid', preferred_retry: 1 } },
            warnings: [], power_warning: true, plan_digest: '3'.repeat(64),
          },
        };
      }
      return { body: { action: act, enabled: true, live_plan_required: false, changes: [], warnings: [], power_warning: false, plan_digest: '4'.repeat(64) } };
    }
    if (url === '/api/confirm') {
      assert.ok(!('preview' in reqBody.params), 'preview must be stripped before /api/confirm');
      if (reqBody.action === 'selective-restore') {
        assert.equal(reqBody.params.plan_digest, digestPin, 'live plan_digest must be pinned into /api/confirm');
      }
      return {
        body: {
          confirmation: 'one-time-tok', expires_in: 120,
          plan: { action: reqBody.action, plan_digest: reqBody.params.plan_digest || '3'.repeat(64), power_warning: true, warnings: [] },
        },
      };
    }
    if (url === '/api/jobs' && method === 'POST') {
      const id = String(++jobSeq).padStart(16, '0');
      if (reqBody.params.preview) {
        jobs.set(id, {
          status: 'complete', phase: 'complete', events: [{ sequence: 1, kind: 'complete' }], bootstrap: '',
          result: {
            device_checked: true,
            plan: {
              action: reqBody.action, enabled: true, live_plan_required: true,
              changes: ['p39'], partition_status: { p39: 'replace', p38: 'unchanged' },
              warnings: ['REPLACES_B_OVERLAY_AND_LOADER', 'SIGNATURE_NOT_CHECKED'],
              verification: { sha256: 'verified', format: 'verified', signature: 'not_checked' },
              power_warning: true, plan_digest: digestPin,
            },
          },
        });
      } else {
        assert.equal(reqBody.confirmation, 'one-time-tok');
        assert.equal(reqBody.params.plan_digest, digestPin);
        assert.ok(!('preview' in reqBody.params));
        jobs.set(id, {
          status: 'complete', phase: 'complete', events: [{ sequence: 1, kind: 'complete' }], bootstrap: '',
          result: { partitions: { p39: 'restored', p38: 'unchanged' } },
        });
      }
      return { status: 202, body: { id } };
    }
    if (url.startsWith('/api/jobs/')) {
      const id = url.slice('/api/jobs/'.length).split('?')[0];
      return { body: jobs.get(id) };
    }
    return { body: {} };
  }, { autoTick: true });

  await flush();
  doc.getElementById('go-recovery').onclick();
  await flush();

  // Check 3 groups and exact 8 actions with unified Open -> buttons
  const groups = doc.getElementById('maint-mount').querySelectorAll('.maint-group');
  assert.equal(groups.length, 3);
  const buttons = doc.getElementById('maint-mount').querySelectorAll('.action-btn');
  assert.equal(buttons.length, 8);
  assert.ok(buttons.every(b => b.textContent === 'Open →'));

  // Check selective-restore targets: strictly 7 core targets (no lk/tee 15-partition sets)
  buttons[2].onclick(); // selective-restore
  await flush();
  const selTargets = doc.getElementById('act-mount').querySelectorAll('input').filter(i => i.name === 'sel-target').map(i => i.value);
  assert.deepEqual(selTargets, ['slot-b', 'p39', 'p38', 'slot-a', 'p26', 'p25', 'p43']);

  // Confirm checkbox must be disabled before live preview
  assert.equal(doc.getElementById('act-check').disabled, true);
  assert.equal(doc.getElementById('act-run').disabled, true);

  // Run live preview -> pins plan_digest and shows partition_status
  await doc.getElementById('act-preview-btn').onclick();
  await flush();
  assert.equal(doc.getElementById('act-preview-badge').hidden, false);
  assert.ok(doc.getElementById('act-part-status').textContent.includes('Unchanged (skipped)'));
  assert.equal(doc.getElementById('act-check').disabled, false);

  // Check ack -> calls /api/confirm with pinned plan_digest and enables Run
  doc.getElementById('act-check').checked = true;
  await doc.getElementById('act-check').onchange();
  await flush();
  assert.equal(doc.getElementById('act-run').disabled, false);

  // Execute -> consumes confirmation once and reaches Done screen with restored/unchanged summary
  await doc.getElementById('act-run').onclick();
  await flush();
  assert.equal(doc.getElementById('step-done').hidden, false);
  assert.ok(doc.getElementById('done-extra').textContent.includes('Restored'));
  assert.ok(doc.getElementById('done-extra').textContent.includes('Unchanged (skipped)'));

  // Check image-write target priority order: openwrt -> slot-b -> p39 -> p38 -> slot-a -> p26 -> p25
  doc.getElementById('btn-done-actions').onclick();
  await flush();
  doc.getElementById('maint-mount').querySelectorAll('.action-btn')[6].onclick(); // image-write
  await flush();
  const iwOpts = doc.getElementById('act-mount').querySelectorAll('select')[0].options.map(o => o.value);
  assert.deepEqual(iwOpts, ['openwrt', 'slot-b', 'p39', 'p38', 'slot-a', 'p26', 'p25']);

  // Switch image-write target to p38 -> verify warning codes & 3-axis verification
  const iwSel = doc.getElementById('act-mount').querySelectorAll('select')[0];
  iwSel.value = 'p38';
  iwSel.onchange({ target: iwSel });
  await flush();
  const iwText = doc.getElementById('act-mount').textContent;
  assert.ok(iwText.includes('Compatibility with this router model'));
  assert.ok(iwText.includes('zero-padded'));
  assert.ok(iwText.includes('Not checked'));

  // Check boot-slot rearm (preferred slot stays A, resets B retry count)
  vm.runInContext("openActionView('boot-slot')", context);
  await flush();
  const slotA = doc.getElementById('act-mount').querySelectorAll('input').find(i => i.name === 'act-boot-slot' && i.value === 'a');
  slotA.checked = true;
  slotA.onchange();
  await flush();
  assert.ok(doc.getElementById('slot-mode-note').textContent.includes('reset to 0'));
  assert.equal(doc.getElementById('act-check').disabled, false, 'Rearm on same preferred slot must remain confirmable');

  // Check input change invalidates live preview and confirmation
  doc.getElementById('btn-done-actions').onclick();
  await flush();
  doc.getElementById('maint-mount').querySelectorAll('.action-btn')[2].onclick(); // selective-restore
  await flush();
  await doc.getElementById('act-preview-btn').onclick();
  await flush();
  assert.equal(doc.getElementById('act-preview-badge').hidden, false);
  const p38Radio = doc.getElementById('act-mount').querySelectorAll('input').find(i => i.name === 'sel-target' && i.value === 'p38');
  p38Radio.checked = true;
  p38Radio.onchange();
  await flush();
  assert.equal(doc.getElementById('act-preview-badge').hidden, true, 'Changing target must invalidate live preview pin');
  assert.equal(doc.getElementById('act-check').disabled, true, 'Confirm checkbox must disable until new live preview');

  // Check fota no-op guard (both slots already disabled)
  vm.runInContext("openActionView('fota')", context);
  await flush();
  const fotaDis = doc.getElementById('act-mount').querySelectorAll('input').find(i => i.name === 'act-fota' && i.value === 'disable');
  fotaDis.checked = true;
  fotaDis.onchange();
  await flush();
  assert.equal(doc.getElementById('act-check').disabled, true, 'FOTA no-op must disable execution');
  assert.ok(doc.getElementById('fota-mode-note').textContent.includes('No write is needed'));

  // Check rollback explicitly mentions p46 erasure on 4-partition layout
  vm.runInContext("openActionView('rollback')", context);
  await flush();
  assert.equal(vm.runInContext('actState.rollbackBackup', context), '', 'Do not select the latest backup for stock rollback');
  assert.equal(doc.getElementById('act-check').disabled, true);
  assert.ok(doc.getElementById('act-impact').textContent.includes('p46'));

  // Check reflash mentions boot slot is not changed and offers Switch Boot Slot link when preferred == a
  vm.runInContext("openActionView('reflash')", context);
  await flush();
  assert.ok(doc.getElementById('act-mount').textContent.includes('Switch Boot Slot'));

  // Check structured write_uncertain error display
  vm.runInContext(`showErr(Object.assign(Error('Device response deadline expired'), {
    failure: { code: 'write_uncertain', category: 'write_or_readback_failed', message: 'Device response deadline expired', recovery_hint: 'Keep power and backup.' }
  }))`, context);
  const alertText = doc.getElementById('alert').textContent;
  assert.ok(alertText.includes('Write state uncertain'));
  assert.ok(alertText.includes('Do not retry, reboot, or run automatic rollback blindly'));

  console.log('PASS Maintenance 8 actions, selective-restore live preview/pin/invalidation, image-write order/warnings, boot-slot rearm, fota no-op, rollback p46, reflash D1, and write_uncertain alert');
}

async function testWizardSixStepsAndLoaderDryRun() {
  const sha = 'd'.repeat(64);
  const shaNew = 'e'.repeat(64);
  const jobs = new Map();
  let seq = 0;
  let confirmCalled = 0;
  let setupPayload = null;
  let backupCalledWithoutConfirm = false;

  const { context, doc, calls } = createHarness(async (url, method, reqBody) => {
    if (url === '/api/config') {
      return {
        body: {
          addresses: [{ address: '192.168.3.250', interface: 'eth0' }],
          roots: [],
          snapshot: {
            inspection: {
              state: 'stock', layout_kind: 'stock_43', slot: 'b', stock: '1.01.46', kernel: '5.4.238',
              partitions: { 43: { start: 1464384, size: 6203264 } },
              p43_usage: { used_bytes: 50 * 1048576, estimated_minimum_bytes: 80 * 1048576 },
              boot_control: {
                booted_slot: 'b', preferred_slot: 'b', supported: true,
                a: { priority: 14, retry: 0, success: 1 }, b: { priority: 15, retry: 0, success: 1 },
                cold: { path: 'openwrt_if_loader_and_payload_valid', preferred_retry: 0, s00_bcab_ok: true },
                warm: { path: 'openwrt_if_loader_and_payload_valid', preferred_retry: 1, s00_bcab_ok: true },
                openwrt_action: 'none',
              },
            },
            fota: { status: 'enabled', slots: { a: { enabled: 1 }, b: { enabled: 1 } } },
          },
          backup_done: null, active_job: null,
        },
      };
    }
    if (url === '/api/serial-ports') return { body: { ports: ['/dev/ttyUSB0'] } };
    if (url === '/api/image') {
      return {
        body: {
          image: reqBody.image, name: 'openwrt-air6-sysupgrade.bin', target: 'openwrt',
          bytes: 16 * 1048576, sha256: sha,
          fit: { fit_bytes: 8 * 1048576, minimum_bytes: 16 * 1048576, recommended_bytes: 64 * 1048576, root_minimum_bytes: 134217728 },
          verification: { sha256: 'computed_only', format: 'verified', signature: 'not_checked' },
        },
      };
    }
    if (url === '/api/plan') {
      return {
        body: {
          action: reqBody.action, enabled: true, live_plan_required: false,
          changes: ['p43', 'GPT', 'p44', 'p45', 'p39 overlay', 'p1 BCAB'],
          warnings: ['KEEP_BACKUP_PRIVATE', 'SIGNATURE_NOT_CHECKED'],
          power_warning: true, verification: { sha256: 'not_applicable', format: 'not_applicable', signature: 'not_checked' },
          plan_digest: '9'.repeat(64),
        },
      };
    }
    if (url === '/api/confirm') {
      confirmCalled++;
      return {
        body: {
          confirmation: 'setup-tok-' + confirmCalled, expires_in: 120,
          plan: { action: reqBody.action, changes: ['p43', 'p44', 'p45'], warnings: ['KEEP_BACKUP_PRIVATE', 'SIGNATURE_NOT_CHECKED'], power_warning: true, plan_digest: '9'.repeat(64) },
        },
      };
    }
    if (url === '/api/jobs' && method === 'POST') {
      const id = String(++seq).padStart(16, '0');
      if (reqBody.action === 'setup') {
        setupPayload = reqBody;
        jobs.set(id, { status: 'complete', phase: 'complete', steps: { backup: true, fota: true, install: true, slot: true }, events: [{ sequence: 1, kind: 'complete' }], bootstrap: '', result: { slot: 'b' } });
      } else if (reqBody.action === 'backup') {
        backupCalledWithoutConfirm = !reqBody.confirmation;
        jobs.set(id, { status: 'complete', phase: 'complete', events: [{ sequence: 1, kind: 'complete' }], bootstrap: '', result: { files: 46, kind: 'pre-install-stock' } });
      } else if (reqBody.action === 'loader-update' && reqBody.params.dry_run) {
        jobs.set(id, { status: 'complete', phase: 'complete', events: [{ sequence: 1, kind: 'complete' }], bootstrap: '', result: { current_sha256: sha, target_sha256: sha, add: [], remove: [], replace: [], status: 'preview' } });
      } else {
        jobs.set(id, { status: 'complete', phase: 'complete', events: [{ sequence: 1, kind: 'complete' }], bootstrap: '', result: {} });
      }
      return { status: 202, body: { id } };
    }
    if (url.startsWith('/api/jobs/')) {
      const id = url.slice('/api/jobs/'.length).split('?')[0];
      return { body: jobs.get(id) };
    }
    return { body: {} };
  }, { autoTick: true });

  await flush();
  // Step 1 -> Step 2 -> Step 3 (simulate inspect complete)
  doc.getElementById('go-install').onclick();
  assert.equal(doc.getElementById('step-prepare').hidden, false);
  doc.getElementById('btn-prep-next').onclick();
  await flush();
  assert.equal(doc.getElementById('step-connect').hidden, false);
  vm.runInContext('step=3;renderView()', context);
  assert.equal(doc.getElementById('step-install-image').hidden, false);

  // Check local image -> Step 4 Storage -> Step 5 Backup -> Step 6 Review -> Modal Confirm -> Done
  doc.getElementById('image-local-path').value = '/tmp/openwrt-air6.bin';
  await doc.getElementById('btn-check-local-image').onclick();
  await flush();
  assert.equal(doc.getElementById('btn-img-next').disabled, false);
  doc.getElementById('btn-img-next').onclick();
  assert.equal(doc.getElementById('step-install-layout').hidden, false);
  assert.equal(doc.getElementById('kernel-size').value, 64);

  doc.getElementById('btn-layout-next').onclick();
  assert.equal(doc.getElementById('step-install-backup').hidden, false);
  doc.getElementById('backup').value = '/tmp/air6-pre-install';
  doc.getElementById('backup').oninput();
  assert.equal(doc.getElementById('btn-backup-next').disabled, false);

  doc.getElementById('btn-backup-next').onclick();
  await flush();
  assert.equal(doc.getElementById('step-install-review').hidden, false);
  assert.ok(doc.getElementById('wiz-review-summary').textContent.includes('/tmp/air6-pre-install'));

  // Click Install -> opens modal -> check ack -> confirm -> runs setup -> reaches Step 7 Done
  const runPromise = doc.getElementById('btn-start-install').onclick();
  await flush();
  assert.equal(doc.getElementById('confirm').open, true);
  assert.equal(doc.getElementById('confirm-run').disabled, true);
  doc.getElementById('confirm-check').checked = true;
  doc.getElementById('confirm-check').onchange();
  assert.equal(doc.getElementById('confirm-run').disabled, false);
  doc.getElementById('confirm-run').onclick();
  await runPromise;
  await flush();

  assert.ok(setupPayload && setupPayload.confirmation === 'setup-tok-1');
  assert.equal(setupPayload.params.prevent_updates, true);
  assert.equal(doc.getElementById('step-done').hidden, false);
  assert.ok(doc.getElementById('done-extra').textContent.includes('Recovery & Maintenance'));

  // Test read-only backup action (runs without /api/confirm)
  doc.getElementById('btn-done-home').onclick();
  doc.getElementById('go-recovery').onclick();
  vm.runInContext("openActionView('backup')", context);
  await flush();
  const destIn = doc.getElementById('act-mount').querySelectorAll('input').find(i => i.type === 'text');
  destIn.value = '/tmp/air6-bk-new';
  destIn.oninput({ target: destIn });
  await flush();
  doc.getElementById('act-check').checked = true;
  await doc.getElementById('act-check').onchange();
  assert.equal(doc.getElementById('act-run').disabled, false);
  await doc.getElementById('act-run').onclick();
  await flush();
  assert.equal(backupCalledWithoutConfirm, true, 'Read-only backup must run without /api/confirm');
  assert.ok(doc.getElementById('done-extra').textContent.includes('46'));

  // Test loader-update dry_run same-version no-op
  doc.getElementById('btn-done-actions').onclick();
  vm.runInContext("openActionView('loader-update')", context);
  await flush();
  const checkLoaderBtn = doc.getElementById('act-mount').querySelectorAll('button').find(b => b.textContent.includes('Check installed boot loader'));
  await checkLoaderBtn.onclick();
  await flush();
  assert.ok(doc.getElementById('act-mount').textContent.includes('already matches the bundled version'));
  assert.equal(doc.getElementById('act-check').disabled, true, 'Same loader version must skip write');

  console.log('PASS Wizard 6-step setup flow, read-only backup, and loader-update dry_run no-op');
}

async function testBrowserReconnectActiveJob() {
  let polled = 0;
  const { doc, calls } = createHarness(async (url, method) => {
    if (url === '/api/config') {
      return {
        body: {
          addresses: [{ address: '192.168.3.250', interface: 'eth0' }],
          roots: [], snapshot: null, backup_done: null,
          active_job: polled ? null : '0123456789abcdef',
        },
      };
    }
    if (url === '/api/serial-ports') return { body: { ports: [] } };
    if (url.startsWith('/api/jobs/0123456789abcdef')) {
      polled++;
      return { body: { action: 'setup', status: 'complete', phase: 'complete', steps: { backup: true, install: true, slot: true }, events: [{ sequence: 1, kind: 'complete' }], bootstrap: '' } };
    }
    return { body: {} };
  }, { autoTick: true });

  await flush();
  await flush();
  assert.ok(polled >= 1, 'Must poll active_job on page reload');
  assert.ok(!calls.some(c => c.url === '/api/jobs' && c.method === 'POST'), 'Must never resubmit POST /api/jobs on reconnect');
  assert.equal(doc.getElementById('step-done').hidden, false);
  console.log('PASS Browser reconnect restores active_job without resubmission');
}

async function testCodexReviewHardening() {
  const jobs = new Map();
  let seq = 0;
  let inspectFail = false;
  let snapshotMode = 'b-retry-2';

  const { context, doc } = createHarness(async (url, method, reqBody) => {
    if (url === '/api/config') {
      const snap = snapshotMode === 'b-retry-2'
        ? {
            inspection: {
              state: 'stock', layout_kind: 'stock_43', slot: 'b', stock: '1.01.46', kernel: '5.4.238',
              partitions: { 43: { start: 1464384, size: 6203264 } },
              boot_control: {
                booted_slot: 'b', preferred_slot: 'b', supported: true,
                a: { priority: 14, retry: 0, success: 1 }, b: { priority: 15, retry: 2, success: 1 },
                cold: { path: 'openwrt_if_loader_and_payload_valid', preferred_retry: 2, s00_bcab_ok: true },
                warm: { path: 'stock_b', preferred_retry: 3, s00_bcab_ok: false },
                openwrt_action: 'rearm_b',
              },
            },
            fota: { status: 'enabled', slots: { a: { enabled: 1 }, b: { enabled: 1 } } },
          }
        : {
            inspection: {
              state: 'stock', layout_kind: 'custom', slot: 'b', stock: '1.01.46', kernel: '5.4.238',
              partitions: { 43: { start: 1464384, size: 1048576 }, 44: { size: 131072 }, 45: { size: 1048576 } },
              boot_control: {
                booted_slot: 'b', preferred_slot: 'b', supported: true,
                a: { priority: 14, retry: 0, success: 1 }, b: { priority: 15, retry: 0, success: 1 },
                cold: { path: 'openwrt_if_loader_and_payload_valid', preferred_retry: 0, s00_bcab_ok: true },
                warm: { path: 'openwrt_if_loader_and_payload_valid', preferred_retry: 1, s00_bcab_ok: true },
                openwrt_action: 'none',
              },
            },
            fota: { status: 'enabled', slots: { a: { enabled: 1 }, b: { enabled: 1 } } },
          };
      return {
        body: {
          addresses: [{ address: '192.168.3.250', interface: 'eth0' }],
          roots: [], snapshot: snap, backup_done: '/tmp/original-pre-install', active_job: null,
        },
      };
    }
    if (url === '/api/serial-ports') return { body: { ports: ['/dev/ttyUSB0'] } };
    if (url === '/api/plan') {
      return {
        body: {
          action: reqBody.action, enabled: true, live_plan_required: reqBody.action === 'selective-restore',
          changes: reqBody.action === 'selective-restore' ? ['p39'] : [],
          warnings: reqBody.action === 'selective-restore' ? ['REPLACES_B_OVERLAY_AND_LOADER', 'SIGNATURE_NOT_CHECKED'] : [],
          power_warning: true, plan_digest: '5'.repeat(64),
        },
      };
    }
    if (url === '/api/jobs' && method === 'POST') {
      const id = String(++seq).padStart(16, '0');
      if (reqBody.action === 'inspect' && inspectFail) {
        jobs.set(id, {
          status: 'failed', phase: 'failed', events: [], bootstrap: '', error: 'Device timeout',
          failure: { code: 'timeout', category: 'device_error', message: 'Device timeout', recovery_hint: 'Check UART/LAN.' },
        });
      } else if (reqBody.action === 'selective-restore' && reqBody.params.preview) {
        jobs.set(id, {
          status: 'complete', phase: 'complete', events: [{ sequence: 1, kind: 'complete' }], bootstrap: '',
          result: {
            device_checked: true,
            plan: {
              action: 'selective-restore', enabled: true, live_plan_required: true,
              changes: [], partition_status: { p39: 'unchanged' },
              warnings: ['REPLACES_B_OVERLAY_AND_LOADER', 'SIGNATURE_NOT_CHECKED'],
              verification: { sha256: 'verified', format: 'verified', signature: 'not_checked' },
              power_warning: false, plan_digest: '6'.repeat(64),
            },
          },
        });
      } else if (reqBody.action === 'setup') {
        jobs.set(id, {
          status: 'failed', phase: 'failed',
          steps: { backup: true, install: false, slot: false },
          progress: { stage: 'write', target: 'p45' },
          events: [{ sequence: 1, kind: 'progress', stage: 'write', target: 'p45' }],
          bootstrap: '', error: 'Device response deadline expired',
          failure: { code: 'write_uncertain', category: 'write_or_readback_failed', message: 'Device response deadline expired',
            last_write: { operation: 'write', target: 'p45', offset: 512, length: 1024 },
            recovery_hint: 'Check the previous extent.' },
        });
      }
      return { status: 202, body: { id } };
    }
    if (url.startsWith('/api/jobs/')) {
      const id = url.slice('/api/jobs/'.length).split('?')[0];
      return { body: jobs.get(id) };
    }
    return { body: {} };
  }, { autoTick: true });

  await flush();

  // 1. Stock B with retry 2 blocks first-time install and directs user to Switch Boot Slot (never auto-runs)
  doc.getElementById('go-install').onclick();
  vm.runInContext('step=3;renderView()', context);
  assert.equal(doc.getElementById('already-installed-box').hidden, false);
  assert.ok(doc.getElementById('already-installed-msg').textContent.includes('Switch Boot Slot'));
  assert.equal(doc.getElementById('switch-to-rec').dataset.openBootSlot, 'true');
  doc.getElementById('switch-to-rec').onclick();
  await flush();
  assert.equal(vm.runInContext('activeAction', context), 'boot-slot');

  // 2. Custom layout (>43 partitions with stock state) shows Custom layout and blocks setup
  snapshotMode = 'custom';
  await vm.runInContext('loadConfig()', context);
  vm.runInContext('activeAction=null;renderView()', context);
  assert.ok(doc.getElementById('status-mount').textContent.includes('Custom layout'));
  doc.getElementById('go-install').onclick();
  vm.runInContext('step=3;renderView()', context);
  assert.equal(doc.getElementById('already-installed-box').hidden, false);
  assert.equal(doc.getElementById('switch-to-rec').dataset.openBootSlot, 'false');

  // 3. All-unchanged live preview suppresses stale p39 loader warning and blocks Run (no 403)
  doc.getElementById('go-recovery').onclick();
  vm.runInContext("openActionView('selective-restore')", context);
  await flush();
  await doc.getElementById('act-preview-btn').onclick();
  await flush();
  assert.ok(doc.getElementById('act-noop').textContent.includes('No write is needed'));
  assert.equal(doc.getElementById('act-check').disabled, true);
  assert.equal(doc.getElementById('act-run').disabled, true);
  assert.ok(!doc.getElementById('act-warnings').textContent.includes('replaces the entire Slot B overlay'), 'p39 unchanged must suppress stale loader replacement warning');

  // 4. Failed second inspect invalidates stale snapshot
  inspectFail = true;
  await vm.runInContext('runInspect()', context);
  await flush();
  assert.equal(vm.runInContext('inspection()', context), null, 'Failed inspect must not reuse previous snapshot');

  // 5. Setup with prevent_updates=false shows 4 steps with FOTA skipped + write_uncertain preserves target & backup path
  await vm.runInContext("startJobUI('setup',{listen:'127.0.0.1',backup:'/tmp/my-stock-bk',prevent_updates:false},'tok')", context);
  await flush();
  const checklistText = doc.getElementById('setup-checklist').textContent;
  assert.ok(checklistText.includes('skipped'), '3-step setup must display FOTA as skipped in 4-step checklist');
  const alertText = doc.getElementById('alert').textContent;
  assert.ok(alertText.includes('/tmp/my-stock-bk'), 'Failed write must preserve backup folder path in alert');
  assert.ok(alertText.includes('write (p45)'), 'Failed write must preserve last stage and target in alert');
  assert.ok(alertText.includes('Check the previous extent.') && alertText.includes('p45 +512 (1024 B)'));
  assert.ok(alertText.includes('GPT mismatch'), 'write_uncertain must mention GPT mismatch refusal possibility');

  console.log('PASS Codex review hardening: stale inspect invalidation, B retry 2 gate, custom layout, all-unchanged p39 handling, 4-step skipped FOTA, and write_uncertain context');
}

function deferred() {
  let resolve, reject;
  const promise = new Promise((ok, fail) => { resolve = ok; reject = fail; });
  return { promise, resolve, reject };
}

async function testImageReplacement() {
  for (const target of ['setup', 'reflash', 'openwrt', 'p25', 'p26', 'p38', 'p39']) {
    const wizard = target === 'setup';
    const action = target === 'reflash' ? target : 'image-write';
    const { context, doc } = createHarness(async () => ({ body: {} }));
    await flush();
    const run = s => vm.runInContext(s, context);
    const state = run('actState');
    const info = name => ({ image: name, name, bytes: 4096, sha256: 'a'.repeat(64) });
    const slow = deferred(), upload = deferred(), confirm = deferred(), plan = deferred();
    const submissions = [];
    context.api = async (kind, params) => {
      if (kind === 'plan') return params.params.image === 'A.bin' ? plan.promise : {};
      if (kind === 'confirm') {
        submissions.push(params.params);
        return submissions.length === 1 ? confirm.promise : { confirmation: 'new', plan: {} };
      }
      assert.equal(kind, 'image');
      if (params.image === 'B.bin') throw Error('Invalid B');
      if (params.image === 'slow.bin') return slow.promise;
      return info(params.image);
    };
    context.uploadBinary = async file => {
      if (file.name === 'B.bin') throw Error('Invalid upload');
      return file.name === 'slow.bin' ? upload.promise : info(file.name);
    };
    run("$('address').value='127.0.0.1'; document.querySelectorAll('[name=layout]')[0].checked=true");
    state.iwTarget = target;
    state.iwBackup = 'saved';
    state.iwOpenwrtAck = true;
    if (wizard) run("mode='install';step=6");
    else run("activeAction='" + action + "'; renderActionView()");
    const mount = doc.getElementById(wizard ? 'image-widget' : 'act-mount');
    const drop = mount.querySelector('.drop');
    const file = drop.querySelector('input');
    const fields = mount.querySelectorAll('input');
    const path = wizard ? doc.getElementById('image-local-path') : fields[fields.indexOf(file) + 1];
    const check = wizard ? doc.getElementById('btn-check-local-image') : drop.parentNode.querySelector('button');
    const edit = value => { path.value = value; path.oninput({ target: path }); };
    const selected = params => params.image || params.images?.[target]?.image;
    const current = () => {
      if (wizard) return run('verified() ? buildSetupParams().image : undefined');
      return selected(context.buildActionParams(action, false));
    };
    const blocked = () => {
      assert.equal(current(), undefined, target);
      if (wizard) {
        assert.throws(() => context.buildSetupParams());
        assert.ok(doc.getElementById('btn-img-next').disabled);
      } else {
        assert.ok(!context.checkActionReadyForPlan(action).ok);
        assert.ok(doc.getElementById('act-run').disabled && doc.getElementById('act-preview-btn').disabled);
        assert.ok(!state.pendingConfirm && !state.livePlan && !state.staticPlan);
      }
    };
    const acknowledge = () => {
      if (wizard) return context.runWizardSetup();
      state.livePlan = { changes: ['test'], plan_digest: 'current' };
      state.livePlanKey = context.paramsKeyFor(action, context.buildActionParams(action, false));
      context.updateActionDynamic(action);
      const chk = doc.getElementById('act-check');
      assert.equal(chk.disabled, false);
      chk.checked = true;
      return context.handleActionAckToggle(action);
    };
    edit('A.bin'); await check.onclick();
    assert.equal(current(), 'A.bin');
    const oldConfirm = acknowledge();
    edit('B.bin'); blocked();
    const failed = check.onclick(); blocked(); await failed; blocked();
    confirm.resolve({ confirmation: 'old', plan: {} });
    plan.resolve({ changes: ['old'] });
    await oldConfirm; await flush(); blocked();
    assert.equal(doc.getElementById('confirm').open, false);
    edit('slow.bin'); const oldPath = check.onclick();
    edit('C.bin'); await check.onclick();
    slow.resolve(info('slow.bin')); await oldPath;
    assert.equal(current(), 'C.bin');
    file.files = [{ name: 'B.bin' }];
    await file.onchange({ target: file }); blocked();
    edit('C.bin'); await check.onclick();
    file.files = [{ name: 'slow.bin' }];
    const oldUpload = file.onchange({ target: file }); blocked();
    assert.equal(path.value, '');
    const dropped = drop.ondrop({ preventDefault() {}, dataTransfer: { files: [{ name: 'D.bin' }] } });
    blocked(); await dropped;
    upload.reject(Error('obsolete upload')); await oldUpload;
    assert.ok(doc.getElementById('alert').hidden);
    assert.equal(current(), 'D.bin');
    const fresh = acknowledge(); await flush();
    assert.deepEqual(submissions.map(selected), ['A.bin', 'D.bin']);
    if (wizard) assert.ok(doc.getElementById('confirm').open);
    else assert.equal(state.pendingConfirm.token, 'new');
    edit(''); await fresh; blocked();
    assert.equal(doc.getElementById('confirm').open, false);
  }
  console.log('PASS Image edits, failures, late responses, uploads, drops and fresh confirmation across all seven pickers');
}

async function testExpectedHashes() {
  const { context, doc } = createHarness(async () => ({ body: {} }));
  await flush();
  const run = s => vm.runInContext(s, context);
  const state = run('actState');
  run("$('address').value='127.0.0.1'");
  state.iwBackup = 'saved';
  state.iwOpenwrtAck = true;
  const live = { verification: { sha256: 'verified', format: 'verified', signature: 'not_checked' } };
  const box = doc.createElement('div');
  const hash = 'a'.repeat(64), other = 'b'.repeat(64);
  for (const target of ['slot-a', 'slot-b', 'p25', 'p26', 'p38', 'p39', 'openwrt', 'reflash']) {
    state.iwTarget = target;
    const action = target === 'reflash' ? 'reflash' : 'image-write';
    const entries = context.activeImageWriteTarget().parts.map(p => state.iwParts[p]);
    const cases = [
      ['', '', 'computed_only'],
      [hash, '', entries.length === 2 ? 'partially_matched' : 'matched_local'],
      [other, '', 'mismatch'],
    ];
    if (entries.length === 2) {
      cases.push(['', other, 'partially_matched'], [hash, other, 'matched_local'],
                 [other, other, 'mismatch'], [hash, hash, 'mismatch']);
    }
    for (const [first, second, status] of cases) {
      state.reflashImage = state.iwOpenwrtImage = { sha256: hash };
      state.reflashTrusted = state.iwOpenwrtTrusted = first;
      entries.forEach((entry, i) => {
        entry.info = { sha256: i ? other : hash };
        entry.trusted = i ? second : first;
      });
      assert.equal(context.checkActionReadyForPlan(action).ok, status !== 'mismatch');
      for (const plan of [null, live]) {
        const result = context.computeActionVerification(action, plan);
        assert.equal(result.sha256, status, target);
        assert.equal(result.signature, 'not_checked');
        for (const language of ['ja', 'en']) {
          run("lang='" + language + "'");
          context.renderVerifyBox(box, result);
          const labels = text[language];
          assert.ok(box.textContent.includes(labels['verify_' + status]));
          assert.equal(box.textContent.includes(labels.verify_matched_local), status === 'matched_local');
          assert.equal(box.textContent.includes(labels.verify_rechecked), !!plan);
          assert.ok(box.textContent.includes(labels.verify_sig_not_checked));
        }
      }
    }
  }
  console.log('PASS JA/EN expected hashes before and after live checks for both slots, both partial cases, single images and mismatches');
}

async function testLoaderVersions() {
  const { context, doc } = createHarness(async () => ({ body: {} }));
  await flush();
  const run = s => vm.runInContext(s, context);
  const state = run('actState');
  run("config={bundled_loader_version:'4.5.6',snapshot:{inspection:{overlay:{installed:true}}}}");
  const overlay = run('config.snapshot.inspection.overlay');
  const render = () => context.buildActionSetupControls('loader-update');
  for (const language of ['en', 'ja']) {
    run("lang='" + language + "'");
    const labels = text[language];
    state.loaderDryRun = null;
    for (const status of ['not_installed', 'unversioned', 'invalid', 'unreadable']) {
      overlay.installed = status !== 'not_installed';
      overlay.loader_version_status = status;
      assert.ok(render().textContent.includes(labels['loader_' + status]));
      assert.ok(!render().textContent.includes(labels.loader_same_note));
    }
    overlay.loader_version_status = 'available';
    for (const value of ['4.5.5', '4.5.6', '4.5.7']) {
      overlay.loader_version = value;
      const page = render().textContent;
      assert.ok(page.includes(value) && page.includes('4.5.6') && page.includes(labels.loader_unchecked));
      assert.ok(!page.includes(labels.loader_same_note));
    }
    const dr = state.loaderDryRun = { current_version: '4.5.6', target_version: '4.5.6' };
    assert.ok(!render().textContent.includes(labels.loader_same_note));
    dr.current_sha256 = 'a'.repeat(64);
    dr.target_sha256 = 'b'.repeat(64);
    const mismatch = render();
    assert.ok(mismatch.textContent.includes(labels.loader_number_match));
    assert.ok(!mismatch.textContent.includes(labels.loader_same_note));
    assert.ok(mismatch.querySelector('details').textContent.includes(dr.current_sha256));
    dr.current_version = null;
    doc.getElementById('address').value = '127.0.0.1';
    assert.ok(!render().querySelector('input[type=text]'));
    assert.ok(context.checkActionReadyForPlan('loader-update').ok);
    assert.ok(!('backup' in context.buildActionParams('loader-update', false)));
    assert.ok(render().textContent.includes(labels.loader_unversioned));
    dr.current_version = dr.target_version;
    dr.current_sha256 = dr.target_sha256;
    assert.ok(render().textContent.includes(labels.loader_same_note));
    context.syncActionDefaults('loader-update');
    assert.equal(state.loaderDryRun, null);
  }
  console.log('PASS JA/EN loader inspection, missing and malformed metadata, comparison and stale preview reset');
}

async function main() {
  await testLoaderVersions();
  await testExpectedHashes();
  await testImageReplacement();
  await testHomeAndBilingualAndWarnings();
  await testBcabSevenStatesAndZeroBasedRetry();
  await testMaintenanceEightActionsAndLivePreviewFlow();
  await testWizardSixStepsAndLoaderDryRun();
  await testBrowserReconnectActiveJob();
  await testCodexReviewHardening();
}
main().catch(err => { console.error(err); process.exitCode = 1; });
