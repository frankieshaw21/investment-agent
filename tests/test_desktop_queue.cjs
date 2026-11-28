const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
let active = 0, peak = 0, calls = [];
const releases = [];
global.window = {pywebview: {api: {request: (path) => {
    calls.push(path); active++; peak = Math.max(peak, active);
    return new Promise(resolve => releases.push(() => { active--; resolve({status: 200, body: '{}'}); }));
}}}};
global.document = {addEventListener() {}};
vm.runInThisContext(fs.readFileSync('web/static/desktop.js', 'utf8'));
const tick = () => new Promise(resolve => setImmediate(resolve));
(async () => {
    const requests = Array.from({length: 12}, (_, i) => window.fetch('/api/' + i));
    const controller = new AbortController();
    const aborted = window.fetch('/api/aborted', {signal: controller.signal});
    const rejection = assert.rejects(aborted, {name: 'AbortError'});
    controller.abort();
    await tick();
    assert.equal(active, 6);
    while (releases.length) { releases.shift()(); await tick(); }
    await Promise.all(requests);
    await rejection;
    assert.equal(peak, 6);
    assert.equal(calls.length, 12);
    assert(!calls.includes('/api/aborted'));
    const next = window.fetch('/api/after');
    await tick(); releases.shift()();
    assert.equal((await next).status, 200);
    console.log('PASS: bounded concurrency, queue cancellation, response delivery, queue recovery');
})().catch(error => { console.error(error); process.exitCode = 1; });
