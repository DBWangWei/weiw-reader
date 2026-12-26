'use strict';

/**
 * @typedef {{name:string, line:number, locals:Record<string,number>}} AlgoViewCall
 * @typedef {{
 *   frame:{array:number[],ids:number[],line:number,event:string,description:string,
 *          stack:AlgoViewCall[],active:number[],sorted:number[],comparisons:number,swaps:number},
 *   index:number,last:number,frameIndex:number,playing:boolean,speed:number,seed:number|null,count:number,
 *   watches:{expression:string,value:number|boolean|null,error:string}[],breakpoints:number[],
 *   selection:null|{kind:'line'|'index'|'frame',index:number},available:string[]
 * }} AlgoViewState
 */

/**
 * The controller owns the trace. Keep inputs and interactive nodes mounted across ticks.
 * @param {HTMLElement} root
 * @param {string[]} code
 * @param {(op:string,arg?:any)=>boolean} dispatch
 */
function createAlgorithmView(root, code, dispatch) {
  const paths = {
    sort: 'M3 20V10h3v10z M10 20V4h3v16z M17 20v-6h3v6z',
    shuffle: 'M3 6h3c5 0 7 12 12 12h3m-3-3 3 3-3 3M3 18h3c1.5 0 3-1.2 4-3m4-6c1-1.8 2.5-3 4-3h3m-3-3 3 3-3 3',
    load: 'M3 7V4h7l2 3h9v3M3 7v13h16l3-10H6L3 20',
    reverse: 'M19 5 9 12l10 7z M10 5 2 12l8 7z',
    play: 'M6 4 20 12 6 20Z', pause: 'M6 5h3v14H6zM15 5h3v14h-3z',
    reset: 'M4 4v6h6M4 10a8 8 0 1 1 1.7 7',
    stepBack: 'M5 5v14M19 5 9 12l10 7z',
    stepInto: 'M12 3v12M7 10l5 5 5-5M10 20h4',
    stepOver: 'M3 13a9 9 0 0 1 17-3M15 10h6V4M10 19h4',
    stepOut: 'M12 15V3M7 8l5-5 5 5M10 20h4',
    runTo: 'M3 5l9 7-9 7zM13 5l9 7-9 7',
    code: 'M7 6l-6 6 6 6m10-12 6 6-6 6M14 3l-4 18',
    scope: 'M3 8V4h4m10 0h4v4m0 8v4h-4M7 20H3v-4M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0',
    stack: 'M2 7l10-5 10 5-10 5zM2 12l10 5 10-5M2 17l10 5 10-5',
    watch: 'M2 12Q12 -3 22 12Q12 27 2 12M15 12a3 3 0 1 1-6 0 3 3 0 0 1 6 0',
    add: 'M12 5v14M5 12h14', remove: 'M6 6l12 12M18 6 6 18',
    event: 'M3 12h5l3-8 4 16 3-8h3'
  };
  const labels = {
    start: '开始', step: '执行', call: '调用', pivot: '选取枢轴', compare: '比较', swap: '交换',
    place: '枢轴归位', return: '返回', done: '完成'
  };
  // Only constant icons and labels enter the template. All trace data uses textContent.
  const icon = (name, title) => `<svg viewBox="0 0 24 24" aria-hidden="true"><title>${title}</title><path d="${paths[name]}"/></svg>`;
  const button = (op, title, glyph = op, label = '') =>
    `<button type="button" data-op="${op}" title="${title}" aria-label="${title}">${icon(glyph, title)}${label}</button>`;
  const view = document.createElement('div');
  view.className = 'algo-view';
  view.innerHTML = `
    <div class="av-layout">
      <section class="av-stage" aria-label="快速排序演示">
        <div class="av-head">
          <h2>${icon('sort', '快速排序')}快速排序</h2>
          <div role="group" class="av-data">
            <label>种子<input name="seed" type="number" min="0" max="2147483647" placeholder="随机"></label>
            <label>数量<input name="count" type="number" min="1" max="64" required></label>
            <button data-op="init" type="button" title="使用指定种子和数量生成数组">生成</button>
            ${button('shuffle', '使用新种子随机生成', 'shuffle', '随机')}
            ${button('file', '从本机导入 JSON、TXT 或 CSV 数组', 'load', '导入')}
            <input type="file" accept=".json,.txt,.csv" hidden>
          </div>
        </div>
        <div class="av-facts">
          <div class="av-key">
            <span>待排序</span><span data-role="active">操作中</span>
            <span data-role="pivot">枢轴</span><span data-role="sorted">已归位</span>
          </div>
          <div class="av-stats">比较 <b data-stat="comparisons"></b> 交换 <b data-stat="swaps"></b></div>
        </div>
        <div class="av-plot">
          <div class="av-chart">
            <div class="av-bars"></div>
            <div class="av-axis"></div>
          </div>
        </div>
        <div class="av-note">
          <strong>${icon('event','当前事件')}<span></span></strong>
          <div class="av-description"></div>
        </div>
        <div class="av-timeline">
          <span>步骤 <b></b> / <span></span></span>
          <input data-op="seek" aria-label="跳转到步骤" type="range" min="0" step="1">
        </div>
        <div class="av-tools">
          <div class="av-nav">
            ${button('reset','重置','reset','<span>重置</span>')}
            ${button('stepBack','后退一步','stepBack','<span>后退</span>')}
            ${button('reverse','倒放','reverse','<span>倒放</span>')}
            ${button('play','播放')}
            ${button('stepInto','单步进入','stepInto','<span>进入</span>')}
            ${button('stepOver','单步跳过','stepOver','<span>跳过</span>')}
            ${button('stepOut','单步跳出','stepOut','<span>跳出</span>')}
          </div>
          <select data-op="speed" aria-label="播放速度" title="播放速度">
            ${[0.5,1,2,4].map(n => `<option value="${n}">${n}×</option>`).join('')}
          </select>
          <label class="av-run">${icon('runTo','运行到下一事件')}
            <select data-op="runTo" aria-label="运行到下一事件" title="运行到下一事件">
              <option value="" disabled selected>运行到</option>
              ${['compare','swap','place','call','return','done','pivot'].map(key =>
                `<option value="${key}">${labels[key]}</option>`).join('')}
            </select>
          </label>
        </div>
      </section>
      <section class="av-source" aria-label="伪代码">
        <div class="av-title"><h3>${icon('code','伪代码')}伪代码</h3><span>点行号设断点 · 点代码引用</span></div>
        <div class="av-lines"></div>
      </section>
      <section class="av-scope" aria-label="调试">
        <div class="av-title"><h3>${icon('scope','局部变量')}局部变量</h3><span></span></div>
        <div class="av-inspect">
          <div class="av-locals"></div>
          <h4>${icon('stack','调用栈')}调用栈 <span></span></h4>
          <div class="av-stack"></div>
          <h4>${icon('watch','监视表达式')}监视表达式</h4>
          <div role="group" class="av-watch">
            <input name="expression" aria-label="监视表达式" placeholder="A[j] <= pivot" required autocomplete="off" spellcheck="false">
            <button data-op="watch" type="button" aria-label="添加监视" title="添加监视">${icon('add','添加监视')}</button>
          </div>
          <div class="av-watches"></div>
        </div>
      </section>
    </div>`;
  root.replaceChildren(view);

  /** @param {string} selector */
  const find = selector => /** @type {HTMLElement} */ (view.querySelector(selector));
  const input = name => /** @type {HTMLInputElement} */ (find(`input[name="${name}"]`));
  const op = name => /** @type {HTMLButtonElement} */ (find(`[data-op="${name}"]`));
  const seed = input('seed'), count = input('count'), expression = input('expression');
  const file = /** @type {HTMLInputElement} */ (find('[type=file]'));
  const seek = /** @type {HTMLInputElement} */ (find('[data-op=seek]'));
  const play = op('play');
  const run = /** @type {HTMLSelectElement} */ (find('[data-op=runTo]'));
  const speed = /** @type {HTMLSelectElement} */ (find('[data-op=speed]'));
  const chart = find('.av-chart'), bars = find('.av-bars'), axis = find('.av-axis');
  const lines = find('.av-lines'), locals = find('.av-locals'), stack = find('.av-stack');
  const watches = find('.av-watches');

  function generate(random) {
    dispatch('init', { seed: random || !seed.value ? Math.floor(Math.random() * 2147483648) : seed.valueAsNumber,
      count: count.valueAsNumber });
  }
  // Local controls must not depend on a browser form submission in a sandboxed document.
  op('init').onclick = () => { if (seed.reportValidity() && count.reportValidity()) generate(false); };
  for (const field of [seed,count,expression]) field.onkeydown = event => {
    if (event.key !== 'Enter' || event.isComposing) return;
    event.preventDefault();
    op(field === expression ? 'watch' : 'init').click();
  };
  op('shuffle').onclick = () => { if (count.reportValidity()) generate(true); };
  op('file').onclick = () => file.click();
  file.onchange = () => {
    const selected = file.files?.[0];
    file.value = '';
    if (selected) dispatch('file', selected);
  };
  op('watch').onclick = () => {
    const value = expression.value.trim();
    if (!value) return;
    if (dispatch('watch', value)) expression.value = '';
    expression.focus({preventScroll:true});
  };
  const nav = Array.from(view.querySelectorAll('.av-nav button'), node => /** @type {HTMLButtonElement} */ (node));
  for (const item of nav) item.onclick = () => dispatch(item.dataset.op);
  seek.oninput = () => dispatch('seek', seek.valueAsNumber);
  speed.onchange = () => dispatch('speed', Number(speed.value));
  run.onchange = () => { const value = run.value; run.value = ''; dispatch('runTo', value); };

  function append(parent, tag, text = '') {
    const node = document.createElement(tag);
    if (node instanceof HTMLButtonElement) node.type = 'button';
    node.textContent = text;
    parent.append(node);
    return node;
  }
  const rows = code.map((source, i) => {
    const line = i + 1;
    const row = append(lines, 'div');
    row.dataset.line = line;
    const marker = append(row, 'button', String(line));
    marker.dataset.op = 'breakpoint';
    marker.title = `切换第 ${line} 行断点`;
    marker.setAttribute('aria-label', marker.title);
    marker.onclick = () => dispatch('breakpoint', line);
    const body = append(row, 'button');
    body.dataset.op = 'selectLine';
    body.title = `引用第 ${line} 行`;
    body.onclick = () => dispatch('selectLine', line);
    for (const token of source.split(/(\b(?:if|else|for|to|do|then|return|while|in|function|procedure|pivot|\d+)\b|\b\w+(?=\())/gi)) {
      if (token === 'pivot' || /^\d+$/.test(token)) append(body, 'em', token);
      else if (/^\w+$/.test(token)) append(body, 'b', token);
      else body.append(token);
    }
    return {row, marker, body};
  });
  let lastLine = -1, lastHeight = 0;
  /** @param {AlgoViewState} state */
  function renderCode({frame, selection, breakpoints}) {
    rows.forEach(({row, marker, body}, i) => {
      row.classList.toggle('av-current', frame.line === i + 1);
      marker.setAttribute('aria-pressed', String(breakpoints.includes(i + 1)));
      body.setAttribute('aria-pressed', String(selection?.kind === 'line' && selection.index === i + 1));
    });
    const current = rows[frame.line - 1]?.row;
    if (current && (lastLine !== frame.line || lastHeight !== lines.clientHeight)) {
      const y = current.offsetTop;
      if (y < lines.scrollTop || y + current.offsetHeight > lines.scrollTop + lines.clientHeight)
        lines.scrollTop = y - (lines.clientHeight - current.offsetHeight) / 2;
    }
    lastLine = frame.line;
    lastHeight = lines.clientHeight;
  }

  // A bar keeps its identity even for equal values. Indices and pointers stay on the axis.
  const columns = new Map();
  /** @param {AlgoViewState} state */
  function renderChart({frame, selection, speed}) {
    const {array, ids, active, sorted} = frame;
    const top = frame.stack.at(-1)?.locals ?? {};
    // During partition's final exchange and return, i holds the result before the caller assigns p.
    const placed = frame.event === 'place' || (frame.event === 'return' && top.pivot != null);
    const pivot = top.p ?? (placed ? top.i : top.pivot != null ? top.hi : -1);
    // Use a common offset for negative inputs to keep every value above its own tick.
    const min = Math.min(0, ...array);
    const range = Math.max(...array) - min || 1;
    chart.style.setProperty('--n', String(array.length));
    chart.style.setProperty('--duration', Math.min(360, 280 / speed) + 'ms');
    chart.style.minWidth = array.length * Math.max(26, 10 * Math.max(...array.map(v => String(v).length)) + 6) + 'px';
    if (columns.size !== array.length) {
      columns.clear();
      bars.replaceChildren();
      axis.replaceChildren();
      ids.forEach((id, index) => {
        const cell = append(bars, 'button');
        cell.dataset.id = id;
        cell.dataset.op = 'selectIndex';
        cell.onclick = () => dispatch('selectIndex', Number(cell.dataset.index));
        columns.set(id, {cell, value:append(cell,'b'), fill:append(cell,'i')});
        const tick = append(axis, 'div');
        append(tick, 'span', String(index));
        append(tick, 'b');
      });
    }
    ids.forEach((id, index) => {
      const {cell, value, fill} = columns.get(id);
      const role = index === pivot ? 'pivot' : sorted.includes(index) ? 'sorted' : active.includes(index) ? 'active' : '';
      const selected = selection?.kind === 'index' && selection.index === index;
      cell.dataset.index = index;
      cell.dataset.role = role;
      cell.classList.toggle('av-placed', role === 'pivot' && sorted.includes(index));
      cell.title = `A[${index}] = ${array[index]} · 初始下标 ${id}`;
      cell.setAttribute('aria-label', cell.title);
      cell.setAttribute('aria-pressed', String(selected));
      cell.style.transform = `translateX(${100 * index}%)`;
      value.textContent = array[index];
      fill.style.height = (8 + (array[index] - min) / range * 92) + '%';
      const tick = /** @type {HTMLElement} */ (axis.children[index]);
      tick.dataset.role = role;
      tick.classList.toggle('av-selected', selected);
      const pointers = ['lo','i','j','p','hi'].filter(key => top[key] === index);
      tick.lastElementChild.textContent = pointers.join('·');
      tick.classList.toggle('av-many', pointers.length > 2);
    });
  }

  /** @param {AlgoViewState} state */
  function renderScope({frame, frameIndex, watches:items}) {
    const call = frame.stack[frameIndex];
    find('.av-scope .av-title span').textContent = call ? `${call.name} · L${call.line}` : '无活动调用';
    locals.replaceChildren();
    for (const [key,value] of Object.entries(call?.locals || {})) {
      const pair = append(locals, 'span');
      pair.dataset.local = key;
      append(pair, 'span', key);
      append(pair, 'b', String(value));
    }
    if (!locals.childElementCount) locals.textContent = '暂无局部变量';
    find('.av-inspect h4 span').textContent = String(frame.stack.length);
    while (stack.childElementCount > frame.stack.length) stack.firstElementChild.remove();
    while (stack.childElementCount < frame.stack.length) {
      const index = stack.childElementCount;
      const row = document.createElement('button');
      row.type = 'button';
      row.dataset.frame = String(index);
      row.dataset.op = 'selectFrame';
      row.onclick = () => dispatch('selectFrame', index);
      append(row, 'span', '#' + index);
      append(row, 'b');
      append(row, 'span');
      stack.prepend(row);
    }
    for (const row of stack.querySelectorAll('button')) {
      const index = Number(row.dataset.frame);
      const {name, locals:{lo,hi},line} = frame.stack[index];
      row.setAttribute('aria-pressed', String(index === frameIndex));
      row.children[1].textContent = lo == null ? name : `${name}(A, ${lo}, ${hi})`;
      row.children[2].textContent = 'L' + line;
    }
    while (watches.childElementCount > items.length) watches.lastElementChild.remove();
    items.forEach(({expression, value, error}, i) => {
      let row = watches.children[i];
      if (!row) {
        row = append(watches, 'div');
        append(row, 'span');
        append(row, 'b');
        row.insertAdjacentHTML('beforeend', button('unwatch', '删除监视', 'remove'));
      }
      row.children[0].textContent = expression;
      row.children[1].textContent = error || String(value);
      row.classList.toggle('av-error', !!error);
      const remove = row.querySelector('button');
      remove.title = '删除监视 ' + expression;
      remove.onclick = () => dispatch('unwatch', expression);
    });
  }

  let previousSeed, previousCount;
  /** @param {AlgoViewState} state */
  function render(state) {
    const {frame, playing, index, last, available} = state;
    if (previousSeed !== state.seed || previousCount !== state.count) {
      seed.value = state.seed == null ? '' : String(state.seed);
      count.value = String(state.count);
      previousSeed = state.seed;
      previousCount = state.count;
    }
    find('[data-stat=comparisons]').textContent = String(frame.comparisons);
    find('[data-stat=swaps]').textContent = String(frame.swaps);
    find('.av-note span').textContent = labels[frame.event] || '执行';
    find('.av-description').textContent = frame.description;
    find('.av-timeline b').textContent = String(index);
    find('.av-timeline span span').textContent = String(last);
    seek.max = String(last);
    seek.value = String(index);
    seek.disabled = !available.includes('seek');
    speed.value = String(state.speed);
    run.disabled = !available.includes('runTo');
    const action = playing ? 'pause' : 'play';
    if (play.dataset.op !== action) {
      play.dataset.op = action;
      play.title = playing ? '暂停' : '播放';
      play.setAttribute('aria-label', play.title);
      play.innerHTML = icon(action, play.title);
    }
    for (const item of nav) item.disabled = !available.includes(item.dataset.op);
    renderChart(state);
    renderCode(state);
    renderScope(state);
  }
  return { render, dispose() { view.remove(); } };
}
