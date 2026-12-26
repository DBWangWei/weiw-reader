'use strict';

// Agent options and log pages belong to one open file, even in the shared chat.
function createAgentPanel({ $, doc, tab, post, notice, token }) {
  const settings = $('agentSettingsDialog'), warning = $('agentNetworkDialog');
  const model = $('agentModel'), webSwitch = $('agentWeb');
  const modelId = cfg => cfg.model || 'codex';
  const webEnabled = cfg => modelId(cfg) === 'codex' && cfg.web;
  const network = {
    pythonNetwork:{program:'python', label:'Python 使用 requests'},
    bashNetwork:{program:'bash', label:'Bash 使用 curl'}
  };
  const fields = {session:'agentSession', python:'agentPython', bash:'agentBash', autoMarks:'agentAuto',
    shared:'agentShared', pythonNetwork:'agentPythonNetwork', bashNetwork:'agentBashNetwork'};
  const modes = cfg => [
    cfg.session ? '持续会话' : '独立会话',
    cfg.shared && '共享文件夹', webEnabled(cfg) && '网页搜索',
    [cfg.python && (cfg.pythonNetwork ? 'Python (requests)' : 'Python'),
      cfg.bash && (cfg.bashNetwork ? 'Bash (curl)' : 'Bash')].filter(Boolean).join('+') ||
      (!cfg.shared && !webEnabled(cfg) && '工具关闭'),
    cfg.autoMarks && '自动批注'
  ].filter(Boolean).join(' · ');
  let editing;

  function checkSettings() {
    const cfg = doc(editing.id)?.agent;
    if (!cfg) return;
    const stale = cfg.revision !== editing.revision && !editing.saving;
    const blocked = editing.saving || editing.picking || cfg.busy || stale;
    const codex = model.value === 'codex', switching = model.value !== modelId(cfg);
    const modelUnavailable = !model.value || model.selectedOptions[0].disabled;
    model.disabled = blocked;
    $('agentModelCheck').hidden = codex || modelUnavailable;
    $('agentModelCheck').disabled = blocked || !!editing.checking;
    $('agentModelCheck').textContent = editing.checking ? '检查中…' : '检查连接';
    $('agentModelResult').hidden = codex || !editing.result;
    $('agentModelResult').textContent = editing.result || '';
    model.setAttribute('aria-invalid', String(modelUnavailable));
    $('agentProvider').textContent = codex ? ' Codex CLI 使用的模型服务商' : ' DeepSeek';
    $('agentSessionHelp').textContent = codex ?
      '通过 Codex CLI 接续本文件的会话。之前发送的正文、引用和工具结果可能继续作为上下文。' :
      '工作台会从本机读取当前会话最近六轮的问答片段，随新问题发给 DeepSeek。';
    // Keep the Codex preference separate from the selected model's active permissions.
    webSwitch.disabled = blocked || !codex;
    webSwitch.checked = codex && editing.web;
    $('agentWebHelp').textContent = codex ?
      '允许 Codex 搜索公开网页、打开链接。搜索词和网址会发往外部服务。沙箱程序的联网权限在下方单独设置。' :
      'Dolphin 尚未接入 DeepSeek 网页搜索。切回 Codex 会恢复搜索设置。下方授权的 requests 或 curl 可读取指定的公开网址。';
    const shared = $('agentShared').checked;
    const sharingOnline = shared && (webSwitch.checked || Object.keys(network).some(k => $(fields[k]).checked));
    const accessChanged = shared !== cfg.shared || webSwitch.checked !== webEnabled(cfg) ||
      (shared && editing.path !== cfg.sharedPath) ||
      Object.keys(network).some(k => $(fields[k]).checked !== !!cfg[k]);
    const newSession = !switching && cfg.connected && $('agentSession').checked && accessChanged;
    $('agentSharedFolder').hidden = !shared;
    const path = $('agentSharedPath');
    if (path.textContent !== editing.path) path.textContent = editing.path;
    $('agentPickShared').disabled = blocked;
    $('agentRevealShared').hidden = !cfg.shared || cfg.sharedPath !== editing.path;
    $('agentRevealShared').disabled = editing.saving || editing.picking || stale;
    $('agentPickShared').textContent = editing.picking ? '选择中…' : '选择文件夹…';
    $('agentDefaultShared').disabled = blocked || editing.path === cfg.defaultSharedPath;
    $('agentCombinedWarning').hidden = !sharingOnline;
    $('agentSessionWarning').hidden = !newSession;
    $('agentAccessWarnings').hidden = !sharingOnline && !newSession;
    for (const [key, id] of Object.entries(fields)) {
      const unavailable = !cfg.backend && (key === 'python' || key === 'bash');
      const program = network[key]?.program;
      $(id).disabled = blocked || (unavailable && !cfg[key]) ||
        !!(program && (!$(fields[program]).checked || (!cfg.backend && !cfg[key])));
    }
    const reset = newSession || editing.reset || !$('agentSession').checked;
    const connected = codex ? '已连接本文件的 Codex CLI 会话。' : '可接续本机保存的 DeepSeek 会话。';
    $('agentSessionState').classList.toggle('switching', switching);
    $('agentSessionState').textContent = switching ?
      '切换模型会重置会话。原有聊天记录仍可查看，不会自动发给新模型。' :
      cfg.connected ? (reset ? '保存后不再接续旧会话。已有记录会保留。' : connected) :
      ($('agentSession').checked ? '下次发送时创建新会话。' : '每次请求独立运行。');
    $('agentReset').disabled = blocked || switching || newSession || !cfg.connected || !$('agentSession').checked;
    $('agentReset').textContent = editing.reset ? '取消重置' : '重置会话';
    $('agentReset').setAttribute('aria-pressed', String(editing.reset));
    $('agentBackend').textContent = cfg.backend || '本机隔离环境不可用';
    $('agentNetworkConfirm').disabled = blocked;
    $('agentSave').disabled = blocked || modelUnavailable || warning.open;
    $('agentSave').textContent = editing.saving ? '保存中…' : '保存设置';
    settings.querySelector('[data-close]').textContent = editing.saving ? '关闭' : '取消';
    const msg = stale ? '设置已在其他窗口更新，请关闭后重试。' :
      cfg.busy ? '当前文件有任务正在处理，结束后可修改设置。' :
      modelUnavailable ? '当前模型不可用，请选择可用的模型。' : editing.error;
    $('agentSettingsStatus').textContent = msg;
    $('agentSettingsStatus').hidden = !msg;
  }
  $('agentSettings').onclick = () => {
    const d = doc();
    editing = { id:d.documentId, opened:d.opened, revision:d.agent.revision, path:d.agent.sharedPath,
      web:d.agent.web, confirmed:new Set(), reset:false, error:'' };
    $('agentSettingsName').textContent = '仅对当前文件生效 · ' + d.name;
    const models = d.agent.models || [{id:'codex', label:'Codex', available:true}];
    model.replaceChildren(...models.map(({id, label, available}) => {
      const option = new Option(available ? label : label + '（不可用）', id);
      option.disabled = !available;
      return option;
    }));
    model.value = modelId(d.agent);
    $('agentModelKey').hidden = !models.some(m => m.id !== 'codex' && !m.available);
    for (const [key, id] of Object.entries(fields)) $(id).checked = d.agent[key];
    checkSettings();
    settings.showModal();
    settings.scrollTop = 0;
  };
  model.onchange = () => { editing.error = ''; checkSettings(); };
  $('agentModelCheck').onclick = async () => {
    const here = editing;
    here.checking = true;
    here.result = '仅查询模型列表，不发送聊天或文件。';
    checkSettings();
    try {
      await post({ action:'checkDeepSeek', documentId:here.id, opened:here.opened });
      here.result = 'DeepSeek 认证成功，已获取模型列表。未发送聊天或文件。';
    } catch (err) {
      here.result = err.message;
    } finally {
      here.checking = false;
      if (editing === here && settings.open) checkSettings();
    }
  };
  webSwitch.onchange = () => { editing.web = webSwitch.checked; checkSettings(); };
  for (const key of ['session','shared']) $(fields[key]).onchange = checkSettings;
  // A pending permission belongs to this edit only. Disabling the interpreter
  // revokes its network switch, and re-enabling either always requires consent.
  for (const [key, {program,label}] of Object.entries(network)) {
    const control = $(fields[key]);
    $(fields[program]).onchange = () => {
      if (!$(fields[program]).checked) {
        control.checked = false;
        editing.confirmed.delete(key);
      }
      checkSettings();
    };
    control.onchange = () => {
      editing.confirmed.delete(key);
      if (control.checked) {
        editing.pendingNetwork = key;
        $('agentNetworkTitle').textContent = '允许 ' + label + ' 联网？';
        warning.showModal();
      }
      checkSettings();
    };
  }
  function decideNetwork(accept) {
    const key = editing.pendingNetwork;
    if (!key) return;
    if (accept && !$('agentNetworkConfirm').disabled) editing.confirmed.add(key);
    else $(fields[key]).checked = false;
    editing.pendingNetwork = null;
    warning.close();
    checkSettings();
  }
  $('agentNetworkCancel').onclick = () => decideNetwork(false);
  $('agentNetworkConfirm').onclick = () => decideNetwork(true);
  warning.oncancel = e => { e.preventDefault(); decideNetwork(false); };
  $('agentPickShared').onclick = async () => {
    const here = editing;
    here.picking = true;
    here.error = '';
    checkSettings();
    try {
      const result = await post({action:'pickShared', documentId:here.id, opened:here.opened});
      if (result.pickedSharedPath) here.path = result.pickedSharedPath;
    } catch (err) {
      here.error = err.message;
    } finally {
      here.picking = false;
      if (editing === here && settings.open) checkSettings();
    }
  };
  $('agentDefaultShared').onclick = () => {
    editing.path = doc(editing.id).agent.defaultSharedPath;
    editing.error = '';
    checkSettings();
  };
  $('agentRevealShared').onclick = async () => {
    const here = editing;
    here.error = '';
    try {
      await post({action:'revealShared', documentId:here.id, opened:here.opened, sharedPath:here.path});
    } catch (err) { here.error = err.message; }
    if (editing === here && settings.open) checkSettings();
  };
  $('agentCopyShared').onclick = () => journal.copyText(
    $('agentCopyShared'),editing.path,() => $('agentSharedPath')
  );
  $('agentReset').onclick = () => {
    editing.reset = !editing.reset;
    checkSettings();
  };
  $('agentSave').onclick = async () => {
    const here = editing;
    const body = {action:'agentSettings', documentId:here.id, opened:here.opened,
      model:model.value, web:model.value === 'codex' ? here.web : doc(here.id).agent.web,
      revision:here.revision, reset:here.reset, sharedPath:here.path, networkConfirmed:[...here.confirmed]};
    for (const [key, id] of Object.entries(fields)) body[key] = $(id).checked;
    here.saving = true;
    checkSettings();
    try {
      await post(body);
      if (editing === here) settings.close();
    } catch (err) {
      here.saving = false;
      here.error = err.message;
      if (editing === here) checkSettings();
    }
  };

  const journal = createAgentLog({ $, doc, notice, token, modes });
  // Usage comes from recorded events. Merely granting a capability must not
  // look like a request has already gone out.
  function showUsage(container, used = [], job = '', docId) {
    const signature = used.join(',');
    if (container.dataset.used === signature) return;
    container.dataset.used = signature;
    container.replaceChildren();
    if (!job) {
      const caption = document.createElement('small');
      caption.textContent = '本文件';
      container.append(caption);
    }
    function badge(filter, label) {
      const button = document.createElement('button');
      button.dataset.network = filter;
      button.textContent = label;
      button.title = label + ' · 查看' + (job ? '本次任务' : '本文件') + '的联网日志';
      button.setAttribute('aria-label',button.title);
      button.onclick = () => journal.openLog(job,docId ?? doc()?.documentId,false,filter);
      container.append(button);
    }
    const programs = [used.includes('python') && 'Python',used.includes('bash') && 'Bash'].filter(Boolean);
    if (programs.length) badge('network', programs.join(' / ') + ' 已联网');
    if (used.includes('web')) badge('web','已用网页搜索');
    container.hidden = !container.querySelector('button');
  }
  function sync() {
    const d = doc(), cfg = d?.agent;
    const disabled = !d || !!tab()?.closing;
    $('agentSettings').disabled = disabled || !cfg;
    $('agentLog').disabled = disabled;
    showUsage($('agentUsage'), cfg?.networkUsed);
    $('agentSummary').textContent = !cfg ? '未打开文件' :
      tab()?.view === 'original' ? '原件对照 · 独立会话 · 工具关闭' :
      !cfg.backend && (cfg.python || cfg.bash) ? '工具不可用，请检查设置' : modes(cfg);
    $('agentSummary').title = $('agentSummary').textContent;
    for (const key of ['agentSettings','agentSummary']) {
      $(key).classList.toggle('enabled', !!cfg && (webEnabled(cfg) || Object.keys(fields).some(k => cfg[k])));
    }
    if (settings.open) {
      if (doc(editing.id)?.opened !== editing.opened) {
        if (warning.open) warning.close();
        settings.close();
      } else checkSettings();
    }
    journal.sync();
  }
  return { sync, showUsage, openLog:journal.openLog };
}
