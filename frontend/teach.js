// Each file keeps its teaching thread and draft while the shared chat is visible.
function createTeaching(options) {
  'use strict';
  const {doc,tab,jobs,cards,post,activate,refresh,notice,scrollChat}=options;
  const $ = id => document.getElementById(id);
  const input = $('query'), aside = input.closest('aside');
  const names = {explain:'自己讲',hint:'给点提示',rebuild:'合上重讲',transfer:'换个条件',retell:'AI 反讲',challenge:'辨错练习',comment:'我的点评',review:'下课评价'};
  // Only first-person examples can become drafts. Keep UI instructions separate.
  const examples = {
    comment:'我觉得你的推理在这一步有问题，因为…',
    explain:'我觉得这一步成立，因为…',
    hint:'我卡在…这一步，哪个条件能帮我？',
    rebuild:'已知…，因为…，所以…',
    transfer:'如果把…改成…，结论还成立吗？',
  };
  function enableExample(field, id, example, before) {
    const button=document.createElement('button');
    button.id=id;
    button.type='button';
    button.className='fill-lesson-example';
    button.hidden=true;
    button.innerHTML='<kbd>Tab</kbd> 填入示例';
    button.title='点击或按 Tab 填入示例，仍可编辑';
    button.setAttribute('aria-keyshortcuts','Tab');
    before.before(button);
    let composing=false;
    function suggestion() {
      if (field.value || composing || field.disabled || field.readOnly) return '';
      return example() || '';
    }
    function sync() {
      const hidden=!suggestion();
      if (button.hidden===hidden) return;
      button.hidden=hidden;
      if (hidden) field.removeAttribute('aria-describedby');
      else field.setAttribute('aria-describedby',button.id);
    }
    function adopt(event) {
      const text=suggestion();
      if (!text) return;
      event.preventDefault();
      field.focus();
      field.value=text;
      const gap=text.indexOf('…');
      if (gap>=0) field.setSelectionRange(gap,gap+1);
      // Keep draft persistence and manual voice corrections on the same path.
      field.dispatchEvent(new Event('input',{bubbles:true}));
    }
    button.onclick=adopt;
    field.addEventListener('compositionstart',()=>{composing=true;sync();});
    field.addEventListener('compositionend',()=>{composing=false;sync();});
    field.addEventListener('focus',sync);
    field.addEventListener('input',sync);
    field.addEventListener('keydown',event=>{
      if (event.key!=='Tab' || event.defaultPrevented || event.shiftKey || event.altKey ||
          event.ctrlKey || event.metaKey || event.isComposing || event.keyCode===229 ||
          event.repeat || document.activeElement!==field) return;
      adopt(event);
    });
    return sync;
  }
  const syncExample=enableExample(input,'fillLessonExample',()=>{
    const t=tab();
    return t?.study && examples[t.stage];
  },$('submitChat'));
  const variant=$('variant');
  enableExample(variant,'fillVariantExample',()=>variant.placeholder.replace(/^例如\s*/, ''),
    $('retellDialog').querySelector('.tutor-check'));
  const controls = Array.from($('learnStages').querySelectorAll('button'));
  const matches = (j, d=doc(), t=tab()) =>
    !!j.teach && d?.documentId===j.documentId && j.teach.lesson===t?.lesson;
  const tutor=createTutor({...options,matches,input});
  const save = async (d,action,fields) => {
    await post({...fields,action,documentId:d.documentId,opened:d.opened,revision:d.learning.revision});
    const latest=doc(d.documentId);
    if (!latest || latest.opened!==d.opened) throw new Error('文件已经关闭或重开，请核对知识图。');
    return latest;
  };
  const graph=createLearningMap({
    save:(d,fields)=>save(d,'saveConnection',fields),
    assess:(d,id,result)=>save(d,'reviewConnection',{id,result}),
    remove:(d,id)=>save(d,'deleteConnection',{id}),
    locate(id) {
      const j=jobs().find(x=>x.id===id);
      if (!j?.teach || !doc(j.documentId)) return notice('没有找到这次讲解。');
      if (doc()?.documentId!==j.documentId) activate(j.documentId);
      start(j.teach.lesson);
      const el=cards.get(j.id);
      if (el) {
        el.tabIndex=-1;
        el.focus({preventScroll:true});
        el.scrollIntoView({block:'center'});
      }
    },
  });
  const modeTabs=[$('exitLesson'),$('teachToggle')];
  function switchMode(study, lesson) {
    const t=tab();
    if (!t || t.closing || (t.study===study && lesson===undefined)) return;
    tutor.pause();
    // A selected passage can start an explanation. Keep chat-only citations
    // and file references with the original question.
    if (study && !t.study && !t.lessonDraft.input && !t.lessonDraft.quote && !t.lessonDraft.whole) {
      if (!t.quote?.answerId) t.lessonDraft.quote=t.quote;
      t.lessonDraft.whole=t.chat.whole;
    }
    if (study && (lesson!==undefined || !t.classId)) {
      tutor.begin(t,lesson ?? t.lesson);
      t.stage='explain';
      t.lesson=lesson ?? t.lesson;
    }
    t.study=study;
    input.value=t.composer.input;
    $('references').open=false;
    refresh();
    scrollChat();
  }
  function start(lesson) {
    switchMode(true,lesson);
    input.focus();
  }
  for (const button of modeTabs) {
    button.onclick=()=>switchMode(button===$('teachToggle'));
    button.onkeydown=event=>{
      if (event.altKey || event.ctrlKey || event.metaKey || event.isComposing) return;
      const other=modeTabs.find(element=>element!==button);
      const next={ArrowLeft:other,ArrowRight:other,Home:modeTabs[0],End:modeTabs[1]}[event.key];
      if (!next || next.disabled) return;
      event.preventDefault();
      next.click();
      next.focus({preventScroll:true});
    };
  }
  $('newLesson').onclick=()=>start('');
  $('learningGraph').onclick=()=>{tutor.pause();graph.open(doc());};
  $('reopenMaterial').onclick=()=>controls[0].click();
  for (const button of controls) button.onclick=()=>{
    const t=tab();
    t.stage=button.dataset.teach;
    refresh();
    input.focus();
  };
  function sync() {
    const d=doc(),t=tab(),active=!!t?.study;
    const recall=active && t.stage==='rebuild';
    graph.sync(d);
    tutor.sync(d,t,active);
    if (active && t.lesson) {
      const root=jobs().find(j=>j.id===t.lesson);
      if (!root) t.lesson='';
    }
    aside.classList.toggle('is-teaching',active);
    $('learningBar').hidden=$('learnStages').hidden=!active;
    const selected=active ? $('teachToggle') : $('exitLesson');
    for (const button of modeTabs) {
      button.disabled=!d || !!t?.closing || (button===$('teachToggle') && input.disabled);
      button.setAttribute('aria-selected',String(button===selected));
      button.tabIndex=button===selected ? 0 : -1;
    }
    $('chatScroll').setAttribute('aria-labelledby',selected.id);
    $('messages').setAttribute('aria-label',active?'本话题的讲解':'全部文件的对话');
    input.setAttribute('aria-label',active?'我的讲解':'问题或操作要求');
    $('recallCover').hidden=!recall;
    if (recall) {
      $('canvas').querySelectorAll('audio,video').forEach(player=>player.pause());
      $('quote').hidden=true;
    }
    const submit=$('submitChat');
    if (!submit.dataset.label) submit.dataset.label=submit.firstChild.nodeValue;
    submit.firstChild.nodeValue=active?'提交讲解 ':submit.dataset.label;
    syncExample();
    if (!active) return;
    const due=d.learning.edges.filter(edge=>Date.parse(edge.review?.due)<=Date.now()).length;
    $('learningGraph').textContent=due?'待复习 · '+due:'知识图 · '+d.learning.edges.length;
    for (const b of controls) b.setAttribute('aria-pressed',String(t.stage===b.dataset.teach));
    input.placeholder=examples[t.stage] || (t.stage==='review'?'补充最后一段讲解，或直接提交评价请求…':'');
    if (t.lesson && jobs().some(j=>matches(j) && ['queued','running'].includes(j.status))) {
      submit.disabled=true;
      $('hint').textContent='可继续起草，等追问返回再提交。另起话题可同时进行。';
      return;
    }
    if (!input.disabled && !t.draft) $('hint').textContent=recall
      ? '材料与旧回答已遮住。本轮仍用指定材料核对，不附上轮提示。'
      : '只读 · 常规追问用本话题最近 6 轮。'+(d.mediaUrl?'只读取播放位置和时间信息。':'');
  }
  function filter(j) {
    const t=tab();
    return !t?.study || (t.stage!=='rebuild' && matches(j));
  }
  function welcome(entries) {
    const t=tab();
    $('teachWelcome').hidden=!t?.study || t.stage==='rebuild' || entries.some(j=>matches(j));
    if (t?.study) $('welcome').hidden=true;
  }
  function attach(article,actions,j,saved) {
    const link=saved || j.connection;
    if (link) {
      const summary=document.createElement('div');
      summary.className='teach-candidate';
      const label=document.createElement('small');
      label.textContent=saved?'已收入知识图':'候选联系 · 待你核对';
      summary.append(label, link.from+' → '+link.relation+' → '+link.to);
      article.append(summary);
    }
    function add(text,cls,fn) {
      const b=document.createElement('button');
      b.className=cls;
      b.textContent=text;
      b.onclick=fn;
      actions.append(b);
    }
    tutor.annotate(article,actions,j);
    if (!['retell','challenge','review'].includes(j.teach.stage)) add(saved?'编辑已收录联系':link?'核对并收入知识图':'手动整理联系','keep-connection',()=>{
      if (doc()?.documentId!==j.documentId) activate(j.documentId);
      const d=doc();
      tutor.pause();
      if (d?.documentId===j.documentId) graph.open(d,j);
    });
    add('继续这次讲解','resume-lesson',()=>{
      if (doc()?.documentId!==j.documentId) activate(j.documentId);
      if (doc()?.documentId===j.documentId) start(j.teach.lesson);
    });
  }
  return {sync,switchMode,filter,welcome,attach,names,request:tutor.request,submitted:tutor.submitted,speaker:tutor.speaker};
}
