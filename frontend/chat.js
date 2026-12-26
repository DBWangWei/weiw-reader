(() => {
  'use strict';
  const { canvas, bridge } = window.workshop;
  let data = window.workshop.state;
  const token = data.token,
    online = Boolean(token && ['http:', 'https:'].includes(location.protocol));
  const get = (id) => document.getElementById(id),
    doc = document.documentElement,
    box = get('query');
  const mobile = matchMedia('(max-width:850px)');
  const btn = (txt, cls, run) => {
    const b = node('button', cls, txt);
    b.type = 'button';
    b.onclick = run;
    return b;
  };
  function node(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text !== undefined) el.textContent = text;
    return el;
  }
  const pressed = (key, value) => get(key).setAttribute('aria-pressed', String(value));
  const mode = () => box.value.trimStart().startsWith('Revise:');
  const fmt = (stamp) =>
    new Date(stamp).toLocaleString('zh-CN', {
      month: '2-digit',
      day: '2-digit',
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit',
      hour12: false,
    });
  const active = () => doc.classList.contains('dockOn');
  let quote = null,
    history = false;
  const notify = (msg) => {
    get('chatError').textContent = msg;
    get('chatError').hidden = !msg;
  };
  function setDock(open) {
    doc.classList.toggle('dockOn', open);
    pressed('openDock', open);
    get('quickQuote').hidden = true;
    dispatchEvent(new Event('resize'));
  }
  function tab(toHistory) {
    history = toHistory;
    get('revisions').hidden = !history;
    get('conversation').hidden = history;
    get('compose').hidden = history || !online;
    pressed('chatTab', !history);
    pressed('historyTab', history);
    if (!history) get('conversation').scrollTop = get('conversation').scrollHeight;
  }
  // Pending jobs lock their original spans even before the first server response.
  const outgoing = new Map(),
    cards = new Map();
  let scheduled,
    polling = false,
    detached = false,
    drag = null,
    deferred = null;
  // The API uses Unicode code points. DOM Range offsets use UTF-16 code units.
  const len = (s) => Array.from(s).length;
  const mapped = (q) =>
    q?.answerRef ? data.chat[q.answerRef.index]?.target ?? null : bridge.resolve(q);
  function allJobs() {
    const seen = new Set([...(data.chat || []), ...(data.jobs || [])].map((j) => j.request.job));
    const jobs = [...(data.jobs || [])];
    for (const [id, j] of outgoing) if (!seen.has(id)) jobs.push(j);
    return jobs;
  }
  const activeJobs = () => allJobs().filter((j) => j.status !== 'error');
  const locks = () =>
    activeJobs()
      .filter((j) => j.kind === 'revision')
      .flatMap((j) => j.locked ?? mapped(j.source) ?? []);
  const speaker = (request) => request.modelLabel || 'Codex';
  const picker = online ? node('select') : null;
  if (online) {
    get('copilot').setAttribute('aria-label', '对话与修订');
    get('openDock').title = '对话与修订';
    get('openDock').setAttribute('aria-label', '对话与修订');
    picker.id = 'slideModel';
    picker.setAttribute('aria-label', '对话模型');
    picker.setAttribute('aria-describedby', 'slideModelHelp');
    picker.title = '对话模型 · 仅对当前讲稿生效';
    for (const { id, label } of data.models) picker.add(new Option(label, id));
    get('submitChat').before(picker);
    picker.onchange = async () => {
      picker.disabled = true;
      controls();
      try {
        await run({ action: 'setModel', model: picker.value, previousModel: data.model });
      } finally {
        picker.disabled = false;
        syncModel();
        controls();
        if (document.activeElement === document.body) picker.focus({ preventScroll: true });
      }
    };
  }
  function syncModel() {
    if (!online || picker.disabled) return;
    for (const [i, model] of data.models.entries()) picker.options[i].disabled = !model.available;
    picker.value = data.model || '';
    get('chatBrand').textContent = data.modelLabel || '请选择模型';
    const current = picker.selectedOptions[0],
      help = get('slideModelHelp');
    picker.setAttribute('aria-invalid', String(!current || current.disabled));
    help.classList.toggle('caution', !current || current.disabled);
    const hint = !current
      ? '无法读取此讲稿的模型设置，请重新选择对话模型。'
      : current.disabled
        ? '请设置 DEEPSEEK_API_KEY 后重启，或选择 Codex。'
        : '将问题、引用及关联问答、相关页、同模型近 5 条对话节选和生效偏好发给 ' +
          data.modelLabel + '，可能产生 API 费用。' +
          (data.models.some((m) => !m.available) ? '使用 DeepSeek 需设置 DEEPSEEK_API_KEY 后重启。' : '');
    if (help.textContent !== hint) help.textContent = hint;
  }
  const { targetProblem } = bridge;
  function controls() {
    const rev = mode(),
      msg = box.value.trim(),
      fromReply = !!quote?.answerRef;
    const problem = quote ? targetProblem(mapped(quote), locks()) : '请先选中需要修订的原文。';
    const blocked = !!(quote && problem);
    const ready = online && !picker.disabled && picker.selectedOptions[0]?.disabled === false;
    get('submitChat').disabled = !ready || !msg || (rev && (!msg.slice(7).trim() || !!problem));
    get('revMode').disabled = !ready || blocked;
    get('revMode').title = blocked ? problem : '加上 Revise: 并立即提交修订';
    get('useAnswer').hidden = !fromReply;
    get('useAnswer').disabled = !!problem;
    get('useAnswer').title = problem || '将所选回答原样写入正文，可撤销';
    get('docUndo').disabled = !data.canUndo;
    get('docRedo').disabled = !data.canRedo;
    get('version').textContent = 'v' + data.version;
    get('footHint').textContent =
      blocked || (rev && !quote)
        ? problem
        : rev
          ? '按 Enter 提交修订，Shift + Enter 换行。'
          : fromReply
            ? '输入问题追问，或直接用选段替换原文。'
            : quote
              ? 'Enter 提问，点击「修订」直接提交修改。'
              : '可选取正文或回答中的文字。Shift + Enter 换行。';
    get('footHint').classList.toggle('caution', blocked);
    pressed('askMode', !rev);
    pressed('revMode', rev);
    get('submitChat').title = rev ? '提交修订 (Enter)' : '发送问题 (Enter)';
    const count = activeJobs().length;
    get('working').hidden = !count;
    if (count) get('working').textContent = count + ' 项处理中 · 可继续提问或修订其他选段';
  }
  function paint() {
    if (!window.CSS?.highlights || !window.Highlight) return;
    const ranges = bridge.highlightRanges;
    function set(name, arr) {
      if (arr.length) CSS.highlights.set(name, new Highlight(...arr));
      else CSS.highlights.delete(name);
    }
    const target = ranges(mapped(quote) || []);
    set('pending-revisions', ranges(locks()));
    if (quote?.answerRef) {
      const a = quote.answerRef,
        reply = get('messages').querySelector('.reply[data-index="' + a.index + '"]');
      const range = textRange(reply, a);
      if (range) target.push(range);
    }
    set('quoted-passage', target);
  }
  function displayQuote(q) {
    quote = q;
    get('quickQuote').hidden = true;
    get('quotation').hidden = !q;
    if (q) {
      const ans = q.answerRef && data.chat[q.answerRef.index];
      get('locate').textContent = ans
        ? bridge.requestLabel(ans.request) + ' · ' + speaker(ans.request) + ' 回答'
        : bridge.selectionLabel(q);
      get('quoteText').textContent = q.text;
      get('quoteText').scrollTop = 0;
      const original = get('originalQuote');
      original.hidden = !ans?.sourceText;
      original.textContent = ans?.sourceText ? '原文　' + ans.sourceText : '';
      original.title = ans?.sourceText || '';
    }
    controls();
    paint();
  }
  function clear() {
    displayQuote(null);
    getSelection()?.removeAllRanges();
  }
  const ignoreSelection = () =>
    !online || drag !== null || !!document.querySelector('dialog[open]');
  const answerRevision = (index) => data.chat[index]?.messageEdits?.assistant?.revision ?? 0;
  function answerSelection() {
    if (ignoreSelection()) return;
    const s = getSelection();
    if (!s?.rangeCount || s.isCollapsed) {
      get('quickQuote').hidden = true;
      return;
    }
    const r = s.getRangeAt(0);
    const parent = (n) => (n.nodeType === 1 ? n : n.parentElement);
    const reply = parent(r.startContainer)?.closest('.reply[data-index]');
    if (reply && reply.contains(r.endContainer)) {
      const text = r.toString();
      if (!text.trim()) return;
      const index = Number(reply.dataset.index);
      displayQuote({ text, answerRef: { index, revision: answerRevision(index), ...textOffsets(reply, r) } });
      const pane = get('conversation'),
        bounds = pane.getBoundingClientRect(),
        rect = r.getBoundingClientRect();
      if (rect.bottom > bounds.bottom)
        pane.scrollTop += Math.min(rect.bottom - bounds.bottom + 10, Math.max(0, rect.top - bounds.top - 8));
      notify('');
      return;
    }
    if (bridge.contains(r.startContainer) && bridge.contains(r.endContainer)) return;
    if (!get('copilot').contains(r.startContainer) && !get('copilot').contains(r.endContainer))
      displayQuote(null);
    else if (reply || parent(r.endContainer)?.closest('.reply[data-index]')) {
      displayQuote(null);
      notify('请在同一条回答内选择文字。');
    }
  }
  function canvasSelection() {
    if (ignoreSelection()) return;
    const selected = canvas.getSelection();
    if (!selected) {
      displayQuote(null);
      if (active()) notify('请选中可引用的标题或正文。');
      return;
    }
    displayQuote(selected);
    if (active()) {
      if (history) tab(false);
      notify('');
    } else {
      const rect = bridge.quoteRect?.();
      if (!rect) return;
      const button = get('quickQuote');
      button.hidden = false;
      button.style.top = Math.max(6, Math.min(innerHeight - 54, rect.bottom + 10)) + 'px';
      button.style.left = Math.max(8, Math.min(innerWidth - 140, rect.left)) + 'px';
    }
  }
  document.addEventListener('selectionchange', answerSelection);
  canvas.onSelectionChange(canvasSelection);
  // Avoid shrinking the chat viewport or replacing nodes during a mouse drag.
  document.addEventListener(
    'pointerdown',
    (e) => {
      if (e.button === 0 && (bridge.contains(e.target) || e.target.closest('#messages .reply'))) drag = e.pointerId;
    },
    true,
  );
  function release(e) {
    if (drag === null || (e.pointerId != null && drag !== e.pointerId)) return;
    drag = null;
    if (e.type === 'pointerup') {
      if (bridge.hasSelection()) canvasSelection();
      else answerSelection();
    }
    const next = deferred;
    deferred = null;
    if (next) accept(next);
  }
  for (const name of ['pointerup', 'pointercancel', 'blur']) window.addEventListener(name, release);

  function diff(before, after) {
    const a = Array.from(before),
      b = Array.from(after);
    let i = 0,
      k = 0;
    while (i < Math.min(a.length, b.length) && a[i] === b[i]) i++;
    while (k < Math.min(a.length, b.length) - i && a[a.length - k - 1] === b[b.length - k - 1]) k++;
    const div = node('div');
    for (const [words, label, tag] of [
      [a, '原文', 'del'],
      [b, '改后', 'ins'],
    ]) {
      const line = node('div', 'line');
      line.append(
        words.slice(0, i).join(''),
        node(tag, '', words.slice(i, words.length - k).join('') || (!words.length ? '（空）' : '')),
        words.slice(words.length - k).join(''),
      );
      div.append(node('div', 'diffTitle', label), line);
    }
    return div;
  }
  function changes(v, open = false) {
    const d = node('details', 'diff');
    d.open = open;
    d.append(node('summary', '', '查看改动 · ' + v.changes.length + ' 处'));
    for (const c of v.changes) {
      const location = bridge.changeLocation(c);
      d.append(
        btn(location.label + ' ↗', 'loc', () => {
          if (mobile.matches) setDock(false);
          canvas.reveal(location, { flash: true });
        }),
        diff(c.before, c.after),
      );
    }
    return d;
  }
  // The editor uses a separate draft. The composer and quoted text can belong to another question.
  const answerDialog = get('answerDialog'),
    answerDraft = get('answerDraft');
  let editingAnswer = null;
  function fullReference(index) {
    const item = data.chat[index];
    return {
      answerRef: { index, revision: answerRevision(index), start: 0, end: len(item.answer) },
      text: item.answer,
    };
  }
  function answerActions(index) {
    const area = node('div', 'answerActions'),
      note = node('div', 'answerReason quiet');
    note.id = 'answerReason' + index;
    const use = btn('用完整回答替换原文', 'wholeAnswer', () => openAnswer(index));
    use.dataset.index = index;
    use.setAttribute('aria-haspopup', 'dialog');
    use.setAttribute('aria-describedby', note.id);
    const cite = btn('引用全文', 'citeAnswer', () => {
      getSelection()?.removeAllRanges();
      displayQuote(fullReference(index));
      notify('');
      box.focus({ preventScroll: true });
    });
    cite.title = '将完整回答引用到输入框，继续追问或请求修订';
    if (len(data.chat[index].answer) > 18000) {
      cite.disabled = true;
      cite.title = '请选择回答中不超过 18,000 字的片段。';
    }
    area.append(use, cite, note);
    return area;
  }
  function syncAnswerActions() {
    const pending = locks(),
      last = data.history?.[data.version];
    for (const button of get('messages').querySelectorAll('.wholeAnswer')) {
      const index = Number(button.dataset.index),
        item = data.chat[index];
      const note = get('answerReason' + index),
        problem = item.answer.length > 18000 && len(item.answer) > 18000
          ? '请选择回答中不超过 18,000 字的片段。'
          : targetProblem(item.target, pending);
      const applied = !item.target && last?.request.direct && last.request.answerRef?.index === index;
      const status = applied ? '已替换原文 · v' + last.version : problem;
      button.disabled = !!problem;
      button.title = status || '可先编辑回答，再确认替换';
      note.hidden = !status;
      if (note.textContent !== status) note.textContent = status;
    }
    updateAnswerEditor();
  }
  function openAnswer(index) {
    const item = data.chat[index];
    if (!online || answerDialog.open || targetProblem(item.target, locks())) return;
    editingAnswer = { index, source: fullReference(index), saving: false, error: '' };
    get('answerPage').textContent = bridge.label(item.target);
    get('answerOriginal').textContent = item.sourceText;
    answerDraft.value = item.answer;
    editingAnswer.initial = answerDraft.value;
    updateAnswerEditor();
    answerDialog.showModal();
    answerDraft.focus({ preventScroll: true });
    answerDraft.setSelectionRange(0, 0);
    get('answerOriginal').scrollTop = answerDraft.scrollTop = answerDialog.scrollTop = 0;
  }
  function updateAnswerEditor() {
    if (!editingAnswer) return;
    const { index, initial, saving, error } = editingAnswer,
      item = data.chat[index],
      value = answerDraft.value;
    const size = len(value);
    const issue =
      (editingAnswer.source.answerRef.revision !== answerRevision(index) && '回答已编辑，请重新打开替换预览。') ||
      targetProblem(item.target, locks()) ||
      (!value.trim()
        ? '请输入替换内容。'
        : size > 18000
          ? '替换内容不能超过 18,000 字。'
          : value === item.sourceText
            ? '替换内容与原文相同。'
            : '');
    get('answerCount').textContent = size.toLocaleString('zh-CN') + ' 字';
    get('answerNotice').textContent = issue || error;
    get('answerNotice').hidden = !(issue || error);
    get('resetAnswer').disabled = saving || value === initial;
    get('cancelAnswer').disabled = saving;
    get('applyAnswer').disabled = saving || !!issue;
    get('applyAnswer').textContent = saving ? '正在保存…' : '确认替换';
    answerDraft.readOnly = saving;
  }
  function closeAnswer() {
    editingAnswer = null;
    answerDialog.close();
    answerDraft.value = '';
    get('answerOriginal').textContent = '';
  }
  async function applyAnswer() {
    updateAnswerEditor();
    if (!editingAnswer || get('applyAnswer').disabled) return;
    const edit = editingAnswer,
      source = edit.source;
    const replacementText = answerDraft.value === edit.initial ? source.text : answerDraft.value;
    edit.saving = true;
    edit.error = '';
    updateAnswerEditor();
    try {
      const next = await postAction({
        action: 'replace',
        job: crypto.randomUUID(),
        answerRef: source.answerRef,
        selectedAnswer: source.text,
        replacementText,
      });
      notify('');
      closeAnswer();
      accept(next);
    } catch (err) {
      edit.saving = false;
      edit.error = err instanceof TypeError ? offlineMsg : err.message;
      updateAnswerEditor();
    } finally {
      schedule(80);
    }
  }
  answerDraft.oninput = () => {
    editingAnswer.error = '';
    updateAnswerEditor();
  };
  get('resetAnswer').onclick = () => {
    answerDraft.value = editingAnswer.initial;
    answerDraft.scrollTop = 0;
    answerDraft.focus();
    answerDraft.setSelectionRange(0, 0);
    answerDraft.oninput();
  };
  get('cancelAnswer').onclick = closeAnswer;
  get('applyAnswer').onclick = applyAnswer;
  answerDialog.oncancel = (e) => {
    e.preventDefault();
    if (!editingAnswer?.saving) closeAnswer();
  };
  answerDialog.addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (!e.isComposing && e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
      e.preventDefault();
      applyAnswer();
    }
  });

  const syncPrefs = bindReaderPreferences({
    get,
    node,
    btn,
    len,
    online,
    postAction,
    accept,
    schedule,
    getPreferences: () => data.preferences,
  });

  // The journal appends in completion order. Keep its original index as the key
  // while listing the question/answer pairs in the same order as the chat pane.
  function orderedEntries(includeJobs = false) {
    const entries = (data.chat || []).map((item, index) => ({ ...item, index }));
    if (includeJobs) entries.push(...allJobs());
    return entries.sort(
      (a, b) =>
        (a.request.order ?? (a.index != null ? 0 : Infinity)) -
        (b.request.order ?? (b.index != null ? 0 : Infinity)),
    );
  }
  const messageKey = (index, role) => index + ':' + role;
  function messages() {
    return orderedEntries().flatMap(({ index, kind, request, answer, time, messageEdits }) => {
      if (request.direct) return [];
      return ['user', 'assistant'].map((role) => ({
        key: messageKey(index, role), index, role, kind,
        modelLabel: speaker(request),
        file: data.fileName, time: request.sent || time,
        text: role === 'user' ? request.message : answer,
        quote: role === 'user' ? request.quote : undefined,
        edited: !!messageEdits?.[role]?.edited,
        revision: messageEdits?.[role]?.revision ?? 0,
      }));
    });
  }
  async function saveMessage({ index, role, revision }, text) {
    try {
      accept(await postAction({ action: 'editMessage', index, role, revision, text }));
    } finally {
      schedule(80);
    }
  }
  get('exportChat').hidden = !online;
  const messagesUI = online ? createMessageTools({ messages, save: saveMessage }) : null;

  function messageHeading(item, role, label) {
    const heading = node('div', 'who message-heading');
    heading.append(node('span', '', label));
    if (!item.status && !item.request.direct)
      messagesUI?.attach(heading, messageKey(item.index, role), role);
    return heading;
  }

  function createCard(item) {
    const ask = node('div', 'bubble'),
      pair = node('div', 'pair'),
      r = item.request;
    ask.append(
      messageHeading(
        item,
        'user',
        bridge.requestLabel(r) + ' · ' +
          (r.direct
            ? '替换原文'
            : r.answerRef
              ? '引用回答 · ' + (item.kind === 'question' ? '追问' : '修订')
              : item.kind === 'question'
                ? '提问'
                : '修订') +
          '　' +
          fmt(r.sent || item.time),
      ),
    );
    if (r.quote) ask.append(node('blockquote', '', r.quote));
    ask.append(r.message);
    pair.append(ask);
    if (item.status === 'error') {
      pair.append(node('div', 'failure', item.error));
      if (!r.direct)
        pair.append(
          btn('取回指令', 'restore', () => {
            if (box.value.trim() && !confirm('用这条指令替换当前草稿？')) return;
            const old = item.source || (r.answerRef
              ? { answerRef: r.answerRef, text: r.answerQuote }
              : bridge.restore(r));
            displayQuote(old);
            write(r.message);
          }),
        );
      pair.append(
        btn('关闭', 'restore', () => {
          if (outgoing.delete(r.job)) {
            refresh();
            return;
          }
          run({ action: 'dismiss', job: r.job });
        }),
      );
    } else if (item.status) {
      const status = item.status === 'queued'
        ? '已排队…'
        : item.kind === 'question' ? '正在回答…' : '正在修订…';
      pair.append(node('div', 'who inProgress', r.direct ? '正在替换…' : speaker(r) + ' ' + status));
    } else {
      const v = data.history[item.version];
      const revised =
        item.kind === 'revision' &&
        v?.kind === 'revision' &&
        (r.job ? v.request.job === r.job : item.time === v.time);
      pair.append(
        messageHeading(
          item,
          'assistant',
          (r.direct ? '已替换原文' : speaker(r)) +
            (revised ? '　已保存 · v' + item.version : item.kind === 'revision' ? '　未改动' : '　回答'),
        ),
      );
      const reply = node('div', r.direct ? 'inserted' : 'reply', item.answer);
      if (!r.direct) reply.dataset.index = item.index;
      pair.append(reply);
      if (item.kind === 'question') pair.append(answerActions(item.index));
      if (revised) pair.append(changes(v));
    }
    return pair;
  }
  function conversation(scroll = false) {
    const log = get('messages'),
      pane = get('conversation');
    const follow =
      scroll ||
      (!answerDialog.open &&
        !quote?.answerRef &&
        pane.scrollHeight - pane.clientHeight - pane.scrollTop < 60);
    const entries = orderedEntries(true);
    get('welcome').hidden = !online || !!entries.length;
    const keep = new Set();
    let prev = null;
    for (const item of entries) {
      const id = item.request.job || 'legacy' + item.index,
        stage = item.status || [item.messageEdits?.user?.revision, answerRevision(item.index)].join(':');
      keep.add(id);
      let card = cards.get(id);
      if (!card || card.dataset.stage !== stage) {
        const fresh = createCard(item);
        fresh.dataset.stage = stage;
        if (card) card.replaceWith(fresh);
        cards.set(id, fresh);
        card = fresh;
      }
      const next = prev ? prev.nextSibling : log.firstChild;
      if (next !== card) log.insertBefore(card, next);
      prev = card;
    }
    for (const [id, card] of cards)
      if (!keep.has(id)) {
        card.remove();
        cards.delete(id);
      }
    syncAnswerActions();
    messagesUI?.sync();
    if (follow && !history) {
      pane.scrollTop = pane.scrollHeight;
      const last = log.lastElementChild;
      if (last && last.offsetHeight > pane.clientHeight)
        pane.scrollTop += last.getBoundingClientRect().top - pane.getBoundingClientRect().top - 12;
    }
  }
  function archive() {
    const list = get('versions');
    list.replaceChildren();
    const names = { initial: '原始文档', revision: '修订', undo: '撤销', redo: '重做', restore: '恢复' };
    for (const v of [...(data.history || [])].reverse()) {
      const current = v.version === data.version,
        r = v.request,
        card = node('div', 'record'),
        top = node('div', 'vTop');
      top.append(
        node(
          'span',
          'vTitle',
          'v' + v.version + '　' + names[v.kind] + (v.target != null ? '至 v' + v.target : ''),
        ),
      );
      if (current) top.append(node('span', 'who', '当前版本'));
      else
        top.append(
          btn('恢复此版', 'restore', () => {
            if (confirm('将整份文档恢复到 v' + v.version + '？当前版本仍会保留，可撤销本次操作。'))
              run({ action: 'restore', target: v.version });
          }),
        );
      const label = [bridge.requestLabel(r), v.kind === 'revision' && !r.direct && speaker(r)]
        .filter(Boolean).join(' · ');
      card.append(top, node('div', 'quiet', fmt(v.time) + (label ? '　·　' + label : '')));
      if (r.quote) card.append(node('blockquote', '', r.quote));
      if (r.message) card.append(node('p', '', r.message));
      if (v.changes.length) card.append(changes(v, current));
      list.append(card);
    }
    get('revisions').scrollTop = 0;
  }
  function refresh(scroll = false) {
    controls();
    conversation(scroll);
    paint();
    syncPrefs();
  }
  function accept(next) {
    if (next.documentId !== canvas.ref.documentId || next.serial <= data.serial) return;
    if (drag !== null) {
      if (!deferred || deferred.serial < next.serial) deferred = next;
      return;
    }
    const changed = next.version !== data.version;
    if (!bridge.accept(next)) return;
    data = next;
    window.workshop.state = next;
    syncModel();
    const cited = quote?.answerRef;
    if (cited && (cited.revision ?? 0) !== answerRevision(cited.index)) {
      displayQuote(null);
      notify('引用的回答已编辑，请重新选择。');
    }
    for (const item of [...data.chat, ...data.jobs]) outgoing.delete(item.request.job);
    if (changed) archive();
    refresh();
    if (next.warning) notify(next.warning);
  }
  function schedule(delay) {
    if (!online || detached) return;
    clearTimeout(scheduled);
    scheduled = setTimeout(poll, delay ?? (activeJobs().length ? 360 : document.hidden ? 12000 : 3000));
  }
  const offlineMsg = '本机服务已断开，请重新启动 dolphin 并打开新生成的链接。';
  async function poll() {
    if (polling || detached) return;
    polling = true;
    try {
      const res = await fetch('/updates?since=' + data.serial, { cache: 'no-store', headers: { 'X-Reader': token } });
      if (!res.ok) {
        if (res.status === 403 || res.status === 404) detached = true;
        throw Error('disconnected');
      }
      const next = await res.json();
      if (get('chatError').textContent === offlineMsg) notify('');
      get('connection').textContent = '本机已连接';
      get('connection').classList.add('ready');
      accept(next);
    } catch (e) {
      get('connection').textContent = '连接中断';
      get('connection').classList.remove('ready');
      notify(offlineMsg);
    } finally {
      polling = false;
      schedule();
    }
  }
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) schedule(0);
  });
  async function postAction(body) {
    const res = await fetch('/action', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'X-Reader': token },
      cache: 'no-store',
      body: JSON.stringify({ base: data.version, ...body, documentId: canvas.ref.documentId }),
    });
    const next = await res.json();
    if (!res.ok) throw Error(next.error || '操作未完成。');
    return next;
  }
  async function run(body) {
    if (!online) return;
    notify('');
    const local = outgoing.get(body.job);
    try {
      const next = await postAction(body);
      if (local) outgoing.delete(body.job);
      accept(next);
    } catch (e) {
      const error = e instanceof TypeError ? offlineMsg : e.message;
      if (local && outgoing.has(body.job)) {
        local.status = 'error';
        local.error = error;
      }
      notify(error);
    } finally {
      refresh();
      schedule(120);
    }
  }
  function send(direct = false) {
    if (!online || (direct ? !quote?.answerRef || get('useAnswer').disabled : get('submitChat').disabled))
      return;
    const source = quote,
      kind = direct || mode() ? 'revision' : 'question';
    const job = crypto.randomUUID(),
      message = direct ? '用回答选段替换原文' : box.value.trim();
    const body = {
      action: direct ? 'replace' : 'send',
      job,
      message,
      ...bridge.fields(source),
    };
    if (!direct) body.model = picker.value;
    if (source?.answerRef) {
      body.answerRef = source.answerRef;
      body.selectedAnswer = source.text;
    }
    outgoing.set(job, {
      kind,
      source,
      status: 'queued',
      request: {
        ...body,
        direct,
        modelLabel: data.modelLabel,
        quote: direct ? data.chat[source.answerRef.index].sourceText : source?.text || '',
        sent: new Date().toISOString(),
      },
    });
    if (!direct) {
      box.value = '';
      box.style.height = '';
    }
    clear();
    refresh(true);
    run(body);
    if (!mobile.matches && active()) box.focus({ preventScroll: true });
  }
  function write(txt) {
    box.value = txt;
    box.focus({ preventScroll: true });
    box.setSelectionRange(txt.length, txt.length);
    box.dispatchEvent(new Event('input'));
  }
  get('dropQuote').onclick = clear;
  get('locate').onclick = () => {
    if (!quote) return;
    const location = bridge.targetLocation(mapped(quote));
    if (location) {
      if (mobile.matches) setDock(false);
      canvas.reveal(location);
    } else if (quote.answerRef)
      get('messages')
        .querySelector('.reply[data-index="' + quote.answerRef.index + '"]')
        ?.scrollIntoView({ block: 'center' });
  };
  get('quickQuote').onclick = () => {
    setDock(true);
    tab(false);
    if (online) box.focus({ preventScroll: true });
  };
  get('egAsk').onclick = () => write('这段话的核心结论是什么？');
  get('egRev').onclick = () => write('Revise: 把这段改得更口语化，保留关键数字。');
  get('submitChat').onclick = () => send();
  get('askMode').onclick = () => write(box.value.replace(/^\s*Revise:\s*/, ''));
  get('revMode').onclick = () => {
    if (!mode()) write('Revise: ' + box.value.trimStart());
    if (!box.value.trim().slice(7).trim()) box.focus({ preventScroll: true });
    else if (!quote) notify('请在正文中选中要修订的文字，再提交。');
    else send();
  };
  get('useAnswer').onclick = () => send(true);
  get('docUndo').onclick = () => run({ action: 'undo' });
  get('docRedo').onclick = () => run({ action: 'redo' });
  get('chatTab').onclick = () => tab(false);
  get('historyTab').onclick = () => tab(true);
  get('exportDoc').onclick = bridge.exportDocument;
  get('exportLog').onclick = () => {
    const { version, history, chat } = data;
    const payload = {
      document: document.title,
      version,
      original: bridge.original(),
      history,
      chat,
    };
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' }),
    );
    const a = node('a');
    a.href = url;
    a.download = 'dolphin-history-v' + version + '.json';
    a.click();
    setTimeout(() => URL.revokeObjectURL(url), 3000);
  };
  box.oninput = () => {
    box.style.height = 'auto';
    box.style.height = Math.max(65, Math.min(170, box.scrollHeight)) + 'px';
    controls();
  };
  box.onkeydown = (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      send();
    }
  };
  get('copilot').addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && !e.isComposing) setDock(false);
    e.stopPropagation();
  });
  get('hideDock').onclick = () => setDock(false);
  get('openDock').onclick = () => {
    setDock(!active());
    if (quote) tab(false);
  };
  get('connection').classList.toggle('ready', online);
  get('connection').textContent = online ? '本机已连接' : '离线阅读';
  get('promptLink').hidden = !online;
  get('historyTab').disabled = !online;
  get('offlineInfo').hidden = online;
  if (!online) {
    get('openDock').title = '查看启动说明';
    get('openDock').setAttribute('aria-label', '查看启动说明');
  }
  syncModel();
  setDock(online && !mobile.matches);
  tab(false);
  archive();
  refresh(true);
  schedule();
})();
