// One set of controls for the workspace and the slide reader. Only visible, completed
// messages enter the picker. The display copy is independent of the original record.
function createMessageTools(options) {
  'use strict';
  const {messages,save}=options;
  const make = (tag, cls, text) => {
    const el = document.createElement(tag);
    if (cls) el.className = cls;
    if (text != null) el.textContent = text;
    return el;
  };
  function button(cls, label, click) {
    const b = make('button', cls, label);
    b.type = 'button';
    b.onclick = click;
    return b;
  }
  function surface(tag, cls) {
    const el = make(tag, cls);
    el.setAttribute('data-workshop','');
    document.body.append(el);
    return el;
  }
  const trigger = document.getElementById('exportChat');
  const toast = surface('div','mt-toast');
  toast.hidden = true;
  toast.setAttribute('role','status');
  let timer;
  function announce(text) {
    toast.textContent = text;
    toast.hidden = false;
    clearTimeout(timer);
    timer = setTimeout(()=>{toast.hidden=true;},2200);
  }

  // One floating menu avoids clipping inside either chat scroller.
  const menu = surface('div','mt-menu');
  menu.setAttribute('role','group');
  menu.setAttribute('aria-label','消息操作');
  menu.hidden = true;
  let opener, menuKey;
  function closeMenu(focus=false) {
    if (menu.hidden) return;
    menu.hidden = true;
    opener.setAttribute('aria-expanded','false');
    if (focus && opener.isConnected) opener.focus({preventScroll:true});
    opener = null;
  }
  function openMenu(anchor, key) {
    const wasOpen = opener === anchor;
    closeMenu();
    if (wasOpen) return;
    const item = lookup(key);
    if (!item) return;
    menuKey = key;
    opener = anchor;
    anchor.setAttribute('aria-expanded','true');
    const option = (id,label,run) => button(id,label,()=>{ closeMenu(true); run(item); });
    menu.replaceChildren(make('small','',item.role === 'assistant' ? (item.modelLabel || 'Codex') + ' 回答' : '我的消息'));
    if (item.role === 'user') menu.append(option('mt-copy-user','复制消息',copy));
    menu.append(option('mt-edit','编辑消息',edit),
      option('mt-single','导出此消息…',entry=>choose(entry.key)),
      option('mt-select','选择多条消息…',entry=>choose(entry.key,true)));
    menu.hidden = false;
    const rect = anchor.getBoundingClientRect();
    const top = rect.bottom + menu.offsetHeight + 8 <= innerHeight ? rect.bottom + 4 : rect.top - menu.offsetHeight - 4;
    menu.style.top = Math.max(6,top)+'px';
    menu.style.left = Math.max(6,Math.min(innerWidth-menu.offsetWidth-6, rect.right-menu.offsetWidth))+'px';
    menu.querySelector('button').focus({preventScroll:true});
  }
  document.addEventListener('pointerdown',e=>{
    if (!menu.hidden && !menu.contains(e.target) && !opener.contains(e.target)) closeMenu();
  },true);
  document.addEventListener('focusin',e=>{
    if (!menu.hidden && !menu.contains(e.target) && e.target!==opener) closeMenu();
  });
  window.addEventListener('resize',()=>closeMenu());
  document.addEventListener('scroll',e=>{if(!menu.hidden && !menu.contains(e.target)) closeMenu();},true);
  menu.addEventListener('keydown',e=>{
    if(e.key==='Escape') {e.preventDefault();e.stopPropagation();closeMenu(true);}
    if(e.key==='ArrowDown' || e.key==='ArrowUp'){
      e.preventDefault();
      const opts=[...menu.querySelectorAll('button')];
      opts[(opts.indexOf(document.activeElement)+(e.key==='ArrowDown'?1:-1)+opts.length)%opts.length].focus();
    }
  });

  function dialog(id, label) {
    const el = surface('dialog','mt-dialog');
    el.id = id;
    const title = make('h2','',label);
    title.id = id+'Title';
    el.setAttribute('aria-labelledby',title.id);
    const head = make('div','mt-head');
    const close = button('mt-close','×',()=>el.close());
    close.setAttribute('aria-label','关闭');
    head.append(title,close);
    el.append(head);
    return el;
  }
  const editor = dialog('messageEditor','编辑消息');
  const draft = make('textarea','mt-draft');
  draft.maxLength = 100000;
  draft.setAttribute('aria-label','消息内容');
  const editInfo = make('p','mt-hint');
  const error = make('div','mt-error');
  error.setAttribute('role','alert');
  const editActions = make('div','mt-foot');
  let editing;
  const restore = button('mt-restore','恢复原始消息',()=>commit(null));
  const apply = button('mt-primary mt-save','保存编辑',()=>commit(draft.value));
  editActions.append(restore,button('','取消',()=>editor.close()),apply);
  editor.append(editInfo,draft,error,editActions);
  function edit(item) {
    editing=item;
    editor.querySelector('h2').textContent='编辑消息 · '+(item.role==='user'?'我':(item.modelLabel || 'Codex'));
    editInfo.textContent='编辑版用于本地显示、引用、复制和导出。原始记录和动作参数保留，不会重新发送或改写文档。';
    draft.value=item.text;
    restore.hidden=!item.edited;
    error.textContent='';
    editor.showModal();
    draft.focus();
    draft.setSelectionRange(0,0);
    draft.scrollTop=0;
  }
  editor.oncancel=e=>{if(apply.disabled)e.preventDefault();};
  editor.onclose=()=>{editing=null;draft.value='';};
  async function commit(text) {
    if (!editing || apply.disabled) return;
    if (text!==null && !text.trim()) {error.textContent='消息不能为空。';return;}
    if (text===editing.text) return editor.close();
    error.textContent='';
    const buttons = editor.querySelectorAll('button');
    buttons.forEach(b=>{b.disabled=true;});
    try {
      await save(editing,text);
      editor.close();
      announce(text===null?'已恢复原始消息':'已保存编辑');
    } catch (e) {error.textContent=e.message || '保存失败，请重试。';}
    finally {buttons.forEach(b=>{b.disabled=false;});}
  }
  const manual=dialog('messageCopy','复制消息');
  const copyBox=make('textarea','mt-draft');
  copyBox.readOnly=true;
  manual.append(make('p','mt-hint','浏览器未允许自动复制。请按 ⌘C 或 Ctrl+C 复制选中的原文。'),copyBox);
  manual.onclose=()=>{copyBox.value='';};
  async function copy(item) {
    if (!item) return;
    try {
      await navigator.clipboard.writeText(item.text);
      announce('已复制消息');
    } catch {
      copyBox.value=item.text;
      manual.showModal();
      copyBox.focus();
      copyBox.select();
    }
  }

  const picker=dialog('chatExport','导出对话');
  const filter=make('input','mt-search');
  filter.type='search';
  filter.placeholder='搜索文件名或消息内容';
  filter.setAttribute('aria-label','筛选消息');
  const list=make('div','mt-list');
  list.setAttribute('role','group');
  list.setAttribute('aria-label','选择要导出的消息');
  const summary=make('strong','mt-count');
  summary.setAttribute('aria-live','polite');
  const download=button('mt-primary mt-download','下载',exportFile);
  const format=make('select','mt-format');
  format.setAttribute('aria-label','导出格式');
  format.add(new Option('HTML · 可离线检索','html'));
  format.add(new Option('Markdown · 原文','md'));
  const context=make('label','mt-context');
  const quoted=make('input');
  quoted.type='checkbox';
  context.append(quoted,'附带引用片段');
  const selection=make('div','mt-selectors');
  const all=button('mt-all','全选',()=>select('all'));
  const replies=button('mt-replies','只选回答',()=>select('assistant'));
  const clear=button('mt-clear','清空',()=>select('clear'));
  selection.append(summary,all,replies,clear);
  const footer=make('div','mt-foot');
  footer.append(context,format,download);
  const status=make('div','mt-error');
  status.setAttribute('role','alert');
  const hint=make('p','mt-hint','范围为当前对话中已完成的消息，按时间顺序导出。只包含勾选的内容。');
  picker.append(hint,filter,selection,list,status,footer);

  let rows=[], autoFilter=false;
  function counts(){
    let n=0, hidden=0, hasQuotes=false;
    for (const row of rows) {
      if (!row.check.checked) continue;
      n++;
      if(row.label.hidden) hidden++;
      if(row.item.quote) hasQuotes=true;
    }
    summary.textContent='已选 '+n+' / '+rows.length+' 条'+(hidden?'（含隐藏 '+hidden+' 条）':'');
    download.disabled=!n;
    quoted.disabled=!hasQuotes;
  }
  function select(which){
    autoFilter=which==='all' && !filter.value.trim();
    for (const r of rows)
      r.check.checked=!r.label.hidden && (which==='all'||which===r.item.role);
    counts();
  }
  function search(){
    const q=filter.value.toLocaleLowerCase().trim();
    let found=0;
    for (const r of rows){
      r.label.hidden=!!q && !r.item.file.toLocaleLowerCase().includes(q) && !r.item.text.toLocaleLowerCase().includes(q);
      if(autoFilter)r.check.checked=!r.label.hidden;
      if(!r.label.hidden)found++;
    }
    all.textContent=q?'全选匹配项':'全选';
    status.textContent=found?'':'没有匹配的消息。';
    list.scrollTop=0;
    counts();
  }
  filter.oninput=search;
  function choose(key=null,multiple=false){
    const single=key!==null && !multiple;
    const entries=messages().filter(item=>!single || item.key===key);
    if (!entries.length) return announce('还没有已完成的消息。');
    autoFilter=key===null;
    picker.querySelector('h2').textContent=single?'导出此消息':'导出对话';
    filter.hidden=selection.hidden=single;
    hint.textContent=single?'只导出这条消息。':'范围为当前对话中已完成的消息，按时间顺序导出。只包含勾选的内容。';
    const fragment=document.createDocumentFragment();
    let active;
    rows=entries.map(item=>{
      const label=make('label','mt-row');
      const check=make('input');
      check.type='checkbox';
      check.checked=key===null || item.key===key;
      check.disabled=single;
      check.onchange=()=>{autoFilter=false;counts();};
      const body=make('span','mt-preview');
      const time=new Date(item.time);
      const when=isNaN(time.getTime())?'':time.toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'});
      const who=item.role==='user'?'我':(item.modelLabel || 'Codex');
      const heading=make('span','mt-line');
      heading.append(make('b','',who),make('span','',item.file),make('time','',when));
      const excerpt=make('span','mt-excerpt',item.text.slice(0,180));
      body.append(heading,excerpt);
      label.append(check,body);
      if(key===item.key) active=label;
      fragment.append(label);
      return {item,check,label};
    });
    list.replaceChildren(fragment);
    quoted.checked=false;
    filter.value='';
    status.textContent='';
    all.textContent='全选';
    counts();
    picker.showModal();
    if(active) active.scrollIntoView({block:'center'});
    else list.scrollTop=0;
    if(key && !multiple) format.focus(); else filter.focus();
  }
  picker.onclose=()=>{rows=[];list.replaceChildren();filter.value='';};
  function exportFile(){
    const selected=rows.filter(r=>r.check.checked);
    if(!selected.length) return;
    const latest=new Map(messages().map(m=>[m.key,m]));
    const data=[];
    for(const {item} of selected){
      const live=latest.get(item.key);
      if(!live || live.revision!==item.revision || live.text!==item.text){
        status.textContent='所选消息已变更或关闭。请重新打开导出窗口。';
        return;
      }
      const {role,text,file,time,kind,edited,modelLabel,quote}=item;
      data.push({role,text,file,time,kind,edited,modelLabel,quote:quoted.checked?quote:undefined});
    }
    const ext=format.value;
    try{
      const contents=renderChatExport(data,ext);
      const type=ext==='html'?'text/html':'text/markdown';
      const url=URL.createObjectURL(new Blob([contents],{type:type+';charset=utf-8'}));
      const link=make('a');
      link.download='Dolphin-'+new Date().toISOString().slice(0,10)+'-'+data.length+'.'+ext;
      link.href=url;
      picker.append(link);
      link.click();
      link.remove();
      setTimeout(()=>URL.revokeObjectURL(url),30000);
      picker.close();
    }catch(e){status.textContent=e.message || '导出失败，请重试。';}
  }
  trigger.onclick=()=>choose();
  let items=new Map();
  const lookup=key=>items.get(key);
  function attach(container,key,role='assistant'){
    const tools=make('span','message-tools');
    tools.dataset.messageKey=key;
    const badge=make('small','mt-edited','已编辑');
    tools.append(badge);
    if(role!=='user'){
      const ctrl=button('mt-copy','复制',()=>copy(lookup(key)));
      ctrl.title='复制消息 · Copy message';
      ctrl.setAttribute('aria-label','复制消息');
      tools.append(ctrl);
    }
    const more=button('mt-more','⋯',()=>openMenu(more,key));
    more.title=role==='user'?'我的消息 · 更多操作':'回答 · 更多操作';
    more.setAttribute('aria-label',more.title);
    more.setAttribute('aria-expanded','false');
    tools.append(more);
    container.append(tools);
  }
  function sync(){
    items=new Map(messages().map(m=>[m.key,m]));
    trigger.disabled=!items.size;
    if(!menu.hidden && (!opener.isConnected || !items.has(menuKey))) closeMenu();
    for(const tools of document.querySelectorAll('.message-tools[data-message-key]')){
      const item=lookup(tools.dataset.messageKey);
      tools.hidden=!item;
      tools.querySelector('.mt-edited').hidden=!item?.edited;
    }
  }
  return {attach,sync};
}
