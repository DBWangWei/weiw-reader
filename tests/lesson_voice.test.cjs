'use strict';

const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const vm = require('node:vm');

const source = readFileSync(join(__dirname, '../frontend/lesson_voice.js'), 'utf8');
function fixture({available, webkit, noMic, noSpeaker, secure = true, draft = '', language = 'zh-CN'} = {}) {
  const context = {key:'document/lesson', active:true, mode:'natural', busy:false, language};
  const document = new EventTarget(), window = new EventTarget(), input = new EventTarget();
  Object.assign(input, {value:draft, selectionStart:draft.length, selectionEnd:draft.length,
    setSelectionRange(start, end) { this.selectionStart = start; this.selectionEnd = end; }});
  const mics = [], spoken = [], errors = [], submitted = [], events = [], states = [];
  class Recognition {
    constructor() { this.processLocally = false; mics.push(this); }
    start() { this.started = true; }
    abort() { this.aborted = true; this.onerror?.({error:'aborted'}); this.onend?.(); }
    // Pass all final results, then any interim hypotheses as [string].
    result(...parts) {
      this.onresult({results:parts.map(part => Object.assign([{transcript:String(part)}],
        {isFinal:typeof part === 'string'}))});
    }
  }
  Recognition.available = available;
  window.isSecureContext = secure;
  if (!noMic) window[webkit ? 'webkitSpeechRecognition' : 'SpeechRecognition'] = Recognition;
  if (!noSpeaker) {
    window.SpeechSynthesisUtterance = class { constructor(text) { this.text = text; } };
    window.speechSynthesis = {
      speak(u) { spoken.push(u); },
      cancel() { const u = spoken.at(-1); u.cancelled = true; u.onerror({error:'canceled'}); },
      getVoices() { return [{lang:'zh-CN'}, {lang:'zh_CN', localService:true}]; },
    };
  }
  let time = 0, sequence = 0;
  const timers = new Map();
  function setTimeout(callback, delay) {
    timers.set(++sequence, {callback, at:time + delay});
    return sequence;
  }
  function advance(ms) {
    const until = time + ms;
    for (;;) {
      const next = [...timers].sort((a, b) => a[1].at - b[1].at)[0];
      if (!next || next[1].at > until) break;
      timers.delete(next[0]);
      time = next[1].at;
      next[1].callback();
    }
    time = until;
  }
  const create = vm.runInNewContext(source + '\ncreateLessonVoice', {
    window, document, Event, setTimeout, clearTimeout:id => timers.delete(id),
  });
  const voice = create({input, readContext:() => context, submit:() => submitted.push(input.value),
    status:s => states.push({...s}), error:e => errors.push(e)});
  input.addEventListener('input', e => { events.push(e); voice.sync(); });
  function edit(text) { input.value = text; input.dispatchEvent(new Event('input')); }
  return {window, document, context, input, edit, mics, spoken, errors, submitted, events, voice, advance,
    status:() => states.at(-1), mic:() => mics.at(-1)};
}

test('no activation from sync, unavailable and insecure contexts stay usable for typing', () => {
  for (const options of [{noMic:true, noSpeaker:true}, {secure:false}]) {
    const f = fixture(options);
    f.voice.sync();
    assert.equal(f.voice.supported, false);
    assert.equal(f.voice.canSpeak, false);
    f.voice.start();
    f.voice.speak('你好');
    assert.equal(f.errors.length, 2);
    f.edit('手写草稿');
    f.advance(60000);
    assert.equal(f.mics.length + f.spoken.length + f.submitted.length, 0);
  }
  const f = fixture({webkit:true});
  f.voice.sync();
  assert.equal(f.mics.length, 0);
  f.voice.start();
  f.voice.start();
  assert.equal(f.mics.length, 1);
  assert.ok(f.mic().started && f.mic().interimResults && f.mic().continuous);
  assert.equal(f.mic().lang, 'zh-CN');
});

test('local availability is opt-in, falls back without installing, and cannot outlive its session', async () => {
  for (const result of ['available', 'unavailable', 'downloadable', 'downloading', 'throw']) {
    let probe;
    const f = fixture({available:async options => {
      probe = options;
      if (result === 'throw') throw Error('unsupported probe');
      return result;
    }});
    assert.equal(probe, undefined);
    await f.voice.start();
    assert.deepEqual([...probe.langs], ['zh-CN']);
    assert.equal(probe.processLocally, true);
    assert.equal(f.mic().processLocally, result === 'available');
    assert.ok(f.mic().started);
  }
  let resolve;
  const f = fixture({available:() => new Promise(r => { resolve = r; })});
  const starting = f.voice.start();
  f.voice.pause();
  resolve('available');
  await starting;
  assert.ok(!f.mic().started);
  assert.equal(f.status().listening, false);
  const stalled = fixture({available:() => new Promise(() => {})});
  const pending = stalled.voice.start();
  stalled.advance(2000);
  await pending;
  assert.ok(stalled.mic().started && !stalled.mic().processLocally);
});

test('interim is visible only in status, cumulative finals dispatch once and speech extends the pause', () => {
  const f = fixture();
  f.voice.start();
  f.mic().result(['可能']);
  assert.equal(f.input.value, '');
  assert.equal(f.events.length, 0);
  assert.equal(f.status().interim, '可能');
  f.mic().result('我觉得', ['可能']);
  f.mic().result('我觉得', ['这里']);
  f.advance(10000);
  assert.deepEqual(f.submitted, []);
  assert.equal(f.input.value, '我觉得');
  f.mic().result('我觉得', '这里', '成立。');
  assert.equal(f.status().interim, '');
  assert.equal(f.events.length, 2);
  assert.ok(f.events.every(e => e.bubbles && e.type === 'input'));
  f.advance(2000);
  f.mic().onspeechstart();
  f.advance(3000);
  assert.deepEqual(f.submitted, []);
  f.mic().result('我觉得', '这里', '成立。', '因为有界。');
  f.advance(2200);
  f.voice.sync();
  f.advance(100);
  assert.deepEqual(f.submitted, ['我觉得这里成立。因为有界。']);
  f.voice.sync();
  f.advance(10000);
  assert.equal(f.submitted.length, 1);
});

test('automatic turns respect mode, punctuation, busy transitions, and language', () => {
  for (const [mode, text, delay] of [['natural','理由',2300], ['curious','理由',1400],
    ['critical','理由',3000], ['adaptive','理由',3400], ['adaptive','理由。',1700]]) {
    const f = fixture();
    Object.assign(f.context, {mode, busy:true});
    f.voice.start();
    f.mic().result(text);
    f.advance(10000);
    f.context.busy = false;
    f.voice.sync();
    f.advance(delay - 1);
    assert.deepEqual(f.submitted, []);
    f.advance(1);
    assert.deepEqual(f.submitted, [text]);
  }
  const f = fixture({language:'en-US'});
  f.voice.start();
  assert.equal(f.mic().lang, 'en-US');
  f.mic().result('First', 'step');
  f.context.busy = true; // The timer itself must recheck, even before the UI syncs.
  f.advance(10000);
  assert.deepEqual(f.submitted, []);
  f.context.busy = false;
  f.context.mode = 'silent';
  f.voice.sync();
  f.mic().result('First', 'step', 'only');
  f.context.mode = 'curious';
  f.voice.sync();
  f.advance(10000);
  assert.equal(f.input.value, 'First step only');
  assert.deepEqual(f.submitted, []);
});

test('typed drafts, manual edits, undo and programmatic replacements never become automatic turns', () => {
  for (const draft of ['先写的', '']) {
    const f = fixture({draft});
    f.voice.start();
    f.mic().result('甲');
    assert.equal(f.input.value, draft + '甲');
    if (!draft) {
      f.edit('甲改');
      f.edit('甲');
    }
    f.mic().result('甲', '乙');
    f.advance(10000);
    assert.equal(f.input.value, draft + '甲乙');
    assert.deepEqual(f.submitted, []);
    f.edit('');
    f.mic().result('甲', '乙', '丙');
    f.input.value = '手工替换';
    f.advance(10000);
    assert.deepEqual(f.submitted, []);
    f.mic().result('甲', '乙', '丙', '丁');
    assert.equal(f.input.value, '手工替换丁');
    f.advance(10000);
    assert.deepEqual(f.submitted, []);
  }
});

test('pause, hide, lesson switch, exit and navigation invalidate all old mic callbacks', () => {
  for (const leave of [
    f => f.voice.pause(),
    f => { f.document.hidden = true; f.document.dispatchEvent(new Event('visibilitychange')); },
    f => { f.context.key = 'another/lesson'; f.voice.sync(); },
    f => { f.context.language = 'en-US'; f.voice.sync(); },
    f => { f.context.active = false; f.voice.sync(); },
    f => f.window.dispatchEvent(new Event('pagehide')),
  ]) {
    const f = fixture();
    f.voice.start();
    const first = f.mic();
    first.result('保留');
    leave(f);
    assert.ok(first.aborted);
    assert.deepEqual(f.status(), {listening:false, speaking:false, interim:''});
    f.context.active = true;
    f.document.hidden = false;
    f.voice.sync();
    f.advance(10000);
    assert.equal(f.mics.length, 1);
    f.voice.start();
    first.result('保留', '迟到');
    first.onerror({error:'network'});
    first.onend();
    f.advance(10000);
    assert.equal(f.mics.length, 2);
    assert.equal(f.input.value, '保留');
    assert.deepEqual(f.submitted, []);
    assert.deepEqual(f.errors, []);
  }
});

test('empty sessions retry once, fatal errors stop, and unsupported local language falls back once', async () => {
  const f = fixture({available:() => 'available'});
  await f.voice.start();
  f.mic().onerror({error:'language-not-supported'});
  f.advance(1000);
  assert.equal(f.mic().processLocally, false);
  f.mic().onerror({error:'language-not-supported'});
  f.advance(10000);
  assert.equal(f.mics.length, 2);
  assert.equal(f.status().listening, false);
  await f.voice.start();
  f.mic().onerror({error:'not-allowed'});
  f.mic().onend();
  f.advance(10000);
  assert.equal(f.mics.length, 3);
  assert.match(f.errors.at(-1), /麦克风/);
  await f.voice.start();
  f.mic().onerror({error:'no-speech'});
  f.advance(1000);
  f.mic().result('   ');
  f.mic().onend();
  f.advance(10000);
  assert.equal(f.mics.length, 5);
  assert.equal(f.status().listening, false);
});

test('a productive session can restart, and a new turn never reuses earlier text', () => {
  const f = fixture();
  f.voice.start();
  f.mic().result('第一轮。');
  f.mic().onend();
  f.advance(2500);
  assert.equal(f.mics.length, 2);
  assert.deepEqual(f.submitted, ['第一轮。']);
  f.input.value = '';
  f.voice.sync();
  f.mic().result('第二轮。');
  f.advance(2500);
  assert.deepEqual(f.submitted, ['第一轮。', '第二轮。']);
  f.mic().onend();
  f.voice.pause();
  f.advance(1000);
  assert.equal(f.mics.length, 2);
});

test('context is checked by late callbacks even if refresh has not called sync yet', async () => {
  const f = fixture();
  f.voice.start();
  f.mic().result('自己的草稿');
  f.context.key = 'different';
  f.input.value = '另一份文件';
  f.mic().result('自己的草稿', '迟到的文字');
  f.advance(5000);
  assert.equal(f.input.value, '另一份文件');
  assert.deepEqual(f.submitted, []);
  assert.equal(f.status().listening, false);
  let resolve;
  const g = fixture({available:() => new Promise(r => { resolve = r; })});
  const starting = g.voice.start();
  g.context.key = 'different';
  resolve('available');
  await starting;
  assert.ok(!g.mic().started);
});

test('playback suppresses echo and resumes only an unpaused listening session', () => {
  const f = fixture();
  f.voice.start();
  const first = f.mic();
  first.result(['还没说完']);
  f.voice.speak(' 请解释 ');
  const [a] = f.spoken;
  assert.equal(a.text, '请解释');
  assert.equal(a.lang, 'zh-CN');
  assert.ok(a.voice.localService && first.aborted);
  assert.deepEqual(f.status(), {listening:false, speaking:true, interim:''});
  first.result('回声');
  assert.equal(f.input.value, '');
  f.voice.speak('新问题');
  assert.ok(a.cancelled);
  a.onend();
  f.advance(1000);
  assert.equal(f.mics.length, 1);
  f.spoken[1].onend();
  f.advance(1000);
  assert.equal(f.mics.length, 2);
  f.voice.speak('朗读');
  f.voice.stopSpeaking();
  f.advance(1000);
  assert.ok(f.spoken[2].cancelled);
  assert.equal(f.mics.length, 3);
  f.voice.speak('再读');
  f.voice.pause();
  f.spoken[3].onend();
  f.advance(1000);
  assert.equal(f.mics.length, 3);
  assert.deepEqual(f.errors, []);
});

test('playback alone never starts recognition, and a lesson switch cancels playback and resumption', () => {
  const f = fixture();
  f.voice.speak('朗读');
  f.spoken[0].onend();
  f.advance(1000);
  assert.equal(f.mics.length, 0);
  f.voice.start();
  f.voice.speak('停止');
  f.context.key = 'next';
  f.voice.sync();
  f.spoken[1].onend();
  f.advance(1000);
  assert.ok(f.spoken[1].cancelled);
  assert.equal(f.mics.length, 1);
  assert.deepEqual(f.status(), {listening:false, speaking:false, interim:''});
});

test('failed playback unblocks ongoing dictation without losing the draft', () => {
  const f = fixture();
  f.voice.start();
  f.mic().result('保留。');
  f.voice.speak('回答');
  f.advance(6000);
  assert.deepEqual(f.submitted, []);
  f.spoken[0].onerror({error:'synthesis-failed'});
  f.advance(500);
  assert.equal(f.mics.length, 2);
  assert.equal(f.input.value, '保留。');
  assert.match(f.errors.at(-1), /朗读/);
  f.voice.pause();
  f.advance(5000);
  assert.deepEqual(f.submitted, []);
});
