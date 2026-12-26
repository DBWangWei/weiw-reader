# 算法演示画布 · 动作设计

双击 [quicksort.html](../examples/programs/quicksort.html) 即可离线演示。在 Dolphin 中用「打开文件」选中同一份 HTML，还能用 Ask / Act。工作台管理会话和授权，HTML 内的 AlgorithmCanvas 管理实验、伪代码、可重放的执行轨迹和变量作用域。界面、快捷键和 Agent 共享同一组动作。模型不生成动画帧，也不能执行页面脚本。

## 先定义用户能做什么

| 场景 | 动作 | 行为 |
| --- | --- | --- |
| 理解当前状态 | `read`、`getSelection`、`getLocation`、`discover` | 读取输入、当前数组、代码行、事件、调用栈、局部变量、监视值和当前可用操作。位置由本次实验 ID 和步号共同确定 |
| 回放 | `play`、`reverse`、`pause`、`stepBack`、`stepInto`、`seek`、`reset`、`speed` | 后退精确恢复上一步。重置回到同一输入。拖动进度条、手动单步时暂停 |
| 调试递归 | `stepOver`、`stepOut` | 越过子调用，或运行到当前调用返回。可查看调用者的变量 |
| 讲解关键事件 | `runTo`、`runToLine`、`playUntil` | 从提交时的位置前往下一次比较、交换、枢轴归位、递归调用、返回、结束或指定行。未命中时保留原位置 |
| 验证猜想 | `watch`、`unwatch` | 只解析受限表达式，如 `A[j] <= pivot`、`hi - lo + 1`。作用域外、越界和输入有误须区分 |
| 调试断点 | `breakpoint` | 点伪代码行号切换断点。播放与倒放都会停在下个断点。异步建议会核对该行的原状态 |
| 新实验 | `init`、`load`、`loadFile` | 由用户用固定初始化函数、种子或本机文件提供整数数组。创建新实验并使旧控制建议失效 |

## 交互和权限

- Ask 只解释当前快照。Act 在显式允许的动作中提出一项建议，点「采用动作」才执行。模型无权打开或改写输入文件。
- 选中数组元素、代码行或调用帧时，问题带上相应的语义目标。跟随当前选中的栈帧求值。
- 动画按离散步骤运行，步号从 0 开始。相对导航绑定到提交时的步骤。切换标签暂停播放，回到原标签仍能检查原实验。
- 把加载数据、算法步骤、播放速度和调试观察分开管理。回退恢复数组与调用栈，保留用户设置的速度、断点和监视表达式。

## 数据和调试语义

[离线版](../examples/programs/quicksort.html) 和工作台使用同一个[控制器](../frontend/algorithm_canvas.js)、[三栏视图](../frontend/algorithm_view.js)和[快速排序引擎](../frontend/quicksort.js)。HTML 内嵌代码和两段 JSON。`dolphin-program` 是[动作清单](../frontend/quicksort_program.json)，使用[独立程序接口](programs.md)。`dolphin-algorithm` 保存快速排序初始数据和调试进度，供工作台额外校验。改名或复制不影响识别。文件名相同但没有接口声明的普通 HTML 仍按文档处理。

- `init(42, 12)` 默认生成 12 个 1 到 99 的整数。可指定 0 至 2147483647 的种子，或点「随机」换种子。用「生成」重现实验。重置只回到本次输入的第 0 步。
- 最多导入 32 KB 的 UTF-8 文本，含 1 至 64 个 −9999 至 9999 的整数。允许重复值。支持 JSON 数组、逗号或空白分隔的整数。[示例输入](../examples/algorithms/input.csv)中有两个 7 和两个 4，每根柱子保有自己的身份。负数用统一偏移显示，数值以柱顶标注为准。
- 使用 Lomuto 分区，取最右元素为枢轴。伪代码行号从 1 开始，下标和步号从 0 开始。调用行仍在父帧，进入后才建立子帧。返回行保留返回前的变量，下一步才弹出。数组始终反映当前步骤，不随检查的栈帧切换。
- 先点演示区空白处，用空格播放或暂停，← 后退，→ 进入，↓ 跳过，↑ 跳出。输入框和下拉框保留原有键盘操作。速度可设 0.5、1、2、4 倍。拖动进度条或「运行到」直接定位，连续播放遇到断点先停。
- 可以同时监视 12 个表达式，每个不超过 100 字符。支持数字、括号、`A.length`、`A[i]`、当前栈帧中的变量、四则运算、取余及大小或相等比较。解析器不会执行脚本。不在作用域、下标越界、除以零均显示在该表达式旁。
- 同一页面切换标签保留实验。重新打开时回到文件保存的进度，未另存的调试更改会丢失。工作台按路径关联对话和日志。导入文件不会被写回。

## 一次 Act 如何控制动画

1. `stateForAgent()` 在发送时截取初始数组、当前数组、伪代码、步号、事件、计数、调用栈、检查中的栈帧、选中项、监视、断点和播放状态。还附上下一次可到达的事件和行号对应的步号。不会附上文件路径或全部执行帧。用户显式引用的其他文档及另行打开的工具遵循工作台原有授权。
2. [服务端](../algorithm_canvas.py)检查快照。Ask 无动作权限。Act 带上当时可用的 `canvasActions`，并用[可调模板](../prompts/workspace_algorithm.md)解释各个参数。比如「演示到下一次比较」可以返回以下建议。

   ```json
   {"op":"playUntil","query":"compare","text":"","color":""}
   ```

3. 服务端复核动作和参数，并绑定提交时的 `runId` 和 `origin`。用户点「采用动作」时，浏览器按本机轨迹执行。`playUntil` 从提交位置开始播放，`runTo` 直接跳转。两者均支持 `compare`、`swap`、`place`、`pivot`、`call`、`return`、`done`。`runToLine` 找下一次执行某行的步骤，`seek` 按绝对步号定位。普通播放、暂停、倒放和速度调整针对当前播放器。
4. 浏览器回报采用结果，日志中可查看提示词、回答及 `algorithm.applied` 的动作参数。一次最多采用一个建议。即使新数组与旧数组数值相同，重新生成后旧建议也会失效。

## 把课堂例子保存到一半

导入 [input.csv](../examples/algorithms/input.csv)，监视 `A[j] <= pivot` 和 `hi - lo + 1`，给第 15 行设断点，运行到第一次比较。点 **另存 HTML**，离线页面和 Dolphin 工作台都能完成这一步。

重新打开副本会暂停在第 7 步。也可以直接打开[保存好的分区示例](../examples/programs/quicksort-partition.html)。输入、步号、速度、断点和监视表达式随文件保存，执行轨迹由输入重新计算。执行中的计时器、暂时选中的调用帧、聊天记录、文件路径和旧运行 ID 不随文件保存。Dolphin 用安装目录内的模板和经校验的数据重建副本，原 HTML 里的自定义脚本不会随之复制。

用 Act 请求「跳到下一次枢轴归位并暂停，解释另一个 4 分到了哪一边」。采用后停在第 28 步。由于判断条件是 `<=`，另一个 4 进入左侧的 A[1]，枢轴在 A[4]。

## 开发与复现

独立页面的浏览器控制台和按钮共用 [AlgorithmActions](../frontend/canvas.d.ts)。例如，用内置数组复现一次分区并后退。

```js
const demo = window.canvasActions
demo.init(42, 12)
demo.watch('hi - lo + 1')
demo.runTo('place')
demo.stateForAgent()  // 第 42 步，A[7] 为 50
demo.stepBack()
```

在 Dolphin 工作台控制台，通过异步代理调用，例如 `await window.canvasActions.invoke("runTo", "place")`。加载数据、另存和选择文件保留在用户界面。

算法引擎提供 `code`、`init`、`trace`、`next`、`validateWatch` 和 `watch`。控制器负责回放、定位与生命周期。新算法可以按通用程序接入，自行定义事件、变量、视图和动作。复用快速排序的断点复核、相对步号和快照导出等专用逻辑时，才需要另写适配。

修改前端后运行 `python3 -m scripts.build_quicksort` 重新生成离线页面。运行 `node --test tests/quicksort.test.cjs`、`python3 -m unittest tests.test_algorithm_canvas tests.algorithm_browser tests.portable_algorithm_browser` 检查轨迹、授权与浏览器行为。
