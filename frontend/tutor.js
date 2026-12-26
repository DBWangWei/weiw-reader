// The student and observer share a document thread, never a persistent model session.
function createTutor(options) {
  'use strict';
  const {input,doc,tab,jobs,post,memory,notice,refresh,send,matches}=options;
  const $=id=>document.getElementById(id);
  const profileKey='dolphin.tutor.v1';
  const audiences={beginner:'初学者',curious:'好奇的学生',rigorous:'严谨的学生',interdisciplinary:'跨专业学生',inventive:'探索者'};
  const modes={natural:'自然提问',silent:'不打断 · 手动提交',curious:'好奇追问',critical:'检查推理',adaptive:'自适应追问'};
  const profile={audience:'beginner',interrupt:'natural',language:'zh-CN',personal:false,background:''};
  try {
    const p=JSON.parse(localStorage.getItem(profileKey));
    if (p && Object.hasOwn(audiences,p.audience) && Object.hasOwn(modes,p.interrupt)) {
      profile.audience=p.audience;
      profile.interrupt=p.interrupt;
      profile.personal=p.personal===true;
      if (p.language==='en-US') profile.language=p.language;
      if (typeof p.background==='string') profile.background=p.background.slice(0,300);
    }
  } catch { /* Private browsing may forbid local storage. */ }
  function persist() {
    try {localStorage.setItem(profileKey, JSON.stringify(profile));}
    catch {notice('浏览器无法保存学生设置，仅在本次打开时生效。');}
    refresh();
  }
  const relevant=()=>jobs().filter(j=>matches(j));
  const busy=()=>relevant().some(j=>j.status==='running'||j.status==='queued');
  function key() {return [doc()?.opened,doc()?.documentId,doc()?.agent?.model,tab()?.classId].join('/');}
  let speaking=false, listening=false, interim='', consented=false;
  let activeKey='',speechTurn='',memoryStamp='';
  const isRetell=j=>['retell','challenge'].includes(j?.teach?.stage);
  const speaker=j=>j.teach.stage==='review'?'听课评议员':isRetell(j)?'AI 学生 · 请你核对':'AI 学生';
  const voice=createLessonVoice({
    input,
    readContext:()=>({key:key(),active:!!tab()?.study&&!tab()?.closing&&!tab()?.draft,
      mode:profile.interrupt,language:profile.language,busy:busy()}),
    submit:()=>{ if (tab()?.study && !$('submitChat').disabled) send(); },
    error:notice,
    status:s=>{({speaking,listening,interim}=s);paintAudio();}
  });
  function paintAudio() {
    const sayReplies=!!tab()?.sayReplies;
    $('listenLesson').textContent=listening?'暂停听讲':speaking?'打断朗读':'语音讲课';
    $('listenLesson').setAttribute('aria-pressed',String(listening));
    $('speakLesson').setAttribute('aria-pressed',String(sayReplies));
    $('speakLesson').textContent=sayReplies?'自动读出':'朗读关';
    $('speakLesson').title='自动朗读新回答。语音合成可能由浏览器在线处理。';
    $('tutorState').textContent=interim || (speaking?'正在朗读 · 麦克风暂停':[
      listening?'正在听':'',audiences[profile.audience],modes[profile.interrupt],
      profile.personal?'个人学生':'本话题'].filter(Boolean).join(' · '));
  }
  function pause(){voice.pause();voice.stopSpeaking();}
  // A modal can obscure the listening indicator and take focus from the draft.
  document.addEventListener('focusin',event=>{
    if ((listening || speaking) && event.target.closest('dialog[open]')) pause();
  });
  function begin(t,lesson) {
    if (t.lesson!==lesson || !lesson) t.goal=jobs().find(j=>j.id===lesson)?.teach?.settings?.goal||'';
    // The browser's listening session survives assignment of the first server turn ID.
    t.classId=crypto.randomUUID();
    t.pendingReply='';
  }
  function request(t) {
    const result={stage:t.stage,lesson:t.lesson};
    const {audience,interrupt,background,personal}=profile;
    if (audience!=='beginner'||interrupt!=='natural'||background||personal||t.goal) {
      result.settings={audience,interrupt,background,personal,goal:t.goal||''};
    }
    return result;
  }
  function submitted(id,t) {
    // A retelling can finish while the file is in chat. Only the uninterrupted
    // foreground lesson may play that reply out loud.
    t.pendingReply=speechTurn=id;
    if (t.stage==='review') pause();
  }
  const form=$('tutorForm');
  $('tutorSettings').onclick=()=>{
    pause();
    for(const [name,value] of Object.entries({...profile,goal:tab().goal||''})) {
      const field=form.elements.namedItem(name);
      if (field.type==='checkbox') field.checked=value;
      else field.value=value;
    }
    $('tutorDialog').showModal();
  };
  form.onsubmit=e=>{
    e.preventDefault();
    const data=new FormData(form);
    for(const name of Object.keys(profile)) profile[name]=name==='personal'?data.has(name):data.get(name).trim();
    tab().goal=data.get('goal').trim();
    $('tutorDialog').close();
    persist();
  };
  $('listenLesson').onclick=()=>{
    if(speaking) return voice.stopSpeaking();
    if(listening) return voice.pause();
    if(!voice.supported) return notice('当前浏览器没有可用的语音识别，请用键盘或系统听写输入。');
    if(consented) return voice.start();
    $('voiceTerms').textContent='当前方式为「'+modes[profile.interrupt]+'」。除「不打断」外，语音停顿后会自动提交整段转写。手动更改会取消自动提交。可点「学生设置」更改。'+
      (voice.canSpeak?'开始后将自动朗读新回复，浏览器可能在线合成语音，可随时关闭。':'');
    $('voiceConsent').showModal();
  };
  $('acceptVoice').onclick=()=>{
    $('voiceConsent').close();
    consented=true;
    tab().sayReplies=voice.canSpeak;
    notice();voice.start();
  };
  $('speakLesson').onclick=()=>{
    const t=tab();
    t.sayReplies=!t.sayReplies;
    if(!t.sayReplies)voice.stopSpeaking();
    paintAudio();
  };
  $('skipComment').onclick=()=>{tab().stage='explain';refresh();input.focus();};
  function sendAs(stage,command) {
    if (!tab()?.study||busy())return;
    pause();
    tab().stage=stage;
    if (!input.value.trim()) {
      input.value=command;
      input.dispatchEvent(new Event('input',{bubbles:true}));
    }
    refresh();
    send();
  }
  $('retellLesson').onclick=()=>{
    if (input.value.trim())return notice('请先提交或移走正在写的讲解，再请学生反讲。');
    pause();
    $('variant').value='';
    $('challengeLesson').checked=false;
    $('retellDialog').showModal();
  };
  $('doRetell').onclick=()=>{
    const challenge=$('challengeLesson').checked;
    $('retellDialog').close();
    sendAs(challenge?'challenge':'retell',$('variant').value.trim()||
      (challenge?'请根据这节课试讲一个待核对的变式，让我找出问题。':'请用你学到的理由讲给我听，让我点评。'));
  };
  $('reviewLesson').onclick=()=>sendAs('review','下课，请评价这次讲解。');

  function item(tag,text,cls='') {
    const el=document.createElement(tag);el.className=cls;el.textContent=text;return el;
  }
  const triple=e=>[e.from,e.relation,e.to].join(' → ');
  const day=e=>e.created.slice(0,10);
  const dialog=$('memoryDialog');
  let writing=false;
  async function change(body,d,revision) {
    if(writing)return;
    writing=true;
    $('memError').textContent='';
    try {
      await post({...body,action:body.action,documentId:d.documentId,opened:d.opened,revision});
    } catch(e) {$('memError').textContent=e.message;}
    finally {writing=false;}
  }
  function displayMemory() {
    const d=doc(),{revision,items}=memory();
    memoryStamp=[d.opened,revision,d.learning.revision].join('/');
    $('useMemory').checked=profile.personal;
    const selected=new Set(items.filter(e=>e.documentId===d.documentId).map(e=>e.edgeId));
    const available=d.learning.edges.filter(e=>!selected.has(e.id));
    for(const [id,entries,approved] of [['memList',items,true],['memAvailable',available,false]]) {
      const list=$(id);
      list.replaceChildren();
      for(const edge of entries) {
        const row=item('div','','memory-row'),details=item('details','');
        details.append(item('summary',triple(edge)), item('small',[approved?day(edge)+' · 授权':'',edge.reason,edge.boundary].filter(Boolean).join(' · ')||'未填写理由'));
        const button=item('button',approved?'撤回':'允许跨课使用',approved?'memory-forget':'memory-add');
        button.onclick=()=>change(approved?{action:'forgetMemory',id:edge.id}:
          {action:'rememberEdge',edgeId:edge.id,graphRevision:d.learning.revision},d,revision);
        row.append(details,button);list.append(row);
      }
      if(!entries.length)list.append(item('p',approved?'还没有授权。':'暂无可选联系。先在「知识图」保存一条联系。'));
    }
    $('clearMemories').disabled=!items.length;
    $('clearMemories').onclick=()=>{
      if(confirm('撤回全部跨课授权？各文件中的知识图会保留。'))change({action:'clearMemories'},d,revision);
    };
  }
  $('memoryShelf').onclick=()=>{
    pause();$('memError').textContent='';displayMemory();dialog.showModal();
  };
  $('useMemory').onchange=e=>{profile.personal=e.target.checked;persist();};

  function sync(d,t,active) {
    $('tutorBar').hidden=!active;
    if(!active || activeKey!==key()) {
      for(const id of ['tutorDialog','voiceConsent','memoryDialog','retellDialog']) if($(id).open)$(id).close();
      speechTurn='';activeKey=active?key():'';
    }
    voice.sync();
    if(!active)return;
    const history=relevant(),waiting=busy();
    const last=history.filter(j=>j.status==='done').at(-1);
    if(t.pendingReply) {
      const j=history.find(x=>x.id===t.pendingReply);
      if(!j||j.status==='done'||j.status==='error') t.pendingReply='';
      if(j?.status==='done'&&!t.lessonDraft.input) {
        if(isRetell(j)&&t.stage==='explain') t.stage='comment';
        if(j.id===speechTurn&&t.sayReplies&&!document.hidden&&!interim&&!document.querySelector('dialog[open]'))
          voice.speak((j.teach.stage==='challenge'?'辨错练习，请核对以下试讲。':'')+j.answer);
      }
    }
    if(dialog.open&&memoryStamp!==[d.opened,memory().revision,d.learning.revision].join('/'))displayMemory();
    $('memoryShelf').textContent='长期记忆'+(profile.personal?' · '+memory().items.length:'');
    $('retellLesson').disabled=waiting||!last||input.disabled||!!t.draft;
    $('reviewLesson').disabled=waiting||(!last&&!input.value.trim())||input.disabled||!!t.draft;
    $('commentPrompt').hidden=t.stage!=='comment';
    $('listenLesson').disabled=input.disabled||!!t.draft;
    $('speakLesson').disabled=!voice.canSpeak;
    paintAudio();
    if(!voice.canSpeak)$('speakLesson').textContent='无朗读';
  }
  function annotate(article,actions,j) {
    const info=j.teach;
    if(info.recall?.length) {
      const box=item('details','','recall-evidence');
      box.append(item('summary','本轮提供了 '+info.recall.length+' 条长期记忆'));
      for(const link of info.recall)box.append(item('p',day(link)+' · '+triple(link)));
      article.append(box);
    }
    if(info.stage==='review') {
      article.classList.add('observer-review');
      const c=info.coverage;
      if(c)article.append(item('small','复盘前 '+c.included+' / '+c.total+' 轮'+(c.excerpted?' · 含节选':'')+'，另含本轮输入。'));
    }
    if(isRetell(j)) {
      article.append(item('p',info.stage==='challenge'?'辨错练习 · 以上试讲可能有误，请先核对。':'听完后，你会怎样点评这段推理？','challenge-note'));
      const respond=item('button','我来点评','comment-reply');
      respond.onclick=()=>{
        if(!matches(j)||!tab()?.study||relevant().filter(x=>x.status==='done').at(-1)?.id!==j.id)
          return notice('请在对应话题的反讲后立即点评，或重新发起反讲。');
        tab().stage='comment'; refresh();input.focus();
      };
      actions.append(respond);
    }
  }
  return {begin,request,submitted,speaker,pause,sync,annotate};
}
