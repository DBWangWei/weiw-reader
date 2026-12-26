# 让独立 HTML 接受 Dolphin 的动作

双击 [counter.html](../examples/programs/counter.html)，用加减按钮或「归零」操作计数器。再在 Dolphin 里点 **打开文件**，选择同一份 HTML。用 **Ask** 问「现在是多少？我可以让你做什么？」Ask 能解释当前可用动作，计数保持不变。

试着依次用 **Act** 发送下面四条指令。每次点 **采用动作**，数字和进度条一起更新。两个入口运行的是同一份页面代码。

| 指令 | 程序收到的动作 | 从 0 开始依次采用后的数值 |
| --- | --- | --- |
| 增加 5 | `increment`，参数 `"5"` | 5 |
| 减少 2 | `decrement`，参数 `"2"` | 3 |
| 设为 20 | `setCount`，参数 `"20"` | 20 |
| 归零 | `reset`，参数为空字符串 | 0 |

每次可加减 1、2 或 5，也可以直接设置为 0 至 20 的任意整数。当前值为 0 时，只能增加或设置数值。达到 20 后，可以减少、设置数值或归零。

## 在页面里接入 v1

准备一份 UTF-8 的自包含 HTML，扩展名为 `.html` 或 `.htm`，大小不超过 2,000,000 字节。把脚本、样式和必要资源放在文件里。可直接复制[计数器源码](../examples/programs/counter.html)，改下面两处。无需向 Dolphin 注册文件名。

### 1. 声明动作上限

```html
<script type="application/json" id="dolphin-program">
{
  "version": 1,
  "name": "计数器",
  "actions": {
    "increment": {"label": "增加", "query": ["1", "2", "5"]},
    "decrement": {"label": "减少", "query": ["1", "2", "5"]},
    "setCount": {"label": "设为", "query": [
      "0", "1", "2", "3", "4", "5", "6", "7", "8", "9", "10",
      "11", "12", "13", "14", "15", "16", "17", "18", "19", "20"
    ]},
    "reset": {"label": "归零"}
  }
}
</script>
```

每个文件只放一份清单。动作名用小写英文字母开头，后续允许字母、数字或下划线，总长不超过 40。最多 48 个动作。保留名有 `none`、`marks`、`changes`、`constructor`、`prototype`。

| 清单的 `query` | 送到页面的 `query` | 例子 |
| --- | --- | --- |
| 省略 | 空字符串 | 归零 |
| 字符串数组 | 数组中的一个完整字符串 | 增加 `"5"` |
| `"text"` | 非空短字符串，最多 256 个字符 | 添加监视表达式 |

服务端核对静态参数范围，页面在执行时再次检查当前值。例如计数为 19 时，快照中的 `availableSteps.increment` 只有 `["1"]`。若此时收到增加 5 的建议，即便 5 在静态清单中，页面也会拒绝这次越界操作。

### 2. 暴露状态、发现和执行方法

下面的片段复用计数器页面中的 `count` 和 `setCount`。手动按钮和程序动作都调用 `setCount`，每次更新画面时由它发出 `window.dispatchEvent(new Event('dolphin-change'))`。即使页面在普通浏览器里打开，这个事件也不依赖 Dolphin。

```js
const runId = crypto.randomUUID()
const {actions} = JSON.parse(document.querySelector('#dolphin-program').textContent)
window.dolphinProgram = {
  snapshot() {
    const availableSteps = {
      increment: actions.increment.query.filter(n => count + Number(n) <= 20),
      decrement: actions.decrement.query.filter(n => count >= Number(n))
    }
    return {runId, count, min: 0, max: 20, availableSteps}
  },
  discover() {
    const ops = []
    if (count < 20) ops.push('increment')
    if (count > 0) ops.push('decrement')
    ops.push('setCount')
    if (count > 0) ops.push('reset')
    return ops
  },
  invoke({op, query}) {
    if (op === 'increment' && actions.increment.query.includes(query))
      return setCount(count + Number(query))
    if (op === 'decrement' && actions.decrement.query.includes(query))
      return setCount(count - Number(query))
    if (op === 'setCount' && actions.setCount.query.includes(query))
      return setCount(Number(query))
    if (op === 'reset' && query === '' && count > 0)
      return setCount(0)
    throw new Error('该动作当前不可用。')
  }
}
```

- `snapshot()` 同步返回可序列化的 JSON 对象。每次打开或换一组数据时生成新 `runId`，正常播放、手动操作时保留。通用程序的快照序列化后限 24,000 个字符。只放希望提交给模型的字段。需要解释选择内容时，将它一并放进快照。
- `discover()` 同步返回此刻可用的动作名数组。只返回清单的子集。计数为 0 时不能归零，达到 20 后不能再增加。
- `invoke({op, query, runId})` 在完成动作后返回，也可返回 Promise。拒绝时抛出简短错误。耗时动画应在启动后立即确认，后续通过变化事件更新状态。宿主等待回执 5 秒，超时不会自动重试。
- 按需实现 `connect()`、`theme(id)`、`suspend()`、`selection()` 和 `clearSelection()`。例如可在切换标签时暂停播放。完整声明见 [DolphinProgram](../frontend/canvas.d.ts)。

## 一次请求怎样到达页面

1. [文件加载器](../program_canvas.py)识别非执行的 JSON 清单。普通 HTML 继续使用文档预览。每个打开的程序有独立的沙盒 iframe 和 [MessageChannel](../frontend/program_canvas.js)。[页面内的桥接脚本](../frontend/program_bridge.js)联络同一文件中的 `window.dolphinProgram`。
2. 点击 Ask 或 Act 时，Dolphin 截取最近一次上报的状态。两种模式都能读取 `programActions` 中的可用动作和参数。只有 Act 可以从 `canvasActions` 中提议动作。通用提示词在 [workspace_program.md](../prompts/workspace_program.md)。
3. Agent 可以建议一项动作或返回 `none`。Dolphin 核对名称和参数，将建议绑定到文件和运行 ID。点击 **采用动作** 后才发给目标页面。换了输入或重新打开文件，旧建议会失效。页面确认成功后记录 `program.applied` 和动作参数。
4. [快速排序](algorithm-canvas.md)沿用这套接口，另带专用数据块和调试规则。相对跳转以提交问题时的步号为基准。只有这一类页面目前支持工作台的 **另存 HTML**。通用程序自行决定如何在独立运行时保存状态。

## 边界

工作台只给页面 `sandbox="allow-scripts"`，没有同源权限。页面内的内容安全策略限制联网、外部脚本、表单和嵌套框架。Dolphin 不把工作台令牌、对话记录、主机文件路径或模型工具接口传进页面。程序动作不会获得改写原文件的权限。另行开启的 Agent 工具和显式引用的文档仍受工作台设置管理。

运行程序仍会执行文件自带的 JavaScript。页面可以显示误导性信息或消耗计算资源。请先确认文件来源，尤其是直接双击时，普通浏览器不会附加 Dolphin 的沙盒。把含真实数据的快照发给他人前也要检查输入内容。

在仓库根目录执行 `python3 -m unittest tests.test_program_canvas tests.program_browser tests.portable_algorithm_browser` 可以复核清单校验、沙盒隔离、采用流程以及副本导出后重新打开。
