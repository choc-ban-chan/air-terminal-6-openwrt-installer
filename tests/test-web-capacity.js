// SPDX-License-Identifier: GPL-2.0-only
// Exercise image changes with the actual storage renderer and a small DOM fixture.
const assert = require('node:assert/strict');
const vm = require('node:vm');
let input = '';
process.stdin.on('data', chunk => input += chunk);
process.stdin.on('end', () => {
  const script = JSON.parse(input);
  const start = script.indexOf('function exactCapacity(');
  const end = script.indexOf('\nfunction renderRecoveryState()', start);
  assert(start >= 0 && end > start);
  const nodes = new Map();
  const element = id => {
    if (!nodes.has(id)) nodes.set(id, {value: '', dataset: {}, hidden: false});
    return nodes.get(id);
  };
  element('stock-size').value = '512';
  const context = vm.createContext({
    $: element,
    document: {querySelector: () => ({value: 'four'})},
    inspection: () => ({partitions: {43: {start: 1464384, size: 6203264}},
      p43_usage: {used_bytes: 104857600, estimated_minimum_bytes: 134217728}}),
    image: null, renderBar: () => {}, syncButtons: () => {},
    t: value => value, size: bytes => String(bytes),
  });
  vm.runInContext(script.slice(start, end), context);
  const image = (digest, size, recommendation) => ({sha256: digest, fit: {
    fit_bytes: size * 1048576, minimum_bytes: size * 1048576,
    recommended_bytes: recommendation * 1048576,
  }});
  context.image = image('first', 20, 64);
  context.renderStorage();
  assert.equal(element('kernel-size').value, 64);
  element('kernel-size').value = '32';
  context.renderStorage();
  assert.equal(element('kernel-size').value, '32', 'rerender must preserve a manual choice');
  context.image = image('second', 50, 76);
  context.renderStorage();
  assert.equal(element('kernel-size').value, 76, 'a new image must reset to its recommendation');
  assert.equal(element('kernel-size').min, 50);
  assert.equal(element('btn-start-install').dataset.bad, 'false');
  element('kernel-size').value = '32';
  context.renderStorage();
  assert.equal(element('btn-start-install').dataset.bad, 'true', 'old capacity must be rejected for a larger image');
  console.log('PASS image change recalculates capacity, preserves manual edits and rejects insufficient choices');
});
