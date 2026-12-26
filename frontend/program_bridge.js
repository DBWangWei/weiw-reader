// Executed inside the opaque sandbox only. The page cannot use this port to
// initiate host operations. It can report state and answer a specific command.
(() => {
  'use strict';
  function connect(event) {
    if (event.source !== parent || event.data !== 'dolphin.connect.v1' || event.ports.length !== 1) return;
    window.removeEventListener('message', connect);
    const port = event.ports[0], api = window.dolphinProgram;
    const send = packet => port.postMessage(JSON.stringify(packet));
    function publish(id = 0, result = null) {
      try {
        send({id,result,state:api.snapshot(),available:api.discover(),selection:api.selection?.() || ''});
      } catch { send({id,error:'程序未提供有效的状态和动作。'}); }
    }
    let scheduled = false;
    window.addEventListener('dolphin-change', () => {
      if (scheduled) return;
      scheduled = true;
      requestAnimationFrame(() => { scheduled=false; publish(); });
    });
    port.onmessage = async ({data:{id,method,arg}}) => {
      try {
        switch (method) {
          case 'invoke':
            if (api.snapshot().runId !== arg.runId) throw new Error('实验已更换，请重新提问。');
            // Relative debugger actions are validated at their submitted origin by the demo.
            if (arg.origin === undefined && !api.discover().includes(arg.op))
              throw new Error('该动作目前不可用。');
            await api.invoke(arg);
            break;
          case 'suspend': await api.suspend?.(); break;
          case 'theme': api.theme?.(arg); break;
          case 'clear': api.clearSelection?.(); break;
          case 'export': return publish(id,api.exportDemo());
          default: return;
        }
        publish(id);
      } catch (e) { send({id,error:String(e.message || '动作执行失败。').slice(0,300)}); }
    };
    try { api.connect?.(); publish(); }
    catch { send({id:0,error:'程序没有正确实现 dolphinProgram 接口。'}); }
  }
  window.addEventListener('message',connect);
})();
