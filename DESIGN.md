# dolphin 的 Canvas 设计

[使用说明](README.md#多文件工作台) · [Canvas 接口与动作速查](docs/canvas-api.md) · [接口定义](frontend/canvas.d.ts) · [适配器与版本协议](docs/canvas.md) · [Canvas 能力发现提案](docs/capabilities.md) · [设计问答](docs/design.md) · [开发清单](TODO.md)

本文跟踪多文件工作台的可用功能和设计取舍。修改动作时，请同时更新对应的接口、写入范围、持久化行为和测试。文末单独列出设想，避免把计划当作已有功能。

## 从一个讲解场景开始

打开 [brief.md](examples/workspace/brief.md) 的副本。讲到“先看分歧”时，用黄色高亮“预测极差”，选中“样品 B”加一条蓝色文字批注“先请听众猜一猜”。再依次选中实验限制和结论，分别点 **隐藏**。讲到相应位置时，点 **揭示下一处**，最后点 **全部显示**。

重新打开文件，颜色和笔记会回来，正文仍是原来的 Markdown。临时遮盖已经清空。若要把选中的建议真正从简报里删掉，使用 **编辑选区 → 删除选区**。**删除线**只留下一个标记。

![左侧标注和遮盖简报，右侧先采用文字批注，再核对隐藏建议](docs/assets/canvas-actions.png)

*工作台实拍。示例数据和 Codex 回复均为演示内容。*

## 选择模型与会话边界

[模型目录](model_catalog.py)列出允许使用的模型。两个入口共用 [Codex CLI](codex_client.py) 和 [DeepSeek API](deepseek_client.py)。新文件在配置了 DeepSeek 密钥时首选 Flash，否则首选 Codex。工作台把选择放在每份文件的 SQLite 配置中，缺少模型字段的旧配置、旧消息和旧客户端请求仍按 Codex 处理。讲稿阅读器单独保存模型 ID。密钥只取自 Python 进程环境，浏览器拿到的是候选项和是否已配置。用户可以只查询模型列表来核对认证。

- **发送时确定模型**。工作台核对浏览器提交的模型与文档配置，把模型写进任务、聊天和日志。任务排队或运行时禁止改设置。模型切换后开始新的持续会话，旧消息仍按原作者显示。显式引用的回答会随本轮发出。偏好和授权的学习记忆仍独立生效。
- **上下文由谁保存**。Codex 以 CLI 线程 ID 接续。DeepSeek 走无状态的 Chat Completions，请求附上当前文档、当前模型、最近一次重置之后完成的最多六轮普通问答，每轮截取指令前 2,000 字符和回答前 3,000 字符。讲解、原件对照和非持续请求不进入这些问答。讲解只使用原模型的同一话题。讲稿模式从最近五条历史中选取同模型的记录。
- **输出与执行**。CLI 用输出模式文件，DeepSeek 采用[非思考模式的 JSON 输出](https://api-docs.deepseek.com/guides/json_mode)，把相同结构和空值示例附在可复制的提示词末尾。客户端逐字段核对类型、枚举和必填项。[工作台](workspace.py)继续检查每个动作的范围、版本和写入权限，[工具循环](agent_runtime.py)只执行本轮获准的工具。原生网页搜索限 Codex。请求失败不重发或切换提供方。
- **验证边界**。[传输测试](tests/test_deepseek_client.py)检查 HTTPS、超时、异常响应和敏感信息。[会话测试](tests/test_model_switching.py)和[浏览器测试](tests/model_browser.py)验证模型、会话、权限及日志。均使用模拟凭据和回复。

## 对话记录和可编辑副本

[消息编辑](message_edits.py)在原有 SQLite 数据库里单独保存每一方的显示文字和修订号。工作台按文档、消息 ID 和角色定位，讲稿模式使用追加式历史的序号。保存时检查修订号，过期编辑会被拒绝。恢复原文会清掉显示文字并推进修订号。操作日志、既有的 Codex 会话与已生成的动作参数不变。主动引用回答时，服务端按编辑后的文字复核选段。

[消息工具](frontend/message_tools.js)与[导出器](frontend/chat_export.js)只接收用户勾选的可见消息用于导出。每条提问与回答可单选。导出前再次核对选中消息是否变动或关闭。程序输出的 HTML 仅使用预定义标记渲染常见 Markdown，原始代码和 HTML 内容作为文本处理。讲稿的正文导出仍独立于对话导出。

## 教 Agent 与个人知识图

右栏顶部的「对话」与「教 Agent」共用当前文件的模型选择。用鼠标或方向键切换模式，各自保留草稿。点击模型名可直接打开该文件的助手设置。切换模式不会提交草稿，也不会启动录音。

讲解输入框为空时，按 Tab 或点击「填入示例」可把当前步骤的灰字变成草稿，并选中第一个省略号。键盘输入、听写和已编辑的内容都不会被示例覆盖。

第一步让学生讲清一个理由。以[单调有界定理](examples/workspace/teach-back.md)为例，学生说「有上界就能靠近它」，Agent 追问「任意上界都行吗？」。学生用常数列反驳自己的说法，才有理由记录「上确界的最小性 → 保证 → 至少有一项超过 L − ε」。这条边可以带理由和适用条件。它不代表学生已经能独立证明收敛。

### 一次讲解会发送什么

- [学习界面](frontend/teach.js)在只读 Ask 上加 `teach: {lesson, stage, settings?}`。首轮用消息 ID 建话题。常规阶段有自己讲、给点提示、合上重讲和换个条件，另有反讲、辨错、点评和下课评价。可以继续打字，同时在另一个话题或文件提交。当前话题等待上次回答返回。
- [工作台](workspace.py)核对文件、本次打开编号与读取范围，拒绝 Act、跨文件引用、引用回答和续做动作。模型读取选区与附近文字、当前可见内容，或明确勾选的全文。音视频只传时间等信息。程序画布只提供状态与能力说明。
- [话题上下文](teaching.py)在常规阶段只选同一文件、同一话题最近六轮已完成的原始对话，每轮最多取学生 2,000 字和回答 1,000 字。合上重讲时，界面遮住材料和已有回答，模型依然可以用本轮指定的材料核对，历史轮次为空。按提交后恢复显示。
- [模板](prompts/workspace_teach.md)指导追问方式。每轮可使用已生效的写作偏好，不从讲解中推断新偏好。每轮独立请求所选模型，关闭常规会话复用、搜索、共享目录和编程工具。模型服务仍会收到本轮上下文。知识图不会自动附给模型。

### 一条联系如何保留

[结构化回答](codex_client.py)包含答复和至多一条候选联系。要求从学生已经讲出的理由或限制中提取。空候选允许手动整理。即使已开启自动采用批注，候选也要经过学生确认。模型可能误判，保存前应核对。

[知识图](frontend/learning_map.js)按概念分组显示有方向的联系。可筛选邻接概念、自测、展开理由、回到原讲解。再次从同一条消息打开时编辑已保存的版本。支持另行手动添加。自测会遮住关系和理由，不给掌握度打分。

[存储](learning_store.py)以文件身份在本机 `workspace.sqlite3` 中分别保存当前关系与变更历史。更新时核对知识图修订号。讲解来源保留原始消息 ID、最多 240 字材料摘录和 1,200 字学生解释。修改消息的显示副本不会改变来源。删除从当前图中移除，历史和聊天仍在本机。保存知识图不修改原文件。

每次自测先隐藏关系与理由。揭晓后可以自评，选择明天再练、提示后讲清（3 天）、独立讲清（7 天）。结果与下次时间保存在学习历史，知识图按到期时间排序，学习栏显示到期数。这些间隔是供试用的选项，学习成效还需要延迟复讲来验证。

### 语音讲课、交换角色与复盘

[个人学生](frontend/tutor.js)用浏览器本地存储 `dolphin.tutor.v1` 保存听众、背景、提问模式、语言和跨课开关。讲解目标属于当前话题。切换听众能改变模型的提问方式，不能抹去模型已经学过的知识。

[语音控制器](frontend/lesson_voice.js)在本人操作并确认后启动。优先使用已有本地语言包，否则使用浏览器提供的识别服务，识别与朗读都可能联网。Dolphin 不录制原声。仅最终转写能触发自动提交，听到新语音、正在输入、已有手写草稿或模型仍在作答时会等待或取消。手动编辑后的稿件要自己提交。好奇、自然、检查推理分别等 1.4、2.3、3 秒，自适应根据句尾标点等 1.7 或 3.4 秒。不打断模式等本人提交。AI 说话时暂停拾音，用户可打断朗读。换话题、切走文件、隐藏页面或进入模态对话框会停止听讲。可随时改用文字。

[反讲与点评](prompts/workspace_retell.md)有两种入口。普通反讲请 AI 用刚听到的方法讲解新情形。主动勾选辨错练习才要求生成一处待纠正的错误，并在界面提醒核对。点评必须接在反讲后面。[评议员](prompts/workspace_observer.md)另起一次只读调用，按轮次和说话人分开列出独立陈述、追问后补充、遗漏、措辞与下次变式。遗漏不证明遗忘。模型可能误判，需对照原句。

反讲与评价以新近轮次优先，约 48,000 字符预算，每轮人类原话最多 6,000 字，AI 最多 2,800 字。保留轮号，标明覆盖数量及节选，排除以前的评价。下课时输入框里的最后一段也交给评议员。反讲、辨错和评价都禁止产生候选联系。

### 个人学习记忆的授权范围

[记忆库](tutor_memory.py)在本机 SQLite 保存用户单独批准的知识联系。个人学生默认关闭。选择「允许跨课使用」并启用「个人学生」后，仅在自己讲、提示或换条件时对当前输入和引用开头 700 字做本地检索。按中文相邻字、英文词和少量特定线索匹配，例如有序、最小可行、从假到真。每次最多给模型三条关系及授权时间，理由和边界各最多 240 字。没有复制整个旧文件或对话，匹配也可能遗漏。显示的日期为授权日期。展开来源可以核对这一轮提供了哪些联系。

撤回或清空授权不会删除原文件的图。原关系编辑、删除时由数据库触发器同时撤销授权。撤回只影响此后的检索，已提交请求、聊天、同话题上下文及历史日志不会被追溯清除。独立重讲不带旧对话或长期记忆。试用可按顺序打开[二分查找](examples/workspace/binary-search.md)和[载重问题](examples/workspace/capacity.md)。[视频](examples/workspace/personal-tutor.mp4)用模拟授权日期展示跨月场景。尚未验证真人长期学习效果。

[语音测试](tests/lesson_voice.test.cjs) · [个人学生流程](tests/tutor_browser.py) · [记忆库测试](tests/test_tutor_memory.py) · [学习流程测试](tests/teach_browser.py) · [上下文和权限测试](tests/test_teaching.py) · [存储测试](tests/test_learning_store.py)

## 已实现的动作

| 用户想做什么 | 浏览器接口 | 作用范围与寿命 |
| --- | --- | --- |
| 修改正文 | `replace`、`insertBefore`、`insertAfter`、`delete`、`move` | 一份文件。接受后写磁盘、备份并生成正文版本 |
| 留下阅读笔记 | `highlight`、`underline`、`strikeThrough`、`annotate`、`listAnnotations`、`updateAnnotation`、`removeAnnotation` | 同目录的独立批注文件。保存后重开自动加载，不生成正文版本 |
| 控制显示 | `find`、`makeVisible`、`hide`、`show`、`revealNext`、`hiddenRanges`、`clearFocus` | 当前浏览器中该文件的当前版本。切换标签保留，刷新、关闭、正文换版后清空 |
| 控制播放 | `play`、`pause`、`seek`、`selectTime`、`playSelection` | 当前播放器。时间选段可用于提问和批注，离开标签时暂停 |
| 控制独立 HTML 程序 | `snapshot`、`discover`、`invoke` | [程序接口 v1](docs/programs.md)。单个沙盒页面，按文件和运行实例隔离，手动采用后调用页面声明的动作 |
| 调试算法 | `stepInto`、`stepOver`、`stepOut`、`stepBack`、`runTo`、`playUntil`、`watch`、`breakpoint` 等 | [快速排序演示](docs/algorithm-canvas.md)。位置由实验 ID 和步号确定，重新生成或导入数据时作废 |

正文工具栏可离线使用。原有 JSON 讲稿沿用自己的提问、修订、批注和版本机制。以下是多文件工作台的实现。

### Ask 与 Act 如何分流

[输入框](frontend/workspace.js)向 `POST /action` 发送 `action: "send"`、明确的 `mode`、读取范围、文档身份、版本和视图。[本机服务](workspace.py)冻结本次请求。两种模式都能使用用户开启的计算工具。

| 入口 | 模型可返回的操作 | 发生的变化 |
| --- | --- | --- |
| `ask` | 回答，不提供动作或改写字段 | 不改文档或视图。用户可另行采用回答 |
| `act` + `view` | 查找、定位、临时遮盖或揭示，控制媒体播放或独立 HTML 程序 | 采用建议后在当前页面显示 |
| `act` + `annotate` | 增加高亮、下划线、删除线、文字批注 | 用户采用后保存。自动采用开关可省略此步 |
| `act` + `edit` | 还可替换、前插、后插、删除、按条件改写附近或整篇 | 通过范围和版本检查后按正文确认策略写入。程序改正文始终先预览 |

- **读取与写入分别授权。** 有精确选区时可选三档权限。无目标时降为 `view`。首次勾选全文时默认 `annotate`，写入上限与选区分别保存在当前文件标签中。显式 Act 请求省略写入权限时，服务端只允许显示。其他引用文件只读。
- **模板和操作清单。** [模板管理器](templates.py)组合 [Act 选择操作](prompts/workspace_action.md) 和 [正文补充](prompts/workspace_revision.md)，可以分别调整。[`act_grant`](workspace_model.py) 生成本轮 `canvasActions`。HTML 预览不开放 `rewriteNearby`。源码不提供遮盖，预览里原本没有遮盖就不提供 `revealNext`。无可行操作时返回 `none`。同一清单用于 [模型输出 Schema](codex_client.py) 和本机校验。
- **返回与执行。** 直接建议只有 `op, text, query, color` 四个字符串。未用参数必须留空。模型无法给直接操作指定路径、坐标或另一个目标。提案返回后，服务重新核对受影响的目标、文件版本与锁。正文直接进入确认策略，批注和显示另行采用。自动采用批注还要核对提交时的批注版本。
- **并发。** 允许改正文的 Act 在模型选择操作前就预留范围，避免两个重叠修订互相覆盖。Ask、仅显示和可批注不预留正文。引用回答时，Act 还要核对原始视图。选区外改动默认预览，提交和执行时的策略取较严格者。
- **兼容。** 新界面点击 Ask 永远只读。手输 `Revise: 要求` 后按 Enter 仍能提交 Act。旧客户端省略 `mode` 时可继续使用 `Revise:` 或 `suggestAction` 协议。简短的 `ok` 只有点「Act 继续」才接续未执行的建议，先前的全文授权不会自动继承。

### 助手怎样得知批注颜色

1. [Canvas 类型](frontend/canvas.d.ts)里的 `capabilities` 当前声明投影格式、目标和保存方式。`MarkColor` 与[手动色板](frontend/canvas_tools.js)约束界面可选颜色。选中的色块不会自动作为指令发给模型。
2. [提示词](workspace_model.py)给有批注权限的 Act 提供 `annotationColors`。目前所有文件共享 `yellow, red, green, blue, pink, purple, orange`。同一份 Python 常量用于动作说明、[编程工具提示](agent_runtime.py)和[批注校验](annotations.py)。可在「日志 → 只看提示词」中搜索 `canvasActions` 和 `annotationColors`。
3. 例如模型返回 `{"answer":"标出这句话。","canvasAction":{"op":"highlight","color":"green","text":"","query":""}}`。服务核对颜色与选区。Python 循环生成的批注还会逐条核对引文和位置。
4. [标记层](frontend/canvas_marks.js)设置 `data-color="green"`，由 [CSS](frontend/canvas_marks.css) 控制颜色和透明度。[主题](frontend/theme.js)独立保存在浏览器 `localStorage` 的 `tm-theme`，兼容旧键 `weiw-reader.theme`。主题不会修改批注颜色或模型提示词。

### 播放器怎样发现可用动作

[MediaPlayerCanvas](frontend/media_canvas.js) 用时间代替字符坐标。播放位置是一个毫秒数，选段是固定的 `timeRange`。例如选取 12–18 秒，继续播放到 40 秒，右侧仍能给最初的 6 秒添加批注。切换标签时保存位置并暂停，返回后等待元数据就绪再恢复位置。浏览器接口见[播放器与时间范围](docs/canvas.md#播放器与时间范围)。

| 本轮状态 | 模型可提议的动作 |
| --- | --- |
| 尚未读到有效时长 | 等待就绪 |
| Ask | 只回答 |
| Act，已暂停 | 跳转、播放 |
| Act，播放中 | 跳转、暂停 |
| Act，有有效选段且允许批注 | 在上列播放控制之外增加时间批注 |

前端 `discover()` 反映此刻可操作的项目。[MediaGrant.discover](media_canvas.py) 在服务端结合选段和权限生成本轮清单，校验模型返回的动作与参数。相对跳转以请求提交时的位置计算。用户点击采用时浏览器才执行播放控制。批注固定到原媒体和原时间段，按设置自动保存或等待确认。主动选段和播放选段由用户控制。

[能力发现方案](docs/capabilities.md)记录这次实现与后续的区别。独立 HTML 可通过 [程序接口 v1](docs/programs.md) 自行声明动作。每个文件拥有自己的隔离页面和消息通道。点击「另存 HTML」可导出快速排序当前输入、步号和调试设置。通用注册表、跨程序的状态导出与动画对象接口尚待实现。

### 会话与沙箱

未保存设置时，[工作台](workspace.py)为所有模型启用持续会话和自动采用批注。验证专用目录身份后启用共享。隔离环境可用时启用 Python、Bash 和 Python requests 联网。网页搜索与 Bash curl 联网默认关闭。已经保存的选择优先，旧配置缺少的权限仍关闭。[会话设置和交互日志](agent_journal.py)按文档 ID 保存在 `workspace.sqlite3`。文件工作台的共享对话栏展示所有已打开文件，每份文件有独立的会话上下文。只有明确勾选的其他文件才作为新引用，既有引用在持续会话中可能继续可见。

- **持续会话**　DeepSeek 按上文规则回放最近六轮。Codex 首次调用保存 CLI 返回的线程 ID，以后用 `codex exec resume <UUID>` 接续。关闭时使用 `--ephemeral`。同一线程排队，其他文件仍可并行。工作台将有效批注统计和最近动作的实际采用状态传入后续请求。重置后不再传入上轮动作，文件已有的标记仍可统计。CLI 的跨项目全局记忆保持关闭。重置不删除历史、日志或 Codex 已保存的会话。原件对照始终独立且不用工具。
- **Python 与 Bash**　[Codex 客户端](codex_client.py)从临时目录启动，禁用原生 shell、项目配置、插件、钩子和外部 MCP。只采纳受限的模型和登录选项。Codex 仍可能读取配置目录里的全局 `AGENTS.md`，工作台指示它忽略这些指令。需要分离配置时指定单独登录的 `CODEX_HOME`。模型用结构化字段 `tool={name,code}` 请求工具。[运行器](agent_runtime.py)核对本轮开关，交给[系统沙箱](sandbox_runner.py)，再把输出作为数据提供给模型。每次请求最多 5 次模型调用，启用文件共享时最多 8 次。每次最多 150 秒，最多执行 4 段程序。每段程序通常限时 10 秒，允许程序联网时为 35 秒，标准输出和错误各保留前 32 KiB。
- **沙箱环境**　macOS 使用系统 Seatbelt 与 Xcode Command Line Tools 的 Python。仅允许读取必要运行库、解释器及本次私有目录中的文件，写入限临时目录。Bash 支持内建命令、循环和重定向。Windows 或 Linux 可在本机 Docker 的 Linux 容器环境预先运行 `docker pull python:3.12-slim-bookworm`，并在启动工作台前设置 `WEIW_READER_DOCKER=1`（PowerShell 用 `$env:WEIW_READER_DOCKER='1'`）。需要 x86_64 或 arm64 内核支持 Landlock，容器禁用网络和宿主目录挂载，根文件系统只读。环境不可用会关闭选项或报错，禁止退回普通终端。容器后端目前只有模拟测试。
- **自动采用批注**　仅对 Act 中已获批注权限且正文和批注版本仍相符的请求生效。上一条本文件动作没有生成建议时，输入 `ok` 可看到「Act 继续」按钮。工作台把被引用的请求和答复带入新一轮，生成的批注仍需确认。没有实际提案或共享文件写入时，卡片标明未写入。修改设置、重开文件或换版后不自动接续这一简短确认。
- **[交互日志](frontend/agent_log.js)**　日志停靠在工作台旁，允许继续选文和提交。独立窗口复用同一面板和轮询，保留筛选、展开状态和滚动位置。主窗口关闭时日志窗口随之关闭。文件日志跟随当前标签页，消息旁打开的任务日志固定在原文件。`GET /agent-log` 校验工作台 Cookie、页面令牌和已打开文件的 ID，按序号向前翻页、向后增量读取。
- **[提示词与工具轮次](agent_runtime.py)**　每次调用前先记一条 `request`，其中 `prompt` 就是本轮送入 Codex CLI 标准输入的原文。包括工作台组装的规则、选区、上下文和本轮已有的工具结果。「复制提示词」直接读取这个字段。CLI 启动参数、恢复线程时由 Codex 补入的旧上下文和模型内部推理均不属于该字段。
- **[本地日志文件](agent_journal.py)**　`workspace.sqlite3` 的 `agent_events` 保存从排队、请求、模型回复、用量、程序与输出到采用、放弃、异常和完成的事件。SQLite 提交后按序追加到 `files/<文档标识>/agent.log`，打开文件时根据已有事件重新生成。写入文本失败会在面板中提示，下次记录时重试。服务中断后，未完成的旧任务在下次打开时标为中断，不自动重放。日志为本机明文，可能含正文、引用文件、偏好和工具输出，分享前请检查。[查看路径与操作示例](README.md#助手设置与日志)。

### 共享文件夹与联网

**一个任务可以写入共享文件，画布仍然只读。** 例如选择「仅显示」后发出 Act 请求「把选段概括为 `summary.md`」。画布仍受 `writeAccess` 保护，另行授权的共享目录可直接收到摘要。Ask、旧版修订协议和简短的「Act 继续」都不能写共享目录。原件对照禁用共享与联网。修改访问权限时工作台不再续接原 Codex 线程，既有日志仍然保留。

**共享目录**　[工作台](workspace.py)只接受系统选择器返回的目录、原授权目录或本机临时目录下的专用子目录。按文件保存目录路径和身份，重新打开与访问前核对。登录用户下的实际绝对路径只用于本机界面和日志。相对路径用 `/` 分隔，允许已有的子目录。[存储层](shared_files.py)约束文件类型和大小，检查链接、工作台数据与已打开的文件。若目录被替换，需重新授权。

| JSON 工具 | `code` 字符串中的参数示例 | 约束 |
| --- | --- | --- |
| `shared_list` | `{"path":""}` | 根目录或子目录，最多 200 项 |
| `shared_read` | `{"path":"notes.md"}` | 返回 UTF-8 内容、字节数与摘要。附带 `"toSandbox":"in.md"` 可导入沙箱新文件 |
| `shared_write` | `{"path":"summary.md","text":"# 结论"}` | 明确的 Act 才能写入。可用 `"fromSandbox":"out.md"` 替代 `text` 从沙箱导出 |

[交换层](file_exchange.py)在主机与独立沙箱之间逐文件传递，单文件 64 KiB。未启用编程工具时仍可直接读写文本。默认新建，覆盖需带 `"overwrite":true`，本次任务必须读过同一路径，工作台在替换前核对读取时的 SHA-256。工作台写入串行化，外部编辑器不参与工作台锁，仍应避免同时修改。每次写入单独生效。关闭网页、之后模型失败、放弃正文提案均不会撤回已经保存的共享文件。

**共享文件链接**　[前端菜单](frontend/file_links.js)按系统生成原始路径、带引号的终端参数及切目录命令。打开、编辑和定位只提交文档、任务、回执序号及动作。[本机处理器](file_links.py)从写入回执找回路径，重新核对目录身份和文件类型，打开和编辑还要校验内容摘要。调用系统应用时按参数传递路径。升级时，若原默认目录身份仍匹配且目的目录不存在，就将其改名为 `WeiW-Reader_Shared`。旧聊天回执同步更新，原始事件保留当时的路径。

**网页搜索**　Dolphin 的 DeepSeek 客户端只向 `/chat/completions` 提交结构化对话，尚未调用[单独计费的搜索接口](https://api-docs.deepseek.com/zh-cn/guides/search/)。访问已知公开网址的 requests 和 curl 由工作台另行授权。[Codex 客户端](codex_client.py)按本轮开关选择 `web_search="live"` 或 `"disabled"`。本机 CLI 需要 `code_mode_host` 调度网页工具，仅在联网时启用。宿主命令、直接套接字访问和 MCP 服务器保持关闭。网页搜索不会开启程序联网。网页内容按不可信数据处理，提示词要求仅用公开信息搜索。该提示无法保证过滤所有敏感信息。

**程序联网**　[设置面板](frontend/agent_panel.js)每次手动打开 `pythonNetwork` 或 `bashNetwork` 都要求确认。[设置校验](agent_journal.py)要求新增权限出现在 `networkConfirmed` 列表中，同时启用对应解释器。提交任务时固定授权，变更只影响之后的任务。启用这两项无需启用 Codex 搜索。

- [运行器](sandbox_runner.py)只为获准的解释器建立标准输入和错误流通道，解释器身份由工作台确定。沙箱仍禁用直接联网。[请求处理](sandbox_http.py)提供受限的 `requests.get/head` 和 `curl` 参数，宿主只接收结构化请求。Python 的 HTTP 实现来自工作台环境的 requests 或 pip 随附版本，Bash 请求由系统 curl 处理。沙箱内的 `curl -o` 只写临时文件。
- [HTTP 传输](public_http.py)限制为公开 HTTP(S) 标准端口的 GET 和 HEAD。逐跳检查地址并固定解析结果，保留域名做 TLS 校验。重定向时清除自定义头。禁止代理、登录凭据和私网目的地址。只有测试网段地址时会拒绝访问。每任务最多 8 次请求，重定向计入，单条链最多 4 次，每条链最长 10 秒，单次响应最多 1 MiB。
- `network.request` 记录程序、网址、方法和参数。`network.sent` 表示请求已交给外部请求客户端，触发红色提示，不能据此断定网站已收到请求。`network.result` 记录状态、字节数或失败原因。发送前被拦截的请求不会标红。Codex 报告 `web.request` 或 `web.result` 时显示黄色提示。文件和任务的历史提示从事件恢复，可点击查看对应日志。

**审计**　`shared.request` 在访问前记录动作、目录、相对路径和调用参数，`shared.result` 记录结果或错误。日志不可写时中止共享请求。成功写入会在聊天中另列回执。`web.request` 和 `web.result` 按 CLI 的事件编号对应。开始时 CLI 可能只有编号，完成时才返回实际查询词、网址、页内查找内容及来源摘要。这里记录 CLI 报告的参数，无法记录未公开的参数或完整网络报文。日志可能含明文文件内容和网页片段。

[共享目录校验](tests/test_shared_files.py) · [文件交换与授权](tests/test_file_exchange.py) · [联网事件](tests/test_web_access.py) · [文件操作](tests/test_file_links.py) · [联网授权](tests/test_network_grants.py) · [HTTP 边界](tests/test_public_http.py) · [共享界面](tests/sharing_browser.py) · [联网界面](tests/network_browser.py)

### 一次按词义筛选的批注

使用 [primes.md](examples/workspace/primes.md) 测试。开启 Python，勾选「全文」，选「可批注」，点「Act 执行」要求用红色高亮表示质数的 prime。第一次程序可以搜索并打印各候选的邻近词，模型看过后再生成类似下面的代码。索引只适用于这个示例。

```python
import re
from canvas import source, highlight

hits = list(re.finditer(r"\bprimes?\b", source, re.I))
assert len(hits) == 5
for i in (1, 2, 4):
    highlight(*hits[i].span(), color="red")
```

这里没有向模型或 Canvas API 提供 `highlightAll`、`replaceAll` 一类命令。模型自行决定循环与条件。Python 可逐处调用 `highlight`、`underline`、`strike`、`note` 和 `replace`。位置使用 Unicode 码点，左闭右开。每次调用把范围与原文写入临时 `actions.jsonl`。首次产生操作后停止工具循环。服务检查程序退出码、文件版本、逐条范围和引文、上限与冲突。相同批注去重，一次写入。无效或部分失败的程序不会写回。程序可错判词义，建议在卡片中逐条核对上下文和页码。

### 关掉网页，改动会去哪儿

1. 提交时冻结已保存版本。Ask 和 Act 都只向工具提供选区或可见摘录。明确勾选「全文」才将本文件的完整源码放进临时 `source.txt`，PDF 使用当前提取正文，含已接受的修订。HTML 可能含标签和隐藏文字。工具输出可能发给模型。沙箱不会取得用户文档的路径或可写句柄。
2. 同一任务的多次调用可共享临时文件，任务结束即清理。只在「全文」加 Act「可改正文」下允许 `replace` 或单独修改 `source.txt` 生成正文提案。不能混合正文与批注，或同时提交改过的文件与操作列表。工作台保留可复核的结果，不同步任意临时文件。
3. 浏览器关闭后，仍在运行的本机服务继续处理任务。重连同一服务可以查看待确认差异。程序修改的正文始终需要人工确认，写回时沿用版本、恢复副本和 PDF 另存规则。待确认预览只在运行中的服务保留。退出服务后需重新提交，未保存的手工草稿和未完成的计算无法从临时文件恢复。
4. 自动采用的批注直接保存到同目录的 `.weiw.json`。其他批注等用户点「采用动作」。原 PDF 字节不变。

### 可直接调用的接口

[Canvas](frontend/canvas.d.ts) 负责读取选区、可见区域、全文与位置。[FileCanvas](frontend/canvas.d.ts) 增加 `canDisplay` 和 `decorate`，由[文本视图](frontend/text_canvas.js)和 [PDF 视图](frontend/pdf_canvas.js)分别把范围映射到网页文字和 PDF 页内坐标。[CanvasActions](frontend/canvas_actions.js) 把这些视图能力和本机保存服务组合起来。可在文件工作台的浏览器控制台试用。

```js
// 打开示例 brief.md 的副本。这里不改正文。
const a = window.canvasActions
const home = a.getLocation()
const [term] = a.find('预测极差')
await a.makeVisible(term)
await a.highlight(term, 'yellow', '解释最大值和最小值之差')
await a.hide(a.find('我们建议先测样品 B')[0])
console.log(await a.read('visible', 'text'))
a.revealNext()
if (home) await a.makeVisible(home)
a.clearFocus()
```

- `Canvas.getSelection()` 捕获富文本或普通文字及其来源。文字可以引用，即使无法改写。`canvasActions.getSelection()` 取工作台保留的**精确范围**，无对应范围时为 `null`。也可用 `range(start,end)` 从当前原始正文创建范围。范围包含文件、适配器、版本和本次打开编号。位置由适配器解释，PDF 还可带页码和页内位置。
- 切换标签、视图、保存正文或关闭后，旧动作对象失效。重新取得 `window.canvasActions`，未打开文件时为 `null`。存在草稿时请先保存或放弃。范围按 Unicode 码点计算，左闭右开，换行统一为 LF。浏览器内部的 UTF-16 偏移需要转换。
- `find(text)` 在**原始正文**按大小写精确匹配，返回不重叠的全部范围。`makeVisible(text | range | location)` 滚动到文字的第一处、特定范围或指定位置，解除重叠遮盖。无法显示的源码命中会切换到源码视图。查找栏可前后跳转。
- `hide(range)` 只接受能在阅读视图准确绘出的范围。重复或重叠遮盖会拒绝。遮盖保留排版，`show(range)` 解除与之交叠的整块遮盖，`revealNext()` 按添加顺序逐一显示。`read('visible', 'text')` 略过遮盖文字。**这项功能用于演示，不能保密或脱敏。** 剪贴板、源码、完整文档、显式选区、附近上下文和引用文件仍可能包含被遮住的内容。
- 标记方法接收 `(range, color?, note?)`，文字批注使用 `annotate(range, note, color?)`。颜色可选 `yellow`、`red`、`green`、`blue`、`pink`、`purple`、`orange`。鼠标移到标记可读笔记。**批注簿**支持定位、改样式、改文字和删除。批注文字按纯文本显示。
- 查找栏的 **全部高亮** 按 `find` 的大小写和空白精确匹配。浏览器控制台可以写 `for (const r of a.find("ABC")) await a.highlight(r, "green")`。工具栏将明确的单处范围放在一次请求中核对与保存。
- `replace(range, text)`、`insertBefore(range, text)`、`insertAfter(range, text)` 和 `delete(range)` 作用于选区。源码视图可用 `move(range, destination)`，位置按移动前的正文计算。界面要求目标文字唯一，移动到它前面。`replace('document', text)` 明确授权处理本文件全文。返回的 Promise 完成表示请求已受理，仍可能等待核对。

### 保存与恢复

| 文件 | 阅读和映射 | 正文写入 | 批注文件 |
| --- | --- | --- | --- |
| `brief.md`、`memo.txt` | 可见文字标记，源码可精确选取 | 原文件 | `brief.md.weiw.json`、`memo.txt.weiw.json` |
| `report.html` | 受限预览。标签、属性等在源码中定位 | 预览局部插入及替换转义为文本。源码与全文按原始 HTML 写入 | `report.html.weiw.json` |
| `paper.pdf` | PDF.js 绘制页面，PyMuPDF 提供字符坐标。选区修订要求文字层与正文的字符顺序可核对 | 另存重排 PDF，原件不变。继续从原件打开 | `paper.pdf.weiw.json` |
| `talk.mp4`、`talk.wav` | 浏览器原生播放器，按毫秒选取和定位 | 媒体只读 | `talk.mp4.weiw.json`、`talk.wav.weiw.json` |

**长批注阅读**　[浮窗](frontend/canvas_marks.js)置于画布滚动区之外，限制高度并允许内部滚动、选字和复制。鼠标移入标记或从批注簿点「阅读」打开，Esc 或 × 关闭。

**时间批注**　[MediaNotes](media_canvas.py) 与文字批注共用保存前冲突检查和临时文件替换。格式为 `weiw-reader.media-annotations`，第 1 版，每项含 `id, kind, color, note, startMs, endMs, fingerprint`。媒体指纹按大小和抽样内容生成，检测到不匹配时保留笔记并标为失去定位。抽样可能遗漏未采样区域的修改。

**PDF 批注定位**　两端对齐的英文行里，浏览器可能把整行排得一样宽，却把行中的单词画偏。工作台按需读取 PDF 的字符边界，按行合并选中字符的矩形，再根据页面旋转和显示尺寸绘制。缩放时复用相对坐标，已有批注无需迁移。整页文字顺序不同的情况下，只有在两份文字中都能唯一定位、且不与其他匹配重叠的完整行才能提供额外的绘制坐标。这样的定位只供显示，不授予修订权限。详见[坐标回归测试](tests/pdf_browser.py)。

标记在阅读视图绘制。源码里选中标签或 Markdown 分隔符仍可加批注，无法画出时请从批注簿定位到源码。纯图像 PDF 和重排后的“原件对照”只读。重排暂不保留原版式、图表或扫描图像。

**正文**使用 [SQLite 版本和恢复副本](docs/canvas.md#文件保存和恢复副本)。[本机编辑器](canvas_edits.py)把局部编辑编译成一次受检查的替换。前插、后插在审批时保护整个选区，历史只记实际插入点，原来的批注和回答仍能指回原文。**全部替换是字面替换**，也会命中 HTML 标签、属性、Markdown 链接和长词中的子串。例如 `ABC` 也会命中 `ABCD`，不会跨文件或修改图片中的字。

**文字批注**在第一次保存时创建同目录 [JSON 文件](annotations.py)。其顶层字段为 `format = weiw-reader.annotations`、`version = 1`、`items`。每条包含 `id, kind, color, note, start, end, quote, textHash`。摘要针对规范化正文。每份最多 2,000 条、8 MiB，每条笔记最多 8,000 个字符，选区最多 100,000 个字符。明文中包含引文和笔记。备份或移动文档时一起复制，改名时保留完整文件名加 `.weiw.json`。分享前检查是否包含私人内容。

- 精确修改会平移未受影响的范围。移动整段会带走段内批注，跨越切口的标记失去定位。全部替换按每个命中计算偏移。手动保存时，仅在引文前后版本都唯一且一侧完整不变时才重新定位。
- 原文被改、定位冲突或缺少可验证历史时，保留原引文并标记“失去定位”。精确恢复原文版本可以让旧锚点重新有效。恢复正文不会撤销笔记内容的改动，也不会找回已删除的批注。
- 保存前核对源文件、批注版本和磁盘副本，临时文件写完才替换。外部修改、无效格式或只读目录会阻止覆盖。正文、批注与对话分开保存，无法组成一次跨文件事务。正文已保存而批注迁移失败时会显示警告，请保留两份文件再重开。

## 待实现与探索

| 阶段 | 方向 | 需要解决的问题 |
| --- | --- | --- |
| 近期 | [能力发现与动作模块](docs/capabilities.md) | 把播放器、算法演示和文档目前分开的动作定义抽成统一注册表，复用状态与权限测试 |
| 探索 | 可选字幕轨与文字检索 | 先确定可读取哪些字幕及时间范围，保留无字幕播放路径 |
| 近期 | 手动重新挂接失去定位的批注，批注独立撤销与导出 | 保留原引文，避免重名段落误配，明确删除后如何恢复 |
| 近期 | 逐条勾选全文命中，支持限定可见文字、整词、排除代码及链接 | 明确用户给的是一个选区、一个样例，还是全文修改授权 |
| 近期 | 正文、批注和建议采用状态的崩溃恢复 | 程序在两次写入之间退出，重开后如何避免重复执行 |
| 探索 | 可保存的演示步骤、分组显示、后退、聚焦、滚动、淡入淡出与时间轴 | 演示步骤跨版本如何重新定位，如何提供减少动画选项 |
| 探索 | 图表、区域批注、原生 PDF 注释、OCR 和讲稿适配器 | 各格式应声明支持的范围与导出能力，不能错误承诺无损写回 |
| 探索 | 跨设备合并、可选的 Agent 批注上下文和多步动作预览 | 决定哪些私人笔记可发送，如何处理冲突、授权和整组撤销 |
| 探索 | 加入其他排序和图算法，推广演示进度导出 | 将事件词汇、局部变量和可视化组件交给各算法定义，明确导入文件和保存实验的权限 |

## 验证入口

[独立程序协议](tests/test_program_canvas.py) · [计数器与隔离](tests/program_browser.py) · [离线导出再打开](tests/portable_algorithm_browser.py)

[快速排序轨迹与表达式](tests/quicksort.test.cjs) · [算法动作授权](tests/test_algorithm_canvas.py) · [算法回放和对话](tests/algorithm_browser.py)

[Ask / Act 权限](tests/test_ask_act.py) · [会话与写回](tests/test_agent_runtime.py) · [隔离工具](tests/test_sandbox_runner.py) · [日志窗口](tests/agent_panel_browser.py) · [日志文件](tests/test_agent_log_file.py) · [批注存储](tests/test_annotations.py) · [正文操作](tests/test_canvas_edits.py) · [异步建议与审批](tests/test_actions.py) · [浏览器交互与 PDF 缩放](tests/actions_browser.py)。[媒体读取](tests/test_media_source.py) · [时间与授权](tests/test_media_canvas.py) · [播放器交互](tests/media_browser.py)。浏览器使用临时文件和模拟 Codex 回复，运行方式见[适配器文档](docs/canvas.md)。
