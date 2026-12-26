'use strict';

// One log view and one authenticated polling loop, docked or in its own window.
// Keep the token in the workspace closure. No log content or auth data in URLs.
function createAgentLog({ $:byId, doc, notice, token, modes }) {
  const journal = byId('agentLogDialog'), home = journal.parentElement;
  const trigger = byId('agentLog');
  const $ = id => journal.querySelector('#' + id);
  let log, popup, activeId;
  const labels = {
    queued:'已排队', started:'开始处理', request:'发送请求', prompt:'发送请求', response:'模型回复',
    'shared.request':'共享请求', 'shared.result':'共享结果', 'web.request':'搜索请求', 'web.result':'搜索结果',
    'network.request':'请求联网', 'network.sent':'已发出', 'network.result':'联网结果',
    tool:'运行工具', output:'工具输出', session:'助手设置', usage:'用量', info:'运行信息',
    error:'失败', done:'已完成', adopted:'已采用', discarded:'已放弃', interrupted:'已中断',
    preview:'等待确认', 'cli.start':'启动 Codex', 'cli.thread':'会话', 'cli.turn':'模型运行',
    'cli.usage':'模型用量', 'cli.error':'调用失败', 'cli.done':'调用结束',
    'deepseek.check':'检查 DeepSeek 连接', 'deepseek.start':'开始调用', 'deepseek.done':'调用结束'
  };
  const fieldNames = {
    prompt:'完整提示词', instruction:'用户指令', answer:'答复', tool:'模型请求的工具',
    model:'模型标识', modelLabel:'模型名称', elapsed_ms:'耗时（毫秒）', usage:'模型用量',
    code:'代码', stdout:'标准输出', stderr:'错误输出', status:'状态', turn:'调用轮次',
    name:'工具名称', version:'文件版本', suggestion:'动作建议', message:'消息',
    teaching:'讲解话题与阶段', connection:'候选知识联系', edits:'修订结果', canvasAction:'画布动作', signals:'偏好信号',
    action:'操作', pythonNetwork:'Python 联网', bashNetwork:'Bash 联网', method:'请求方法', httpStatus:'HTTP 状态码',
    sent:'已发出', origin:'发起方', index:'文件序号', shared:'共享文件夹', sharedPath:'共享路径', web:'Codex 网页搜索',
    path:'相对路径', folder:'共享目录', bytes:'字节数', sha256:'内容摘要', overwrite:'允许覆盖',
    fromSandbox:'沙箱源文件', toSandbox:'沙箱目标文件',
    text:'文本', entries:'目录项', created:'新建文件', query:'查询', queries:'查询列表', url:'网址',
    pattern:'查找内容', domains:'域名范围', recency:'时间范围（天）', itemId:'联网操作编号',
    results:'查询结果', result:'结果', error:'错误', parameters:'操作参数'
  };
  const isRequest = kind => kind === 'request' || kind === 'prompt';
  const typeOf = kind => isRequest(kind) || kind === 'response' ? 'model' :
    ['tool','output','shared.request','shared.result','web.request','web.result','network.request','network.sent','network.result'].includes(kind) ? 'tool' :
    ['error','interrupted','cli.error'].includes(kind) ? 'error' : 'state';
  const elem = (tag, text) => {
    const el = journal.ownerDocument.createElement(tag);
    el.textContent = text;
    return el;
  };
  const format = data => typeof data === 'string' ? data : JSON.stringify(data, null, 2);
  const operations = {open_file:'打开文件', edit_file:'用编辑器打开', reveal_file:'显示文件',
    copy_path:'复制完整路径', copy_shell_path:'复制终端路径', copy_shell_dir:'复制终端目录', copy_cd:'复制 cd 命令',
    reveal:'打开文件夹',shared_list:'列出文件', shared_read:'读取', shared_write:'写入',
    search:'搜索', open_page:'打开网页', find_in_page:'页内查找', other:'联网访问'};
  const failed = data => ['error','failed','denied'].includes(data?.status);
  // Resolve the recorded ID, even after another model has been chosen for this file.
  const modelName = data => data.modelLabel ||
    (data.model && (doc(log.id)?.agent?.models?.find(m => m.id === data.model)?.label || data.model));
  function summaryOf({kind,data}) {
    if (typeof data !== 'object' || !data) return String(data);
    const model = modelName(data);
    const prefix = model ? model + ' · ' : '';
    if (kind === 'session' && 'session' in data) return prefix + modes(data);
    if (kind === 'queued' && data.instruction) return prefix + data.instruction;
    if (kind === 'started') return '文件版本 v' + data.version;
    if (kind === 'discarded') return '未采用修改';
    if (kind === 'adopted' && data.added != null) return (data.automatic ? '自动' : '') + '新增 ' + data.added + ' 条批注';
    if (kind === 'cli.start') return data.persistent ? '持续会话' : '独立会话';
    if (kind === 'cli.thread') return data.resumed ? '已接续上次会话' : '已创建新会话';
    if (kind === 'cli.turn') return '正在等待模型回复';
    if (kind === 'cli.usage') return '输入 ' + (data.input_tokens ?? '—') +
      ' · 输出 ' + (data.output_tokens ?? '—') + ' tokens';
    if (kind === 'deepseek.start') return model || 'DeepSeek';
    if (kind === 'cli.done' || kind === 'deepseek.done') {
      const elapsed = '耗时 ' + (data.elapsed_ms / 1000).toFixed(1) + ' 秒';
      return prefix + elapsed + (data.usage?.total_tokens != null ? ' · ' + data.usage.total_tokens + ' tokens' : '');
    }
    if (kind.startsWith('network.')) {
      const outcome = data.sent === false ? '未发出' : failed(data) ? '失败' : data.httpStatus;
      return [data.tool, data.action, outcome, data.method, data.url, data.message].filter(Boolean).join(' · ');
    }
    if (kind.startsWith('shared.') || kind.startsWith('web.')) {
      const op = Object.hasOwn(operations,data.action) ? operations[data.action] : data.action;
      const queries = Array.isArray(data.queries) && data.queries.join('、');
      const target = data.path || queries || data.query || data.url || data.folder ||
        (data.status === 'started' ? '已发起，参数见搜索结果' : '');
      const outcome = failed(data) ? '失败' : kind.endsWith('.result') ?
        (data.created ? '已新建' : data.created === false ? '已更新' : '完成') : '';
      const bytes = typeof data.bytes === 'number' ? data.bytes.toLocaleString() + ' B' : '';
      return [outcome,op,target,bytes,data.message].filter(Boolean).join(' · ') || format(data);
    }
    if (kind === 'tool') return data.name + ' · ' + data.code;
    if (kind === 'output' && 'status' in data) {
      return '退出码 ' + data.status + ' · ' + (data.stderr || data.stdout || '无输出');
    }
    if (isRequest(kind) && typeof data.prompt === 'string') {
      // A second tool turn may have observations after the original request.
      for (const line of data.prompt.split('\n').reverse()) {
        if (!line.startsWith('{"instruction":')) continue;
        try { return prefix + JSON.parse(line).instruction; } catch { /* Plain text. */ }
      }
      return prefix + data.prompt;
    }
    return String(data.instruction || data.answer || data.message || data.error || data.code ||
      data.stdout || data.stderr || data.prompt || JSON.stringify(data));
  }
  // Copy from the raw event, independent of truncation in the row summary.
  async function copyText(button, value, reveal) {
    const target = button.ownerDocument;
    const label = button.textContent;
    try {
      await target.defaultView.navigator.clipboard.writeText(value);
      button.textContent = '已复制';
    } catch {
      // Selection also works when the browser denies Clipboard API access.
      const content = reveal();
      const range = target.createRange();
      range.selectNodeContents(content);
      const selection = target.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      content.scrollIntoView({block:'nearest'});
      button.textContent = /Mac/.test(navigator.platform) ? '请按 ⌘C' : '请按 Ctrl+C';
    }
    button.disabled = true;
    setTimeout(() => { button.textContent = label; button.disabled = false; }, 1800);
  }

  const path = $('agentLogPath'), file = $('agentLogFile'), copyPath = $('agentLogCopyPath');
  function showPath(show) {
    path.hidden = !show;
    file.setAttribute('aria-expanded',String(show));
    return path;
  }
  file.onclick = () => showPath(path.hidden);
  copyPath.onclick = () => copyText(copyPath,path.textContent,() => showPath(true));
  function storage(logPath = '', logError = '') {
    if (path.textContent !== logPath) {
      path.textContent = file.title = logPath;
      showPath(false);
    }
    file.disabled = copyPath.disabled = !logPath;
    const error = $('agentLogError');
    error.hidden = !logError;
    error.textContent = logError;
  }

  function expand(entry, details) {
    if (details.childElementCount > 1) return;
    const document = journal.ownerDocument;
    const {job,seq,time,data} = entry;
    const panel = document.createElement('section');
    const meta = document.createElement('div');
    meta.className = 'agent-log-meta';
    const isPrompt = isRequest(entry.kind) && typeof data?.prompt === 'string';
    const ref = elem('span', '#' + seq + (isPrompt && data.turn ? ' · 第 ' + data.turn + ' 轮' : '') +
      (job ? ' · 任务 ' + job.slice(0,8) : ''));
    ref.title = new Date(time).toLocaleString('zh-CN') + (job ? ' · 任务 ' + job : '');
    meta.append(ref);
    if (job && !log.job) {
      const filter = elem('button','仅看此任务');
      filter.onclick = () => openLog(job, log.id);
      meta.append(filter);
    }
    if (!isPrompt) {
      const copy = elem('button','复制内容');
      copy.onclick = () => copyText(copy,format(data),() => {
        let raw = panel.querySelector('.log-raw');
        if (!raw) {
          raw = elem('pre',format(data));
          raw.className = 'log-raw';
          meta.after(raw);
        }
        return raw;
      });
      meta.append(copy);
    }
    panel.append(meta);
    // Show text and code as-is, without JSON escape sequences. Never treat a
    // model reply, document fragment or shell output as executable markup.
    const values = typeof data === 'object' && data ? Object.entries(data) : [];
    if (!values.length) values.push(['',data]);
    for (const [key, value] of values) {
      if (isPrompt && key === 'turn') continue;
      if (key === 'prompt' && typeof value === 'string') {
        panel.append(elem('strong','完整提示词 · ' + Array.from(value).length.toLocaleString() + ' 字符'));
      } else if (key) panel.append(elem('strong',Object.hasOwn(fieldNames,key) ? fieldNames[key] + ' · ' + key : key));
      const line = elem('pre', format(value));
      if (key === 'prompt') line.className = 'log-prompt';
      line.tabIndex = 0;
      panel.append(line);
    }
    details.append(panel);
  }

  const list = $('agentLogEvents'), scroll = $('agentLogScroll'), more = $('agentLogMore');
  const search = $('agentLogSearch'), type = $('agentLogType');
  const stamp = new Intl.DateTimeFormat('zh-CN', {month:'2-digit',day:'2-digit',
    hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:false});
  function row(entry) {
    const {kind, time, seq} = entry;
    const document = journal.ownerDocument;
    const details = document.createElement('details'), header = document.createElement('summary');
    details.dataset.seq = String(seq);
    details.dataset.type = typeOf(kind);
    if (failed(entry.data)) details.dataset.failed = '';
    if (kind.startsWith('web.')) details.dataset.network = 'web';
    if (kind === 'network.sent' || (kind === 'network.result' && entry.data?.sent))
      details.dataset.network = 'network';
    const clock = elem('time', stamp.format(new Date(time)));
    clock.dateTime = time;
    header.append(clock,elem('b',labels[kind] || kind),elem('span',summaryOf(entry).slice(0,260)));
    if (isRequest(kind) && typeof entry.data?.prompt === 'string') {
      const copy = elem('button','复制提示词');
      copy.className = 'copy-prompt';
      copy.title = '复制本轮发给 ' + (modelName(entry.data) || '模型') + ' 的完整提示词';
      copy.onclick = event => {
        event.preventDefault();
        copyText(copy,entry.data.prompt,() => {
          details.open = true;
          expand(entry,details);
          return details.querySelector('.log-prompt');
        });
      };
      header.append(copy);
    }
    details.append(header);
    details.ontoggle = () => {
      if (details.open && details.childElementCount === 1 && details.isConnected) expand(entry,details);
    };
    return details;
  }
  function filterRows() {
    if (!log) return;
    const q = search.value.trim().toLowerCase();
    let count = 0;
    for (const {details, entry} of log.rows) {
      const filter = type.value;
      const matches = !filter || filter === details.dataset.type || filter === entry.kind ||
        (filter === 'request' && isRequest(entry.kind)) ||
        entry.kind.startsWith(filter + '.') || (filter === 'error' && details.hasAttribute('data-failed'));
      details.hidden = !!(!matches ||
        (q && !(details.firstChild.textContent + ' ' + entry.job + ' ' + (entry.data?.prompt ?? format(entry.data))).toLowerCase().includes(q)));
      if (!details.hidden) count++;
    }
    $('agentLogCount').textContent = (log.job ? '当前任务' : '当前文件') + ' · ' + count +
      (count !== log.rows.length ? ' / ' + log.rows.length : '') + ' 条 · 最新在前';
    $('agentLogEmpty').hidden = count > 0 || !log.loaded;
    $('agentLogEmpty').textContent = log.rows.length ?
      '已加载的记录中没有匹配项。' : '暂无交互记录。发送请求后，日志会自动更新。';
  }
  function insert(events, newer) {
    const fragment = journal.ownerDocument.createDocumentFragment();
    for (const entry of events.sort((a,b) => b.seq-a.seq)) {
      const details = row(entry);
      log.rows.push({details,entry});
      fragment.append(details);
    }
    const height = scroll.scrollHeight, previous = scroll.scrollTop;
    if (newer) list.prepend(fragment);
    else list.append(fragment);
    filterRows();
    if (newer && (previous > 0 || list.querySelector('details[open]:not([hidden])'))) {
      scroll.scrollTop = previous + scroll.scrollHeight - height;
    }
  }
  async function load(older = false) {
    const here = log;
    if (!here || here.fetching) return;
    if (popup?.closed) return closeLog();
    here.fetching = true;
    clearTimeout(here.timer);
    const query = new URLSearchParams({documentId:here.id});
    if (here.job) query.set('job',here.job);
    const newer = here.loaded && !older;
    if (older) query.set('before', list.lastElementChild.dataset.seq);
    if (newer) query.set('after', list.firstElementChild?.dataset.seq || '0');
    more.disabled = true;
    let delay = 2000, retryOlder = false;
    here.abort = new AbortController();
    const timeout = setTimeout(() => here.abort.abort(), 12000);
    const sync = $('agentLogSync');
    try {
      const res = await fetch('/agent-log?' + query, {signal:here.abort.signal,
        cache:'no-store', headers:{'X-Reader':token}});
      if (!res.ok) throw new Error();
      const {events, more:hasMore, logPath, logError} = await res.json();
      if (here !== log) return;
      storage(logPath,logError);
      here.loaded = true;
      if (!newer) more.hidden = !hasMore;
      if (newer && hasMore) delay = 0;
      if (!newer || events.length) insert(events, newer);
      sync.textContent = '实时 · ' + new Date().toLocaleTimeString('zh-CN',{hour12:false});
      sync.classList.remove('error');
    } catch {
      if (here !== log) return;
      sync.textContent = '读取失败，正在重试';
      sync.classList.add('error');
      retryOlder = older;
      delay = 4000;
    } finally {
      clearTimeout(timeout);
      if (here === log) {
        here.fetching = false;
        more.disabled = false;
        here.timer = setTimeout(() => load(retryOlder), delay);
      }
    }
  }
  function stopLog() {
    if (!log) return;
    clearTimeout(log.timer);
    log.abort?.abort();
    log = null;
    list.replaceChildren();
  }
  function openLog(job = '', id = doc()?.documentId, follow = false, filter = '') {
    const d = doc(id);
    if (!d) return notice('请先打开对应的文件。');
    stopLog();
    activeId = doc()?.documentId;
    log = {id, opened:d.opened, job, rows:[]};
    $('agentLogName').textContent = $('agentLogName').title = d.name;
    $('agentLogSync').textContent = '读取中…';
    $('agentLogSync').classList.remove('error');
    $('agentLogAll').hidden = !job;
    more.hidden = true;
    type.value = filter;
    search.value = '';
    storage();
    filterRows();
    scroll.scrollTop = 0;
    journal.hidden = false;
    trigger.setAttribute('aria-expanded','true');
    if (popup) {
      popup.document.title = d.name + ' · 交互日志';
      if (!follow) popup.focus();
    } else if (!follow) {
      journal.scrollIntoView({block:'nearest'});
      $('agentLogClose').focus({preventScroll:true});
    }
    load();
  }

  const detach = $('agentLogDetach');
  // The detached about:blank document has the styles but no theme picker.
  function syncTheme() {
    if (popup && !popup.closed) {
      popup.document.documentElement.dataset.theme = document.documentElement.dataset.theme;
    }
  }
  document.addEventListener('reader-theme', syncTheme);
  function dock() {
    const win = popup;
    popup = null;
    const top = scroll.scrollTop;
    home.append(journal);
    detach.textContent = '独立窗口 ↗';
    detach.title = '移到另一个窗口，方便并排查看';
    scroll.scrollTop = top;
    if (win && !win.closed) win.close();
  }
  function closeLog() {
    stopLog();
    journal.hidden = true;
    if (popup) dock();
    trigger.setAttribute('aria-expanded','false');
  }
  detach.onclick = () => {
    if (popup) return dock();
    const win = window.open('', '_blank', 'popup,width=760,height=830,resizable=yes,scrollbars=yes');
    if (!win) return notice('独立窗口被浏览器拦截，日志仍显示在工作台中。');
    win.opener = null;
    popup = win;
    syncTheme();
    const top = scroll.scrollTop;
    win.document.documentElement.lang = 'zh-CN';
    win.document.title = doc(log.id).name + ' · 交互日志';
    win.document.head.append(document.querySelector('head style').cloneNode(true));
    win.document.body.append(journal);
    detach.textContent = '放回工作台';
    detach.title = '移回主窗口';
    scroll.scrollTop = top;
    win.addEventListener('pagehide', () => {
      if (popup === win) {
        popup = null;
        closeLog();
        dock();
      }
    });
    win.focus();
  };
  window.addEventListener('pagehide', closeLog);
  trigger.onclick = () => {
    if (popup && log.id === doc()?.documentId && !log.job) return popup.focus();
    if (!popup && log?.id === doc()?.documentId && !log.job) return closeLog();
    openLog();
  };
  $('agentLogClose').onclick = closeLog;
  journal.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !event.isComposing) {
      event.preventDefault();
      closeLog();
      trigger.focus();
    }
  });
  $('agentLogAll').onclick = () => openLog('', log.id);
  search.oninput = type.onchange = () => { filterRows(); scroll.scrollTop = 0; };
  more.onclick = () => load(true);
  function sync() {
    if (!log) return;
    const next = doc()?.documentId;
    if (popup?.closed || !next) return closeLog();
    // A task-specific log stays on the originating file when the reader switches tabs.
    if (!log.job && next !== activeId) return openLog('', next, true);
    activeId = next;
    if (doc(log.id)?.opened !== log.opened) closeLog();
  }
  return {sync,openLog,copyText};
}
