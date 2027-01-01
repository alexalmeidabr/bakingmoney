const assert = require('node:assert/strict');
const fs = require('node:fs');
const test = require('node:test');
const vm = require('node:vm');
const { ReadableStream, WritableStream } = require('node:stream/web');

const source = fs.readFileSync('static/app.js', 'utf8');
const start = source.indexOf('async function exportBackupFile()');
const end = source.indexOf('\nconst simulationEl', start);
const zipHeaders = new Map([['Content-Type', 'application/zip']]);

function harness({ native = false } = {}) {
  const status = { textContent: '', className: '' };
  const button = { disabled: false };
  const frames = [];
  const calls = [];
  const file = { createWritable: async () => { throw Error('Configure test destination'); } };
  const context = {
    backupStatusEl: status, backupExportBtn: button, backupIncludeEnvEl: { checked: true },
    window: native ? {} : { showSaveFilePicker: async options => { calls.push(options); return file; } },
    document: {
      createElement: tag => {
        assert.equal(tag, 'iframe');
        return { remove() { this.removed = true; } };
      },
      body: { appendChild(frame) { frames.push(frame); } },
    },
    fetch: async url => { calls.push(url); throw Error('Configure test response'); },
    extractErrorMessage: (payload, fallback) => payload?.error || fallback,
  };
  vm.createContext(context);
  vm.runInContext(source.slice(start, end), context);
  return { context, status, button, frames, calls, file, run: () => context.exportBackupFile() };
}

test('streams directly to a chosen file and reports success only after close', async () => {
  const h = harness();
  const writes = [];
  let closed = false;
  h.file.createWritable = async () => new WritableStream({
    write(chunk) { writes.push(chunk.length); }, close() { closed = true; },
  });
  h.context.fetch = async url => {
    assert.equal(h.calls.length, 1, 'picker precedes fetch');
    assert.equal(url, '/api/backup/export?include_env=1');
    assert.equal(h.button.disabled, true);
    return { ok: true, headers: zipHeaders, body: new ReadableStream({
      start(controller) {
        for (let i = 0; i < 64; i++) controller.enqueue(new Uint8Array(32768));
        controller.close();
      },
    }), blob() { throw Error('Whole-file Blob is forbidden'); } };
  };
  await h.run();
  assert.equal(writes.length, 64);
  assert.equal(closed, true);
  assert.equal(h.status.textContent, 'Backup saved successfully.');
  assert.equal(h.button.disabled, false);
});

test('HTTP errors never open the output file for writing', async () => {
  const h = harness();
  h.context.fetch = async () => ({ ok: false, json: async () => ({ error: 'Backup size limit' }) });
  await h.run();
  assert.equal(h.status.textContent, 'Error: Backup size limit');
  assert.equal(h.button.disabled, false);
});

test('interrupted response aborts the destination and never reports success', async () => {
  const h = harness();
  let aborted = false;
  h.file.createWritable = async () => new WritableStream({ abort() { aborted = true; } });
  h.context.fetch = async () => ({ ok: true, headers: zipHeaders, body: new ReadableStream({
    start(controller) { controller.enqueue(new Uint8Array(7)); controller.error(Error('Connection lost')); },
  }) });
  await h.run();
  assert.equal(aborted, true);
  assert.equal(h.status.textContent, 'Error: Connection lost');
  assert.equal(h.button.disabled, false);
});

test('picker cancellation makes no request', async () => {
  const h = harness();
  h.context.window.showSaveFilePicker = async () => { throw Object.assign(Error('cancel'), { name: 'AbortError' }); };
  await h.run();
  assert.equal(h.calls.length, 0);
  assert.equal(h.status.textContent, 'Backup download cancelled.');
  assert.equal(h.button.disabled, false);
});

test('failure to open the chosen destination cancels the HTTP response', async () => {
  const h = harness();
  let cancelled = false;
  h.file.createWritable = async () => { throw Error('Destination unavailable'); };
  h.context.fetch = async () => ({ ok: true, headers: zipHeaders, body: new ReadableStream({
    cancel() { cancelled = true; },
  }) });
  await h.run();
  assert.equal(cancelled, true);
  assert.equal(h.status.textContent, 'Error: Destination unavailable');
  assert.equal(h.button.disabled, false);
});

test('a successful HTTP response without ZIP data never opens the destination', async () => {
  const h = harness();
  let opened = false;
  h.file.createWritable = async () => { opened = true; return new WritableStream(); };
  h.context.fetch = async () => ({ ok: true, body: null,
    headers: new Map([['Content-Type', 'application/zip']]),
  });
  await h.run();
  assert.equal(opened, false);
  assert.match(h.status.textContent, /Error:/);
});

test('a non-ZIP success response is cancelled before opening the destination', async () => {
  const h = harness();
  let cancelled = false;
  let opened = false;
  h.file.createWritable = async () => { opened = true; return new WritableStream(); };
  h.context.fetch = async () => ({ ok: true,
    headers: new Map([['Content-Type', 'application/json']]),
    body: new ReadableStream({ cancel() { cancelled = true; } }),
  });
  await h.run();
  assert.equal(opened, false);
  assert.equal(cancelled, true);
  assert.match(h.status.textContent, /did not return a ZIP/);
});

test('a pipe that cannot start still aborts the destination', async () => {
  const h = harness();
  let aborted = false;
  const body = new ReadableStream();
  const reader = body.getReader();
  h.file.createWritable = async () => new WritableStream({ abort() { aborted = true; } });
  h.context.fetch = async () => ({ ok: true, headers: zipHeaders, body });
  try {
    await h.run();
    assert.equal(aborted, true);
    assert.match(h.status.textContent, /Error:/);
  } finally { reader.releaseLock(); }
});

test('native fallback delegates to browser and surfaces JSON errors without replacing the app', async () => {
  const h = harness({ native: true });
  h.context.backupIncludeEnvEl.checked = false;
  await h.run();
  assert.equal(h.calls.length, 0, 'no fetch/Blob buffering');
  assert.equal(h.frames.length, 1);
  const frame = h.frames[0];
  assert.equal(frame.src, '/api/backup/export?include_env=0');
  assert.equal(frame.hidden, true);
  assert.match(h.status.textContent, /requested.*browser downloads/);
  frame.contentDocument = { body: { textContent: '' } };
  frame.onload();
  assert.equal(frame.removed, undefined, 'initial blank load is not completion');
  frame.contentDocument.body.textContent = JSON.stringify({ error: 'Archive validation failed' });
  frame.onload();
  assert.equal(h.status.textContent, 'Error: Archive validation failed');
  assert.equal(frame.removed, true);
  assert.equal(h.button.disabled, false);
});
