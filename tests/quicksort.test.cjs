'use strict';

const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const {test} = require('node:test');
const vm = require('node:vm');

const source = readFileSync(join(__dirname, '../frontend/quicksort.js'), 'utf8');
const {code, init, trace, next, watch, validateWatch} = vm.runInNewContext(source + '\nquicksort', {}, {
  contextCodeGeneration: {strings:false, wasm:false},
});

test('the seeded example is reproducible and the first swap really moves two items', () => {
  assert.ok(Object.isFrozen(code));
  assert.deepEqual([...init(42)], [25, 9, 58, 23, 38, 3, 45, 12, 87, 99, 85, 50]);
  assert.notDeepEqual(init(42), init(43));
  assert.ok(init(0, 64).every(n => Number.isInteger(n) && n > 0 && n < 100));
  const frames = trace(init(42, 12));
  assert.deepEqual(frames, trace(init(42)));
  const start = frames[next(frames, frames.length - 1, 'reset')];
  assert.equal(start.event, 'start');
  assert.deepEqual(structuredClone(start.stack), [{name:'quicksort', line:1, locals:{lo:0, hi:11}}]);
  const swap = next(frames, 0, 'runTo', 'swap');
  assert.deepEqual([...frames[swap].active], [2, 3]);
  assert.equal(frames[swap].swaps, 1);
  assert.equal(frames[swap].array[2], 23);
  assert.equal(frames[swap].array[3], 58);
  const place = frames[next(frames, swap, 'runTo', 'place')];
  assert.deepEqual([...place.sorted], [7]);
  assert.equal(place.array[7], 50);
});

test('only dense, bounded integer arrays and valid demo sizes are accepted', () => {
  for (const invalid of [null, 1, '1', [], new Array(2), [1, , 2], Array(65).fill(0),
                         [1.5], [NaN], [Infinity], [true], ['3'], [-10000], [10000]])
    assert.throws(() => trace(invalid), /整数|长度/);
  for (const n of [0, 1.5, 65, '12']) assert.throws(() => init(42, n), /长度/);
  assert.throws(() => init(NaN), /种子/);
  const worst = trace(Array(64).fill(0)).at(-1);
  assert.equal(worst.comparisons, 64 * 63 / 2);
  assert.equal(worst.swaps, 0);
  assert.equal(worst.sorted.length, 64);
});

test('identity, final positions, partition boundaries and counts hold on every step', () => {
  for (const input of [[0], [2, 1], [2, 2, 2], [4, 3, 2, 1], [1, 2, 3, 4],
                       [1, -3, 1, 0, -3, 9999, -9999, 1], [...init(42)]]) {
    const ordered = [...input].sort((a, b) => a - b);
    const positions = input.map((_, i) => i);
    const frames = trace(Object.freeze(input));
    let comparisons = 0, swaps = 0;
    for (const [index, f] of frames.entries()) {
      const last = frames[index - 1] || f;
      assert.deepEqual([...f.ids].sort((a, b) => a - b), positions);
      assert.deepEqual([...f.array], Array.from(f.ids, id => input[id]));
      assert.ok(f.active.every(i => positions.includes(i)));
      assert.deepEqual([...f.sorted], [...new Set(f.sorted)].sort((a, b) => a - b));
      for (const i of last.sorted) {
        assert.ok(f.sorted.includes(i));
        assert.equal(f.ids[i], last.ids[i]);
      }
      for (const i of f.sorted) assert.equal(f.array[i], ordered[i]);
      const moved = positions.filter(i => f.ids[i] !== last.ids[i]);
      if (moved.length) {
        assert.ok(f.event === 'swap' || f.event === 'place');
        assert.equal(moved.length, 2);
        assert.deepEqual([...f.active], moved);
        swaps++;
      }
      const top = f.stack.at(-1);
      if (f.event === 'swap') assert.equal(moved.length, 2);
      if (f.event === 'compare') {
        comparisons++;
        const {j, hi, pivot} = top.locals;
        assert.deepEqual([...f.active], [j, hi]);
        assert.equal(f.array[hi], pivot);
        assert.equal(frames[index + 1].line === 13, f.array[j] <= pivot);
      }
      if (f.event === 'place') {
        const {lo, hi, i, pivot} = top.locals;
        assert.ok(f.sorted.includes(i));
        assert.equal(f.array[i], pivot);
        assert.ok(f.array.slice(lo, i).every(n => n <= pivot));
        assert.ok(f.array.slice(i + 1, hi + 1).every(n => n > pivot));
        assert.equal(frames[index + 1].stack.at(-1).locals.i, i);
      }
      assert.equal(f.comparisons, comparisons);
      assert.equal(f.swaps, swaps);
    }
    const end = frames.at(-1);
    assert.equal(end.event, 'done');
    assert.equal(end.stack.length, 0);
    assert.deepEqual([...end.sorted], positions);
    assert.deepEqual([...end.array], ordered);
  }
});

test('all snapshot containers and stack locals are independent of each other and the input', () => {
  const input = [4, 1, 2, 3];
  const seen = new Set([input]);
  for (const f of trace(input)) {
    const objects = [f, f.array, f.ids, f.active, f.sorted, f.stack, ...f.stack, ...f.stack.map(c => c.locals)];
    for (const obj of objects) {
      assert.ok(!seen.has(obj));
      seen.add(obj);
    }
  }
});

test('calls suspend on their line and returning restores the correct scope at any depth', () => {
  const frames = trace([4, 1, 2, 3, 2]);
  for (const [index, f] of frames.entries()) {
    assert.ok(f.line >= 1 && f.line <= code.length);
    if (f.event === 'done') continue;
    const top = f.stack.at(-1);
    assert.equal(top.line, f.line);
    const expected = ['lo', 'hi'];
    if (top.name === 'partition') {
      if (f.line >= 9) expected.push('pivot');
      if (f.line >= 10) expected.push('i');
      if (f.line >= 11 && f.line <= 14) expected.push('j');
    } else if (f.line >= 5) expected.push('p');
    assert.deepEqual(Object.keys(top.locals).sort(), expected.sort());
    const into = next(frames, index, 'stepInto');
    assert.equal(into, index + 1);
    assert.equal(next(frames, into, 'stepBack'), index);
    const after = frames[into];
    const depth = f.stack.length;
    const over = next(frames, index, 'stepOver');
    if (f.event === 'call') {
      assert.deepEqual(after.stack.slice(0, -1), f.stack);
      assert.equal(after.line, f.line === 4 ? 8 : 1);
      assert.equal(after.stack.at(-1).name, f.line === 4 ? 'partition' : 'quicksort');
      assert.equal(next(frames, into, 'stepOut'), over);
      assert.equal(frames[over].stack.length, depth);
      assert.equal(frames[over].line, f.line + 1);
      if (f.line === 4)
        assert.equal(frames[over].stack.at(-1).locals.p, frames[over - 1].stack.at(-1).locals.i);
    } else {
      assert.equal(over, into);
      assert.equal(after.stack.length, f.event === 'return' ? depth - 1 : depth);
    }
  }
  assert.equal(next(frames, 0, 'stepOut'), frames.length - 1);
});

test('event and line jumps are strictly forward, seek is absolute, misses return -1', () => {
  const frames = trace([3, 1, 2]);
  const compare = next(frames, 0, 'runTo', 'compare');
  const second = next(frames, compare, 'runToLine', '12');
  assert.ok(second > compare);
  assert.equal(second, next(frames, compare, 'runTo', 'compare'));
  assert.equal(next(frames, second, 'runTo', 'compare'), -1);
  assert.equal(next(frames, second, 'runToLine', '8'), -1);
  assert.equal(next(frames, second, 'seek', String(compare)), compare);
  assert.equal(next(frames, 0, 'seek', second), second);
  assert.equal(next(frames, 0, 'stepBack'), -1);
  assert.equal(next(frames, 0, 'runTo', 'done'), frames.length - 1);
  for (const op of ['stepInto', 'stepOut', 'stepOver', 'runTo', 'unknown'])
    assert.equal(next(frames, frames.length - 1, op, 'done'), -1);
  for (const query of ['', '-1', '1.5', '1e0', String(frames.length)])
    assert.equal(next(frames, 0, 'seek', query), -1);
});

test('watches use the selected frame, arithmetic precedence, numeric indices and comparisons', () => {
  const frames = trace([4, 1, 3]);
  const f = frames[next(frames, 0, 'runTo', 'compare')];
  const vars = f.stack.at(-1).locals;
  for (const [expr, value] of [
    ['A[j] <= pivot', false], ['A[hi] == pivot', true], ['A[i] != A[hi]', true],
    ['hi - lo + 1', 3], ['(hi + lo) * 3 + -A[j]', 2], ['A[A[1]]', 1],
    ['A.length >= 3', true], ['A[A.length - 1] > 2', true], ['-1.5 < 0', true],
    ['9 - 3 - 1', 5], ['12 / 2 / 3', 2], ['3 + 4 * 5 % 6', 5],
  ]) {
    assert.ok(validateWatch(expr), expr);
    assert.deepEqual(structuredClone(watch(expr, f.array, vars)), {value, error:''}, expr);
  }
  assert.match(watch('A[j] <= pivot', f.array, f.stack[0].locals).error, /作用域/);
});

test('watch syntax is bounded and checked separately from runtime errors', () => {
  for (const [expr, reason] of [
    ['p', /作用域/], ['A[-1]', /越界/], ['A[A.length]', /越界/], ['A[1/2]', /整数/],
    ['1 / 0', /零/], ['7 % 0', /零/], ['A[1 < 2]', /数值/],
  ]) {
    assert.equal(validateWatch(expr), true, expr);
    const result = watch(expr, [1, 2], Object.create({p:1}));
    assert.equal(result.value, null);
    assert.match(result.error, reason);
  }
  for (const expr of [null, '', ' ', 'unknown', 'i +', 'A[]', 'A[i', 'A[0] = 1', '1 2',
                      'A.map(i)', 'A.constructor', 'A.__proto__', 'A.length()', 'globalThis',
                      '++i', 'j--', 'x => x', '1; 2', '1 && 2', '0 < i < 3', '1'.repeat(101)]) {
    assert.equal(validateWatch(expr), false, expr);
    const result = watch(expr, [1, 2], {});
    assert.equal(result.value, null);
    assert.match(result.error, /[\u4e00-\u9fff]/);
  }
  assert.equal(validateWatch('1'.repeat(100)), true);
});
