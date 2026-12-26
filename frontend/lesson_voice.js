// One controller for the shared textarea. Only start() opens a listening session.
function createLessonVoice(options) {
  'use strict';
  const {input, readContext, submit, status, error} = options;
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const synth = window.speechSynthesis, Utterance = window.SpeechSynthesisUtterance;
  const secure = window.isSecureContext === true;
  const supported = secure && typeof Recognition === 'function';
  const canSpeak = secure && typeof Utterance === 'function' &&
    typeof synth?.speak === 'function' && typeof synth.cancel === 'function';
  const delays = {natural:2300, curious:1400, critical:3000};
  const problems = {
    'not-allowed':'请允许浏览器使用麦克风，或改用键盘输入。',
    'service-not-allowed':'浏览器未允许使用语音识别服务，请检查权限或改用键盘输入。',
    'audio-capture':'无法使用麦克风，请检查设备和权限。',
    'language-not-supported':'浏览器不支持当前识别语言，请切换语言或改用键盘输入。',
    'network':'语音识别服务连接失败，请检查网络或改用键盘输入。',
    'no-speech':'暂时没有听到声音，准备好后可重新开始。',
  };

  let owner = null, listening = false, mic = null, speech = null;
  let local, emptyEnds, restartTimer, turnTimer, turnMode;
  let interim = '', hearing = false, draft = '', ownEvent = null;

  function report() {
    status({listening:listening && !speech, speaking:!!speech, interim});
  }
  function cancelTurn() {
    clearTimeout(turnTimer);
    turnTimer = null;
  }
  function forget() {
    cancelTurn();
    draft = '';
  }
  // Invalidate the instance before abort/cancel: some engines fire events synchronously.
  function releaseMic() {
    clearTimeout(restartTimer);
    const old = mic;
    mic = null;
    hearing = false;
    interim = '';
    try { old?.abort(); } catch { /* already disconnected */ }
  }
  function cancelSpeech() {
    if (!speech) return;
    speech = null;
    synth.cancel();
  }
  function pause() {
    listening = false;
    forget();
    releaseMic();
    report();
  }
  function reset() {
    owner = null;
    cancelSpeech();
    pause();
  }
  function context() {
    const c = readContext();
    const active = c.active && !document.hidden;
    if (owner && (!active || c.key !== owner.key || c.language !== owner.language)) reset();
    return active ? c : null;
  }

  // Only a whole, unedited, voice-authored draft may be sent automatically.
  input.addEventListener('compositionstart', forget);
  input.addEventListener('input', event => { if (event !== ownEvent) forget(); });
  function sync() {
    const c = context();
    if (!c || !listening) return;
    if (input.disabled || input.readOnly) return pause();
    if (!draft) return;
    if (input.value !== draft || c.mode === 'silent') return forget();
    if (c.busy || speech || hearing || interim) return cancelTurn();
    if (turnTimer != null && turnMode === c.mode) return;
    cancelTurn();
    const delay = c.mode === 'adaptive'
      ? (/[。！？.!?]$/.test(draft) ? 1700 : 3400) : delays[c.mode];
    if (!Number.isFinite(delay)) return forget();
    turnMode = c.mode;
    turnTimer = setTimeout(() => {
      turnTimer = null;
      const now = context();
      if (!now || !listening || !draft || now.mode !== turnMode || now.busy || speech ||
          hearing || interim || input.value !== draft || input.disabled || input.readOnly) return sync();
      forget();
      submit();
    }, delay);
  }
  function join(previous, text, language) {
    if (!text) return previous;
    const space = previous && !/\s$/.test(previous) && !/^[。！？、，；：,.!?;:]/.test(text) &&
      (language === 'en-US' || (/[a-z0-9]$/i.test(previous) && /^[a-z0-9]/i.test(text)));
    return previous + (space ? ' ' : '') + text;
  }
  function append(text, c) {
    const before = input.value;
    const eligible = c.mode !== 'silent' && (!before.trim() || before === draft);
    const {selectionStart, selectionEnd, selectionDirection} = input;
    input.value = join(before, text, c.language);
    if (selectionStart < before.length) input.setSelectionRange(selectionStart, selectionEnd, selectionDirection);
    draft = eligible ? input.value : '';
    ownEvent = new Event('input', {bubbles:true});
    try { input.dispatchEvent(ownEvent); } finally { ownEvent = null; }
  }

  function failed(code) {
    pause();
    error(problems[code] || '无法继续语音识别，请重新开始或改用键盘输入。');
  }
  function restart(delay) {
    clearTimeout(restartTimer);
    restartTimer = setTimeout(openMic, delay);
  }
  async function openMic() {
    const c = context();
    if (!c || !listening || speech || mic) return;
    let rec;
    try {
      rec = mic = new Recognition();
      rec.lang = c.language;
      rec.continuous = true;
      rec.interimResults = true;
      // Prefer an available local pack. Never install one or prompt on page load.
      if (local === undefined && 'processLocally' in rec && typeof Recognition.available === 'function') {
        let available, timeout;
        try {
          available = await Promise.race([
            Recognition.available({langs:[rec.lang], processLocally:true}),
            new Promise(resolve => { timeout = setTimeout(resolve, 2000); }),
          ]);
        } catch { /* experimental probe unavailable; use the disclosed browser default */ }
        finally { clearTimeout(timeout); }
        if (!context() || mic !== rec) return;
        local = available === 'available';
      }
      if (local) {
        try { rec.processLocally = true; } catch { local = false; }
      }

      let finalized = 0, heardText = false;
      rec.onspeechstart = () => {
        if (!context() || mic !== rec) return;
        hearing = true;
        cancelTurn();
      };
      rec.onspeechend = () => {
        if (mic !== rec) return;
        hearing = false;
        sync();
      };
      rec.onresult = ({results}) => {
        const now = context();
        if (!now || mic !== rec) return;
        if (input.disabled || input.readOnly) return pause();
        cancelTurn();
        hearing = false;
        interim = '';
        let text = '';
        // Web Speech replays all earlier finals and can replace or remove any interim.
        for (let i = finalized; i < results.length; i++) {
          const part = results[i][0]?.transcript.trim() || '';
          if (results[i].isFinal) {
            finalized = i + 1;
            text = join(text, part, rec.lang);
          } else interim = join(interim, part, rec.lang);
        }
        if (text) {
          heardText = true;
          emptyEnds = 0;
          append(text, now);
        }
        sync();
        report();
      };
      rec.onend = () => {
        if (!context() || mic !== rec) return;
        mic = null;
        interim = '';
        hearing = false;
        if (!heardText && ++emptyEnds > 1) return failed('no-speech');
        restart(400);
        sync();
        report();
      };
      rec.onerror = ({error:code}) => {
        if (!context() || mic !== rec) return;
        if (code === 'no-speech') return rec.onend();
        if (local && code === 'language-not-supported') {
          local = false;
          releaseMic();
          restart(400);
          report();
          return;
        }
        failed(code);
      };
      rec.start();
    } catch (e) {
      if (rec === mic || !rec) failed(e.name === 'NotAllowedError' ? 'not-allowed' : '');
    }
  }
  function start() {
    const c = context();
    if (!c || input.disabled || input.readOnly) return;
    if (!supported) return error(secure ? '浏览器不支持语音识别，请用键盘输入。' : '语音识别需要安全连接。');
    const interrupting = !!speech;
    if (interrupting) stopSpeaking();
    if (listening) return;
    owner = {key:c.key, language:c.language};
    listening = true;
    local = undefined;
    emptyEnds = 0;
    report();
    if (interrupting) return restart(250);
    return openMic();
  }

  function stopSpeaking() {
    if (!context() || !speech) return;
    cancelSpeech();
    if (listening) restart(250);
    sync();
    report();
  }
  function speak(text) {
    const c = context();
    if (!c || !text.trim()) return;
    if (!canSpeak) return error('浏览器不支持朗读，请直接阅读文字。');
    cancelSpeech();
    cancelTurn();
    releaseMic();
    owner = {key:c.key, language:c.language};
    function finish(problem) {
      if (!context() || speech !== utterance) return;
      speech = null;
      if (listening) restart(250);
      sync();
      report();
      if (problem) error('无法朗读，请检查浏览器语音设置或直接阅读文字。');
    }
    let utterance = null;
    try {
      utterance = speech = new Utterance(text.trim());
      utterance.lang = c.language;
      const voice = synth.getVoices?.().find(v => v.localService && v.lang.replace('_','-') === c.language);
      if (voice) utterance.voice = voice;
      utterance.onend = () => finish(false);
      utterance.onerror = () => finish(true);
      report();
      if (speech === utterance) synth.speak(utterance);
    } catch { finish(true); }
  }

  document.addEventListener('visibilitychange', sync);
  window.addEventListener('pagehide', reset);
  return {start, pause, stopSpeaking, speak, sync, supported, canSpeak};
}
