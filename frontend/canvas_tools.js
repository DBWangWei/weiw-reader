const canvasColors = { red:['红','#ff3737'], yellow:['黄','#ffda4e'], green:['绿','#52d99a'], blue:['蓝','#75baff'],
    pink:['粉','#ff8da1'], purple:['紫','#c7a2ff'], orange:['橙','#ffac60'] };

// UI commands and Codex suggestions share the same checked action methods.
function createCanvasTools(host) {
  const { $, doc, tab, actions, controls, notice, byId, node, button } = host;
  const colors = canvasColors;
  const styles = {highlight:'高亮', underline:'下划线', strike:'删除线', note:'文字批注'};
  const names = { ...styles, play:'播放', pause:'暂停', seek:'跳转', find:'查找', makeVisible:'定位', hide:'隐藏', show:'显示',
    revealNext:'揭示下一处', replace:'替换', insertBefore:'前插',
    insertAfter:'后插', delete:'删除', marks:'批注', changes:'正文修改' };
  let color, painted, search, editing, annotation;
  async function attempt(run, control) {
    if (control) {
      control.disabled = true;
      control.dataset.busy = '1';
    }
    try {
      notice();
      await run();
      return true;
    } catch (e) {
      notice(e.message);
      return false;
    } finally {
      if (control) {
        delete control.dataset.busy;
        control.disabled = false;
      }
      controls();
    }
  }
  async function saveDialog(dialog,run) {
    const message = dialog.querySelector('.save-error');
    message.hidden = true;
    dialog.inert = true;
    try {
      await run();
      dialog.close();
    } catch (e) {
      message.textContent = e.message;
      message.hidden = false;
    } finally {
      dialog.inert = false;
      controls();
    }
  }
  function pick(key) {
    color = key;
    $('highlightText').style.setProperty('--swatch', colors[key][1]);
    $('markMatches').style.setProperty('--swatch', colors[key][1]);
    for (const el of $('colors').children) el.setAttribute('aria-pressed', String(el.dataset.color === color));
  }
  for (const [key,[label,fill]] of Object.entries(colors)) {
    const swatch = button('', '', () => pick(key));
    swatch.title = label + '色';
    swatch.dataset.color = key;
    swatch.setAttribute('aria-label', swatch.title);
    swatch.style.setProperty('--swatch', fill);
    $('colors').append(swatch);
    $('noteColor').add(new Option(swatch.title,key));
  }
  pick('yellow');
  for (const [kind,label] of Object.entries(styles)) $('noteKind').add(new Option(label,kind));

  function sync() {
    const d = doc(), t = tab(), api = actions();
    const unavailable = !d || t.view === 'original' || !host.canvas().capabilities.targets.includes('range');
    $('canvasTools').hidden = unavailable;
    if (search && (unavailable || search.tab !== t || search.version !== d.version || t.draft)) {
      search = null;
      $('searchBar').hidden = true;
      $('findText').setAttribute('aria-expanded','false');
    }
    if (unavailable) { painted = null; return; }
    const {items, revision, warning} = d.annotations;
    const scene = t.present;
    const blocked = !!(t.draft || t.closing || t.saving);
    const selected = !blocked && !!t.quote?.range && t.quote.ref.version === d.version;
    for (const btn of document.querySelectorAll('[data-mark],#noteText')) btn.disabled = !selected || !!warning;
    $('hideText').hidden = t.view !== 'preview';
    $('hideText').disabled = !selected;
    $('editText').disabled = !selected;
    $('findText').disabled = $('annotationList').disabled = blocked;
    if (search) $('markMatches').disabled = blocked || !!warning || !!$('markMatches').dataset.busy ||
      !search.hits.length || !$('searchInput').value.trim();
    $('annotationList').querySelector('b').textContent = items.length;
    $('markWarning').hidden = !warning;
    $('markWarning').textContent = warning;
    $('revealHidden').hidden = $('revealNext').hidden = blocked || !scene.hidden.length || t.view !== 'preview';
    $('revealNext').querySelector('b').textContent = scene.hidden.length;
    if (t.draft) {
      if (painted) host.canvas().decorate([],[],null);
      painted = null;
      return;
    }
    if (painted?.api !== api || painted.revision !== revision ||
        painted.hidden !== scene.hidden || painted.focus !== scene.focus) {
      host.canvas().decorate(items,scene.hidden,scene.focus);
      painted = {api,revision,hidden:scene.hidden,focus:scene.focus};
    }
  }
  function addMark(api,r,kind,c,note='') {
    if (kind === 'note') return api.annotate(r,note,c);
    return api[kind === 'strike' ? 'strikeThrough' : kind](r,c,note);
  }
  function release(q) {
    if (q && tab()?.quote === q) {
      tab().quote = null;
      getSelection()?.removeAllRanges();
    }
  }
  for (const btn of document.querySelectorAll('[data-mark]')) {
    btn.onclick = () => attempt(async () => {
      const q = tab().quote;
      await addMark(actions(),actions().getSelection(),btn.dataset.mark,color);
      release(q);
    },btn);
  }
  $('hideText').onclick = () => attempt(() => actions().hide(actions().getSelection()),$('hideText'));
  $('revealHidden').onclick = () => attempt(() => { const api = actions(); for (const r of api.hiddenRanges()) api.show(r); });
  $('revealNext').onclick = () => attempt(() => actions().revealNext());

  function openNote(api,revision,item) {
    const range = item ? null : api.getSelection();
    annotation = {api,revision,item,range,q:tab()?.quote};
    $('noteTitle').textContent = item ? '编辑批注' : '添加批注';
    $('noteQuote').textContent = item ? item.quote : annotation.q.text;
    $('noteColor').value = item?.color ?? color;
    $('noteKind').value = item?.kind ?? 'note';
    $('noteBody').value = item?.note ?? '';
    $('removeNote').hidden = !item;
    $('noteDialog').querySelector('.save-error').hidden = true;
    $('noteDialog').showModal();
    $('noteBody').focus();
  }
  $('noteText').onclick = () => openNote(actions(),doc().annotations.revision);
  $('saveNoteText').onclick = () => {
    const {api,item,revision,range,q} = annotation;
    const kind = $('noteKind').value, c = $('noteColor').value, note = $('noteBody').value;
    if (kind === 'note' && !note.trim()) return $('noteBody').focus();
    saveDialog($('noteDialog'),async () => {
      if (item) await api.updateAnnotation(item.id,{kind,color:c,note},revision);
      else {
        await addMark(api,range,kind,c,note);
        release(q);
      }
    });
  };
  $('removeNote').onclick = () => {
    const {api,revision,item} = annotation;
    saveDialog($('noteDialog'),() => api.removeAnnotation(item.id,revision));
  };
  $('annotationList').onclick = () => {
    const api = actions(), items = api.listAnnotations(), list = $('marksList');
    const {revision,warning} = doc().annotations;
    $('markPath').textContent = doc().name + '.weiw.json · 与原文件放在一起，重新打开时自动加载。';
    list.replaceChildren();
    if (!items.length) list.append(node('p','',warning || '选中正文后，可添加高亮、下划线、删除线或文字批注。'));
    for (const item of items) {
      const row = node('div','mark-row'), head = node('header');
      row.style.setProperty('--swatch',colors[item.color][1]);
      const go = button(item.orphaned ? '失去定位' : '定位','',() => {
        $('marksDialog').close();
        attempt(() => api.makeVisible(api.range(item.start,item.end)));
      });
      go.disabled = item.orphaned;
      const edit = button('编辑','',() => {
        $('marksDialog').close();
        openNote(api,revision,item);
      });
      edit.disabled = !!warning;
      head.append(node('span','dot'),styles[item.kind]);
      if (item.note) head.append(button('阅读','',() => {
        $('marksDialog').close();
        canvasNoteReader.show($('annotationList'),item.note,{fromList:true});
      }));
      head.append(go,edit);
      row.append(head,node('blockquote','',item.quote),node('div','',item.note));
      list.append(row);
    }
    $('marksDialog').showModal();
  };

  function openSearch(value='') {
    search = {tab:tab(),version:doc().version,hits:[],index:-1};
    $('searchBar').hidden = false;
    $('findText').setAttribute('aria-expanded','true');
    $('searchInput').value = value;
    $('searchInput').focus();
    searchChanged();
  }
  function closeSearch() {
    search = null;
    $('searchBar').hidden = true;
    $('findText').setAttribute('aria-expanded','false');
    actions().clearFocus();
  }
  function searchChanged() {
    const value = $('searchInput').value;
    search.hits = value ? actions().find(value) : [];
    search.index = -1;
    $('searchCount').textContent = value ? search.hits.length + ' 处' : '';
    $('searchPrev').disabled = $('searchNext').disabled = $('replaceMatches').disabled = !search.hits.length;
    actions().clearFocus();
  }
  async function step(dir) {
    const n = search.hits.length;
    if (!n) return;
    const i = (search.index < 0 ? dir < 0 ? n-1 : 0 : (search.index + dir + n) % n);
    search.index = i;
    $('searchCount').textContent = (i+1) + ' / ' + n;
    await actions().makeVisible(search.hits[i]);
  }
  $('findText').onclick = () => search ? closeSearch() : openSearch();
  $('searchClose').onclick = closeSearch;
  $('searchInput').oninput = searchChanged;
  $('searchPrev').onclick = () => attempt(() => step(-1));
  $('searchNext').onclick = () => attempt(() => step(1));
  $('searchInput').onkeydown = e => {
    if (e.key === 'Escape') closeSearch();
    if (e.key === 'Enter' && !e.isComposing) attempt(() => step(e.shiftKey ? -1 : 1));
  };

  function openEdit(all) {
    const api = actions(), query = all ? $('searchInput').value : null;
    editing = {api,query,hits:all ? search.hits : null,range:all ? null : api.getSelection()};
    $('editTitle').textContent = all ? '全部替换 · ' + search.hits.length + ' 处' : '编辑选区';
    $('editQuote').textContent = all ? query : tab().quote.text;
    $('editKind').hidden = all;
    $('editKind').value = 'replace';
    $('editKind').querySelector('[value="move"]').disabled = tab().view !== 'source';
    $('editBody').value = '';
    $('editKind').onchange();
    $('editDialog').querySelector('.save-error').hidden = true;
    $('editDialog').showModal();
  }
  $('editKind').onchange = () => {
    const op = $('editKind').value;
    $('editBody').hidden = op === 'delete';
    $('editBody').placeholder = op === 'move' ? '输入目标文字，选区将移到它前面' : '输入新内容…';
    $('editHelp').textContent = editing.query ? '将替换原始全文中所有匹配项，包括 HTML 标签和链接。留空即删除。' :
      op === 'move' ? '目标文字必须在源码中唯一。此操作按全文修改处理。' :
      op === 'delete' ? '将删除选中文字。可通过版本历史恢复。' : '遵循右侧的修订确认设置，接受后自动保存。';
  };
  $('editText').onclick = () => openEdit(false);
  $('replaceMatches').onclick = () => openEdit(true);
  $('markMatches').onclick = () => attempt(async () => {
    const here = search, value = $('searchInput').value, api = actions();
    const d = doc();
    api.getLocation(); // Revalidate the mounted version and edit state.
    const marks = here.hits.map(({anchor}) => ({...anchor, op:'highlight', quote:value, color, note:''}));
    const {batch:result} = await host.post({action:'annotate',op:'add',documentId:d.documentId,
      view:tab().view, base:d.version, revision:d.annotations.revision, marks});
    if (search === here && actions() === api && value === $('searchInput').value) {
      $('searchCount').textContent = result.count + ' 处 · 新增 ' + result.added;
      if (result.count) await revealMark(api,here.hits[0].anchor.start);
    }
  },$('markMatches'));
  $('applyText').onclick = () => {
    const {api,range,query} = editing, text = $('editBody').value, op = $('editKind').value;
    if (!query && op !== 'delete' && !text) return $('editBody').focus();
    saveDialog($('editDialog'),() => {
      if (query) {
        api.getLocation();
        const changes = editing.hits.map(({anchor}) => ({...anchor,op:'replace',quote:query,text}));
        return host.post({action:'canvasEdit',documentId:api.ref.documentId,base:api.ref.version,
          view:tab().view,op:'patches',whole:true,changes});
      }
      if (op !== 'move') return api[op](range,text);
      const hits = api.find(text);
      if (hits.length !== 1) throw new Error('目标文字须在文档中出现且只出现一次。');
      return api.move(range,hits[0].anchor.start);
    });
  };

  // Reveal without a transient search overlay obscuring the chosen color.
  async function revealMark(api,anchor) {
    if (actions() !== api || tab().view !== 'preview' || tab().draft || tab().quote) return;
    api.clearFocus();
    await host.canvas().reveal({ref:api.ref, anchor});
  }

  // A proposal is inert until explicitly adopted. Resolve its original target
  // against current history, never against whatever happens to be selected now.
  async function adopt(j) {
    if (!j?.suggestion || !doc(j.documentId) || tab(j.documentId).draft) throw new Error('请先核对目标文件和草稿。');
    const {op,query} = j.suggestion;
    if (j.suggestion.runId) {
      if (doc().documentId !== j.documentId) host.activate(j.documentId);
      const d = doc(j.documentId);
      await host.canvas().applySuggestion(j.suggestion);
      return host.post({action:'adopt', suggestionId:j.id, documentId:d.documentId,
        opened:d.opened, base:d.version, runId:j.suggestion.runId});
    }
    if (doc(j.documentId).mediaUrl) {
      if (op === 'note') {
        const d = doc(j.documentId);
        return host.post({action:'adopt', suggestionId:j.id, documentId:j.documentId,
          opened:d.opened, base:d.version, revision:d.annotations.revision});
      }
      if (doc().documentId !== j.documentId) host.activate(j.documentId);
      const api = actions();
      if (op === 'play') return api.play();
      if (op === 'pause') return api.pause();
      if (op === 'seek' && api.makeVisible({ref:api.ref,anchor:{timeMs:j.suggestion.timeMs}})) return;
      throw new Error('此媒体不支持该动作。');
    }
    const batch = op === 'marks' || op === 'changes';
    if (batch && doc(j.documentId).version !== j.suggestion.version)
      throw new Error('全文已变化，请重新请求动作。');
    const needsRange = !batch && !['find','makeVisible','revealNext'].includes(op);
    if ((needsRange && (!j.target || j.target.whole)) || (op === 'changes' && !j.target?.whole))
      throw new Error('原文已变化，请重新选择文字并请求动作。');
    const view = ['hide','show','revealNext'].includes(op) ? 'preview' : j.view;
    if (doc().documentId !== j.documentId || tab().view !== view) host.activate(j.documentId,view);
    const api = actions();
    if (op === 'find') { openSearch(query); return step(1); }
    if (op === 'makeVisible') return api.makeVisible(query);
    if (op === 'revealNext') return api[op]();
    if (op === 'hide' || op === 'show') return api[op](api.range(j.target.start,j.target.end));
    const d = doc();
    await host.post({action:'adopt', suggestionId:j.id, documentId:d.documentId,
      opened:d.opened, base:d.version, revision:d.annotations.revision});
    if (op === "marks") await revealMark(api,j.suggestion.first.start);
  }
  const eventNames = {compare:'比较',swap:'交换',place:'枢轴归位',pivot:'选取枢轴',call:'调用',return:'返回',done:'排序完成'};
  function suggestion(article,container,j) {
    const {op,text,query,color:c} = j.suggestion;
    const program = j.suggestion.runId && doc(j.documentId).program;
    const generic = program && doc(j.documentId).format === 'program';
    if (!Object.hasOwn(program ? program.actions : names,op)) {
      article.append(node('small','',j.adopted ? '旧版动作 · 已采用' : '旧版动作已停用，请重新提交。'));
      return;
    }
    const label = generic ? [j.suggestion.label || op, query].filter(Boolean) : program ? ['第 ' + j.suggestion.origin + ' 步', op === 'breakpoint' ? (j.suggestion.wasSet ? '移除断点' : '设置断点') : program.actions[op].label,
      Object.hasOwn(eventNames,query) ? eventNames[query] : query].filter(Boolean) : [j.mediaId && op === 'note' ? '时间批注' : names[op], op === 'seek' && mediaTime(j.suggestion.timeMs), c && colors[c][0] + '色', query && '「' + query + '」',
      j.suggestion.count && j.suggestion.count + ' 处'].filter(Boolean);
    if (op === 'marks') {
      const tags = new Set(j.suggestion.marks.map(m => colors[m.color][0] + '色' + styles[m.kind]));
      if (tags.size === 1) label.push(...tags);
    }
    article.append(node('div','suggestion',label.join(' · ') + (op === 'changes' ? '' :
      text ? '\n' + text : !program && op === 'replace' ? ' · 替换为空（删除）' : '')));
    if (op === 'marks') {
      const d = doc(j.documentId);
      if (d.version === j.suggestion.version) {
        const list = node('details','mark-preview'), chars = Array.from(d.text);
        list.append(node('summary','', '核对批注位置'));
        for (const mark of j.suggestion.marks) {
          const {start,end,kind,color,note} = mark;
          const page = d.pdfSpans?.findIndex(([a,b]) => a <= start && start < b);
          const caption = (page >= 0 ? '第 ' + (page+1) + ' 页 · ' : '') + colors[color][0] + '色' + styles[kind];
          const row = node('p','', caption + '　' + chars.slice(Math.max(0,start-14),start).join(''));
          const sample = node('mark','',chars.slice(start,Math.min(end,start+100)).join(''));
          sample.style.background = colors[color][1];
          row.append(sample,chars.slice(end,end+14).join(''), note ? ' · ' + note : '');
          row.append(' ',button('定位','',() => attempt(async () => {
            const file = doc(j.documentId);
            if (!file || file.version !== j.suggestion.version || tab(j.documentId).draft)
              throw new Error('文件或版本已变化，请核对最新正文。');
            if (doc() !== file || tab().view !== 'preview') host.activate(j.documentId,'preview');
            const api = actions();
            await api.makeVisible(api.range(start,end));
          })));
          list.append(row);
        }
        article.append(list);
      }
      article.append(node('small','batchInfo','仅保存批注'));
    }
    const use = button('采用动作','adoptAction',async () => {
      use.dataset.busy = '1';
      use.disabled = true;
      await attempt(() => adopt(byId(j.id)));
      delete use.dataset.busy;
      const fresh = byId(j.id);
      updateSuggestion(use,fresh);
    });
    container.append(use);
  }
  function updateSuggestion(use,j) {
    if (!j?.suggestion) { use.disabled = true; return; }
    const expired = j.suggestion.runId ? tab(j.documentId).program?.state?.runId !== j.suggestion.runId :
      j.suggestion.version != null && j.suggestion.version !== doc(j.documentId).version;
    use.disabled = !!(j.adopted || j.reviewing || expired || use.dataset.busy);
    const status = use.closest('article')?.querySelector('.result');
    if (status && !j.suggestion.runId && (j.suggestion.op === 'marks' || j.suggestion.op === 'changes' ||
        Object.hasOwn(styles,j.suggestion.op)))
      status.textContent = j.adopted ? '已保存' : expired ? '建议已过期，未写入' : '等待确认 · 尚未写入';
    use.textContent = j.adopted ? '已采用' : j.reviewing ? '等待确认' : expired ? (j.suggestion.runId ? '实验已更换，请重试' : '版本已变化，请重试') : '采用动作';
    const info = use.closest('article')?.querySelector('.batchInfo');
    if (info && j.adopted) {
      const duplicates = j.suggestion.count - j.added;
      info.textContent = '新增 ' + j.added + ' 处批注' + (duplicates ? ' · 已有 ' + duplicates + ' 处，已跳过' : '');
    }
  }
  return {sync,suggestion,updateSuggestion};
}
