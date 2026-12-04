# AGENTS.md

Probatrix——结构构件批量计算书工具。FastAPI 后端 + Vue3 前端，pip 分发，`probatrix serve` 一条命令起本地服务。

## 常用命令

```bash
pip install -e .                      # 可编辑安装（改后端代码即时生效）
python -m pytest tests -q             # Python 契约、API、桌面后台、工程文件与模板回归
python -m pytest tests/test_server.py::test_run_batch -q   # 单个测试

probatrix serve --templates examples --port 8317 --no-browser   # 起本地服务
probatrix serve --templates <目录>      # 生产形态：自动开浏览器，默认端口 8317

cd web
npm install                           # 仅前端开发需要 Node
npm run dev                           # vite:5173，/api 代理到 127.0.0.1:8317
npm run build                         # 构建到 src/probatrix/web/ 并拷贝 vendor-katex
```

- **打包验证**：`pip wheel --no-deps -w _wheelcheck .`（wheel 应 ~2.4 MB，含 `src/probatrix/web` 与 `src/probatrix/vendor`，用完删 `_wheelcheck/`）。
- **Windows x64 便携包**：安装 Rust MSVC 工具链与 `pip install build`，运行 `python tools/build_release.py`，产出 `release/probatrix-<版本>-windows-x64-portable.zip`。 [构建说明](README.md#构建-windows-便携包)
- **Tauri 宿主测试**：`cargo test --locked --manifest-path src-tauri/Cargo.toml`。Windows 上可用 `PROBATRIX_TEST_PYTHON` 指向实际 Python 解释器。
- 服务端 Python 代码改动需重启服务；`src/probatrix/web`、`src/probatrix/vendor` 由构建产出，**不要手改**。
- 打包配置在 `pyproject.toml`（package-data 含 web/vendor）+ `MANIFEST.in`，两者要同步维护。

## 架构（数据流）

> 这里是速查图。入口形态、跨子系统约定与刻意不做的边界见 `docs/架构全景.md`；文档怎么分层见 `docs/README.md`。

```
Windows 桌面入口（src-tauri/）
  → 无控制台启动 probatrix.desktop，监听就绪后回报本机端口给 Tauri
  → WebView2 从该端口打开 server.py 托管的 Vue 界面，走现有 /api
  → 主界面挂载自绘顶栏后隐藏系统标题栏，仅当前主 WebView 与本次回环地址可调用窗口操作
  → 关窗关闭 stdin 管道，通知 Python 正常停机

桌面 Agent 协作（agent.py + server.py 的 /api/agent）
  → desktop.py 起手建 AgentSession（instance_id / controller_token / project_id / revision）：
     controller_token 只经就绪行 stdout 给宿主、再经主 WebView 地址 fragment 进页面；
     公开登记 %LOCALAPPDATA%/Probatrix/instances/<instance_id>.json 只有 url/instance_id/pid（无凭据，退出即删）
  → Agent：GET /api/agent 读 project_id → POST /api/agent/requests 得 request_id+token →
     轮询 GET 等 active.id → 写操作带 Authorization: Bearer <token>（不带 revision，提交时复核会话 token）
     POST /api/agent/items 整批加项（shared+各项 params 合成完整参数，锁内复核 id 未被占用；
     任一项失败整批不入库）、PATCH /api/agent/items/{id} 改参重算（锁内复核被改项未被替换）、
     DELETE /api/agent/items/{id} 按唯一 ID 删除单项与对应缓存结果（锁内完成，revision 加一）、
     POST /api/agent/finish 只标记完成（工程仍只读，等人工收回）
  → 人：申请（POST /api/agent/requests）本身不需要凭据，只是排队等人点头；放行/拒绝与
     工程写操作要控制器凭据，其中人写工程、审批另带当前 revision（不符 409）；
     「允许编辑」= 草稿与授权同一把锁里原子提交（不动 .pbproj），持权期间界面只读
     （参数可复制、预览与导出可用、写操作置灰），「收回编辑权」才拿回最新工程，人再自己保存
  → 诊断只给人：/api/templates、/api/run(-batch)、GET /api/project 无控制器凭据时把模板 traceback、
     加载报错路径换成摘要；窗口/日志留全文

模板入口（examples/gl.py 或 examples/steel_report/template.py）
  → loader.py    目录扫描，importlib 导入（报错隔离到 errors，不打断其他文件），
                 收集 __probatrix_template__ 标记，填 template_id = "文件名或子目录名.函数名"，算入口的 sha256；
                 入口源码读入即 compile+exec（不吃 .pyc 缓存，同秒等长修改刷新即生效）；
                 读模块级 __probatrix_requires__ 声明并查环境（find_spec），缺的记入 meta.missing_deps
  → engine.py    run_template(meta, params_dict, name="")：校验（含自定义校验器抛的
                 任意异常，一并归「参数校验失败」）→ 执行 → 永不抛异常，
                 失败时 traceback 原样进 RunResult.error（这是模板作者的调试界面）；
                 模板函数声明可选 name 形参时，计算项「名称」作项目编号传入
  → probatrix.py Probatrix Builder：formula/subs/check/cite/image/table/markdown → items；
                 to_html() 直出 HTML（预览/导出用）、to_markdown() 惰性生成、
                 仅供 /api/export/md（预览响应不携带，避免双份图文导出物）；
                 check() 一等公民：正文判定行 + 末尾自动「验算结论汇总」表 + max_ratio；
                 all_ok 三态：无验算项 None（不适用）/ 全满足 True / 否则 False；
                 metric(name, 值)：批量表格附加指标列（不进正文，随 RunResult.metrics 到前端动态成列）
  → server.py    FastAPI：/api/templates、/api/run(-batch)（默认附 html；批量试算可设
                 include_html=false 省去响应里的正文）、/api/export/md 按需重算并导出 Markdown、
                 表格 schema 与单表校验、/api/project（顶层带 server_id，前端把
                 保存句柄绑定到它，服务重启即失效）、/api/hash-check（单请求内按文件
                 去重）、/api/export/html、/api/doc.css；
                 桌面形态另有 /api/agent（见上方「桌面 Agent 协作」）；
                 静态托管 src/probatrix/web
  → web/ (Vue3)  store.js 单一状态源；参数变更防抖 300ms 自动重算（改动即标脏，
                 导出前按脏标记补算，防「改参后立即导出拿到旧结果」）；工程 800ms 防抖
                 回写服务端（刷新页面不丢）；保存句柄绑定 server_id（服务重启后重选文件）；
                 预览直接用 run 返回的 html（KaTeX 扫描）；导出：HTML 走
                 api.exportHtml（多项合并时前端拼 page-break div；勾选离线版则 inline_assets=true，
                 未包含项点名提示），Markdown 走 api.exportMd 服务端现算；
                 界面主题/离线偏好存 localStorage
  → project.py   .pbproj 纯 JSON：items[{id,name,template_id,template_hash,params,deps}] + views；
                 表格是 params 内的有序行对象数组；表格待复核时保留原值，确认后更新模板 hash；
                 其余写入口按模板 schema 规范化参数（类型统一、剔派生与死键；校验失败保留原样）
  → docstyle.py  计算书文档排版 CSS（.cb-doc）唯一定义处：预览经 /api/doc.css 加载，
                 导出模板注入 @@DOCSTYLE@@——保证所见即所得，不要在别处复制这份样式
```

## 关键设计决定（改代码前先读 `docs/架构全景.md`）

- **改了机制/约定必须同步文档**：凡涉及契约、API、数据流、行为约定的变更，
  同轮同步相关 md（`AGENTS.md` 架构图、`docs/架构全景.md`、`docs/manual/` 中的相应手册、
  `README.md`），不能只改代码。
- **模板第三方依赖用 `__probatrix_requires__` 声明**（模块级 import 名列表，可选）：
  loader 加载时检查环境，缺失记入 meta.missing_deps（/api/templates 与 schema 带出，
  前端下拉标注）；run 前拦截给「缺少依赖 + pip 指引」；engine 另兜底 ModuleNotFoundError
  （解析 `No module named 'X'`，给出缺库名）。便携版用户通过包内 `python/python.exe -m pip install` 安装所需的 PyPI 包。
- **Windows 便携包**由 `tools/build_release.py` 组装。`Probatrix.exe` 是 Tauri Release，
  同目录的 `python/` 内含嵌入版 Python 3.12、pip、Probatrix、numpy/scipy/pandas/matplotlib/openpyxl。
  `examples/` 放模板，`docs/manual/` 是随包分发的用户手册（其余 `docs/` 子目录不进发行物）。wheel 供构建时安装进包内 Python。
  目标机需装 WebView2，解压即可离线使用内置示例。日志及 WebView2 缓存保存在本机应用数据目录。
- **契约是产品核心**：模板作者只 import `Probatrix / Field / template` 三个名字（`src/probatrix/__init__.py`）。参数声明的 `label/unit/choices/group/batch_hidden/row/show_if/derived` 同时驱动前端表单、批量表格列、.pbproj 三处——改契约要三处一起考虑（batch_hidden：批量表格默认隐藏列，可在「列显隐」勾回；row：声明相邻且同标记的参数在单件表单并排一行；show_if：条件显隐小表达式，不满足时表单隐藏但值保留，批量侧降级为默认隐藏列——它只是界面提示，开关想改变计算需模板计算里自己分支；derived：只读派生值，引擎执行前按声明顺序逐项求值并立即写回参数实例（后面的派生可引用前面的；frozen 模型直写保同源），界面显示与模板 `p.该参数` 同源，不进 .pbproj、不进统一设置与 Excel 粘贴、批量默认隐藏列）。
- **编辑权是唯一入口**：桌面形态同一时刻只有一个编辑者（`agent.py` 的 `AgentSession`）。人的写操作要桌面窗口的控制器凭据 + 当前 `revision`；Agent 要一次人工放行的 token。放行时草稿与授权在同一把锁里原子提交（只改内存工程，不碰 `.pbproj`）；Agent 持权期间人的写操作与写入口一律 409，界面只读。Agent 端点只给一句话错误摘要，traceback 只留给人。细节见 `docs/架构全景.md` §6。
- **按界面标注的单位录入数值**。`Field(unit=...)` 声明该单位，模板可选用与公式相容的计算单位，并在需要时显式换算。 [模板单位约定](docs/manual/05-计算与验算.md#1-把一条手算式写成-python)
- **表格参数**用 `Field(table=True)` 声明有序的 `list[行模型]`。行模型固定列并用 `extra="forbid"` 校验旧列。单项内嵌、批量摘要格与统一设置共用 `TableEditor`。草稿应用时校验单张表，计算时校验完整参数。 [表格声明](docs/manual/04-参数输入界面.md#8-录入工况或土层表格)
- **统一设置是批量赋值操作**。每行 `params` 存完整值，应用整表时为每个计算项复制行数据。
- **hash 只覆盖模板主文件**，`deps` 字段为依赖模块（如 Hsteel.py）预留。
- **离线导出只内联 woff2**：woff/ttf 加上会到 1.73 MB，不划算；vendor 目录只备 css+2js+20 个 woff2。
- **导出页模板用 `@@MARKER@@` 占位 + `str.replace`**，不能用 `str.format`（CSS 花括号冲突）。
- **管线是 items → HTML 直通**（无隐式 md 解析层）：结构只由 Builder API 决定，文本一律 `_esc` 后进 `_inline`（仅 `**粗体**`），转义与行内格式契约由 `tests/test_html_contract.py` 锁定。改渲染须同步《计算书排版》的「内容语法契约」。`markdown(text)` 是显式例外：整篇 Markdown 经 `md.py` 排成块级结构（标题/代码块/列表/表格/引用），`p()` 仍永不解析。 [计算书排版](docs/manual/06-计算书排版.md#内容语法契约)

## 界面设计系统（v2-pro 通透风，改样式前先看这段）

- **UI 设计标准（v2-pro 定稿）见 `docs/subsystems/UI设计规范.md`**：三档半径（squircle 变曲率）、Mica/Acrylic 三级材质、全按钮无突出色等硬规则；新增或修改界面一律遵照该文档。设计稿真源在 `ui-concepts/`（`v2-pro.html` 为实现基准，其余三版为历史方案对照）。

- **所有颜色走 App.vue `:root` 的 `--cb-*` token**（画布与色斑/材质/文字/语义色/三档半径/字体三级），Element Plus 的 `--el-*` 映射到 token。**改配色只改 token，不硬编码色值**。
- **主题切换 = 换 `data-theme` 属性下的色组**（雾蓝/素白/暖砂三套画布色相，材质与半径不变；暗色暂不做）。新主题只需在 App.vue 加一个 `:root[data-theme=…]` 块。
- EP 的 `--el-color-primary-light-3/5/7/8/9`、`-dark-2` 是编译期字面量，**换主色必须逐个覆盖**，只改 `--el-color-primary` 会让 plain 按钮/标签还是旧色。
- 硬规则（详见 `docs/subsystems/UI设计规范.md` §6）：半径只许三档（卡 24 / 工作区输入 12 / 操作胶囊 999px），禁止自定半径；按钮统一玻璃胶囊、无实心突出色；阴影蓝灰调双层；常规过渡 150–200ms，视图切换的选中胶囊在轨道内滑动；数值等宽（`--cb-font-num` + tabular-nums）；光自上来（上缘 1px 高光、下缘暗线）。
- 双密度：批量表格保持紧凑（small/13px/单行），其余界面 14px 带呼吸感；批量表格列 min-width 由表头文字单行宽度算出（`colMinW`），单元格 nowrap。
- 文档预览区（.cb-doc）是正式纸感（衬线/黑白/2px 直角，`.doc-paper` 显式白底），与界面风格刻意分区——预览必须与导出一致，改排版只改 `docstyle.py`。

## 前端易错点（都踩过）

- **store 里往 items 塞对象后必须返回数组里的元素**（`store.project.items[len-1]`）——push 进 reactive 数组的原始对象赋值会绕过代理、界面不刷新（数据对、显示错，极难排查）。
- `web/src/main.js` 用独立导出的 `init()`，不是 `store.init()`。
- 刷新/切模板后预览仍靠 `scheduleRun` 补算无缓存结果的项；导出另有 `freshResultOf` 兜底（脏标记/无结果自动补算、在途等待），别让两条路径的语义分叉。切换模板与加项共用当前参数请求，晚到的旧选择不得覆盖新模板。
- Element Plus 2.9 的 el-select 选中值不在 `input.value` 里，读 DOM 验证用 `.el-select__wrapper` 的 textContent。
- **EP 的 el-scrollbar 滚动条默认 hover 才显示**（v-show 的 display:none）——要常显必须 `display:block !important`，只覆盖 opacity 无效；thumb 宽度由 EP 在 resize/scroll 时计算，改容器宽度后要触发 window resize 才会更新。
- **BatchView 的控件类型函数是 `cellType`，SingleView 的是 `controlType`**——同名不同文件，混用会运行时白屏（踩过：统一设置弹窗空白）。
- 读 el-table 样式别读根元素的 borderColor——未设置的边 fallback 到 currentColor，会误判成深色；要看 td/th 具体边的 style+width+color。
- **表格透明化后冻结列必须给遮挡底色**：EP 的冻结列（fixed）是 sticky 覆盖层，靠自身背景遮挡横滚内容——表格整体设透明（落在玻璃卡内）时，必须给 `.el-table-fixed-column--left/--right` 的 td/th 不透明底色（含 hover 态），否则中间列内容会穿透固定列（踩过）。
- label 里包 el-button **不会**触发关联 file input（交互元素拦截转发），要用 `input.click()`。
- **预览纸面 `.doc-paper` 必须显式白底**：`.cb-doc` 本身无背景色，历史上靠白底 pane “透”出白色；pane 改为玻璃卡后必须给 `.doc-paper` 自建白底 + 2px 直角 + 纸感阴影，否则纸面会透出玻璃色。

## Git 约定

- 中文提交信息，小步聚焦；前缀风格：`init: 范围`、`feat: …`、`fix: …`、`chore: …`、`docs: …`、`test: …`。
- `.gitattributes` 强制 LF、字体图片标 binary——新加二进制类型记得补。
- `src/probatrix/web` 与 `src/probatrix/vendor` 是**提交入库的构建产物**（使 pip 安装的使用侧无需 Node），改动前端后必须 `npm run build` 再提交。
- 杀本地服务进程按端口找 PID（`netstat -ano | findstr :8317` → `taskkill /F /PID <pid>`），**禁止** `taskkill /IM python.exe`。
