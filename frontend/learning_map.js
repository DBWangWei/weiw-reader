// A map belongs to one opening of one document. A draft keeps its own write base.
function createLearningMap(options) {
  'use strict';
  const {save, remove, locate} = options;
  function make(tag, cls, text) {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  }
  function button(cls, label, click) {
    const el = make('button', cls, label);
    el.type = 'button';
    el.onclick = click;
    return el;
  }

  const dialog = make('dialog', 'lm-dialog');
  dialog.id = 'learningMap';
  dialog.setAttribute('data-workshop', '');
  dialog.setAttribute('aria-labelledby', 'learningMapTitle');
  const head = make('div', 'lm-head');
  const title = make('h2');
  title.id = 'learningMapTitle';
  const file = make('span', 'lm-file');
  const add = button('lm-add primary', '＋ 添加关系', () => edit());
  const close = button('lm-close', '×', () => dialog.close());
  close.setAttribute('aria-label', '关闭知识图');
  head.append(title, file, add, close);
  const body = make('div', 'lm-body');
  const error = make('div', 'lm-error');
  error.setAttribute('role', 'alert');
  dialog.append(head, body, error);
  document.body.append(dialog);

  let live, focus = '', editor, pending;
  const edges = () => live.learning?.edges || [];
  const same = doc => doc && doc.documentId === live.documentId && doc.opened === live.opened;

  function page(label = '') {
    title.textContent = label ? '知识图 · ' + label : '知识图';
    add.hidden = !!label;
    error.textContent = '';
    editor = null;
    body.replaceChildren();
    body.scrollTop = 0;
  }
  function open(doc, job = null) {
    if (!doc) return;
    live = doc;
    pending = null;
    add.disabled = close.disabled = false;
    focus = '';
    file.title = file.textContent = doc.name;
    const saved = job && edges().find(edge => edge.messageId === job.id);
    if (saved) {
      edit(saved);
    } else if (job) {
      edit({
        ...job.connection, id:'', messageId:job.id, student:job.instruction,
        source:job.quote, stage:job.teach?.stage,
      }, !!job.connection);
    } else {
      browse();
    }
    if (!dialog.open) dialog.showModal();
    (body.querySelector('[name=from], .lm-filter') || add).focus({preventScroll:true});
  }
  dialog.onclose = () => {
    if (dialog.open) return;
    live = editor = pending = null;
    body.replaceChildren();
  };
  dialog.oncancel = e => { if (pending) e.preventDefault(); };
  dialog.onkeydown = e => {
    // Keep the workspace's source-save shortcut out of this modal.
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') {
      e.preventDefault();
      e.stopPropagation();
      if (!pending && !e.isComposing) editor?.requestSubmit();
    }
  };
  function sync(doc) {
    if (!dialog.open) return;
    if (!same(doc)) return dialog.close();
    const changed = live.learning?.revision !== doc.learning?.revision;
    live = doc;
    file.title = file.textContent = doc.name;
    if (!changed || pending || body.querySelector('.lm-quiz')) return;
    if (editor) {
      error.textContent = '知识图已在别处更新。草稿已保留，请复制修改后返回知识图核对。';
    } else {
      browse();
      (body.querySelector('.lm-filter') || add).focus();
    }
  }

  async function write(operation, saved) {
    if (pending) return;
    const token = pending = {};
    error.textContent = '';
    const active = document.activeElement;
    const controls = dialog.querySelectorAll('button, input, textarea, select');
    controls.forEach(el => { el.disabled = true; });
    try {
      const updated = await operation();
      if (pending !== token || !dialog.open) return;
      if (!same(updated)) return dialog.close();
      if (updated.learning.revision >= live.learning.revision) live = updated;
      if (saved && saved.from !== focus && saved.to !== focus) focus = '';
      browse();
      if (saved) {
        const entry = edges().find(e => e.from === saved.from && e.to === saved.to && e.relation === saved.relation);
        if (entry) savedItem(entry.id)?.querySelector('.lm-review').focus();
      }
    } catch (e) {
      if (pending !== token || !dialog.open) return;
      error.textContent = e.message || '操作失败，请重试。';
    } finally {
      if (pending === token) {
        pending = null;
        controls.forEach(el => { el.disabled = false; });
        if (dialog.open && !body.contains(document.activeElement))
          (active?.isConnected ? active : body.querySelector('.lm-filter') || add).focus();
      }
    }
  }

  function origin(edge) {
    const box = make('div', 'lm-origin');
    const stage = {explain:'自己讲', hint:'给点提示', rebuild:'合上重讲', transfer:'换个条件', comment:'反讲点评'}[edge.stage];
    if (edge.student) {
      box.append(make('b', '', stage ? '我的原话 · ' + stage : '我的原话'),
        make('blockquote', 'lm-student', edge.student));
    }
    if (edge.source) box.append(make('b', '', '引用片段'), make('blockquote', 'lm-source', edge.source));
    return box;
  }
  function evidence(edge) {
    const box = make('div', 'lm-evidence');
    if (edge.reason) box.append(make('b', '', '理由'), make('div', 'lm-reason', edge.reason));
    if (edge.boundary) box.append(make('b', '', '适用边界'), make('div', 'lm-boundary', edge.boundary));
    if (edge.student || edge.source) box.append(origin(edge));
    return box;
  }
  function jump(edge) {
    return button('lm-locate', '回到对话', () => {
      dialog.close();
      locate(edge.messageId);
    });
  }

  // One column of shared concepts branches into directed, labelled rows. When
  // focused on a target, draw the incoming arrows back towards that concept.
  function diagram(edge, reverse = false, interactive = true) {
    const line = make('div', 'lm-line');
    if (reverse) line.classList.add('lm-incoming');
    function concept(name) {
      if (!interactive) return make('span', 'lm-node', name);
      const node = button('lm-node', name, () => filter(focus === name ? '' : name));
      node.setAttribute('aria-pressed', String(focus === name));
      node.title = focus === name ? '显示全部关系' : '查看与「' + name + '」相连的关系';
      return node;
    }
    const label = make('div', 'lm-relation');
    const arrow = make('i');
    arrow.setAttribute('aria-hidden', 'true');
    label.append(make('span', '', edge.relation), arrow);
    // Keep the reading order from → relation → to for assistive technology.
    line.append(concept(edge.from), label, concept(edge.to));
    return line;
  }
  function filter(name) {
    focus = name;
    browse();
    body.querySelector('.lm-filter').focus({preventScroll:true});
  }
  function row(edge, reverse) {
    const item = make('article', 'lm-edge');
    item.dataset.edgeId = edge.id;
    item.setAttribute('aria-label', edge.from + ' → ' + edge.to);
    item.append(diagram(edge, reverse));
    const actions = make('div', 'lm-actions');
    const details = evidence(edge);
    if (details.childElementCount) {
      details.hidden = true;
      const toggle = button('lm-details', '详情', () => {
        details.hidden = !details.hidden;
        toggle.setAttribute('aria-expanded', String(!details.hidden));
      });
      toggle.setAttribute('aria-expanded', 'false');
      actions.append(toggle);
    }
    if (edge.messageId) actions.append(jump(edge));
    actions.append(
      button('lm-review', '自测', () => review(edge)),
      button('lm-edit', '编辑', () => edit(edge)),
      button('lm-delete', '删除', () => {
        const base = live;
        if (confirm('删除这条关系？\n' + edge.from + ' — ' + edge.relation + ' → ' + edge.to))
          write(() => remove(base, edge.id));
      })
    );
    if(edge.review) {
      const {result,due}=edge.review;
      const tag={independent:'独立讲清',prompted:'提示后讲清',retry:'还需练习'}[result];
      const date=new Date(due);
      item.append(make('small','lm-reminder',tag+' · '+(date<=new Date()?'今天复讲':'下次复讲 '+date.toLocaleDateString('zh-CN'))));
    }
    item.append(actions, details);
    return item;
  }
  function browse() {
    page();
    const all = edges().slice().sort((a,b)=>(Date.parse(a.review?.due)||Infinity)-(Date.parse(b.review?.due)||Infinity));
    if (!all.length) {
      const empty = make('div', 'lm-empty');
      empty.append(make('strong', '', '还没有保存的关系'),
        make('p', '', '把两个概念连成一句话，记下它为什么成立、什么时候不适用。'),
        diagram({from:'二分查找', relation:'要求', to:'序列有序'}, false, false));
      body.append(empty);
      return;
    }
    const concepts = new Set(all.flatMap(e => [e.from, e.to]));
    if (!concepts.has(focus)) focus = '';
    const shown = focus ? all.filter(e => e.from === focus || e.to === focus) : all;
    const tools = make('div', 'lm-tools');
    const select = make('select', 'lm-filter');
    select.setAttribute('aria-label', '按概念筛选关系');
    select.add(new Option('全部概念', ''));
    for (const name of concepts) select.add(new Option(name, name));
    select.value = focus;
    select.onchange = () => filter(select.value);
    tools.append(select, make('span', 'lm-count',
      (focus ? '相连的 ' : concepts.size + ' 个概念 · ') + shown.length + ' 条关系'));
    if (focus) tools.append(button('lm-clear', '显示全部', () => filter('')));
    else tools.append(make('span', 'lm-tip', '点选概念查看相连的关系'));
    body.append(tools);
    const groups = new Map();
    for (const edge of shown) {
      const root = focus || edge.from;
      // Repeat a busy node before its label scrolls too far offscreen.
      if (!groups.has(root) || groups.get(root).childElementCount === 5) {
        const group = make('div', 'lm-group');
        groups.set(root, group);
        body.append(group);
      }
      groups.get(root).append(row(edge, edge.from !== root));
    }
  }

  function savedItem(id) {
    return [...body.querySelectorAll('.lm-edge')].find(el => el.dataset.edgeId === id);
  }
  function back(id, selector) {
    browse();
    (savedItem(id)?.querySelector(selector) || add).focus();
  }
  function review(edge) {
    page('自测');
    const quiz = make('div', 'lm-quiz');
    const base=live;
    const prompt = make('p', '', '试着说出两个概念的关系。为什么成立？在什么情况下不适用？');
    const line = diagram({...edge, relation:'？'}, false, false);
    const foot = make('div', 'lm-foot');
    const done = button('lm-back', '返回知识图', () => back(edge.id, '.lm-review'));
    const show = button('lm-reveal primary', '查看答案', () => {
      const answer = diagram(edge, false, false);
      answer.tabIndex = -1;
      answer.setAttribute('role', 'group');
      answer.setAttribute('aria-label', edge.from + '，' + edge.relation + '，' + edge.to);
      line.replaceWith(answer, evidence(edge));
      prompt.textContent = '对照保存的关系，看看自己漏掉了什么。可按本次自测结果安排下次复讲。';
      const choices=make('div','lm-actions');
      for(const [result,label] of [['retry','再练一次 · 明天'],['prompted','提示后讲清 · 3 天'],['independent','独立讲清 · 7 天']]) {
        choices.append(button('lm-rate '+result,label,()=>write(()=>options.assess(base,edge.id,result),edge)));
      }
      quiz.append(choices);
      if (edge.messageId) foot.prepend(jump(edge));
      show.remove();
      answer.focus({preventScroll:true});
      body.scrollTop = 0;
    });
    foot.append(done, show);
    quiz.append(prompt, line, foot);
    body.append(quiz);
    show.focus();
  }

  function edit(edge = {}, candidate = false) {
    page(candidate ? '核对 AI 候选' : edge.id ? '编辑关系' : '添加关系');
    const form = make('form', 'lm-editor');
    form.noValidate = true;
    form.autocomplete = 'off';
    // Polls can deliver a newer revision while the user is typing.
    const base = {...live, learning:{...live.learning}};
    editor = form;
    if (candidate) form.append(make('p', 'lm-candidate', '这是 AI 建议的关系。请按自己的理解修改，保存后才会加入知识图。'));
    if (edge.student || edge.source) {
      const quote = origin(edge);
      quote.tabIndex = 0;
      form.append(quote);
    }
    const names = make('datalist');
    names.id = 'learningMapConcepts';
    for (const name of new Set(edges().flatMap(e => [e.from, e.to]))) names.append(new Option(name, name));
    const triple = make('div', 'lm-triple');
    const fields = [];
    function field(name, label, example, required) {
      const container = make('label', 'lm-field');
      const cap = make('span', 'lm-caption');
      const count = make('small');
      count.setAttribute('aria-hidden', 'true');
      cap.append(label, count);
      const input = make(required ? 'input' : 'textarea');
      input.name = name;
      input.required = required;
      input.placeholder = example;
      input.value = edge[name] || '';
      if (!required) input.rows = 3;
      if (name === 'from' || name === 'to') input.setAttribute('list', names.id);
      const max = required ? 80 : 1200;
      // Native maxlength counts UTF-16 code units. Match the service's code points.
      function validate(submit) {
        const value = input.value.trim();
        const length = [...value].length;
        count.textContent = length + ' / ' + max;
        const issue = length > max ? label + '不能超过 ' + max + ' 字。'
          : required && !length && submit ? '请填写' + label + '。' : '';
        input.setAttribute('aria-invalid', String(!!issue));
        return issue;
      }
      input.oninput = () => {
        if (input.getAttribute('aria-invalid') === 'true') error.textContent = '';
        validate(false);
      };
      validate(false);
      fields.push({input, validate});
      container.append(cap, input);
      return container;
    }
    triple.append(field('from', '起点概念', '例如，二分查找', true),
      field('relation', '关系', '要求', true), field('to', '终点概念', '序列有序', true));
    const foot = make('div', 'lm-foot');
    const submit = make('button', 'lm-save primary', '保存关系');
    submit.type = 'submit';
    foot.append(button('lm-cancel', '取消', () => back(edge.id, '.lm-edit')), submit);
    form.append(triple, names, field('reason', '理由（选填）', '为什么会有这种关系？', false),
      field('boundary', '适用边界（选填）', '条件变了，这个关系还成立吗？', false), foot);
    form.onsubmit = e => {
      e.preventDefault();
      const data = {id:edge.id || '', messageId:edge.messageId || ''};
      for (const {input, validate} of fields) {
        const issue = validate(true);
        if (issue) {
          error.textContent = issue;
          input.focus();
          return;
        }
        data[input.name] = input.value.trim();
      }
      write(() => save(base, data), data);
    };
    body.append(form);
    fields[0].input.focus({preventScroll:true});
  }
  return {open, sync};
}
