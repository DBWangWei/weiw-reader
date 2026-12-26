(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const node = (tag, cls, text) => {
    const n = document.createElement(tag);
    if (cls) n.className = cls;
    if (text != null) n.textContent = text;
    return n;
  };
  const button = (text, cls, click) => {
    const n = node('button', cls, text);
    n.onclick = click;
    return n;
  };
  const boot = JSON.parse($('bootstrap').textContent);
  $('bootstrap').remove();
  const { token, ...initial } = boot;
  const tabs = new Map(), cards = new Map(), pending = new Map();
  const recovered = new Map(); // Unsaved drafts if another browser closes a file.
  let state = initial, current = state.documents[0]?.documentId, canvas, unsubscribe;
  let activeActions, answer, review, stopped = false;
  const query = $('query');
  const doc = (id = current) => state.documents.find(d => d.documentId === id);
  const tab = (id = current) => tabs.get(id);
  const jobs = () => [...state.chat, ...state.jobs, ...pending.values()];
  const byId = (id) => jobs().find(j => j.id === id);
  const isBusy = (j) => ['running', 'queued', 'preview'].includes(j.status);
  const hasDraft = (id = current) => !!tab(id)?.draft;
  const stamp = (time) => {
    const t = new Date(time);
    return isNaN(t) ? '' : t.toLocaleString('zh-CN', {month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
  };
  function notice(text = '') {
    $('alert').hidden = !text;
    $('alert').firstElementChild.textContent = text;
  }
  $('alert').lastElementChild.onclick = () => notice();
  function update(next) {
    if (!next.documents || next.serial <= state.serial) return;
    const previous = doc();
    const index = state.documents.indexOf(previous);
    state = next;
    for (const j of [...state.jobs, ...state.chat]) pending.delete(j.id);
    setupTabs();
    if (!doc()) current = (state.documents[Math.max(0, index)] || state.documents.at(-1))?.documentId;
    // A repeated phrase at the old offsets could point to a different passage.
    // The service rebases answer references. Local selections are version-bound.
    for (const d of state.documents) {
      const t = tab(d.documentId);
      const answerQuote = t.chat.quote;
      if (answerQuote?.answerId && !byId(answerQuote.answerId)?.answer?.includes(answerQuote.text)) {
        t.chat.quote = null;
        notice('所引用的回答已编辑，请重新选择文字。');
      }
      for (const draft of [t.chat, t.lessonDraft]) {
        if (draft.quote?.ref && draft.quote.ref.version !== d.version) {
          draft.quote = null;
          notice(d.name + ' 已更新，请重新选择原文。');
        }
      }
    }
    if (doc()?.opened !== previous?.opened) {
      query.value = tab()?.composer.input ?? '';
      $('references').open = false;
      mount();
      tab()?.group.scrollIntoView({ block:'nearest', inline:'nearest' });
    } else if (doc()?.version !== previous?.version && !hasDraft()) {
      if (canvas && !tab().closing) tab().location = canvas.getLocation();
      mount();
    }
    refresh();
  }
  async function timedFetch(url,options,timeout = 10000) {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(),timeout);
    try {
      const response = await fetch(url,{...options,signal:controller.signal});
      return {response, data:await response.json()};
    } finally { clearTimeout(timer); }
  }
  async function post(body) {
    if (body.documentId) body.opened ??= tab(body.documentId)?.opened;
    const options = {
      method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Reader': token },
      body: JSON.stringify(body),
    };
    if (body.action === 'send') {
      let receipt;
      try { receipt = await timedFetch('/action',options,15000); }
      catch {
        // The service may have queued the job even if the POST receipt was lost.
        try {
          const latest = await timedFetch('/updates?since=-1',{cache:'no-store',headers:{'X-Reader':token}});
          if (latest.response.ok) update(latest.data);
        } catch { /* normal polling keeps trying */ }
        if ([...state.jobs,...state.chat].some(j => j.id === body.job)) return state;
        throw new Error('未收到提交回执。请先查看连接和日志，核对任务后再试。');
      }
      if (!receipt.response.ok) throw new Error(receipt.data.error || '操作失败，请重试。');
      update(receipt.data);
      return receipt.data;
    }
    const response = await fetch('/action',options);
    const next = await response.json();
    if (!response.ok) throw new Error(next.error || '操作失败，请重试。');
    update(next);
    return next;
  }
  async function action(body, control) {
    if (control) control.disabled = true;
    try {
      notice();
      return await post(body);
    } catch (e) {
      notice(e.message);
    } finally {
      if (control) control.disabled = false;
      controls();
    }
  }
  $('connection').onclick = () => $('agentSettings').click();
  function showModel() {
    const status = $('connection');
    const agent = doc()?.agent;
    const label = agent?.modelLabel || '';
    const detail = agent?.model === 'codex' ? agent.codexModel : null;
    const name = detail ? label + ' · ' + detail : label;
    status.hidden = !label;
    status.disabled = !label || !!tab()?.closing;
    if (status.dataset.model !== name) {
      const title = node('span', '', label);
      if (detail) title.append(' ', node('small', '', detail));
      status.replaceChildren(title);
      status.dataset.model = name;
      status.title = name + ' · 打开设置切换模型';
      status.setAttribute('aria-label', '当前模型 ' + name + '，打开助手设置');
    }
  }
  function setDisconnected(lost) {
    if ($('connection').classList.contains('lost') === lost) return;
    $('connection').classList.toggle('lost', lost);
    $('connectionState').textContent = lost ? '已断开' : '';
  }
  async function poll() {
    try {
      const {response:res,data} = await timedFetch('/updates?since=' + state.serial,
        {cache:'no-store',headers:{'X-Reader':token}});
      if (!res.ok) {
        stopped = res.status === 403;
        throw new Error();
      }
      update(data);
      setDisconnected(false);
    } catch {
      setDisconnected(true);
      if (stopped) notice('连接已更新，请重新启动工作台。');
    } finally {
      if (!stopped) setTimeout(poll, state.jobs.some(isBusy) || pending.size ? 400 : 2200);
    }
  }

  // Keep stable draft objects so a late send failure can restore its original mode.
  const newComposer = (input = '') => ({input, whole:false, quote:null, refs:new Set()});
  const unsaved = t => t.draft || t.media?.note || t.chat.input.trim() || t.lessonDraft.input.trim();
  function setupTabs() {
    for (const [id, t] of tabs) {
      if (doc(id)?.opened === t.opened) continue;
      if (!t.closing && unsaved(t)) {
        // A close in a different window must not silently discard our changes.
        recovered.set(id, { draft:t.draft, view:t.view, study:t.study,
          chat:newComposer(t.chat.input), lessonDraft:newComposer(t.lessonDraft.input),
          media:t.media && {note:t.media.note,color:t.media.color,editing:null,start:'',end:''} });
        notice(t.el.title + ' 已在其他窗口关闭。在此重新打开文件可找回草稿。');
      }
      if (answer?.documentId === id) {
        $('answerDialog').close();
        answer = null;
      }
      if ($('historyDialog').dataset.documentId === id) $('historyDialog').close();
      for (const [key, j] of pending) if (j.documentId === id) pending.delete(key);
      for (const other of tabs.values()) other.chat.refs.delete(id);
      t.program?.destroy();
      t.group.remove();
      tabs.delete(id);
    }
    for (const d of state.documents) {
      const id = d.documentId;
      if (!tabs.has(id)) {
        const group = node('div', 'tab-group');
        const el = button('', 'file-tab', () => activate(id));
        el.append(node('span'));
        const close = button('×', 'close-tab', () => closeTab(id));
        group.append(el, close);
        $('tabs').append(group);
        tabs.set(id, { el, group, close, opened:d.opened, view:'preview', access:d.mediaUrl ? 'annotate':'edit', wholeAccess:'annotate',
          study:false, stage:'explain', lesson:'', chat:newComposer(), lessonDraft:newComposer(),
          get composer() { return this.study ? this.lessonDraft : this.chat; },
          // Canvas adapters read and change the currently displayed selection.
          get quote() { return this.composer.quote; },
          set quote(value) { this.composer.quote = value; },
          ...recovered.get(id) });
        recovered.delete(id);
      }
      const t = tab(id);
      if (t.model && t.model !== d.agent.model && t.lesson) {
        t.lesson = '';
        t.stage = 'explain';
        if (id === current && t.study) notice('模型已切换，已另起话题。先前的讲解留在原模型下。');
      }
      t.model = d.agent.model;
      const { el, close } = t;
      el.title = el.firstChild.textContent = d.name;
      close.title = '关闭 ' + d.name;
      close.setAttribute('aria-label', close.title);
    }
  }
  async function closeTab(id) {
    const d = doc(id), t = tab(id);
    if (!d || t.closing) return;
    if (t.saving || t.media?.busy) return notice('请等待保存完成后再关闭。');
    const active = jobs().find(j => j.documentId === id && isBusy(j));
    if (active) return notice(active.status === 'preview'
      ? '请先确认或放弃待处理的修订，再关闭文件。'
      : '该文件有任务正在处理，请等待完成后再关闭。');
    if (unsaved(t) && !confirm('关闭「' + d.name + '」并放弃未保存的草稿？')) return;
    const focused = document.activeElement === t.close;
    t.closing = true;
    controls();
    await action({ action:'close', documentId:id, base:d.version, opened:d.opened });
    t.closing = false;
    controls();
    if (focused && document.activeElement === document.body) (tab()?.el || $('firstOpen')).focus();
  }
  function mount() {
    unsubscribe?.();
    unsubscribe = null;
    canvas?.dispose();
    $('canvas').replaceChildren();
    canvas = activeActions = null;
    const d = doc(), t = tab();
    if (!d) return;
    const display = t.draft ? { ...d, text: t.draft.text, version: t.draft.base } : d;
    const pdf = d.format === 'pdf';
    if (pdf && t.view === 'original' && !d.pdfRevised) t.view = 'preview';
    if (d.program) {
      canvas = createProgramCanvas(host);
    } else if (d.mediaUrl) {
      canvas = createMediaPlayerCanvas(host);
    } else if (pdf && t.view !== 'source') {
      canvas = createPdfCanvas($('canvas'), d, token, t.view === 'original', t.pdfSettings ??= {});
    } else {
      canvas = createTextCanvas($('canvas'), display, t.view, (text) => {
        t.draft = !t.saving && text === doc().text ? null : { base: t.draft?.base ?? d.version, text };
        t.chat.quote = t.lessonDraft.quote = null;
        controls();
      });
      if (pdf) $('canvas').querySelector('textarea').classList.add('pdf-editor');
    }
    activeActions = canvas.actions ?? createCanvasActions(host);
    unsubscribe = canvas.onSelectionChange(selection => {
      if (selection === null && d.program) {
        if (!t.quote?.answerId) { t.quote = null; controls(); }
        return;
      }
      const selected = selection ?? canvas.getSelection();
      if (!selected?.text.trim() || hasDraft() || document.querySelector('dialog[open]')) return;
      t.quote = selected;
      t.composer.whole = false;
      controls();
    });
    if (t.location && !d.program) {
      const loc = { ...t.location, ref: canvas.ref };
      if (loc.ref.version !== t.location.ref.version) delete loc.pdfPage;
      canvas.reveal(loc);
    }
  }
  function activate(id, view) {
    if (!doc(id) || tab(id)?.closing) return;
    if (canvas && !tab().closing) tab().location = canvas.getLocation();
    current = id;
    const t = tab();
    if (view && view !== t.view) {
      t.view = view;
      for (const draft of [t.chat, t.lessonDraft]) {
        if (view === 'original') draft.whole = false;
        if (view === 'original' || !draft.quote?.answerId) draft.quote = null;
      }
    }
    $('references').open = false;
    query.value = t.composer.input;
    mount();
    refresh();
    t.group.scrollIntoView({ block:'nearest', inline:'nearest' });
  }
  $('originalView').onclick = () => activate(current, 'original');
  $('previewView').onclick = () => activate(current, 'preview');
  $('sourceView').onclick = () => activate(current, 'source');
  $('exportAlgorithm').onclick = async () => {
    const d = doc();
    if (d?.format !== 'algorithm' || tab().closing) return;
    let demo;
    try { demo = await canvas.exportDemo(); }
    catch(e) { return notice(e.message); }
    const file = await action({ action:'exportAlgorithm',documentId:d.documentId,opened:d.opened,demo }, $('exportAlgorithm'));
    if (file?.html) {
      const url = URL.createObjectURL(new Blob([file.html],{type:'text/html;charset=utf-8'}));
      const link = document.createElement('a');
      link.href=url;
      link.download='quicksort-step-' + demo.step + '.html';
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
    }
  };
  $('openFile').onclick = async () => {
    const known = new Set(state.documents.map(d => d.documentId));
    $('firstOpen').disabled = true;
    const next = await action({ action: 'open' }, $('openFile'));
    $('firstOpen').disabled = false;
    const added = next?.documents.find(d => !known.has(d.documentId));
    const id = added?.documentId ?? next?.selectedDocument;
    if (id && id !== current && tab(id)) activate(id);
  };
  $('firstOpen').onclick = () => $('openFile').click();
  $('saveSource').onclick = async () => {
    const t = tab(), id = current, draft = t.draft;
    if (!draft || t.saving || draft.base !== doc().version) return;
    t.saving = true;
    const next = await action({ action: 'edit', documentId: id, ...draft });
    t.saving = false;
    if (next && tab(id) === t && doc(id).text === draft.text) {
      // Typing can continue even while the previous draft is being saved.
      if (t.draft === draft) t.draft = null;
      else if (t.draft) t.draft.base = doc(id).version;
      // A new saved version needs a new CanvasRef, including in source view.
      if (id === current) {
        t.location = canvas.getLocation();
        const source = $('canvas').querySelector('textarea');
        const focused = source && source === document.activeElement;
        mount();
        if (source) {
          const nextSource = $('canvas').querySelector('textarea');
          if (focused) nextSource.focus({ preventScroll: true });
          nextSource.setSelectionRange(source.selectionStart, source.selectionEnd);
          nextSource.scrollTop = source.scrollTop;
        }
      }
    }
    controls();
  };
  $('discardDraft').onclick = () => {
    if (!confirm('放弃这份文件的未保存修改？')) return;
    tab().draft = null;
    mount();
    controls();
  };
  document.addEventListener('keydown', e => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's' && hasDraft()) {
      e.preventDefault();
      $('saveSource').click();
    }
  });
  window.addEventListener('beforeunload', (e) => {
    if (recovered.size || [...tabs.values()].some(unsaved)) {
      e.preventDefault();
      e.returnValue = '';
    }
  });

  function targetFor(q) {
    if (!q) return null;
    if (q.answerId) {
      const target = byId(q.answerId)?.target;
      return target?.whole ? null : target;
    }
    return q.range?.anchor;
  }
  function locked(id) {
    return jobs().filter(j => j.documentId === id && isBusy(j) && j.kind !== 'question' && j.target &&
      (j.kind !== 'act' || j.writeAccess === 'edit'))
      .map(j => j.target);
  }
  function revisionIssue(id, range) {
    if (hasDraft(id)) return '请先保存源码草稿。';
    if (!range) return '没有可写的原文选区，仍可提问。';
    if (locked(id).some(r => range.whole || r.whole || (r.start < range.end && r.end > range.start)))
      return '选区与未完成的修订重叠，仍可提问。';
    return '';
  }
  function continueAction() {
    const t = tab();
    return t && !t.study && t.view !== 'original' && !t.chat.whole && !t.quote?.answerId && !t.chat.refs.size &&
      /^(ok(?:ay)?|yes|好的?|可以|行|同意|确认|接受)[！!。.]?$/i.test(query.value.trim())
      ? doc()?.agent.continueId : null;
  }
  const teaching = createTeaching({ doc, tab, jobs, cards, post, activate, refresh, notice, scrollChat,
    memory:()=>state.tutorMemory, send:()=>send('ask') });
  function controls() {
    const d = doc(), t = tab(), q = t?.quote, whole = t?.composer.whole;
    for (const [id, item] of tabs) {
      item.el.setAttribute('aria-current', String(current === id));
      item.group.classList.toggle('current', current === id);
      item.close.disabled = !!item.closing;
      item.el.classList.toggle('changed', !!item.draft);
    }
    $('policy').value = state.policy;
    $('fileStatus').hidden = !d;
    $('canvas').hidden = !d || !!d.program;
    $('programs').hidden = !d?.program;
    $('programs').inert = !!t?.closing;
    $('noFile').hidden = !!d;
    const media = !!d?.mediaUrl, algorithm = !!d?.program, generic = d?.format === 'program';
    $('whole').closest('label').hidden = algorithm;
    $('exportAlgorithm').hidden = d?.format !== 'algorithm';
    $('exportAlgorithm').disabled = !t?.program?.state || !!t?.closing;
    query.placeholder = generic ? '询问程序状态，或描述希望执行的动作…' : algorithm ? '例如，用 Act「演示到下一次比较」或 Ask「为什么选这个枢轴？」' : '输入问题，或描述想做的操作…';
    $('docTools').hidden = !d || media || algorithm;
    $('policy').hidden = media || algorithm;
    $('actAccess').querySelector('[value=edit]').disabled = media;
    $('actAccess').querySelector('[value=edit]').hidden = media;
    $('actAccess').querySelector('[value=view]').textContent = generic ? '程序控制' : algorithm ? '动画控制' : media ? '播放控制' : '仅显示';
    const imageOnly = d?.format === 'pdf' && !d.text.trim();
    $('query').disabled = !d || !!t?.closing || imageOnly;
    $('canvas').inert = $('docTools').inert = !!t?.closing;
    $('whole').disabled = !d || media || algorithm || imageOnly || !!q?.answerId || t?.view === 'original';
    $('whole').checked = !!whole;
    $('references').hidden = state.documents.length < 2;
    $('quote').hidden = !q;
    const range = targetFor(q);
    if (d) {
      document.title = d.name + ' · dolphin';
      const pdf = d.format === 'pdf';
      $('originalView').hidden = !d.pdfRevised;
      $('originalView').setAttribute('aria-pressed', String(t.view === 'original'));
      $('previewView').textContent = pdf ? (d.pdfRevised ? '重排稿' : 'PDF 原件') : '预览';
      $('sourceView').hidden = imageOnly;
      $('sourceView').textContent = pdf ? '编辑正文' : '源码';
      $('previewView').setAttribute('aria-pressed', String(t.view === 'preview'));
      $('sourceView').setAttribute('aria-pressed', String(t.view === 'source'));
      $('version').textContent = 'v' + d.version;
      $('fileKind').textContent = pdf ? (t.view === 'original' ? 'PDF · 原件只读' : t.view === 'source' ? 'PDF · 提取正文' : 'PDF.js') : d.format.toUpperCase();
      $('saveNote').textContent = imageOnly ? '没有文字层 · 仅可阅读' : pdf ? (t.draft ? '预览显示已保存的版本' : '重排另存 · ' + d.output) : '修订自动写回 · 保留恢复副本';
      if (generic) {
        $('fileKind').textContent = d.program.name;
        $('saveNote').textContent = '独立程序 · 隔离运行';
      } else if (algorithm) {
        $('fileKind').textContent = '算法演示';
        $('saveNote').textContent = '原文件只读 · 另存可保留演示进度';
      } else if (media) {
        $('fileKind').textContent = d.format === 'video' ? '视频' : '音频';
        $('saveNote').textContent = '原件只读 · 批注另存为 ' + d.output + '.weiw.json';
      }
      $('saveNote').title = $('saveNote').textContent;
      $('saveSource').hidden = $('discardDraft').hidden = !t.draft;
      const conflict = t.draft && t.draft.base !== d.version;
      $('saveSource').disabled = !!conflict || !!t.saving;
      $('discardDraft').disabled = !!t.saving;
      $('dirtyLabel').textContent = conflict ? '有新版本，请复制草稿后核对' : t.draft ? '未保存' : '';
      $('scope').textContent = d.name + ' · ' + (whole ? '全文' : q?.answerId ? '引用回答' :
        generic ? '程序状态' : algorithm ? (q ? '当前选中项' : '当前步骤') : media ? (q?.range ? '已选时间段' : '当前播放位置') : q?.range ? '选区及附近' : q ? '只读选区' : '当前可见区域');
      $('scope').title = $('scope').textContent;
      $('welcome').querySelector('p').textContent = generic ? 'Ask 解释当前程序状态。Act 可以建议执行程序公开的动作。' : algorithm ?
        '点数组、代码或栈帧提问。用 Act 控制演示，点「采用动作」后执行。' : media ?
        '拖动时间轴选取片段，写下批注。Ask 可就时间信息提问，Act 可以控制播放或给选段加批注。' :
        'Ask 只回答问题。Act 可按授权定位、批注或改写。选中文字或勾选「全文」后，可设置 Act 的写入权限。';
      for (const example of $('welcome').querySelectorAll('[data-example]')) example.hidden = media || generic || example.hasAttribute('data-algorithm') !== algorithm;
      const count = t.chat.refs.size;
      $('references').querySelector('summary').textContent = '＋ 引用文件' + (count ? ' ('+count+')' : '');
      if (q) {
        $('locate').textContent = q.answerId ? (byId(q.answerId)?.modelLabel || 'Codex') + ' 回答 · 定位原文 ↗' : q.location.label + ' ↗';
        $('locate').disabled = q.answerId && !range;
        $('quoteText').textContent = q.text;
      }
      canvas?.highlight?.(t.draft ? null : range, t.draft ? [] : locked(current));
    } else {
      document.title = 'dolphin · 文件工作台';
      $('scope').textContent = '尚未打开文件';
    }
    const target = whole ? {whole:true} : range;
    const issue = revisionIssue(current, target);
    const mediaReady = !media || (!t.closing && activeActions.discover().length > 0);
    const canSend = (!algorithm || !!t?.program?.state) && mediaReady && !!d && !imageOnly && !t.closing && !hasDraft() && !!query.value.trim();
    const differentView = q?.answerId && byId(q.answerId)?.view !== t.view;
    const writable = !!target && !differentView && t.view !== 'original' && !imageOnly;
    const access = writable ? (whole ? t.wholeAccess : t.access) : 'view';
    $('actAccess').disabled = !writable;
    $('actAccess').value = access;
    $('submitChat').disabled = !canSend;
    const retry = continueAction();
    $('agentAction').textContent = retry ? 'Act 继续' : 'Act 执行';
    $('agentAction').disabled = !canSend || t?.view === 'original' || !!(q && !range && !media && !algorithm) || !!differentView || query.value.trim() === 'Revise:' ||
      (access === 'edit' && !!issue);
    showModel();
    panel.sync();
    tools.sync();
    canvas?.sync?.();
    $('useAnswer').hidden = media || algorithm || !q?.answerId;
    $('useAnswer').disabled = !!issue;
    $('hint').textContent = !d ? '打开文件后即可开始对话。' :
      imageOnly ? '这份 PDF 没有文字层，无法引用或修订。' :
      hasDraft() ? '请先保存或放弃当前文件的草稿。' :
      t.view === 'original' ? '对照原件时只能使用 Ask。' :
      generic ? '可用动作 · ' + (t.program.available.map(op=>d.program.actions[op].label).join('、') || '暂无') :
      algorithm ? 'Ask 解释当前步骤。Act 可控制回放、设置断点或监视变量。' :
      media ? '模型可见时间信息，不接收音视频内容。' :
      issue && (q && !range || access === 'edit') ? issue :
      differentView ? '若要使用 Act，请先切回该回答的原始视图。' :
      retry ? 'Act 继续上次请求，按本轮授权重新确认。Ask 仅提问。' :
      query.value.trimStart().startsWith('Revise:') ? 'Revise: + Enter 提交 Act 改写。点击 Ask 仍然只读。' :
      whole && access !== 'edit' ? '本轮可读全文，正文受保护。' :
      access === 'edit' && state.policy === 'never' ? 'Act 可直接写入正文。程序改写仍需确认。' :
      whole ? 'Act 可以改写全文。请核对确认策略。' :
      !target && d.agent.shared ? 'Ask 可读共享文件。Act 可写入共享目录，正文受保护。' :
      !target ? '选中文字或勾选「全文」后，可批注或改写。' :
      'Enter 提问，Ctrl / ⌘ + Enter 执行，Shift + Enter 换行。';
    teaching.sync();
  }
  function references() {
    const list = $('referenceList');
    list.replaceChildren();
    for (const other of state.documents) {
      if (other.documentId === current) continue;
      const t = tab(), label = node('label'), box = node('input');
      box.type = 'checkbox';
      box.value = other.documentId;
      box.disabled = !!other.program || !!other.mediaUrl || other.format === 'pdf' && !other.text.trim();
      box.checked = t.chat.refs.has(box.value);
      box.onchange = () => {
        if (box.checked) t.chat.refs.add(box.value);
        else t.chat.refs.delete(box.value);
        controls();
      };
      label.append(box, other.name + (other.mediaUrl || !!other.program ? ' · 无可引用正文' : ' · v' + other.version));
      list.append(label);
    }
  }
  document.addEventListener('click', e => {
    if (!$('references').contains(e.target)) $('references').open = false;
  });
  $('actAccess').onchange = () => {
    const t = tab();
    t[t.composer.whole ? 'wholeAccess' : 'access'] = $('actAccess').value;
    controls();
  };
  $('whole').onchange = () => {
    tab().composer.whole = $('whole').checked;
    tab().quote = null;
    controls();
  };
  $('dropQuote').onclick = () => { if (doc().program) activeActions.clearSelection(); tab().quote = null; controls(); };
  function targetLocation(target) {
    return {ref:canvas.ref, anchor:target.kind === 'timeRange' ? {timeMs:target.startMs} : target.start};
  }
  $('locate').onclick = () => {
    const q = tab().quote;
    canvas.reveal(q.answerId ? targetLocation(targetFor(q)) : q.location);
  };
  $('policy').onchange = () => action({ action:'policy', policy:$('policy').value }, $('policy'));
  query.oninput = () => {
    if (tab()) tab().composer.input = query.value;
    controls();
  };
  for (const example of document.querySelectorAll('[data-example]')) {
    example.onclick = () => {
      query.value = example.dataset.example;
      query.oninput();
      query.focus();
    };
  }

  function scrollChat() {
    const scroll = $('chatScroll');
    scroll.scrollTop = $('welcome').hidden && $('teachWelcome').hidden ? scroll.scrollHeight : 0;
  }
  function cite(job, text) {
    if (current !== job.documentId || tab()?.view === 'original') {
      activate(job.documentId, tab(job.documentId).view === 'original' ? 'preview' : undefined);
    }
    if (tab().study) teaching.switchMode(false);
    if (doc().program) activeActions.clearSelection();
    tab().quote = { answerId: job.id, text };
    tab().chat.whole = false;
    controls();
  }
  document.addEventListener('selectionchange', () => {
    const selection = getSelection();
    if (!selection?.rangeCount || selection.isCollapsed) return;
    const r = selection.getRangeAt(0);
    const reply = r.startContainer.parentElement?.closest('.reply');
    if (!reply || !reply.contains(r.endContainer) || !r.toString().trim()) return;
    const j = byId(reply.dataset.id);
    if (j && !tab()?.study) cite(j, r.toString());
  });
  function progress(j) {
    const elapsed = Math.max(0, Math.floor((Date.now() - Date.parse(j.time))/1000)) || 0;
    const phase = $('connection').classList.contains('lost') ? '已断开，等待重新连接' :
      j.phase || (j.status === 'queued' ? '已排队' : '正在处理');
    return ($('connection').classList.contains('lost') ? '' : '处理中 · ') + phase + ' · ' + elapsed + ' 秒';
  }
  setInterval(() => {
    for (const j of [...state.jobs, ...pending.values()]) {
      const bar = cards.get(j.id)?.querySelector('.progress');
      if (bar) bar.textContent = progress(j);
    }
  }, 1000);
  const fileLinks = createFileLinks({node, button, post, notice});
  const isConversation = j => ['question','act','revision'].includes(j.kind);
  const messagesUI = createMessageTools({
    messages: () => state.chat.filter(j=>isConversation(j) && teaching.filter(j)).flatMap(j => {
      const d = doc(j.documentId);
      return ['user','assistant'].map(role => ({
        key:j.id+':'+role, messageId:j.id, role, kind:j.teach?'teach':j.kind, time:j.time,
        documentId:d.documentId, opened:d.opened, file:d.name,
        modelLabel:j.modelLabel,
        text:role==='user'?j.instruction:j.answer,
        quote:role==='user'?j.quote:undefined,
        revision:j.messageEdits?.[role]?.revision ?? 0, edited:!!j.messageEdits?.[role]?.edited,
      }));
    }),
    save: ({messageId, role, documentId, opened, revision}, text) =>
      post({action:'editMessage', messageId, role, documentId, opened, revision, text})
  });
  function makeCard(j, saved) {
    const article = node('article'), meta = node('div', 'meta');
    const d = doc(j.documentId);
    const kind = { question:'Ask 提问', act:'Act 执行', revision:'修订', replace:'替换', canvas:'编辑' };
    meta.append(button(d.name, 'job-file', () => {
      activate(j.documentId, tab(j.documentId).view === 'original' ? 'preview' : undefined);
      const target = byId(j.id)?.target;
      if (target && !hasDraft()) canvas.reveal(targetLocation(target));
    }), j.teach ? '教 Agent · '+teaching.names[j.teach.stage] : j.suggestAction && j.kind !== 'act' ? '动作' : kind[j.kind], node('time','',stamp(j.time)));
    if (['question','revision','act'].includes(j.kind))
      meta.append(button('日志','job-log',() => panel.openLog(j.id,j.documentId)));
    article.append(meta, node('div','network-use'));
    if (j.refs?.length) article.append(node('small', '', '引用 · ' + j.refs.join('、')));
    if (j.quote) article.append(node('blockquote', '', j.quote));
    const editable = j.status==='done' && isConversation(j);
    const prompt = node('div','prompt',j.instruction);
    if (editable) {
      const row = node('div','mt-question');
      row.append(prompt);
      messagesUI.attach(row,j.id+':user','user');
      article.append(row);
    } else article.append(prompt);
    fileLinks.append(article,j,d.opened);
    const actions = node('div','actions');
    if (j.status === 'error') {
      article.append(node('div','error',j.error));
      actions.append(button('关闭','',() => action({action:'dismiss', job:j.id})));
    } else if (j.status === 'preview') {
      article.append(node('div','result','等待确认 · 正文尚未写入'));
      actions.append(button('查看改动','reviewChange', () => showReview(j)));
    } else if (j.status !== 'done') {
      article.append(node('div','result progress', progress(j)));
    } else {
      const header = node('div','mt-reply-heading');
      const model = j.modelLabel || 'Codex';
      const result = j.version != null ? '已写入 · v' + j.version : j.teach ? teaching.speaker(j) : '';
      header.append(node('div','result', result ? result + (isConversation(j) ? ' · ' + model : '') : model));
      if (editable) messagesUI.attach(header,j.id+':assistant');
      article.append(header);
      const reply = node('div', ['replace','canvas'].includes(j.kind) ? 'prompt' : 'reply', j.answer);
      reply.dataset.id = j.id;
      article.append(reply);
      if (j.warning) article.append(node('div', 'error', j.warning));
      if (j.suggestion) tools.suggestion(article, actions, j);
      else if (j.suggestAction && !j.sharedWrites?.length && (!j.operation || j.operation === 'none')) {
        article.append(node('small','no-action','未生成可执行动作 · 未写入'));
        actions.append(button('重新填写动作','',() => {
          if (tab(j.documentId).chat.input) return notice('请先处理输入框中的草稿。');
          if (j.documentId !== current) activate(j.documentId);
          if (tab().study) teaching.switchMode(false);
          query.value = byId(j.continued)?.instruction || j.instruction;
          query.oninput();
          query.focus();
        }));
      }
      if (j.teach) teaching.attach(article, actions, j, saved);
      else if (!j.suggestAction && !['replace','canvas'].includes(j.kind)) {
        const use = button('用完整回答替换原文','wholeAnswer', () => editAnswer(byId(j.id),j.answer));
        if (!d.mediaUrl && !d.program) actions.append(use);
        actions.append(button('引用回答','citeAnswer',() => {
          cite(byId(j.id),j.answer);
          query.focus();
        }));
      }
    }
    article.append(actions);
    return article;
  }
  function chat() {
    const messages = $('messages'), scroll = $('chatScroll');
    const nearEnd = scroll.scrollHeight-scroll.scrollTop-scroll.clientHeight < 60;
    const entries = jobs().sort((a,b) => a.time.localeCompare(b.time));
    $('welcome').hidden = !doc() || !!entries.length;
    teaching.welcome(entries);
    const connections = new Map();
    for (const d of state.documents) {
      for (const edge of d.learning.edges) {
        if (edge.messageId) connections.set(edge.messageId,edge);
      }
    }
    const seen = new Set();
    let prev = null;
    for (const j of entries) {
      seen.add(j.id);
      let el = cards.get(j.id);
      const opened = String(doc(j.documentId).opened);
      const writes = String(j.sharedWrites?.length || 0);
      const saved = j.teach && connections.get(j.id);
      const edits = JSON.stringify([j.messageEdits, saved?.from, saved?.relation, saved?.to]);
      if (!el || el.dataset.stage !== j.status || el.dataset.opened !== opened || el.dataset.writes !== writes || el.dataset.edits !== edits) {
        const fresh = makeCard(j, saved);
        fresh.dataset.edits = edits;
        fresh.dataset.stage = j.status;
        fresh.dataset.writes = writes;
        fresh.dataset.opened = opened;
        if (el) el.replaceWith(fresh);
        cards.set(j.id,fresh);
        el = fresh;
      }
      el.hidden=!teaching.filter(j);
      if (el.querySelector('.progress')) el.querySelector('.progress').textContent = progress(j);
      el.querySelector('.job-file').textContent = doc(j.documentId).name;
      panel.showUsage(el.querySelector('.network-use'),j.networkUsed,j.id,j.documentId);
      const adopt = el.querySelector('.adoptAction');
      if (adopt) {
        tools.updateSuggestion(adopt,j);
        if (j.warning && !el.querySelector('.error')) el.append(node('div','error',j.warning));
      }
      const use = el.querySelector('.wholeAnswer');
      if (use) {
        const issue = revisionIssue(j.documentId, j.target?.whole ? null : j.target);
        use.disabled = !!issue;
        use.title = issue || '可先编辑回答';
      }
      const next = prev ? prev.nextSibling : messages.firstChild;
      if (next !== el) messages.insertBefore(el,next);
      prev = el;
    }
    for (const [id, el] of cards) if (!seen.has(id)) {
      el.remove();
      cards.delete(id);
    }
    messagesUI.sync();
    if (nearEnd && !getSelection()?.toString()) scrollChat();
  }
  function refresh() {
    controls();
    references();
    chat();
  }
  async function send(mode) {
    const id = current, t = tab(), d = doc();
    if (!d || t.closing || hasDraft()) return;
    const draft = t.composer, {quote:q, whole} = draft;
    if (q && !q.answerId && (q.ref.documentId !== id || q.ref.version !== d.version)) {
      t.quote = null;
      controls();
      return notice('文件已更新，请重新选择原文。');
    }
    const lesson = t.study ? teaching.request(t) : null;
    if (lesson && $('submitChat').disabled) return;
    if (lesson && mode !== 'ask') return notice('讲解时不会执行文档操作。');
    const act = mode === 'act', message = query.value.trim();
    const continueId = act ? continueAction() : null;
    const writeAccess = act ? $('actAccess').value : 'view';
    const target = whole ? {start:0, end:Array.from(d.text).length, whole:true} : targetFor(q);
    if (!message) return;
    if (writeAccess === 'edit' && revisionIssue(id, target)) return notice(revisionIssue(id, target));
    const refs = [...draft.refs].map(documentId => ({
      documentId, version:doc(documentId).version, opened:doc(documentId).opened,
    }));
    if (refs.some(r => hasDraft(r.documentId))) return notice('引用文件有草稿，请先保存。');
    const body = {
      action:'send', mode, model:d.agent.model, writeAccess, continueId, documentId:id, opened:d.opened, job:crypto.randomUUID(), base:d.version, message,
      view:t.view, refs, scope:whole ? 'document' : q ? 'selection' : 'visible', selection:null,
    };
    if (lesson) body.teach = lesson;
    if (d.program) {
      body.scope = 'visible';
      body[d.format] = canvas.stateForAgent();
      body.available = activeActions.discover();
    } else if (d.mediaUrl) {
      try { body.media = canvas.stateForAgent(); }
      catch(e) { return notice(e.message); }
    } else if (act && t.view === 'preview') {
      const hidden = activeActions.hiddenRanges();
      const overlap = target && !target.whole && hidden.some(({anchor:r}) =>
        r.start < target.end && r.end > target.start);
      body.maskState = overlap ? 'overlap' : hidden.length ? 'elsewhere' : 'empty';
    }
    if (q?.answerId) {
      body.answerId = q.answerId;
      body.answerQuote = q.text;
    } else if (d.mediaUrl && q) {
      body.selection = { startMs:target.startMs, endMs:target.endMs };
    } else if (q && !d.program) {
      body.selection = { ...q.range?.anchor, text:q.text, surroundings:q.surroundings };
    } else if (!whole && !d.program && !body.media) {
      const view = canvas, input = query.value;
      let visible;
      try { visible = await view.read('visible','text'); }
      catch { if (canvas === view) notice('本页无法读取，请切换视图重试。'); return; }
      if (canvas !== view || current !== id || doc()?.version !== body.base || t.composer !== draft || draft.quote || draft.whole || query.value !== input) return;
      if (!visible.text.trim()) return notice('请先选中要讨论的正文。');
      body.visible = visible.text;
    }
    if (tab(id) !== t || t.closing || refs.some(r => doc(r.documentId)?.opened !== r.opened)) return;
    if (lesson ? (!t.study || t.stage!==lesson.stage || t.lesson!==lesson.lesson) : t.study) return;
    if (lesson && $('submitChat').disabled) return;
    const restore = {...draft};
    let teach;
    if (lesson) {
      if (byId(lesson.lesson)?.status==='error') lesson.lesson='';
      t.lesson=lesson.lesson || body.job;
      teach={...lesson,lesson:t.lesson};
      teaching.submitted(body.job,t);
      t.stage='explain';
    }
    pending.set(body.job, {id:body.job, time:new Date().toISOString(), documentId:id, instruction:message,
      teach, model:d.agent.model, modelLabel:d.agent.modelLabel, status:'queued', suggestAction:act, writeAccess, kind:act ? 'act':'question', target, quote:q?.text, refs:refs.map(r => doc(r.documentId).name)});
    Object.assign(draft, newComposer());
    if ((d.mediaUrl || d.program) && !q?.answerId) draft.quote = q;
    query.value = '';
    getSelection()?.removeAllRanges();
    refresh();
    scrollChat();
    const accepted = await action(body);
    pending.delete(body.job);
    if (!accepted && lesson && t.lesson===teach.lesson) {
      t.lesson=lesson.lesson;
      if (!draft.input && t.stage==='explain') t.stage=lesson.stage;
    }
    if (!accepted && tab(id) === t && !draft.input && (!draft.quote || draft.quote === q) && !draft.whole && !draft.refs.size) {
      for (const r of refs) if (doc(r.documentId)?.opened !== r.opened) restore.refs.delete(r.documentId);
      if (hasDraft(id) || t.view !== body.view || (q?.ref && q.ref.version !== doc(id).version) ||
          (q?.answerId && !byId(q.answerId)?.answer?.includes(q.text))) restore.quote = null;
      if (t.view === 'original') restore.whole = false;
      Object.assign(draft,restore);
      if (current === id && t.composer === draft) query.value = draft.input;
    }
    refresh();
  }
  $('submitChat').onclick = () => send('ask');
  $('agentAction').onclick = () => send('act');
  query.onkeydown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
      e.preventDefault();
      if (tab()?.study) { $('submitChat').click(); return; }
      const revise = query.value.trimStart().startsWith('Revise:');
      if (revise && $('actAccess').value !== 'edit') return notice('改写需要选择原文或全文，并允许 Act 改正文。');
      $(revise || e.ctrlKey || e.metaKey ? 'agentAction' : 'submitChat').click();
    }
  };

  for (const el of document.querySelectorAll('[data-close]')) el.onclick = () => el.closest('dialog').close();
  function editAnswer(j,text) {
    const d = doc(j.documentId);
    if (!j.target || j.target.whole || hasDraft(j.documentId)) return notice('请先核对原文选区和草稿。');
    answer = j;
    $('answerName').textContent = d.name + ' · v' + d.version + (j.view === 'source' ? ' · 源码' : ' · 预览');
    $('answerOriginal').textContent = Array.from(d.text).slice(j.target.start, j.target.end).join('');
    $('answerDraft').value = text;
    $('answerDialog').showModal();
  }
  $('useAnswer').onclick = () => editAnswer(byId(tab().quote.answerId),tab().quote.text);
  $('applyAnswer').onclick = async () => {
    const j = answer, text = $('answerDraft').value;
    if (!text.trim()) return $('answerDraft').focus();
    const next = await action({action:'replace', job:crypto.randomUUID(), answerId:j.id,
      documentId:j.documentId, text}, $('applyAnswer'));
    if ($('answerDialog').open) $('answerDialog').close();
    if (next && tab(j.documentId)?.chat.quote?.answerId === j.id) tab(j.documentId).chat.quote = null;
    controls();
  };

  function showReview(j) {
    review = j;
    const scopes = {selection:'选区', nearby:'含选区外文字',document:'整篇文档'};
    $('reviewName').textContent = doc(j.documentId).name + ' · ' + scopes[j.preview.scope] + ' · 确认后自动保存';
    const a = Array.from(j.preview.before), b = Array.from(j.preview.after);
    let i = 0, k = 0;
    while (i < Math.min(a.length,b.length) && a[i] === b[i]) i++;
    while (k < Math.min(a.length,b.length)-i && a[a.length-1-k] === b[b.length-1-k]) k++;
    for (const [el,words] of [[$('before'),a],[$('after'),b]]) {
      el.replaceChildren(words.slice(0,i).join(''),node('mark','',words.slice(i,words.length-k).join('')),
        words.slice(words.length-k).join(''));
    }
    $('reviewDialog').showModal();
    for (const el of [$('before'),$('after')]) el.querySelector('mark').scrollIntoView({block:'nearest'});
  }
  for (const [id,op] of [['approve','confirm'],['discard','discard']]) {
    $(id).onclick = () => {
      $('reviewDialog').close();
      if (op === 'confirm' && hasDraft(review.documentId)) return notice('请先处理目标文件的源码草稿。');
      action({action:op, job:review.id});
    };
  }
  $('history').onclick = () => {
    const d = doc(), list = $('versionHistory');
    $('historyDialog').dataset.documentId = d.documentId;
    $('historyName').textContent = d.name + ' · 恢复后会生成新版本并自动保存。';
    list.replaceChildren();
    const labels = {initial:'打开文件',edit:'手动编辑',revision:'AI 修订',act:'Act 改写',replace:'回答替换',canvas:'工具编辑',restore:'恢复'};
    for (const item of [...d.history].reverse()) {
      const row = node('div');
      row.append(node('strong','','v'+item.version),labels[item.kind] || item.kind,node('small','',stamp(item.time)));
      if (d.version !== item.version) {
        const restore = button('恢复此版','',() => {
          if (!confirm('将 ' + d.name + ' 恢复至 v' + item.version + ' 并自动写入？')) return;
          $('historyDialog').close();
          action({action:'restore', documentId:d.documentId, base:d.version, version:item.version});
        });
        restore.dataset.version = item.version;
        restore.disabled = hasDraft();
        row.append(restore);
      }
      list.append(row);
    }
    $('historyDialog').showModal();
  };

  const host = { $, doc, tab, post, controls, refresh, activate, notice, byId, node, button,
    root:$('canvas'), colors:canvasColors, canvas:() => canvas, actions:() => activeActions };
  const panel = createAgentPanel({ $, doc, tab, post, notice, token });
  const tools = createCanvasTools(host);
  Object.defineProperty(window, 'canvasActions', { get:host.actions });
  setupTabs();
  mount();
  refresh();
  scrollChat();
  setTimeout(poll, 400);
})();
