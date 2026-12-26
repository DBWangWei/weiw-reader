// One opaque frame and private channel per open file. No script from the file is
// evaluated in the parent. Only the host initiates operations on the channel.
function openProgramFrame(host, d, t) {
  const frame = document.createElement('iframe');
  frame.className = 'program-frame';
  frame.title = d.name;
  frame.setAttribute('sandbox','allow-scripts');
  frame.referrerPolicy = 'no-referrer';
  frame.setAttribute('allow',"camera 'none'; microphone 'none'; geolocation 'none'; clipboard-read 'none'; clipboard-write 'none'");
  const pending = new Map();
  const program = {frame, request, destroy, state:null, available:[], selection:'', listener:null};
  const channel = new MessageChannel(), port = channel.port1;
  let serial = 0, destroyed = false, connected = false;
  const active = () => !destroyed && host.tab() === t;
  const fail = message => { if (active()) host.notice(message); };
  function rejectAll() {
    for (const item of pending.values()) item.reject(new Error('程序已关闭或重新载入。'));
    pending.clear();
  }
  function destroy() {
    destroyed = true;
    clearTimeout(timeout);
    document.removeEventListener('reader-theme', theme);
    rejectAll();
    port.close();
    frame.remove();
  }
  function request(method,arg=null) {
    return new Promise((resolve,reject) => {
      if (destroyed || !connected) return reject(new Error('程序尚未就绪。'));
      const id = ++serial;
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error('程序未回报动作结果，请检查当前状态。'));
      },5000);
      pending.set(id,{resolve:v=>{clearTimeout(timer);resolve(v);},reject:e=>{clearTimeout(timer);reject(e);}});
      port.postMessage({id,method,arg});
    });
  }
  function theme() {
    if (connected) request('theme',document.documentElement.dataset.theme).catch(()=>{});
  }
  port.onmessage = ({data}) => {
    if (destroyed || typeof data !== 'string' || data.length > 100000) return;
    let msg;
    try { msg=JSON.parse(data); } catch { return; }
    if (!msg || !Number.isInteger(msg.id)) return;
    const item = pending.get(msg.id);
    if (msg.id && !item) return;
    pending.delete(msg.id);
    if (typeof msg.error === 'string') {
      if (item) item.reject(new Error(msg.error.slice(0,300)));
      else fail(msg.error.slice(0,300));
      return;
    }
    const {state,available,selection} = msg;
    if (!state || typeof state.runId !== 'string' || !/^[0-9a-f-]{36}$/.test(state.runId) ||
        typeof selection !== 'string' || selection.length > 2000 ||
        !Array.isArray(available) || available.length > 48 ||
        !available.every(k=>typeof k === 'string' && Object.hasOwn(d.program.actions,k))) {
      item?.reject(new Error('程序状态不符合接口声明。'));
      return fail('程序状态不符合接口声明。');
    }
    clearTimeout(timeout);
    const changed = program.state?.runId !== state.runId;
    const selected = selection !== program.selection;
    const capabilitiesChanged = program.available.join(',') !== available.join(',');
    Object.assign(program,{state,available,selection});
    if (changed) { t.quote = null; host.refresh(); }
    else if (capabilitiesChanged && active() && d.format === 'program') host.controls();
    if (selected && active()) program.listener?.();
    item?.resolve(msg.result);
  };
  const timeout = setTimeout(()=>fail('程序没有响应，请检查该 HTML 是否实现 Dolphin 接口。'),8000);
  frame.onload = () => {
    if (destroyed) return;
    if (connected) { fail('程序导航已中止，请重新打开文件。'); destroy(); return; }
    connected = true;
    frame.contentWindow.postMessage('dolphin.connect.v1','*',[channel.port2]);
    theme();
  };
  document.addEventListener('reader-theme', theme);
  host.post({action:'programFrame',documentId:d.documentId,opened:d.opened}).then(({html})=>{
    if (destroyed) return;
    frame.srcdoc = html;
    host.$('programs').append(frame);
  }).catch(e=>fail(e.message));
  return program;
}

function createProgramCanvas(host) {
  const d = host.doc(), t = host.tab();
  const p = t.program ??= openProgramFrame(host,d,t);
  const ref = Object.freeze({adapter:d.format,documentId:d.documentId,version:d.version,opened:d.opened});
  let disposed = false;
  p.frame.hidden = false;
  function current() {
    if (disposed || host.tab() !== t || t.closing) throw new Error('程序标签已切换或关闭。');
    return p.state;
  }
  const stateForAgent = () => structuredClone(current());
  function getLocation() {
    const state = current();
    if (!state) return null;
    return {ref,anchor:{runId:state.runId,index:state.index ?? 0},
      label:d.format === 'algorithm' ? '第 ' + state.index + ' 步' : d.program.name};
  }
  function getSelection() {
    return p.selection ? {ref,location:getLocation(),format:'text',text:p.selection,range:null} : null;
  }
  function applySuggestion(s) {
    const state = current();
    if (!state || state.runId !== s.runId) throw new Error('实验已更换，请重新提问。');
    if (!Object.hasOwn(d.program.actions,s.op)) throw new Error('程序没有声明该动作。');
    if (d.format !== 'algorithm' && !p.available.includes(s.op)) throw new Error('该动作目前不可用。');
    const {op,query,runId,origin,wasSet} = s;
    return p.request('invoke',{op,query,runId,origin,wasSet});
  }
  function invoke(op,query='') {
    const s = current();
    if (!s || !p.available.includes(op)) throw new Error('此时无法使用该动作。');
    return applySuggestion({op,query:String(query),runId:s.runId,origin:d.format==='algorithm' ? s.index : undefined,
      wasSet:op==='breakpoint' && s.breakpoints?.includes(Number(query))});
  }
  function reveal(loc) {
    if (!loc || loc.ref.documentId !== ref.documentId || loc.anchor.runId !== current()?.runId) return false;
    if (d.format === 'algorithm' && current().index !== loc.anchor.index)
      return invoke('seek',loc.anchor.index).then(()=>true);
    p.frame.focus();
    return true;
  }
  const read = async (scope,format='text')=>({ref,scope,format,granularity:'exact',text:JSON.stringify(current())});
  const actions = {ref,getSelection,getLocation,makeVisible:reveal,read,stateForAgent,invoke,
    discover:()=>{current();return [...p.available];},
    clearSelection:()=>{current();return p.request('clear').catch(e=>host.notice(e.message));}};
  if (d.format === 'algorithm') {
    // Compatibility shortcuts are confined to the built-in debugger vocabulary.
    for (const op of ['seek','speed','breakpoint','stepBack','stepInto','stepOver','stepOut',
      'play','pause','reverse','reset','runTo','playUntil','runToLine','watch','unwatch']) {
      if (Object.hasOwn(d.program.actions,op)) actions[op]=arg=>invoke(op,arg);
    }
  }
  return {ref,getSelection,getLocation,reveal,read,actions:Object.freeze(actions),stateForAgent,applySuggestion,
    exportDemo:()=>{current();return p.request('export');},
    capabilities:{formats:['text','markdown'],targets:[],saveModes:d.format==='algorithm'?['export']:[]},
    onSelectionChange(fn) {p.listener=()=>fn(getSelection());return ()=>{p.listener=null;};},
    dispose() {disposed=true; p.frame.hidden=true; p.request('suspend').catch(()=>{});}
  };
}
