# Canvas 与 Agent 的接口 · v1

[返回首页](../README.md) · [动作设计与路线图](../DESIGN.md) · [各类型动作速查](canvas-api.md) · [类型定义](../frontend/canvas.d.ts) · [文本视图](../frontend/text_canvas.js) · [PDF 视图](../frontend/pdf_canvas.js) · [播放器](../frontend/media_canvas.js) · [讲稿视图](../frontend/slide_canvas.js) · [共享对话](../workspace.py) · [保存与恢复](../file_store.py)

设想你在 Markdown 预览里选中链接文字 **ABC**，提问后切到另一个文件。回答里有一句 **DEF GHI**，你想用其中的 **GHI** 修改初始选区。正确结果是第一个文件里的 `[ABC](report.pdf)` 变成 `[GHI](report.pdf)`。链接地址、其他同名文字和第二个文件都应保持原样。

这件事需要分别记住三样东西。**引用**是给模型看的文字，**位置**是点一下可以回去的地方，**范围**是本次获准修改的源内容。即使三者看上去都对应 ABC，也不能互相代替。

## 快速试用

在仓库目录启动文件工作台。可省略路径，再点「打开文件」多选。Markdown、HTML、TXT、PDF 和[本地音视频](#播放器与时间范围)可以共用工作台。下面用两份练习文件演示，**接受修订会改动练习文件**。希望保留仓库原样时，请先复制[示例目录](../examples/workspace/)再打开副本。

```sh
# macOS
python3 reader.py --workspace examples/workspace/brief.md examples/workspace/evidence.html
```

```powershell
# Windows
.\open-workspace.cmd "examples\workspace\brief.md" "examples\workspace\evidence.html"
```

### 启动和重连

文件模式默认监听 `127.0.0.1:45687`。也可双击 [Mac 启动器](../open-workspace.command) 或 [Windows 启动器](../open-workspace.cmd)。额外文件由系统选择器授予，网页请求和模型均不能指定本机路径。系统选择器不可用时，可用上面的命令直接传入路径。

- **第一次启动**　保留终端窗口，使用自动打开的浏览器页面。启动器的一次性链接在 3 分钟内有效，使用后立即失效。新浏览器直接打开根地址会收到 HTTP 403，运行同一启动命令即可获得新入口。
- **浏览器没有自动打开**　在仓库根目录运行 `python3 reader.py --workspace --no-open`，Windows 使用 `py -3 reader.py --workspace --no-open`。打开终端显示的完整一次性链接，勿转发。
- **更新后重启**　程序启动时固定工作台页面模板和脚本。重复启动会核对本机程序和前端文件的版本。若提示旧版本仍在运行，先保存草稿、处理未完成的任务，在原终端按 `Ctrl+C`，再重新启动。重新选取文件可继续查看已保存的版本、聊天和批注。

### 已确定的六项行为

| 场景 | 工作台如何处理 |
| --- | --- |
| 同时打开 A 和 B | 共用右侧对话。标签、输入草稿、视图和版本各自独立。A 的任务在切到 B 后仍归 A。其他文件只能显式引用，只读 |
| 预览和源码 | 两边都能选取、提问。只有能准确映射到源码的选区才能修订。源码支持手动修改 |
| 默认上下文 | 选区及附近内容。没有选区时读取可见区域。选择「全文」才请求整篇 |
| 改动超过选区 | 默认先预览并确认。可改为每次都确认或无需确认。无法把局部修订自动升级为整篇修订 |
| 接受修改 | 立即创建恢复副本并写回，版本历史可随时恢复。手动输入先留在草稿，按保存键才写入 |
| PDF 写回 | 提取文字层，重新排版成独立 PDF。原件保留，版面可以改变 |

## 关闭与重新打开

单击标签上的 **×**，工作台会释放文件锁，移除这个标签、对该文件的待发送引用，以及它在共享对话栏里的消息。磁盘上的文件、历史和聊天记录保留。关闭最后一个标签后，仍可点「选择文件」继续工作。

- 关闭前会提示是否放弃未保存的编辑或输入框草稿。任务正在执行或等待确认时不能关闭，先完成、确认或放弃该任务。
- 文件列表由同一服务的浏览器窗口共享。其他窗口关闭了你在编辑的文件时，当前页面会在内存中暂存你的草稿。在这个页面重开文件可以找回，刷新或关闭页面会丢失未保存的草稿。
- `close` 请求同时校验稳定的 `documentId`、本次打开编号 `opened` 和版本 `base`，防止延迟到达的请求关闭刚重开的同名文档。

## 一个文件可以有多个视图

[工作台界面](../frontend/workspace.js)按文档 ID 保存当前视图、滚动位置、引用和草稿。切换标签或视图时先记录位置，解除旧订阅，再创建新视图并尝试定位。后台任务由 [Python 工作台](../workspace.py)持有，界面切换不会重新分派任务。

[类型文件](../frontend/canvas.d.ts)中，`Canvas` 是可直接调用、经 TypeScript 检查的浏览器接口。`Workspace`、`DocumentSession` 和 `FormatAdapter` 描述职责和数据约束。当前宿主用 Python 类与 HTTP 操作实现这些职责。添加新格式需要同时实现视图、源范围校验和保存逻辑。

| 责任 | 代码入口 |
| --- | --- |
| 呈现内容、读取文字、选区与导航 | [createTextCanvas](../frontend/text_canvas.js)、[createPdfCanvas](../frontend/pdf_canvas.js) 和 [讲稿 Canvas](../frontend/slide_canvas.js) |
| 媒体流、播放器、时间范围与批注 | [MediaFile](../media_source.py)、[createMediaPlayerCanvas](../frontend/media_canvas.js)、[MediaGrant 和 MediaNotes](../media_canvas.py) |
| 冻结请求、按文件分配任务、接收和确认结果 | [Workspace.submit / worker / propose / write](../workspace.py) |
| 验证引用、组装上下文、校验提案、重定位范围 | [capture / prepare / plan / current_span](../workspace_model.py) |
| 解码、备份、写回、恢复 | [StoredFile](../file_store.py) 和 [PDF 适配器](../pdf_reflow.py) |

## 批注、演示和正文操作

多文件工作台通过 [CanvasActions](../frontend/canvas_actions.js) 接入本地工具栏和右侧 Act 建议。阅读视图用 [Canvas 标记层](../frontend/canvas_marks.js) 绘制批注、遮盖和定位提示。源码可添加批注，预览中只画出能精确映射的标记。文件旁的 `原文件名.weiw.json` 在首次保存批注时创建，打开原文件时自动读取。遮盖是临时演示状态，可见区域投影略过遮盖文字，明确选择的原文、附近文字、全文和源码仍可包含它。

要让助手标记所有表示质数的 prime，可在 **设置** 开启 Python，勾选「全文」，选「可批注」，点 **Act 执行**。程序读取当前保存的源码，结合上下文判断，再循环提交单处标记。展开 **核对批注位置** 检查选词、颜色和页码，点 **采用动作**。自动采用批注可独立开启。离线的 **查找 → 全部高亮** 沿用查找栏精确匹配，无需模型。

[DESIGN.md](../DESIGN.md) 包含可运行示例、批注格式、重新定位规则、写入边界和后续设想。

## 可运行的 Canvas 接口

用讲稿启动器打开[五页示例](../examples/README.md)。下面的代码可在页面开发者工具里运行。打开控制台时浏览器可能收起选区，因此先订阅，再在正文中选文字。

```js
const canvas = window.workshop.canvas
const stop = canvas.onSelectionChange(() => console.log(canvas.getSelection()))
const here = canvas.getLocation()
const visible = await canvas.read('visible', 'markdown')
const full = await canvas.read('document', 'text')
// 手动滚动到另一处后再执行
if (here) await canvas.reveal(here, { flash: true })
stop()
```

| 接口 | 约定 |
| --- | --- |
| `ref` | 包含 `documentId`、适配器及其协议版本 `adapter`、正文版本 `version`。轮询序号 `serial` 只表示界面需要刷新 |
| `capabilities` | 声明能读取的格式、可修改的目标和可保存的方式。仍须按本次选区检查权限 |
| `getSelection()` | 同步捕获此刻的文字、格式、位置和可选的源范围。没有选区返回 `null`。有文字但无法准确回写时返回 `range: null`，仍可提问 |
| `onSelectionChange(listener)` | 视图产生选区时通知右栏，返回解除订阅的函数。右栏立即保存引用，用户转去输入时不丢失 |
| `read(scope, format, signal?)` | 异步读取 `visible` 或 `document`，格式选 `text` 或 `markdown`。结果注明版本及边界粒度。可取消。未知范围应报错，不能默认为全文 |
| `getLocation()` / `reveal(location)` | 得到可序列化的定位信息，或让同一文档显示该处。无法解析或属于其他文档时返回 `false`，不猜测位置 |

讲稿取与窗口相交的完整段落，粒度为 `block`。文件视图按显示行裁剪，包括自动折行的长段，预览不包含对话栏。源码视图返回源文本。Markdown 预览能按 Markdown 读取原文，其他预览的 Markdown 投影会尽可能标记标题和列表。预览投影适合阅读，不能作为保留格式的保存副本。

### 范围跟着源内容走

以讲稿里第 2 页的段落 `🧪 ABC 与 ABC` 为例。选中第二个 ABC，简化后的返回结果如下。

```js
const ref = { documentId: 'A', adapter: 'slides/v1', version: 4 }
const selection = {
  ref, format: 'text', text: 'ABC',
  location: { ref, anchor: 'b', label: '第 2 页 · 讲稿' },
  range: { kind: 'range', ref, anchor: [{ id: 'b', start: 8, end: 11 }] }
}
```

`anchor` 的含义由适配器定义。右侧只存储和传递，不能自行解释成页码或字符偏移。讲稿按 Unicode 码点计数，左闭右开，允许一个选区跨多段。浏览器 DOM 按 UTF-16 计数，例中实际偏移是 `[9, 12)`。转换在讲稿适配器中完成。

| 文件类型 | 定位提示 | 可写范围与限制 |
| --- | --- | --- |
| 现有讲稿 | 段落 ID 和页码标签 | 有序段落区间，提交时由 Python 从相应版本重读原文。保留既有同页相邻段落衔接规则 |
| Markdown | 源码位置和行号 | 预览的单个文本片段可改，链接标签与链接地址独立。跨格式或多段修订可切到源码视图 |
| HTML | 源码位置和行号 | 预览仅构建有限的结构标签，不加载原页资源或执行脚本。可改的文本按字面转义。跨标签、解码后的实体等选区只可提问 |
| PDF | 页码、页内滚动位置与可验证的正文偏移 | PDF.js 显示原件或重排稿，文字层支持引用。可精确映射到当前正文时开放修订 |
| TXT | 文字偏移和行号 | 直接替换 UTF-8 文字 |

文件视图使用同一套 Unicode 码点偏移，范围 `[start, end)`，换行在内存中统一为 LF。浏览器把选区转成 `{start, end, text}`，服务端校验基础版本和原文是否完全相同。原文仅可引用时只有 `text`，可另附只读的上下文。定位标签或文字相同不代表指向同一份文件。

## 播放器与时间范围

把录音或视频作为独立标签打开。播放器支持的音频扩展名有 `mp3 wav m4a ogg oga opus weba flac aac`，视频有 `mp4 m4v webm mov ogv mkv`。实际解码取决于浏览器和系统。浏览器用 `<audio>` 或 `<video>` 读取本机服务的媒体流，支持 HTTP Range 跳转。服务只接受该工作台和本次打开实例对应的媒体地址，原文件保持只读。

**用户操作**　在原生播放条下方的时间轴上点击跳转、拖动选段。也可以填写起止秒数，点「选取时间段」。写好批注后点「保存批注」，与媒体同目录的 `*.weiw.json` 会保存时间、颜色和文字。点击笔记的时间标签即可定位。打开一段至少 3 秒的录音，等待时长出现，在浏览器控制台逐行试用以下接口。最后一行会保存一条真实批注。

```js
const player = window.canvasActions
player.discover()
player.seek(1.25)
const here = player.getLocation()
const clip = player.selectTime(1, 3)
await player.playSelection()
player.pause()
player.makeVisible(here)
await player.annotate(clip, "复听并核对单位", "green")
```

- `play()`、`pause()` 控制正常播放。跳转和选段接口接收秒数。位置用 `anchor.timeMs` 表示，选段用 `startMs`、`endMs` 表示。播放位置改变不会移动选段。切换文件后重新获取 `window.canvasActions`。
- `read()` 导出文件名和时间信息。Ask 和 Act 可看到文件名、当前位置、时长、暂停状态、选段时间和本轮提供的文字。没有自动转录或画面识别，音视频不能作为全文引用。可另选一份文字稿作为参考。
- Act 的「播放控制」可以建议 `play`、`pause` 或 `seek`。选段且允许批注时增加 `note`。服务校验跳转秒数、颜色和原选段，拒绝正文写入。用户可在「提示词」中调整[音视频模板](../prompts/workspace_media.md)。
- 例子中，用户把 1–3 秒交给助手后，再选 4–6 秒。旧建议的批注仍保存到 1–3 秒。原媒体指纹不符时，旧批注会标为「失去定位」。

## PDF 原件、阅读视图和编辑正文

打开[两页示例](../examples/workspace/predictions.pdf)。第一页的图在阅读视图里保持原样。第二页表格的数字来自文字层，可选取并提问。

- **阅读**　[PDF.js](https://mozilla.github.io/pdf.js/examples/) 在浏览器的 `<canvas>` 上绘制可见页和附近的页面。透明的 HTML 文字层贴在图像上，处理鼠标选区。页码框、上下翻页、缩放和适合宽度由工作台提供。页面不会转换成可任意编辑的 HTML。
- **定位**　[PyMuPDF](../pdf_reflow.py) 在本机提取文字并计算每页对应的正文区间。[PDF 视图](../frontend/pdf_canvas.js) 逐页核对字符和顺序，忽略排版空白与换行。比如两页都出现 ABC，只能在选中的那一页换算偏移。不能逐字核对或跨页时仅保留引用。可切到「编辑正文」重新选取。纯图像 PDF 仅供浏览。
- **批注坐标**　工作台按需从本机 `/pdf/{documentId}/{opened}/{version}/geometry/{page}` 读取当前页的字符边界。页码从 1 开始，返回的 `lines` 按行分组，每个字符用 `[正文偏移, 左, 上, 右, 下]` 表示。坐标已经过页面旋转，按页宽、页高归一化。批注、定位和等待修订的标记共用这些坐标。整页文字顺序有差异时，可以在本页两种文本中核对唯一且不重叠的完整行。没有对应坐标时，工作台只在文字层与正文逐字对应的页面上回退到浏览器测量，否则保留批注并允许在正文中定位。批注文件只保存文字范围，重新打开文件即可更新显示。
- **修订**　「编辑正文」里的文字与版本历史相对应。PDF 原始字节始终保留。接受修订后用正文重新排版，主视图显示「重排稿」。「原件对照」展示未改动的页面，选区和可见内容可供提问，不能当作新稿的写入目标。
- **传输**　本机读取 PDF 时，服务核对登录 Cookie、页面令牌、文档 ID、本次打开编号、版本和磁盘摘要。Agent 接收文字，不接收 PDF 二进制文件或图表像素。可见范围以和视口相交的 PDF 文字片段为单位。
- **离线资源**　仓库内的 [pdfjs.zip](../frontend/pdfjs.zip) 打包了 Mozilla `pdfjs-dist` 6.5.438 的阅读模块、Worker、字体、CMap 与图像解码资源。保留 Apache 2.0 及各资源的许可文件。无需 npm、外部 CDN 或在线转换服务。维护者可用 [vendor_pdfjs.py](../scripts/vendor_pdfjs.py) 从校验过的 npm 源包重建。渲染原页不调用模型。

## 模型能读到什么

在 `brief.md` 里选中建议，勾选 `evidence.html`，再问「这句有依据吗？」。浏览器用 `POST /action` 发送本次指令、任务 ID、文档 ID 和版本、视图、选区以及只读参考文件的 ID 和版本。服务端核对后才把参考内容加入提示词。

- **当前选区**前后各取至多 420 个字符。短文或整屏刚好可见时，实际内容可能覆盖全篇。Markdown 附近内容可以包含链接目标等源标记。HTML 预览选区的相邻内容取自可读文字。
- **无选区**时只发当前可见内容，可提问。需要修订时请明确选取文字或勾选全文。
- **全文与引用文件**按提交时的完整源文本发送，PDF 发送提取后的正文。HTML 源码可能包含注释、脚本、链接和隐藏数据。持续会话中，已发送的引用可能保留在后续上下文中。发送前请确认内容适合交给模型。上下文 JSON 上限为 10 万字符，超出会提示缩小范围。
- **追问**显式携带引用摘录、上一问、上一条回答的前 4,500 个字符和原始引文。若原始选区依然有效，服务端会重新定位。上次选了全文或引用其他文件，不会自动再次发送整份文件。共享栏的其余聊天记录不自动附带。开启持续会话后，Codex 可接续本文件过去的对话。
- **编程工具**默认只获得本轮选区或可见文字的副本。只有明确勾选「全文」时，`source.txt` 才使用完整正文。若全文令上下文过长，启用 Python 或 Bash 时可以只传文件长度和版本，由程序分段读取。工具输出可能进入提示词。其他引用文件不会挂载到沙箱。
- **[共享目录和联网](../DESIGN.md#共享文件夹与联网)** 按文档分别授权。共享文件可读入本轮上下文或单独导入沙箱，明确的 Act 还能直接保存共享文件。写入后可以点击完整路径打开文件，右键可定位文件或复制终端命令。Codex 网页搜索、Python requests 和 Bash curl 分别授权。黄色提示表示使用过网页搜索，红色提示表示程序已发起联网请求。点击提示可查看日志。
- **偏好和模板**使用相同数据目录中的全局偏好与当前文件偏好。提交时固定有效规则、[通用模板](../prompts/workspace_common.md)、问答模板或 Act 的[动作](../prompts/workspace_action.md)与[正文补充](../prompts/workspace_revision.md)模板及适用的追问、偏好模板。可点「提示词」调整。偏好学习从用户指令提取信号，放弃修订不会撤回已学到的偏好。

问题和修订交给最多四个后台线程，通过[本机 Codex CLI](../codex_client.py)调用模型。持续会话按文件排队，工具和持续会话均可单独关闭。浏览器通过 `GET /updates?since=…` 接收状态。模型可以远程推理。工作台的确认菜单只控制文档写入，不授予 Codex 执行命令或访问其他路径的权限。

## 谁能决定写入范围

**Ask 只回答。Act 让模型在本轮允许清单中选择动作。** 服务端依据有效选区、视图和 `writeAccess` 生成 `canvasActions`。没有明确选区或全文授权时画布只开放显示操作。共享文件写入由独立开关控制。勾选全文可以只做批注，改写还需「可改正文」。[参见完整权限表](../DESIGN.md#ask-与-act-如何分流)。

- 改写 ABC 为 DEF，用 `replace` 返回 `DEF`。删除选区用 `delete`，在 ABC 后补一句用 `insertAfter`，只返回新增文字。跨文件移动和直接指定任意坐标写入不对模型开放。
- `send` 发起Ask 或 Act。Act 允许一次直接建议或一组经校验的程序操作。程序修改正文时始终要求预览确认。用户采用时，视图操作在本页执行，`adopt` 从服务端原始记录取出写入参数。工具栏的 `annotate` 管理批注，`canvasEdit` 提交正文编辑。
- `replace` 用用户选定或编辑过的回答直接替换初始选区。`edit` 保存手动编辑。`restore` 恢复历史版本。后三种都无需再次调用模型。
- `confirm` 和 `discard` 处理待确认提案。打开、关闭、改确认设置、选择版本和写磁盘都由用户及本机工作台控制。模型没有这些操作的调用权限。

选中 Markdown 链接里的 ABC，允许 Act 改正文。下面的建议只会替换三个字符。

```json
{"answer":"建议把缩写改为 GHI。","canvasAction":{"op":"replace","text":"GHI","query":"","color":""}}
```

| 操作 | 实际范围 | 默认确认 |
| --- | --- | --- |
| `replace`、`insertBefore`、`insertAfter`、`delete` | 精确选区或其边界 | 自动写入 |
| `rewriteNearby` | 为局部衔接替换含选区的上下文窗口。需改到选区，前后没变时按选区处理。HTML 预览不提供此权限 | 超出选区后先预览 |
| `rewriteDocument` | 勾选「全文」并允许改正文，返回完整新正文 | 先预览 |

「每次修订确认」会让正文替换和工具编辑进入预览。「无需确认」自动写入可接受的直接提案。编程工具改正文仍需确认。请求途中更改策略时采用提交时与处理时较严格的一项。已经进入预览的提案仍需处理。手动保存源码及版本恢复由用户直接发起。

**例如选中一处 ABC，要求把整篇所有 ABC 改成 DEF**。局部模式没有 `rewriteDocument` 权限。模型应说明范围不足，越权目标会被拒绝。若要精确替换，可在「查找」中检查命中数量，点「全部替换」。这一操作按原始全文做字面替换，包含链接、属性和长词中的子串。也可开启 Python，勾选「全文」，选择「可改正文」，点 Act 请求程序逐处调用 `replace`，再核对正文差异。模型也可选择 `rewriteDocument` 整篇重写，无法保证找齐所有匹配项或只改变目标词。建议保留确认并核对差异。逐项审核与跨文件批量替换列于 [TODO](../TODO.md)。

Markdown 写回 Markdown，TXT 和 PDF 写回文字。HTML 预览内局部替换按纯文本转义，源码视图和全文改写会将模型给出的 HTML 写入磁盘。工作台的受限预览不能保证写回的源文件安全。把 HTML 当网页运行前，请检查脚本、事件属性和资源链接。

### 并发、回答和恢复

1. 执行中和待确认的修订占用目标范围。重叠时仍可提问，不能再提交重叠的修订。未提交的选区在文件换版后清除，输入框内容保留。
2. 已提交的独立选区可以并行完成。服务端通过已接受修改的起止位置和新长度换算偏移，确认时再逐字核对预览原文。遇到重叠、手动整篇编辑或无法验证的版本就停止。切换标签后，点击消息上的文件名可以回到对应文档。
3. 回答中的「采用选段」和「用完整回答替换原文」始终追溯最初的精确选区。窗口里可先改文字。未选区、全文问答或原文已经改变时，无法直接采用。
4. 手动修改源码后用 `Ctrl+S` 或 `⌘S` 保存。有草稿时必须先保存或放弃，才能以该文档发起请求。草稿只保留在本网页中。重启服务后会恢复已打开文件各自的历史对话，未完成任务和待确认提案不会恢复。

## 文件保存和恢复副本

- 使用[默认数据目录](../README.md#数据与备份)或启动时指定的 `--data-dir`。`workspace.sqlite3` 保存对话、确认策略、文件助手设置、持续会话 ID、动作建议及交互日志。每份文件还会生成可直接查阅的 [files/\<ID\>/agent.log](../README.md#助手设置与日志)。详见[会话与沙箱](../DESIGN.md#会话与沙箱)。每份文件使用规范路径生成稳定 ID，单独在 `files/<ID>/history.sqlite3` 记录各版本正文、改动范围和磁盘摘要。移动或重命名会建立新身份。
- 保存前核对磁盘内容，将上个版本的原始字节存到 `files/<ID>/backups/`，再登记待写版本、用同目录临时文件替换目标、确认 SQLite 保存点。发现外部变化时停止覆盖。请先复制草稿，重启服务后再开文件。若写入时进程中断，重开会核对摘要，无法确认的待写正文会留在 `unsaved-*.txt`。
- 可从「版本历史」选择旧版，恢复会创建新版本并自动保存。只支持普通文件，文本要求 UTF-8，保留原有 BOM 和换行习惯。手动源码保存上限为 200 万字符。符号链接、硬链接和只读目标不支持写入。
- PDF 需安装[可选依赖](../requirements-pdf.txt)。首次写入生成同目录的 `名称.revised.pdf`，遇到同名文件自动换用 `名称.revised-2.pdf` 等。后续接受修订时更新这份副本。请从原始 PDF 重开以延续历史。仅处理文字层，抽取顺序可能受多栏布局影响。原件的图表和原版式仍可查看，重排稿不保留它们。暂不支持 OCR。
- 原讲稿 JSON 和带 `readerBlocks` 的旧版 HTML 单独启动时沿用[讲稿模式](architecture.md)，使用原有历史库和 HTML 快照。用 `--workspace` 打开 HTML 会把它当普通源文件直接写回，请留意区别。

## 验证

```sh
python3 -m pip install -r requirements-pdf.txt playwright==1.58.0
python3 -m playwright install chromium
python3 -m unittest discover -v
python3 -m unittest tests.canvas_browser tests.text_canvas_browser tests.workspace_browser tests.pdf_browser tests.actions_browser tests.agent_panel_browser tests.media_browser tests.sharing_browser tests.network_browser tests.branding_browser -v
```

[后台测试](../tests/test_workspace.py)、[文件保存测试](../tests/test_file_store.py)、[文本视图测试](../tests/text_canvas_browser.py)、[PDF 视图测试](../tests/pdf_browser.py)和[浏览器联调](../tests/workspace_browser.py)使用临时文件与模拟回答。Windows 可将 `python3` 换成 `py -3`。[播放器测试](../tests/media_browser.py)使用静音 WAV，本机有 FFmpeg 时也会生成无声 WebM 测试播放和跳转。日常运行工作台无需安装 Playwright、FFmpeg 或 TypeScript。
