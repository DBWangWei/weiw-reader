// AlgorithmCanvas separates a replayable trace from the player, debugger and host.
// Only the host can open local data. An agent can propose one checked player action.
/** @returns {import('./canvas').AlgorithmCanvas} */
function createAlgorithmCanvas(root, doc, memory, notice, changed = () => {}, engine = quicksort) {
  const ref = Object.freeze({documentId:doc.documentId, version:doc.version, opened:doc.opened, adapter:'algorithm'});
  const m = memory;
  const events = ['compare','swap','place','pivot','call','return','done'];
  let disposed = false, timer, stopAt, listener, loadToken = 0;
  const view = createAlgorithmView(root, [...engine.code], (op, arg) => {
    notice('');
    try {
      if (op === 'file') loadFile(arg).catch(err => { if (!disposed) notice(err.message); });
      else if (op === 'init') init(arg.seed, arg.count);
      else dispatch(op, arg);
      return true;
    } catch (err) { notice(err.message); return false; }
  });

  function current() {
    if (disposed) throw new Error('演示已切换或关闭。');
    return m.frames[m.index];
  }
  const last = () => m.frames.length - 1;
  function discover() {
    current();
    /** @type {import('./canvas').AlgorithmOp[]} */
    const ops = ['seek','speed','breakpoint'];
    if (m.index > 0) ops.push('stepBack','reset');
    if (m.playing) ops.push('pause');
    else if (m.index > 0) ops.push('reverse');
    if (m.index < last()) {
      ops.push('stepInto','stepOver','stepOut','runTo','runToLine','playUntil');
      if (!m.playing) ops.push('play');
    }
    if (m.watches.length < 12) ops.push('watch');
    if (m.watches.length) ops.push('unwatch');
    return ops;
  }
  function snapshot() {
    const frame = current();
    const locals = frame.stack[m.frameIndex]?.locals ?? {};
    const watches = m.watches.map(expression => ({expression,...engine.watch(expression,frame.array,locals)}));
    return {frame, index:m.index, last:last(), frameIndex:m.frameIndex, playing:m.playing, speed:m.speed,
      seed:m.seed, count:frame.array.length, watches, breakpoints:[...m.breakpoints], selection:m.selection,
      available:discover()};
  }
  function stateForAgent() {
    const {frame, available, seed, count, ...state} = snapshot();
    const {array, line, event, stack, comparisons, swaps} = frame;
    const nextEvents = {};
    /** @type {Record<string,number>} */
    const nextLines = {};
    for (let i=m.index+1; i<=last(); i++) {
      const f = m.frames[i];
      if (events.includes(f.event)) nextEvents[f.event] ??= i;
      nextLines[f.line] ??= i;
    }
    return structuredClone({...state, direction:m.playing ? Math.sign(stopAt-m.index) : 0, runId:m.runId, initial:m.frames[0].array, array, line, event,
      stack, comparisons, swaps, nextEvents, nextLines, code:engine.code});
  }
  function paint() {
    view.render(snapshot());
    if (window.parent !== window) window.dispatchEvent(new Event('dolphin-change'));
  }
  function stop() {
    clearTimeout(timer);
    m.playing = false;
  }
  function move(index) {
    const hadSelection = !!m.selection;
    m.index = index;
    m.frameIndex = current().stack.length - 1;
    m.selection = null;
    if (hadSelection) listener?.(null);
  }
  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(() => {
      if (disposed || !m.playing) return;
      move(m.index + Math.sign(stopAt - m.index));
      if (m.index === stopAt || m.breakpoints.includes(current().line)) stop();
      else schedule();
      paint();
    }, 560 / m.speed);
  }
  function load(array, seed = null) {
    if (disposed) throw new Error('演示已关闭。');
    const frames = engine.trace(array);
    loadToken++;
    stop();
    Object.assign(m, {frames, runId:crypto.randomUUID(), seed, speed:m.speed ?? 1,
      watches:m.watches ?? [], breakpoints:m.breakpoints ?? []});
    move(0);
    paint();
    changed();
  }
  function init(seed=42, count=12) {
    if (!Number.isInteger(seed) || seed < 0 || seed > 2147483647) throw new Error('种子须为 0 到 2147483647 的整数。');
    load(engine.init(seed,count),seed);
  }
  async function loadFile(file) {
    current();
    if (!(file instanceof File) || file.size > 32768) throw new Error('请选择不超过 32 KB 的整数数据文件。');
    const token = ++loadToken;
    const raw = (await file.text()).trim();
    if (disposed || token !== loadToken) return;
    let array;
    if (raw.startsWith('[')) {
      try { array = JSON.parse(raw); }
      catch { throw new Error('JSON 应是整数数组，例如 [4, 1, 3]。'); }
    } else {
      if (!/^[+-]?\d+(?:(?:\s*,\s*|\s+)[+-]?\d+)*$/.test(raw))
        throw new Error('请导入 JSON 整数数组，或用逗号、空白分隔的整数。');
      array = raw.split(/[\s,]+/).map(Number);
    }
    load(array);
  }
  function lineNumber(n) {
    return Number.isInteger(n) && n >= 1 && n <= engine.code.length;
  }
  function select(kind, index) {
    const frame = current();
    const valid = kind === 'line' ? lineNumber(index) :
      Number.isInteger(index) && index >= 0 && index < (kind === 'frame' ? frame.stack.length : frame.array.length);
    if (!valid) throw new Error('请选择当前步骤中的元素、代码行或栈帧。');
    stop();
    if (kind === 'frame') m.frameIndex = index;
    m.selection = {kind,index};
    paint();
    listener?.(getSelection());
  }
  function dispatch(op, arg = undefined, origin = m.index) {
    current();
    if (!Number.isInteger(origin) || !m.frames[origin]) throw new Error('原步骤已失效。');
    switch (op) {
      case 'selectFrame': return select('frame', arg);
      case 'selectLine': return select('line', arg);
      case 'selectIndex': return select('index', arg);
      case 'pause': stop(); break;
      case 'reverse':
      case 'play':
      case 'playUntil': {
        const start = op === 'playUntil' ? origin : m.index;
        const end = op === 'reverse' ? 0 : op === 'play' ? last() : events.includes(arg) ? engine.next(m.frames,start,'runTo',arg) : -1;
        if (end < 0 || end === start) throw new Error('后面没有匹配的步骤。');
        if (start !== m.index) move(start);
        stopAt = end;
        m.playing = true;
        schedule();
        break;
      }
      case 'speed':
        if (![0.5,1,2,4].includes(arg)) throw new Error('不支持此速度。');
        m.speed = arg;
        if (m.playing) schedule();
        break;
      case 'breakpoint':
        if (!lineNumber(arg)) throw new Error('断点行号无效。');
        m.breakpoints = m.breakpoints.includes(arg) ? m.breakpoints.filter(n=>n!==arg) : [...m.breakpoints,arg];
        break;
      case 'watch':
      case 'unwatch': {
        const expr = typeof arg === 'string' ? arg.trim().replace(/\s+/g,' ') : '';
        if (!engine.validateWatch(expr)) throw new Error('监视只接受变量、数组下标、数字、算术和比较，如 A[j] <= pivot。');
        if (op === 'watch') {
          if (m.watches.includes(expr)) throw new Error('已经在监视该表达式。');
          if (m.watches.length >= 12) throw new Error('最多同时监视 12 个表达式。');
          m.watches.push(expr);
        } else m.watches = m.watches.filter(v=>v!==expr);
        break;
      }
      case 'reset': case 'seek': case 'stepBack': case 'stepInto': case 'stepOver': case 'stepOut':
      case 'runTo': case 'runToLine': {
        if (op === 'runTo' && !events.includes(arg)) throw new Error('没有这个事件。');
        const index = engine.next(m.frames,origin,op,arg);
        if (index < 0) throw new Error('没有匹配的步骤，当前位置未改变。');
        stop();
        move(index);
        break;
      }
      default: throw new Error('不支持此演示动作。');
    }
    paint();
  }
  function getLocation() {
    current();
    return {ref,anchor:{runId:m.runId,index:m.index},label:'第 ' + m.index + ' 步'};
  }
  function reveal(loc) {
    if (disposed || loc?.ref?.documentId !== ref.documentId || loc.anchor?.runId !== m.runId ||
        !Number.isInteger(loc.anchor.index) || !m.frames[loc.anchor.index]) return false;
    if (m.index !== loc.anchor.index) dispatch('seek',loc.anchor.index);
    root.scrollIntoView({block:'nearest'});
    return true;
  }
  /** @returns {import('./canvas').Selection | null} */
  function getSelection() {
    const frame = current();
    if (!m.selection) return null;
    const {kind,index:i} = m.selection;
    const text = kind === 'line' ? '第 ' + i + ' 行 · ' + engine.code[i-1].trim() :
      kind === 'frame' ? frame.stack[i].name + ' ' + JSON.stringify(frame.stack[i].locals) :
      'A[' + i + '] = ' + frame.array[i];
    return {ref,text,format:'text',range:null,location:getLocation()};
  }
  /** @type {import('./canvas').Canvas['read']} */
  const read = async function(scope, format='text') {
    const state = stateForAgent();
    const text = '快速排序 · 第 ' + state.index + ' 步\n' + current().description + '\n' + JSON.stringify(state,null,2);
    return {ref,scope,format,granularity:'exact',text:format==='markdown' ? '~~~text\n'+text+'\n~~~' : text};
  }
  function applySuggestion({op,query,runId,origin,wasSet}) {
    if (runId !== m.runId) throw new Error('输入数据已更换，请重新提出动作。');
    if (op.startsWith('select')) throw new Error('不能代替用户选择。');
    const arg = ['speed','seek','breakpoint','runToLine'].includes(op) ? Number(query) : query;
    if (op === 'breakpoint' && m.breakpoints.includes(arg) !== wasSet)
      throw new Error('此行的断点在提问后已改变，请核对后重试。');
    dispatch(op,arg,origin);
  }
  const actions = Object.freeze({
    ref, read, discover, init, load:array=>load(array), loadFile, stateForAgent, getLocation, getSelection,
    makeVisible:reveal, selectIndex:i=>select('index',i), selectFrame:i=>select('frame',i), selectLine:i=>select('line',i),
    reverse:()=>dispatch('reverse'), play:()=>dispatch('play'), pause:()=>dispatch('pause'), speed:n=>dispatch('speed',n),
    reset:()=>dispatch('reset'), seek:n=>dispatch('seek',n), stepInto:()=>dispatch('stepInto'),
    stepBack:()=>dispatch('stepBack'), stepOver:()=>dispatch('stepOver'), stepOut:()=>dispatch('stepOut'),
    runTo:e=>dispatch('runTo',e), runToLine:n=>dispatch('runToLine',n), playUntil:e=>dispatch('playUntil',e),
    breakpoint:n=>dispatch('breakpoint',n), watch:x=>dispatch('watch',x), unwatch:x=>dispatch('unwatch',x),
    clearSelection() { current(); m.selection=null; paint(); listener?.(null); }
  });
  // Restrict shortcuts to the visualizer. Never intercept typing in the chat or watch fields.
  const shortcuts = {'ArrowLeft':'stepBack','ArrowRight':'stepInto','ArrowUp':'stepOut','ArrowDown':'stepOver'};
  const stage = root.querySelector('.av-stage');
  stage.tabIndex = 0;
  stage.title = '空格播放或暂停 · ← 后退 · → 进入 · ↓ 跳过 · ↑ 跳出';
  stage.addEventListener('keydown', e => {
    if (e.altKey || e.ctrlKey || e.metaKey || e.shiftKey || e.target.closest('input,select,textarea')) return;
    if (e.key === ' ' && e.target.closest('button')) return;
    const op = e.key === ' ' ? (m.playing ? 'pause' : 'play') : shortcuts[e.key];
    if (op && discover().includes(op)) { e.preventDefault(); dispatch(op); }
  });
  // A saved lesson contains only reproducible input and debugger settings. Replaying
  // the trace locally gives each open tab a fresh run ID and leaves it paused.
  function restore(data) {
    const {version,algorithm,input,step,speed,breakpoints,watches} = data;
    if (version !== 1 || algorithm !== 'quicksort') throw new Error('不支持这个演示版本。');
    if (Array.isArray(input)) load(input);
    else init(input.seed,input.count);
    if (!Number.isInteger(step) || !m.frames[step] || ![0.5,1,2,4].includes(speed) ||
        !Array.isArray(breakpoints) || breakpoints.length > engine.code.length || !breakpoints.every(lineNumber) ||
        !Array.isArray(watches) || watches.length > 12 || !watches.every(x=>engine.validateWatch(x)))
      throw new Error('无法恢复演示进度或监视表达式，已回到初始数组。');
    Object.assign(m,{speed,breakpoints:[...new Set(breakpoints)],watches:[...new Set(watches)]});
    move(step);
    paint();
  }
  /** @returns {import('./canvas').AlgorithmDemo} */
  function exportDemo() {
    current();
    return {version:1, algorithm:'quicksort',
      input:m.seed == null ? [...m.frames[0].array] : {seed:m.seed,count:m.frames[0].array.length},
      step:m.index, speed:m.speed, watches:[...m.watches], breakpoints:[...m.breakpoints]};
  }
  if (m.frames) paint();
  else if (doc.algorithm) {
    try { restore(doc.algorithm); }
    catch (err) { if (!m.frames) init(); notice(err.message); }
  } else init();
  return {
    ref, actions, getSelection, getLocation, reveal, read, stateForAgent, applySuggestion, exportDemo,
    capabilities:{formats:['text','markdown'],targets:[],saveModes:['export']},
    onSelectionChange(fn) { listener=fn; return ()=>{listener=null;}; },
    dispose() { disposed=true; stop(); view.dispose(); }
  };
}

/** Save a standalone document without requesting write access to an existing file. */
function downloadAlgorithmHTML(html,step) {
  const url = URL.createObjectURL(new Blob([html],{type:'text/html;charset=utf-8'}));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'quicksort-step-' + step + '.html';
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
}
