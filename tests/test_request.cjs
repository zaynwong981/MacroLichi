const test = require('node:test'), assert = require('node:assert/strict');
const Net = require('../web/request.js');
test('structured server errors reach the user; writes are never replayed', async () => {
  const original = global.fetch; let calls = 0;
  global.fetch = async () => { calls++; return {ok:false, json:async()=>({error:'页面已过期，请刷新'})}; };
  try {
    await assert.rejects(Net.json('/api/profile', {method:'POST'}), /页面已过期/);
    assert.equal(calls,1);
  } finally { global.fetch = original; }
});
test('lost write response warns that the result is unknown, without duplicate submission', async () => {
  const original = global.fetch; let calls = 0;
  global.fetch = async () => { calls++; throw new TypeError('network'); };
  try {
    await assert.rejects(Net.json('/api/profile', {method:'POST'}), /可能仍在执行/);
    assert.equal(calls,1);
    await assert.rejects(Net.json('/api/state'), /确认服务已启动/);
  } finally { global.fetch = original; }
});
test('non-JSON failure is readable instead of leaking parser errors', async () => {
  const original = global.fetch;
  global.fetch = async () => ({ok:false, json:async()=>{throw new SyntaxError('html')}});
  try { await assert.rejects(Net.json('/api/state'), /服务返回异常/); }
  finally { global.fetch = original; }
});
