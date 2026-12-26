# Dolphin Canvas 接口与动作速查 · v1

[工作台使用说明](../README.md#多文件工作台) · [TypeScript 声明](../frontend/canvas.d.ts) · [写入与版本协议](canvas.md) · [设计与路线图](../DESIGN.md)

想让 Agent 把 PDF 中的公式逐个标出来，查[沙箱里的 Python](#python)。想让它控制一个能独立运行的网页，查[程序接口](#program)。想核对某个按钮为什么不可用，先看[本轮权限](#grants)。

**先区分谁在调用。** 例如用户选中文字，要求加删除线。界面调用 `strikeThrough(range, color)`，模型提议 `op: "strike"`，Python 循环调用 `strike(start, end, color)`。三种入口的参数与授权各有不同。

| 调用者 | 入口 | 作用 |
| --- | --- | --- |
| 视图与工作台 | `Canvas` | 把当前选区、文字和位置交给宿主，在指定位置显示内容 |
| 本地用户或界面代码 | `window.canvasActions` | 对当前挂载的文件、媒体或程序执行操作，切换标签、视图或版本后要重新获取 |
| Ask / Act | 提示词里的 `canvasActions`、`programActions` | Ask 能解释状态。Act 可提议本轮授权的动作，宿主校验并决定如何采用 |
| 已授权的程序工具 | 沙箱中的 `canvas` 模块 | 在一份文本副本上逐处计算偏移，提交一批批注或正文修改 |

## 1. 文件类型和保存位置

| 类型 | 可读内容与选区 | 可改内容与持久化 |
| --- | --- | --- |
| [Markdown、TXT、SRT](#text) | 阅读和源码视图，SRT 按纯文本打开 | 精确选区或全文。保存到原文件，批注另存 |
| [普通 HTML](#text) | 受限预览不执行页面脚本。跨标签、实体等无法准确映射时只可引用 | 预览局部写入按字面转义，源码和全文写入 HTML |
| [PDF](#text) | PDF.js 渲染页面，文字层支持选择。跨页、坐标不确定及原件对照的引用只可提问 | 修改提取的正文，另存同目录 `名称.revised.pdf`。原 PDF 保留，批注另存 |
| [音频、视频](#media) | 进度、时长、播放状态和时间段 | 控制播放器，时间批注另存，媒体字节保持不变 |
| [交互 HTML](#program) | 程序公布的状态与语义选区，例如计数值 | 通过页面动作改变本次运行。宿主不会自动把运行状态写入 HTML |
| [快速排序 HTML](#algorithm) | 在程序接口上增加数组、伪代码、调用栈及监视值 | 可回放、调试，能另存包含当前实验的独立 HTML |
| [独立讲稿](#slides) | JSON 或带 `readerBlocks` 的讲稿 HTML，按页与文本块定位 | 独立服务保存版本和 HTML 快照，使用讲稿自己的修订协议 |

<a id="grants"></a>
## 2. 本轮权限与动作发现

下表由[生成脚本](../scripts/build_canvas_api.py)调用实际授权函数、读取文件类型和示例清单生成。文档行使用一份短正文，除注明重叠外均无遮挡。`none` 表示没有直接动作。表中列出直接建议，Python 批量操作另算。例如「全文，仅批注」没有单处 `highlight`，但可以让 Python 遍历全文。

<!-- canvas-api:begin -->

文档扩展名有 `.md`、`.markdown`、`.html`、`.htm`、`.txt`、`.srt`、`.pdf`。音视频扩展名有 `.mp4`、`.m4v`、`.webm`、`.mov`、`.ogv`、`.mkv`、`.mp3`、`.wav`、`.m4a`、`.ogg`、`.oga`、`.opus`、`.weba`、`.flac`、`.aac`。

文字与时间批注共用颜色表，取值为 `yellow`、`red`、`green`、`blue`、`pink`、`purple`、`orange`。

| 本轮场景 | 权限 | 可提议的动作 |
| --- | --- | --- |
| 阅读视图，无选区 | `view` | `none`、`find`、`makeVisible` |
| 阅读视图，选区与遮盖重叠 | `view` | `none`、`find`、`makeVisible`、`revealNext`、`show` |
| PDF 阅读视图，精确选区 | `annotate` | `none`、`find`、`makeVisible`、`hide`、`highlight`、`underline`、`strike`、`note` |
| Markdown 阅读视图，精确选区 | `edit` | `none`、`find`、`makeVisible`、`hide`、`highlight`、`underline`、`strike`、`note`、`replace`、`insertBefore`、`insertAfter`、`delete`、`rewriteNearby` |
| HTML 阅读视图，精确选区 | `edit` | `none`、`find`、`makeVisible`、`hide`、`highlight`、`underline`、`strike`、`note`、`replace`、`insertBefore`、`insertAfter`、`delete` |
| HTML 源码视图，精确选区 | `edit` | `none`、`find`、`makeVisible`、`highlight`、`underline`、`strike`、`note`、`replace`、`insertBefore`、`insertAfter`、`delete`、`rewriteNearby` |
| 全文，仅批注 | `annotate` | `none`、`find`、`makeVisible` |
| 全文，允许修订 | `edit` | `none`、`find`、`makeVisible`、`rewriteDocument` |
| 音视频，已暂停，无选段 | `view` | `none`、`seek`、`play` |
| 音视频，播放中，已选时间段 | `annotate` | `none`、`seek`、`pause`、`note` |

| 随仓库提供的 HTML 程序 | 清单声明的全部动作，实际可用项随状态变化 |
| --- | --- |
| [counter.html](../examples/programs/counter.html) | `increment`、`decrement`、`setCount`、`reset` |
| [quicksort-partition.html](../examples/programs/quicksort-partition.html)、[quicksort.html](../examples/programs/quicksort.html) | `play`、`pause`、`reverse`、`speed`、`reset`、`stepBack`、`stepInto`、`stepOver`、`stepOut`、`runTo`、`playUntil`、`runToLine`、`seek`、`watch`、`unwatch`、`breakpoint` |

<!-- canvas-api:end -->

每次提交都会重新计算授权。`capabilities` 说明格式、目标和保存方式。播放器和程序的 `discover()` 反映当前界面状态。模型能提议什么，还要经过[文本授权](../workspace_model.py)、[媒体授权](../media_canvas.py)或[程序授权](../program_canvas.py)校验。文件型 `CanvasActions` 没有 `discover()`。

**模型返回的数据。** 每次直接建议最多一个动作，`canvasAction` 必须含四个字符串，未用字段填 `""`。例子中的原文坐标由宿主根据提交时的选区提供。

```json
{
  "answer": "建议给当前选中的公式加绿色高亮。",
  "canvasAction": {"op": "highlight", "query": "", "text": "复习时核对单位", "color": "green"}
}
```

- `view` 允许定位、演示或播放，`annotate` 增加批注权限，文本的 `edit` 还允许修订。没有可验证目标时，文本请求退回 `view`。引用的其他文件只读，每个任务最多写一个主文件。
- 默认提供选区及附近文字。未选取时提供可见区域。要读取全文需显式选择。读到的上下文不会自动变成写入范围。Ask 可以使用启用的读取与计算工具，无法直接改 Canvas。
- HTML 程序在 Ask 中也能描述 `programActions` 和 `unavailableProgramActions`。`allowed` 用于旧修订协议，不能拿它判断计数器是否支持加一。Act 的可提议动作见 `canvasActions`。
- 用户可以在日志中核对实际发出的提示词、参数和返回结果。视图、播放和程序控制建议需要点「采用动作」。批注可单独开启自动采用，正文按[确认策略](#review)处理。

## 3. 所有视图共用的 Canvas

| 成员 | 返回值与约定 |
| --- | --- |
| `ref` | `{documentId, adapter, version}`。同一文档可以切换视图，旧版本的范围不能直接用于新版本 |
| `capabilities` | `{formats, targets, saveModes}`。格式为 `text` 或 `markdown`，目标可为 `range`、`document`、`timeRange`，保存方式可为 `save`、`saveAs`、`export`、`sidecar` |
| `getSelection()` | `Selection \| null`。选区含 `ref, text, format, location, range` 及可选的 `surroundings`。`range: null` 表示可引用、无法精确回写 |
| `onSelectionChange(listener)` | 返回取消订阅函数。在焦点移到右栏前捕获选区 |
| `read(scope, format, signal?)` | `Promise<Projection>`。`scope` 取 `visible` 或 `document`，可传 `AbortSignal`。结果含 `ref, scope, format, text, granularity`，粒度为 `exact`、`block` 或 `page`。请求 Markdown 时仍可能得到纯文本或状态摘要 |
| `getLocation()` | `Location \| null`，位置含 `ref, anchor, label`。只有对应适配器解释 `anchor` |
| `reveal(location, {flash?}?)` | `boolean` 或其 Promise，表示能否定位。把之前取得的位置原样传回 |

`Location` 用于滚动或跳转。`Target` 指定授权写入的范围。`AnswerQuote` 引用回答时带有 `answerId, excerpt, origin, ref`，采用回答时仍需追溯最初的可写原文。

下文代码在浏览器开发者控制台中执行。工作台未打开文件时 `window.canvasActions` 为 `null`。动作对象的 `getSelection()` 可能只返回范围，和表中的视图方法有区别。遇到草稿、切换文件、版本变化或重新打开同名文件，先刷新状态再调用。

<a id="text"></a>
## 4. 文本与 PDF

[CanvasActions 实现](../frontend/canvas_actions.js) · [文本视图](../frontend/text_canvas.js) · [PDF 视图](../frontend/pdf_canvas.js) · [编辑校验](../canvas_edits.py)

文本位置按换行统一为 LF 后的源文本计数。`[start, end)` 从 0 开始，按 Unicode 码点计算，右端不含。在 JavaScript 中用 `Array.from(text)` 计数，避免 emoji 造成偏移。`TextRange` 包含 `{kind: "range", ref, opened, anchor: {start, end}}`。`opened` 区分同一文件的不同打开次数。

### 定位、查找和遮盖

| 本地方法 | 返回值与行为 | Act 对应动作 |
| --- | --- | --- |
| `range(start, end)` | `TextRange`，要求合法、非空 | 宿主生成范围 |
| `getSelection()`、`getLocation()`、`read(…)` | 分别返回当前引用的 `TextRange \| null`、位置或异步投影 | 提交时捕获 |
| `find(query)` | `TextRange[]`，在源文中区分大小写，按字面匹配，不重叠 | `find`，`query` 最多 6,000 字符 |
| `makeVisible(textOrRangeOrLocation)` | `Promise<void>`，字符串取首个命中。解除相交遮盖，必要时切换到源码 | `makeVisible`，只接受字面 `query` |
| `hide(range)` | `Promise<void>`，限阅读视图可验证的可见文字，拒绝与已有遮盖重叠 | `hide`，作用于当前选区 |
| `show(range)`、`revealNext()` | `void`，前者完整揭开所有相交遮盖，后者按添加顺序揭开一处 | `show`、`revealNext` |
| `hiddenRanges()`、`clearFocus()` | 返回 `TextRange[]`，或清除定位强调并返回 `void` | 仅本地 |

`FileCanvas` 还实现 `canDisplay(bounds, purpose?)` 判断是否能定位或遮盖，以及 `decorate(items, hidden, focus)` 绘制标记。遮盖只改变本次打开的当前版本的显示，换页签可以保留，刷新、关闭或换版会清除。遮盖内容仍可能随原文发送。

```js
const a = window.canvasActions
const matches = a.find("OpenAI")
if (matches.length >= 2) await a.makeVisible(matches[1])
```

### 批注与正文

下表中的本地写操作返回 `Promise<void>`。完成表示宿主已处理请求，可能仍在等待确认。`r` 是当前版本的 `TextRange`。批注颜色默认 `yellow`，文字最多 8,000 字符。

| 本地方法 | 参数与用途 | Act 对应动作 |
| --- | --- | --- |
| `listAnnotations()` | 同步返回 `Annotation[]`，含 `id, start, end, kind, color, note, quote, orphaned` | 仅本地 |
| `highlight(r, color?, note?)`、`underline(r, color?, note?)`、`strikeThrough(r, color?, note?)` | 高亮、下划线、删除线 | `highlight`、`underline`、`strike`，提供 `color`，`text` 可留空 |
| `annotate(r, note, color?)` | 添加文字批注，内容非空 | `note`，需 `text` 和 `color` |
| `updateAnnotation(id, patch, revision?)`、`removeAnnotation(id, revision?)` | 更新 `kind/color/note` 的子集或删除。省略批注版本时使用当前值 | 仅本地 |
| `replace(r, text)`、`insertBefore(r, text)`、`insertAfter(r, text)`、`delete(r)` | 替换、前插、后插或删除 | 同名。前三项在 `text` 中给出新文字，删除时留空 |
| `move(r, destination)` | 仅源码视图。`destination` 是移动前的码点边界，必须在区间及两端之外，按整篇修改确认 | 仅本地 |
| `replace("document", text)` | 用完整源码替换整篇 | `rewriteDocument`，须明确选择全文、允许修订并符合 10 万字符限制 |
| 宿主计算上下文窗口 | 为衔接语句，返回选区前后各至多 420 字符加选区组成的完整新窗口，未改部分原样保留 | `rewriteNearby`，必须改到选区。HTML 预览及已覆盖全文的选区不提供 |

PDF 选区能否提问和能否写入要分别判断。纯图片页没有 OCR，跨页文字或未能映射到源文本的引文不能直接修订。重排后可打开「原件对照」提问，文件动作对象在该只读视图会拒绝操作，包括 `find`。重排稿不保留图表和原版式。再次打开原 PDF 可延续历史。

<a id="python"></a>
## 5. 沙箱里的 Python

在工作台打开[预测误差.pdf](tour/examples/预测误差.pdf)，开启 Python，选择「全文」和批注权限，用 Act 要求“把等式标黄，不等式标绿”。[导览实测](tour/README.md#formula)中两页共 8 处，5 黄、3 绿。下面是适用于这份示例的脚本，遇到跨行公式或复杂数学排版时需要另行验证。

```python
import re
from canvas import source, highlight

pattern = r"[a-zA-Zμ] *([=<>≤≥]) *[^\n。，\u4e00-\u9fff]+"
for match in re.finditer(pattern, source):
    start = match.start()
    end = start + len(match.group().rstrip())
    highlight(start, end, "yellow" if match[1] == "=" else "green")
```

[运行时](../agent_runtime.py)在启用 Python 且授权文本批注的 Act 任务中提供 `canvas.py`。`source` 是 `source.txt` 对应的 Python 字符串。只授权选区时，偏移从该副本的 0 开始，宿主负责映射回源文。PDF 提供提取后的文字。媒体及 HTML 程序控制不使用这些偏移。

| Python 调用 | 前提与效果 |
| --- | --- |
| `highlight(start, end, color="yellow", note="")`、`underline(…)`、`strike(…)` | 参数一致，每次记录一处标记 |
| `note(start, end, text, color="yellow")` | 记录一处非空文字批注 |
| `replace(start, end, text)` | 仅限明确授权全文修订。可提交多处互不重叠的替换 |

每次调用返回 `None`，把操作记录到沙箱内的 `actions.jsonl`。每批上限 2,000 条，仍受批注总量和大小限制。批注和替换分批提交。也可在授权全文修订时单独用 Python 或 Bash 改 `source.txt`，让工作台生成差异预览。不要同时改副本和提交操作记录。

没有 `highlightAll`、`replaceAll` 这样的模型动作。界面的「全部替换」是用户发起的本地命令。沙箱里的临时文件随任务结束清理，原文件由宿主保存。另行授权的共享目录通过 `shared_list`、`shared_read` 和 Act 的 `shared_write` 交换文件，访问规则见[共享文件夹与联网](../README.md#共享文件夹与联网)。

<a id="media"></a>
## 6. 音视频播放器

[MediaPlayerCanvas](../frontend/media_canvas.js) · [服务端校验](../media_canvas.py) · [示例视频](../examples/workspace/personal-tutor.mp4)

文件能否播放还取决于浏览器解码能力。命令用**秒**，状态和批注以整数**毫秒**保存。`stateForAgent()` 由播放器视图提供，含 `positionMs, durationMs, paused`。`read(…)` 返回文件名、时间与选段摘要，模型不会自动取得音轨、画面或转写。

| `MediaActions` 本地方法 | 返回值与行为 | Act |
| --- | --- | --- |
| `discover()` | 当前动作名数组。时长未知时为空 | 服务端再核对权限 |
| `seek(seconds)`、`play()`、`pause()` | 跳到绝对时间、播放、暂停。播放返回 `Promise<void>`，其余为 `void` | `seek` 的 `query` 为秒数字符串，最多三位小数。按状态开放 `play` 或 `pause` |
| `selectTime(startSeconds, endSeconds)`、`getSelection()` | 创建或取回 `TimeRange`，无选段时后者返回 `null`。范围含 `startMs, endMs` 及对应的 `anchor` | 由用户指定时间段 |
| `playSelection()`、`clearSelection()` | 异步播放选段，或同步清除选段 | 仅本地 |
| `getLocation()`、`makeVisible(location)` | 位置锚点为 `{timeMs}`，定位返回 `boolean` | 使用 `seek` |
| `listAnnotations()`、`annotate(range, note, color?)` | 同步列出 `MediaNote[]`，或异步添加时间批注 | 仅 `note`，须已选时间段、有批注权限且提供 `text` 和 `color` |
| `updateAnnotation(id, patch, revision?)`、`removeAnnotation(id, revision?)` | 异步修改 `color/note` 或删除，写入旁注文件 | 仅本地 |

```js
const player = window.canvasActions
player.selectTime(4.5, 8)
await player.playSelection()
```

<a id="program"></a>
## 7. 交互 HTML 程序

[接入教程与完整清单示例](programs.md) · [页面桥接](../frontend/program_bridge.js) · [宿主代理](../frontend/program_canvas.js) · [计数器源码](../examples/programs/counter.html)

同一文件可以独立运行。Dolphin 识别 `id="dolphin-program"` 的 JSON 清单，把页面放在隔离的 iframe 中，通过 `MessageChannel` 通信。宿主取页面清单、当前可执行动作和服务端约束的交集。模型只收到快照和动作描述。

### 7.1 在工作台调用

| `ProgramActions` | 返回值与行为 |
| --- | --- |
| `stateForAgent()`、`discover()` | 当前快照副本或 `null`，以及此刻可用的动作名数组 |
| `invoke(op, query = "")` | `Promise<unknown>`。向程序发出一条已声明的命令。等待完成后再读取新状态 |
| `getSelection()`、`clearSelection()` | 语义选区的 `range` 为 `null`，未选中时返回 `null`。清除操作异步完成 |
| `read(…)`、`getLocation()`、`makeVisible(loc)` | 读取序列化状态，位置锚点为 `{runId, index}`。同一次运行中，通用程序获得焦点，快速排序可回到指定步骤。定位返回布尔值或其 Promise |

计数器的本地调用示例。用 Act 发送“增加 5”时，模型应提议 `{"op":"increment","query":"5","text":"","color":""}`，用户采用后才执行。开发者直接调用 `invoke` 会立即执行。

```js
const counter = window.canvasActions
if (counter.discover().includes("increment") &&
    counter.stateForAgent().availableSteps.increment.includes("5")) {
  await counter.invoke("increment", "5")
}
console.log(counter.stateForAgent().count)
```

| 计数器动作 | `query` 和执行条件 |
| --- | --- |
| `increment`、`decrement` | `"1"`、`"2"` 或 `"5"`，还要出现在对应的 `availableSteps` 中。数值不能超出 0 至 20 |
| `setCount` | 0 至 20 的整数字符串 |
| `reset` | 空字符串，当前值大于 0 时归零 |

### 7.2 在独立页面实现

`window.dolphinProgram` 只定义在程序自己的页面中。清单形如 `{"version":1,"name":"计数器","actions":{"increment":{"label":"增加","query":["1","2","5"]}}}`。最多 48 个动作。`query` 省略时仅接受空字符串，枚举允许 1 至 64 个字符串，`"text"` 允许最多 256 字符的非空短文本。

| 页面方法 | 约定 |
| --- | --- |
| `snapshot()` | 必需。返回可序列化的状态，含 `runId`。通用快照序列化后上限 24,000 字符。新实验换 ID，普通单步保留 ID |
| `discover()` | 必需。同步返回当前可用的动作名，不能超出清单 |
| `invoke({op, query, runId, origin?, wasSet?})` | 必需。返回 `void` 或 `Promise<void>`，执行前再核对当前状态和参数，失败时抛错 |
| `connect()`、`theme(id)`、`suspend()` | 可选。建立连接、应用主题、离开标签时暂停。暂停可异步 |
| `selection()`、`clearSelection()` | 可选。返回可引用的字符串，或清空语义选区 |
| `exportDemo()` | 可选。当前用于快速排序，返回 `AlgorithmDemo` |

每次手动操作或程序动作改变状态后，页面发出 `window.dispatchEvent(new Event("dolphin-change"))`。采用前若用户已经更换实验，旧建议失效。超时后先检查最新快照，避免重复执行加一等动作。

<a id="algorithm"></a>
## 8. 快速排序调试器

[算法设计](algorithm-canvas.md) · [16 个程序动作](../frontend/quicksort_program.json) · [调试控制器](../frontend/algorithm_canvas.js) · [参数校验](../algorithm_canvas.py)

[默认实验](../examples/programs/quicksort.html)从第 0 步开始。[分区示例](../examples/programs/quicksort-partition.html)使用另一组输入，从第 7 步开始，已设两个监视表达式和第 15 行断点。两者共享下表。

| 动作 | 参数及可用条件 |
| --- | --- |
| `play`、`reverse`、`pause` | 无参数。暂停时且未到末步可正放，已离开第 0 步可倒放，播放中可暂停 |
| `speed`、`seek` | 倍速 `0.5/1/2/4`，或 `0…last` 的绝对步号 |
| `reset`、`stepBack` | 无参数。步号大于 0 时可回到相同输入的起点或退一步 |
| `stepInto`、`stepOver`、`stepOut` | 未到末步时可单步进入、跳过更深层调用、运行到当前调用结束。无参数 |
| `runTo`、`playUntil` | 立即跳转或播放至下一个事件。必须是 `nextEvents` 中存在的键，可选 `compare, swap, place, pivot, call, return, done` |
| `runToLine`、`breakpoint` | 伪代码行号从 1 开始。前者要求行号存在于 `nextLines`，后者切换对应断点 |
| `watch`、`unwatch` | 新增或按原文移除表达式，如 `A[j] <= pivot`。最多 12 项，每项最多 100 字符，不执行函数调用或赋值 |

工作台通过 `ProgramActions` 异步调用，`query` 为字符串，无参数传空字符串。表中的 16 个动作也提供同名异步快捷方法。相对命令绑定到提交时的 `origin` 步号，切换断点还核对提交时的 `wasSet`。

```js
// 在 Dolphin 中打开默认实验后，跳到下一次实际交换。
const demo = window.canvasActions
if (demo.discover().includes("runTo") && demo.stateForAgent().nextEvents.swap != null) {
  await demo.invoke("runTo", "swap")
  console.log(demo.stateForAgent().array)
}
```

**双击 HTML 独立运行时**，`window.canvasActions` 是 `AlgorithmActions`。上表动作同步返回 `void`，数值参数直接传数字，如 `seek(7)`。页面还提供 `discover()`、`stateForAgent()`、`getSelection()`、`getLocation()`、`makeVisible(location)`、`read(…)` 和以下本地操作。

| 独立页方法 | 用途 |
| --- | --- |
| `init(seed = 42, count = 12)`、`load(array)` | 用固定种子或整数数组开始新实验，旧建议失效 |
| `loadFile(file)` | `Promise<void>`，最多 32 KiB 的 UTF-8 JSON 数组或逗号、空白分隔的整数。1 至 64 项，值在 −9999 至 9999 之间 |
| `selectLine(line)`、`selectFrame(index)`、`selectIndex(index)`、`clearSelection()` | 选择伪代码行、调用栈帧、数组元素，或清除选择。数组和栈帧下标从 0 开始 |

```js
// 在独立网页的控制台中执行。
const lab = window.canvasActions
lab.init(42, 12)
lab.watch("A[j] <= pivot")
lab.runTo("compare")
```

选择、导入与初始化由用户控制。`AlgorithmCanvas.applySuggestion` 负责应用已验证的建议，`exportDemo()` 导出输入、步号、倍速、断点和监视项。切换标签会暂停，单步回退保留调试设置。

<a id="slides"></a>
## 9. 独立讲稿

[SlideCanvas](../frontend/slide_canvas.js) 暴露 `window.workshop.canvas`，适配器为 `slides/v1`。它实现第 3 节的读取、选取和定位方法。位置锚点是文本块 ID，范围锚点是按文档顺序排列的 `[{id, start, end}, …]`。讲稿的 `bridge` 属于兼容层。

| 用户操作 | 约束与结果 |
| --- | --- |
| 选取、提问、追问 | 引用最多 100 段、合计 8,000 字符，跨页可提问 |
| `Revise:` 修订、采用回答选段或全文 | 需要同页原文选区，核对重叠与版本。使用讲稿服务的块级修订协议 |
| `undo`、`redo`、`restore`、导出 | 通过[讲稿服务](../reader.py)和工具栏操作。历史保存在 SQLite，另有 HTML 快照，离线快照不能向模型提交修订 |

工作台按普通文档打开的讲稿 HTML 与独立讲稿模式有不同的保存行为。当前没有直接读取或写回 `.ppt`、`.pptx` 的 Canvas。

<a id="review"></a>
## 10. 确认、恢复和扩展

| 变化 | 何时生效 | 如何恢复 |
| --- | --- | --- |
| 正文修订 | `always` 每次预览，`outside` 默认只预览超出选区的修改，`never` 自动接受通过校验的直接修订。程序生成的正文变更始终预览 | 接受后自动写入并备份。从版本历史恢复时创建新版本 |
| 文本与时间批注 | 直接操作或采用建议后写入同目录的 `原文件名.weiw.json`，单独检查批注版本 | 用批注编辑或删除功能处理。正文回退不会同时回滚旁注文件，失去定位的标记需检查 `orphaned` |
| 视图、播放与网页程序 | 本地操作立即执行，Agent 建议待采用 | 揭开遮盖、重新定位或使用程序自身的回退功能。通用网页程序没有统一的撤销协议 |

工作台取提交与处理时较严格的正文确认策略。进行中或待确认的修订锁定目标，仍可提问。只有确认互不重叠的编辑才能换算偏移。原文不符、版本过旧、文件在磁盘上被修改或运行实例已替换时，重新获取目标再提交。

### 添加一种 Canvas

能自行运行的交互网页通常只需实现[第 7 节](#program)。需要读写新文件格式时，按以下边界接入。`Workspace`、`DocumentSession`、`FormatAdapter` 是[类型契约](../frontend/canvas.d.ts)，对应的宿主职责目前由 Python 服务和浏览器协作实现。

1. **视图**。实现 `Canvas` 与卸载清理，定义选区、位置、只读投影和可用动作。分别验证能引用但不能写入、切换标签、重新打开等情况。
2. **读写**。实现 `decode → plan → apply → encode`，明确写回、另存或旁注策略。`DocumentSession` 管理 `saveSource` 和 `restore`。只读类型无需虚构可写目标。
3. **授权**。区分静态上限、实时状态和本轮读写授权。服务端校验参数和目标，采用时复核。覆盖 Ask、Act、过期版本、非法参数及拒绝越权的测试。
4. **宿主**。`Workspace` 管理 `open / close / mount`、`setPolicy` 和 `submit / subscribe / confirm / discard`。提交成功只代表受理，异步结果可能是回答、预览、提交回执或失败。
5. **同步参考**。更新接口与本页的参数说明，执行以下命令刷新第 2 节，并运行[文档测试](../tests/test_canvas_api.py)。

```sh
python3 -m scripts.build_canvas_api
python3 -m scripts.build_canvas_api --check
python3 -m unittest tests.test_canvas_api
```

代码入口包括[工作台前端](../frontend/workspace.js)、[请求及保存流程](../workspace.py)、[文件读写](../file_store.py)、[批注存储](../annotations.py)和[能力发现设计](capabilities.md)。
