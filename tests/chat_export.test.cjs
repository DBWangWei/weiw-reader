const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const source = fs.readFileSync(path.join(__dirname, '../frontend/chat_export.js'),'utf8');
const render = vm.runInNewContext(source + '\nrenderChatExport');
const user = {
  file:'实验.html', time:'2026-12-26T12:34:00+08:00', role:'user', kind:'act',
  text:'检查 *结果*', quote:'甲\n乙'
};
const reply = {
  ...user, role:'assistant', quote:'not selected', edited:true, original:'original text',
  token:'workspace credential', text:'# 观察\n\n- **值**为 `4`\n- 仍有 _两项_\n\n~~~js\nif (i < j) alert(1)\n~~~'
};

test('mixed Markdown transcript keeps raw syntax, order and quoted context', () => {
  const raw = render([user, reply], 'md');
  assert.ok(raw.includes('> 甲\n> 乙\n\n' + user.text));
  assert.ok(raw.includes(reply.text));
  assert.ok(raw.indexOf(user.text) < raw.indexOf(reply.text));
  assert.match(raw, /## 02 · Codex · 实验.html · Act · [^\n]+ · 已编辑/);
  assert.throws(() => render([reply], 'other'));
});

test('only the selected message and its displayed version are exported', () => {
  for (const format of ['md','html']) {
    const text = render([reply], format);
    assert.doesNotMatch(text,/workspace credential|original text|not selected|检查|甲|乙/);
    assert.ok(text.includes('Codex') && text.includes('已编辑'));
  }
});

test('static transcript renders Markdown and an anchor for each message', () => {
  const html = render([user, reply], 'html');
  assert.match(html, /<h3>观察<\/h3>/);
  assert.match(html, /<li><strong>值<\/strong>为 <code>4<\/code><\/li>/);
  assert.match(html, /<pre><code>if \(i &lt; j\) alert\(1\)<\/code><\/pre>/);
  assert.match(html, /<blockquote>甲\n乙<\/blockquote>/);
  assert.deepEqual([...html.matchAll(/href="#msg-(\d+)"/g)].map(m=>m[1]),['1','2']);
  assert.deepEqual([...html.matchAll(/<article id="msg-(\d+)"/g)].map(m=>m[1]),['1','2']);
});

test('no user-controlled markup can escape into the page or its one offline script', () => {
  const attack = '</option><img src=x onerror=alert(1)><script>alert(1)</script><a href="javascript:alert(1)">X</a>';
  const html = render([{...user, text:attack, quote:attack, file:attack}], 'html');
  assert.doesNotMatch(source, /<\/script/i);
  assert.doesNotMatch(html, /<img|href="javascript|<script src/i);
  assert.match(html, /&lt;img src=x onerror=alert/);
  assert.match(html, /default-src 'none'/);
  assert.equal(html.match(/<script>/g).length, 1);
  assert.equal(html.match(/<\/script>/g).length, 1);
  const script = html.match(/<script>([\s\S]*)<\/script>/)[1];
  assert.doesNotMatch(script, /alert\(1\)/);
  new vm.Script(script);
});

test('raw source used for copying round-trips whitespace, entities, HTML and quotes', () => {
  const text = '  \t\r\n&amp; " <tag> \'\n> 例子 🙂\n\n';
  const html = render([{...reply, text}], 'html');
  const attr = html.match(/data-source="([^"]*)"/)[1];
  const decoded = attr.replaceAll('&quot;', '"').replaceAll('&#39;', "'")
    .replaceAll('&lt;', '<').replaceAll('&gt;', '>').replaceAll('&amp;', '&');
  assert.equal(JSON.parse(decoded), text);
});
