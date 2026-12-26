// Shared by the workspace and the offline page. Lines are one-based, array and step indices zero-based.
const quicksort = (() => {
  const code = Object.freeze([
    'quicksort(A, lo, hi)',
    '  if lo >= hi',
    '    return',
    '  p = partition(A, lo, hi)',
    '  quicksort(A, lo, p - 1)',
    '  quicksort(A, p + 1, hi)',
    '  return',
    'partition(A, lo, hi)',
    '  pivot = A[hi]',
    '  i = lo',
    '  for j = lo to hi - 1',
    '    if A[j] <= pivot',
    '      swap(A[i], A[j])',
    '      i = i + 1',
    '  swap(A[i], A[hi])',
    '  return i',
  ]);

  /** @typedef {{name:'quicksort'|'partition', line:number, locals:Record<string,number>}} Call */
  /** @typedef {{array:number[], ids:number[], line:number, event:string, description:string,
   *   stack:Call[], active:number[], sorted:number[], comparisons:number, swaps:number}} Frame */

  function checkCount(count) {
    if (!Number.isInteger(count) || count < 1 || count > 64)
      throw new RangeError('数组长度须为 1 到 64。');
  }

  function init(seed = 42, count = 12) {
    checkCount(count);
    if (!Number.isSafeInteger(seed)) throw new RangeError('种子须为安全整数。');
    let state = seed >>> 0;
    return Array.from({length:count}, () => {
      state = (Math.imul(state, 1664525) + 1013904223) >>> 0;
      return 1 + Math.floor(state * 99 / 2 ** 32);
    });
  }

  /** @param {readonly number[]} input */
  function trace(input) {
    if (!Array.isArray(input)) throw new TypeError('请输入整数数组。');
    checkCount(input.length);
    const array = [...input];
    if (array.some(n => !Number.isInteger(n) || Math.abs(n) > 9999))
      throw new RangeError('数组元素须为 -9999 到 9999 的整数。');
    const ids = array.map((_, index) => index);
    const sorted = [];
    /** @type {Call[]} */
    const stack = [];
    /** @type {Frame[]} */
    const frames = [];
    let comparisons = 0, swaps = 0;

    // Calls suspend at their source line. Returns still expose the callee until the next step.
    function record(line, event, description, active = []) {
      if (stack.length) stack.at(-1).line = line;
      frames.push({
        array:array.slice(), ids:ids.slice(), line, event, description,
        stack:stack.map(call => ({...call, locals:{...call.locals}})),
        active, sorted:sorted.slice(), comparisons, swaps,
      });
    }

    function finish(index) {
      sorted.push(index);
      sorted.sort((a, b) => a - b);
    }

    function exchange(a, b) {
      if (a === b) return;
      [array[a], array[b]] = [array[b], array[a]];
      [ids[a], ids[b]] = [ids[b], ids[a]];
      swaps++;
    }

    function partition(lo, hi) {
      /** @type {Record<string,number>} */
      const locals = {lo, hi};
      stack.push({name:'partition', line:8, locals});
      record(8, 'step', `进入分区，处理下标 ${lo} 到 ${hi}。`);
      const pivot = array[hi];
      locals.pivot = pivot;
      record(9, 'pivot', `选末尾的 A[${hi}] = ${pivot} 作枢轴。`, [hi]);
      locals.i = lo;
      record(10, 'step', `从下标 ${lo} 开始放置不大于枢轴的数。`);
      for (let j = lo; j < hi; j++) {
        locals.j = j;
        record(11, 'step', `查看 A[${j}] = ${array[j]}。`, [j]);
        comparisons++;
        const take = array[j] <= pivot;
        record(12, 'compare', take
          ? `${array[j]} ≤ ${pivot}，放到左侧。`
          : `${array[j]} > ${pivot}，暂留原位。`, [j, hi]);
        if (take) {
          const i = locals.i;
          if (i === j) {
            record(13, 'step', `A[${j}] 已在左侧，无需交换。`, [j]);
          } else {
            exchange(i, j);
            record(13, 'swap', `交换 A[${i}] 和 A[${j}]，把 ${array[i]} 放到左侧。`, [i, j]);
          }
          locals.i++;
          record(14, 'step', `左侧增加一个元素，下一个位置是 ${locals.i}。`);
        }
      }
      delete locals.j;
      const i = locals.i;
      exchange(i, hi);
      finish(i);
      record(15, 'place', `枢轴 ${pivot} 归位，以后不再移动 A[${i}]。`, i === hi ? [i] : [i, hi]);
      record(16, 'return', `分区完成，返回枢轴下标 ${i}。`);
      stack.pop();
      return i;
    }

    function sort(lo, hi) {
      /** @type {Record<string,number>} */
      const locals = {lo, hi};
      stack.push({name:'quicksort', line:1, locals});
      record(1, stack.length === 1 ? 'start' : 'step', `快速排序，当前区间为 [${lo}, ${hi}]。`);
      if (lo >= hi) {
        record(2, 'step', lo === hi ? '只有一个元素，无需分区。' : '区间为空，无需分区。');
        if (lo === hi) finish(lo);
        record(3, 'return', lo === hi ? `A[${lo}] 已在最终位置，返回。` : '直接返回。');
      } else {
        record(2, 'step', `区间有 ${hi - lo + 1} 个元素，需要分区。`);
        record(4, 'call', `调用 partition，划分区间 [${lo}, ${hi}]。`);
        const p = partition(lo, hi);
        locals.p = p;
        record(5, 'call', `p = ${p}，递归处理枢轴左侧。`);
        sort(lo, p - 1);
        record(6, 'call', '左侧排好，递归处理枢轴右侧。');
        sort(p + 1, hi);
        record(7, 'return', `区间 [${lo}, ${hi}] 已排好，返回。`);
      }
      stack.pop();
    }

    sort(0, array.length - 1);
    record(frames.at(-1).line, 'done', '排序完成，所有元素都已归位。');
    return frames;
  }

  /** @param {readonly Frame[]} frames @param {string|number} query */
  function next(frames, index, op, query = '') {
    const valid = n => Number.isInteger(n) && n >= 0 && n < frames.length;
    if (!valid(index)) return -1;
    if (op === 'reset') return 0;
    if (op === 'stepBack') return index - 1;
    if (op === 'stepInto') return valid(index + 1) ? index + 1 : -1;
    const target = typeof query === 'number' || /^\d+$/.test(query) ? Number(query) : -1;
    if (op === 'seek') return valid(target) ? target : -1;
    const depth = frames[index].stack.length;
    for (let i = index + 1; i < frames.length; i++) {
      const frame = frames[i];
      if (op === 'stepOver' && frame.stack.length <= depth) return i;
      if (op === 'stepOut' && frame.stack.length < depth) return i;
      if (op === 'runTo' && frame.event === query) return i;
      if (op === 'runToLine' && frame.line === target) return i;
    }
    return -1;
  }

  // Build a deferred calculation so syntax checking never needs a live stack frame.
  const operators = [['<', '<=', '>', '>=', '==', '!='], ['+', '-'], ['*', '/', '%']];
  const variables = ['lo', 'hi', 'i', 'j', 'pivot', 'p'];

  function number(value) {
    if (!Number.isFinite(value)) throw new Error('需要有效的数值。');
    return value;
  }

  function binary(op, a, b) {
    number(a);
    number(b);
    if ((op === '/' || op === '%') && b === 0) throw new Error('除数不能为零。');
    switch (op) {
      case '<': return a < b;
      case '<=': return a <= b;
      case '>': return a > b;
      case '>=': return a >= b;
      case '==': return a === b;
      case '!=': return a !== b;
      case '+': return number(a + b);
      case '-': return number(a - b);
      case '*': return number(a * b);
      case '/': return number(a / b);
      case '%': return number(a % b);
      default: throw new SyntaxError('不支持此运算符。');
    }
  }

  function parseWatch(expression, array, locals) {
    if (typeof expression !== 'string') throw new SyntaxError('请输入监视表达式。');
    if (expression.length > 100) throw new SyntaxError('监视表达式不能超过 100 个字符。');
    const tokens = expression.match(/\d+(?:\.\d+)?|\.\d+|[a-zA-Z_]\w*|<=|>=|==|!=|\+\+|--|\S/g);
    if (!tokens) throw new SyntaxError('请输入监视表达式。');
    let pos = 0;
    const expect = token => {
      if (tokens[pos++] !== token) throw new SyntaxError(`表达式缺少 ${token}。`);
    };

    /** @returns {() => number|boolean} */
    function atom() {
      const token = tokens[pos++];
      if (token === '(') {
        const get = read();
        expect(')');
        return get;
      }
      if (token === '+' || token === '-') {
        const get = atom();
        return () => (token === '-' ? -1 : 1) * number(get());
      }
      if (token === 'A') {
        if (tokens[pos] === '.') {
          pos++;
          expect('length');
          return () => array.length;
        }
        expect('[');
        const index = read();
        expect(']');
        return () => {
          const i = number(index());
          if (!Number.isInteger(i)) throw new Error('数组下标须为整数。');
          if (i < 0 || i >= array.length) throw new Error(`下标 ${i} 越界。`);
          return number(array[i]);
        };
      }
      if (variables.includes(token)) return () => {
        if (!locals || !Object.hasOwn(locals, token)) throw new Error(`${token} 不在当前作用域内。`);
        return number(locals[token]);
      };
      if (/^[.\d]/.test(token) && Number.isFinite(Number(token))) return () => Number(token);
      throw new SyntaxError('表达式有误，请检查数字、变量和运算符。');
    }

    /** @returns {() => number|boolean} */
    function read(level = 0) {
      if (level === operators.length) return atom();
      let get = read(level + 1);
      while (operators[level].includes(tokens[pos])) {
        const op = tokens[pos++], left = get, right = read(level + 1);
        get = () => binary(op, left(), right());
        if (level === 0) break; // At most one comparison per expression.
      }
      return get;
    }

    const calculate = read();
    if (pos !== tokens.length) throw new SyntaxError('表达式中有多余的字符。');
    return calculate;
  }

  function validateWatch(expression) {
    try { parseWatch(expression, [], {}); return true; }
    catch { return false; }
  }

  function watch(expression, array = [], locals = {}) {
    try { return {value:parseWatch(expression, array, locals)(), error:''}; }
    catch (e) { return {value:null, error:e.message}; }
  }

  return Object.freeze({code, init, trace, next, watch, validateWatch});
})();
