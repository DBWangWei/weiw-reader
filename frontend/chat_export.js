// The exporter accepts only the already selected, displayed messages. Never serialize
// a workspace record, an edited message's original, or any ambient document state.
function renderChatExport(messages, format) {
  'use strict';
  const labels = new Map([['question','Ask'], ['teach','教 Agent'], ['act','Act'], ['revision','修订'],
    ['replace','替换'], ['canvas','编辑']]);
  const date = new Intl.DateTimeFormat('zh-CN', {year:'numeric', month:'2-digit', day:'2-digit',
    hour:'2-digit', minute:'2-digit', hourCycle:'h23'});
  const rows = messages.map(({role, text, file, time, kind, quote, edited, modelLabel}, i) => {
    const at = new Date(time);
    return {
      id:i+1, number:String(i+1).padStart(2,'0'), user:role === 'user',
      speaker:role === 'user' ? '我' : (modelLabel || 'Codex'), mode:labels.get(kind) || '',
      file:String(file || '').replace(/[\r\n]+/g, ' '),
      stamp:isNaN(at.getTime()) ? '' : date.format(at),
      quote:role === 'user' && quote ? String(quote) : '',
      text:String(text ?? ''), edited:edited === true,
    };
  });
  if (format === 'md') {
    return '# Dolphin 对话记录\n\n' + rows.map(m => {
      const header = [m.number, m.speaker, m.file, m.mode, m.stamp, m.edited && '已编辑'].filter(Boolean);
      const quote = m.quote ? '> ' + m.quote.replace(/\r\n?|\n/g,'\n> ') + '\n\n' : '';
      return '## ' + header.join(' · ') + '\n\n' + quote + m.text;
    }).join('\n\n') + '\n';
  }
  if (format !== 'html') throw new Error('不支持此对话导出格式。');

  // Only this fixed set of Markdown constructs creates markup. Links, image URLs,
  // and arbitrary HTML remain inert text. Keep original source separately for copy.
  const escape = s => s.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;')
    .replaceAll('"','&quot;').replaceAll("'",'&#39;');
  const inline = text => escape(text).replace(
    /`([^`\n]+)`|\*\*([^*\n]+)\*\*|\*([^*\n]+)\*|~~([^~\n]+)~~/g,
    (_, code, strong, em, strike) => {
      if (code) return '<code>' + code + '</code>';
      if (strong) return '<strong>' + strong + '</strong>';
      if (em) return '<em>' + em + '</em>';
      return '<del>' + strike + '</del>';
    });
  function markdown(source) {
    const lines = source.replace(/\r\n?/g,'\n').split('\n');
    const html = [];
    let group = '', body = [];
    function flush() {
      if (!group) return;
      html.push('<' + group + '>' + body.join('\n') + '</' + group + '>');
      group = '';
      body = [];
    }
    for (let i=0; i<lines.length; i++) {
      const line = lines[i];
      const fence = line.match(/^\s*(`{3,}|~{3,})/);
      if (fence) {
        flush();
        const block = [];
        while (++i < lines.length && !lines[i].trimStart().startsWith(fence[1])) block.push(lines[i]);
        html.push('<pre><code>' + escape(block.join('\n')) + '</code></pre>');
        continue;
      }
      const heading = line.match(/^\s*(#{1,6})\s+(.+)$/);
      if (heading) {
        flush();
        const h = 'h' + Math.min(6,heading[1].length+2);
        html.push('<'+h+'>' + inline(heading[2]) + '</'+h+'>');
        continue;
      }
      if (!line.trim()) { flush(); continue; }
      const bullet = line.match(/^\s*([-*+]|\d+[.)])\s+(.*)$/);
      const quote = line.match(/^\s*> ?(.*)$/);
      const tag = bullet ? (/^\d/.test(bullet[1]) ? 'ol' : 'ul') : quote ? 'blockquote' : 'p';
      if (tag !== group) flush();
      group = tag;
      body.push(bullet ? '<li>'+inline(bullet[2])+'</li>' : inline(quote ? quote[1] : line));
    }
    flush();
    return html.join('\n');
  }

  const files = [...new Set(rows.map(m=>m.file))];
  const options = files.map(file => '<option>' + escape(file) + '</option>').join('');
  const index = rows.map(m => {
    const title = m.text.trim().replace(/^[#>*` ]+/,'').split('\n',1)[0].slice(0,110);
    return `<a href="#msg-${m.id}"><span>${m.number}</span><div><small>${escape(m.speaker)} · ${escape(m.file)}</small><b>${escape(title) || '…'}</b></div></a>`;
  }).join('\n');
  const articles = rows.map(m => `
<article id="msg-${m.id}" tabindex="-1" data-role="${m.user?'user':'assistant'}" data-source="${escape(JSON.stringify(m.text))}">
  <header>
    <h2><span>${m.number}</span> ${escape(m.speaker)}</h2>
    <button class="copy" title="复制原始 Markdown">复制消息</button>
  </header>
  <div class="meta"><span class="file">${escape(m.file)}</span>${m.mode ? '<span>'+m.mode+'</span>':''}<time>${m.stamp}</time>${m.edited?'<span>已编辑</span>':''}</div>
  ${m.quote ? '<details><summary>引用原文</summary><blockquote>'+escape(m.quote)+'</blockquote></details>':''}
  <div class="body">${markdown(m.text)}</div>
</article>`).join('\n');

  // Stringified into the exported page, with no dependency on Dolphin or the host.
  function archiveControls() {
    const $ = id => document.getElementById(id);
    const search = $('search'), file = $('file'), role = $('role');
    const links = [...$('index').querySelectorAll('a')];
    const entries = [...document.querySelectorAll('main article')].map((el,i) => {
      const text = JSON.parse(el.dataset.source);
      const name = el.querySelector('.file').textContent;
      const quote = el.querySelector('details blockquote')?.textContent || '';
      return {el, link:links[i], text, name, content:[name,text,quote].join('\n').toLowerCase()};
    });
    let visible = entries, active, scheduled = false;
    function track() {
      scheduled = false;
      let low = 0, high = visible.length;
      while (low < high) {
        const mid = Math.floor((low+high)/2);
        if (visible[mid].el.getBoundingClientRect().top <= 90) low = mid+1;
        else high = mid;
      }
      const item = visible[Math.max(0,low-1)];
      if (item === active) return;
      active?.link.removeAttribute('aria-current');
      active = item;
      if (item) {
        item.link.setAttribute('aria-current','location');
        const nav = $('index'), a = item.link.getBoundingClientRect(), b = nav.getBoundingClientRect();
        if (a.top < b.top || a.bottom > b.bottom) nav.scrollTop += a.top-b.top - b.height/3;
      }
    }
    function filter() {
      const term = search.value.trim().toLowerCase();
      visible = entries.filter(({el,link,name,content}) => {
        const match = (!role.value || role.value === el.dataset.role) &&
          (!file.selectedIndex || file.value === name) && content.includes(term);
        link.hidden = el.hidden = !match;
        return match;
      });
      $('count').textContent = visible.length + ' / ' + entries.length + ' 条消息';
      $('empty').hidden = !!visible.length;
      window.scrollTo(0,0);
      $('index').scrollTop = 0;
      track();
    }
    search.oninput = file.onchange = role.onchange = filter;
    $('reset').onclick = () => {
      search.value = role.value = '';
      file.selectedIndex = 0;
      filter();
      search.focus();
    };
    document.addEventListener('keydown', e => {
      if (e.key === '/' && e.target !== search && !e.metaKey && !e.altKey && !e.ctrlKey) {
        e.preventDefault();
        search.focus();
      }
      if (e.key === 'Enter' && e.target === search) visible[0]?.link.click();
    });
    window.addEventListener('scroll', () => {
      if (!scheduled) requestAnimationFrame(track);
      scheduled = true;
    }, {passive:true});
    $('index').onclick = e => {
      if (e.target.closest('a') && matchMedia('(max-width:760px)').matches) $('menu').open = false;
    };
    if (matchMedia('(max-width:760px)').matches) $('menu').open = false;
    track();

    async function copy(text) {
      try { await navigator.clipboard.writeText(text); return true; }
      catch {
        const input = document.createElement('textarea');
        input.value = text;
        input.style.position = 'fixed';
        input.style.opacity = '0';
        document.body.append(input);
        input.select();
        try { return document.execCommand('copy'); }
        catch { return false; }
        finally { input.remove(); }
      }
    }
    for (const {el,text} of entries) {
      const button = el.querySelector('.copy');
      button.onclick = async () => {
        button.disabled = true;
        button.textContent = await copy(text) ? '已复制' : '复制失败';
        setTimeout(()=>{ button.textContent='复制消息'; button.disabled=false; },1500);
      };
    }
  }
  return `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Dolphin · 对话记录</title>
<style>
:root{--paper:#fffdf6;--warm:#f3ecd9;--ink:#242e2b;--quiet:#626957;--line:#d9d5c4;--accent:#096452;--tint:#e3eee4}
*{box-sizing:border-box}
[hidden]{display:none!important}
body{display:grid;grid-template-columns:clamp(280px,28vw,360px) minmax(0,1fr);max-width:1440px;margin:auto;background:var(--paper);color:var(--ink);font:16px/1.8 system-ui,"PingFang SC","Microsoft YaHei",sans-serif}
button,select,input{border:1px solid var(--line);border-radius:7px;background:var(--paper);color:inherit;font:inherit;font-size:14px;padding:6px 10px;min-width:0}
button,summary,select{cursor:pointer}
a,button{color:var(--accent);text-decoration:none}
a:hover,button:hover{background:var(--tint)}
:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
aside{position:sticky;top:0;height:100vh;height:100dvh;display:flex;flex-direction:column;gap:12px;background:var(--warm);padding:24px;border-inline-end:1px solid var(--line);overflow:auto}
.brand{display:flex;align-items:baseline;gap:10px;font-size:14px}
.brand strong{font-weight:780;font-size:25px;letter-spacing:-1px;color:var(--accent)}
label,h1{position:absolute;clip-path:inset(100%);width:1px;height:1px;overflow:hidden}
.filters{display:grid;grid-template-columns:minmax(0,1fr) auto;gap:8px}
.status,header{display:flex;align-items:center;justify-content:space-between;gap:8px}
.status,.meta,summary,nav span,nav small{color:var(--quiet);font-size:13px}
.status button{background:none;border:0;padding:0}
#menu{border-top:1px solid var(--line);padding-top:12px}
#menu summary{margin-bottom:6px}
#index{overflow:auto;max-height:calc(100vh - 285px);max-height:calc(100dvh - 285px);min-height:90px;scrollbar-width:thin}
nav a{display:flex;gap:12px;padding:10px 8px;border-radius:6px;color:inherit;line-height:1.55}
nav a[aria-current]{background:var(--paper);color:var(--accent);box-shadow:inset 3px 0 var(--accent)}
nav span,h2 span{font:13px/1.6 ui-monospace,monospace}
nav div{min-width:0}
nav small,nav b{display:block;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
nav b{font-weight:550;font-size:14px}
main{width:min(100%,900px);padding:0 clamp(22px,5vw,76px) 20vh;margin-inline:auto;min-width:0}
article{padding:34px 0;border-bottom:1px solid var(--line);overflow-wrap:anywhere}
article:target h2 span{background:var(--accent);color:white}
h2{font-size:19px;margin:0;line-height:1.6}
h2 span{display:inline-block;border-radius:5px;padding:2px 7px;background:var(--warm);margin-right:6px;vertical-align:2px}
[data-role="assistant"] h2{color:var(--accent)}
[data-role="assistant"]:not(:target) h2 span{background:var(--tint)}
.copy{padding:3px 10px;font-size:13px}
.meta{display:flex;gap:4px 14px;flex-wrap:wrap;margin:6px 0 16px}
details blockquote{white-space:pre-wrap;overflow:auto;max-height:45vh}
.body>:first-child{margin-top:10px}
.body>:last-child{margin-bottom:0}
.body p,blockquote{white-space:pre-wrap}
p,ul,ol,pre,blockquote{margin:12px 0}
blockquote{border-left:3px solid var(--accent);padding:6px 16px;color:var(--quiet);background:var(--warm)}
ul,ol{padding-left:1.6em}
h3,h4,h5,h6{margin:20px 0 8px;font-size:1.08em;line-height:1.55}
h3{font-size:1.25em}
code{background:var(--warm);border-radius:4px;padding:1px 4px;font: .9em/1.65 ui-monospace,monospace}
pre{background:#193632;color:#f6f0df;overflow:auto;padding:16px 19px;border-radius:9px}
pre code{background:none;padding:0}
.top{position:fixed;bottom:18px;right:18px;padding:5px 12px;border-radius:30px;border:1px solid var(--line);background:var(--paper);font-size:14px}
@media(max-width:760px){
  body{display:block}
  aside{position:static;height:auto;padding:16px 20px;gap:8px;border-right:0;border-bottom:1px solid var(--line)}
  #index{max-height:42vh}
  article{padding:24px 0}
}
@media print{
  body{display:block;background:white}
  main{width:100%;padding:0}
  aside,.top,.copy{display:none}
  article{padding:16px 0}
  pre{white-space:pre-wrap;background:none;color:black}
}
</style>
</head>
<body id="top">
<aside>
  <div class="brand"><strong>dolphin</strong> 对话记录</div>
  <label for="search">搜索消息</label>
  <input type="search" id="search" placeholder="搜索内容、文件或引用" aria-keyshortcuts="/">
  <div class="filters">
    <select id="file" aria-label="筛选文件"><option value="">全部文件</option>${options}</select>
    <select id="role" aria-label="筛选发言者"><option value="">全部角色</option><option value="user">我</option><option value="assistant">助手</option></select>
  </div>
  <div class="status"><span id="count" role="status">${rows.length} / ${rows.length} 条消息</span><button id="reset">清除筛选</button></div>
  <details id="menu" open><summary>消息目录</summary><nav id="index" aria-label="消息目录">${index}</nav></details>
</aside>
<main>
  <h1>对话记录</h1>
  <p id="empty" hidden>没有匹配的消息，请更改关键词或清除筛选。</p>
  ${articles}
</main>
<a class="top" href="#top">↑ 顶部</a>
<script>(${archiveControls.toString()})()<\/script>
</body>
</html>`;
}
