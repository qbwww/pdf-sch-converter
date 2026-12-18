# 写入后端与运行时发现

三个后端实现同一组方法：capabilities 返回能力字典，preflight 检查前置条件，write 消费 design_ir.json 产出工程与报告。verify 只属于 cli-source（独立回读工程自身导出的网表）；standard-json 与 ir-only 不回读自己写出的文件，一律 verifiable 为 false。调度器只依赖接口，新增后端只需在 backends 目录加文件并在此补一行，上游产物零改动。

## 能力矩阵

| 后端 | 前置条件 | editable_project | verifiable | b2_pass | 降级标记 |
|---|---|---:|---:|---|---|
| cli-source | 客户端 4.1.118+，CLI 提供 open/invoke/session；常规图纸要求元件均有可用绑定（系统库绑定或 source=custom_symbol 的自绘绑定），系统库绑定须 pin_map 可解，自绘绑定只放符号本体不布线；存在 unresolved_dense 密集页时允许部分写入（至少 1 个已绑定元件可落位） | true | true | 由 verify_report.json 定 | 前置不满足退出 3；部分写入/自绘符号 degraded=true |
| standard-json | 无 | false | false | 恒为 false（diffs 记 backend_unverifiable） | degraded 为 true |
| ir-only | 无 | false | false | 恒为 false（diffs 记 backend_unverifiable） | degraded 为 true |

auto 模式按 cli-source、standard-json、ir-only 顺序取第一个写成功的后端；每跳过一个后端都要在 backend_report.json 的 skipped 数组里写明 backend、code、kind、phase、reason。指定后端不可用时退出码 3，不自动换后端，也不生成半成品。

b2_pass 的唯一权威是 verify_report.json：b2_pass = write_ok and verifiable and pass。backend_report.json 的 b2_pass 恒为 null，并带 b2_pass_authority 字段说明权威文件；写阶段只写 write_ok。

## cli-source 写链路

一次写入只开一个独立 headless 会话（open --headless true），在 try/finally 中保证 session close --session --destroy，绝不触碰用户已打开的会话。调用顺序：

1. 会话内一次能力探针与落位（invoke#1，元件 ≤25/批）：`typeof eda.xxx.yyy === 'function'` 逐项探测 → dmt_Project.createProject → waitForReady → openProject → waitForReady → dmt_Schematic.getAllSchematicsInfo → 需要时 createSchematic 补足到 `source.pages` 个图页（每个 PDF 页对应一个 schematic，新页名为 P1；按名称自然序映射为第 1..N 页并记入 identity.pages）→ **自绘符号建设备**（当 IR 中有 source=custom_symbol 的绑定：按 custom_symbol.seed_keywords 经 lib_Device.search 取真实系统库候选，用 lib_Symbol.getGeometry 校验其实际引脚数等于目标 pin_count，再 lib_Symbol.copy(种子symbolUuid, 种子libraryUuid, identity.projectId, [], 自定义名) 复制进工程库，lib_Device.create(identity.projectId, 设备名, [], {symbolUuid: 副本, symbolType: 2}, 注释, {designator: 前缀, addIntoBom: true, addIntoPcb: true}) 建设备；结果记入 identity.custom 与 place_result.custom_symbols）→ sch_SourcePrimitiveComponent.add（按元件 page 选择对应 schematicName/pageName；系统库配 libraryUuid=库 uuid、name=device_name；自绘绑定改用 libraryUuid=工程 uuid、name=自绘设备名；传 x + y + designator + properties{Value,Comment}，Value/Comment 始终来自原理图）→ sch_SourceDocument.waitForPersistReady → 逐器件 sch_SourcePin.getGeometry（同页对应 schematicName/pageName；引脚表键为第 1 页用位号本身、其它页用 `p<page>:<位号>`）。
2. Python 侧纯函数计划（scripts/sch_plan.py）：plan_placement 按页把 PDF 坐标映射进嘉立创原理图坐标系（10 mil 单位、原点在图框左下、**y 向上**、A4 图框 1170×825）：有 `source.page_sizes` 时等比缩放并居中贴合图框（`s = min(1170/W, 825/H)`、`ox = (1170 − W·s)/2`、`oy = (825 − H·s)/2`，`x = ox + x_pdf·s`、`y = oy + (H − y_pdf)·s`，保持 PDF 宽高比不拉伸），无页尺寸时按页聚类并做 Y 翻转与 100/72 单位/点缩放（边界 100 起）；元件带 `symbol_bbox`（来自 lib_Symbol.getGeometry 的 fullBBox，符号自身坐标系、单位 10 mil）时按包围盒中心对齐 PDF 位置，再对齐 10 单位网格并保持在图框内；落位前对同页已放符号做包围盒碰撞检测（间距 COLLISION_GAP=10），重叠时取欧氏距离最小的网格偏移并在 notes 记 position_collision_shifted，输出 layout 元数据（coordinate_system=schematic_x_right_y_up、sheet 1170×825、pages.mode=page_fit/cluster_fit）。无包围盒时按默认半宽 20、半高 10 保守避让。build_pin_map 建立 PDF 引脚号到库引脚号的映射；plan_wiring 用网标法为每个已连引脚生成本页内 30 单位外伸短线加端点网标，端点碰撞与网标去重按 (page,x,y) 隔离。pin_maps 以元件 id 优先（兼容位号键），跨页重名位号不会互相串用引脚映射。
3. 会话内一次布线（invoke#2，操作 ≤60/批）：按 wire/label 的 page 选择对应图页，sch_SourcePrimitiveWire.add({line, net}) 与 sch_SourcePrimitiveAttribute.addNetLabel({net, x, y, rotation})。
4. 会话内一次导出（invoke#3）：waitForPersistReady → 逐个图页 dmt_EditorControl.openDocument(pageUuid) → waitForDocumentReady → activateDocument（记录 openedPages）→ sch_Document.waitForAllDocsConsistent → 逐页激活后调用 sch_Netlist.getNetlist('Protel2')（该接口只导出当前激活文档），把各页网表文本按页序拼接后由 Python 落盘为 `<out>/<run_id>_cli/netlist_protel2.txt`（脱敏后保存并附 sha256），页清单记入 netlist_pages。
5. 会话关闭后可选门：cli_commands 含 format 时对每页落盘的 .esch2 调用 `format validate --file`，逐页汇总进 backend_report.format_validate，任一页失败记为 format_validate_failed。
6. 密集页/部分写入：IR 中存在 pin_geometry=unresolved_dense 的元件时，preflight 只要求至少 1 个已绑定元件可落位；未绑定元件不进工程，记入 placement.unplaceable 与校对清单。此类元件无引脚可布线（pins=[]），被落位时仅放置符号本体，backend_report.degraded=true、degradation_kind=write_partial，回读时缺失位号或 dense 引脚不可验证如实记入 verify diffs，b2_pass=false。常规（非 dense）图纸要求元件均有绑定（系统库或 source=custom_symbol）且系统库绑定 pin_map 可解，否则 preflight 退出 3。同一图页重复位号在 plan_placement 阶段只保留首个，其余以 reason=duplicate_designator_on_page 记入 placement.unplaceable，不提交到 Source API（避免 DUPLICATE_DESIGNATOR 落位错误），并由 verify 以 component_unplaced diff 列出。
7. 自绘符号与回读边界：self-drawn 绑定在 IR 中 library_uuid="@project"（微占位符，只由写入器解析为工程 uuid），pin_map 恒为 null，落位后只放置符号本体、不参与布线（其连通性不在 IR pin_map 约定内，verify 会以 pin_unmapped→pin_missing 如实列出）。backend_report.custom_symbols 记录 requested/created/failed/details（符号副本 uuid、设备 uuid、工程库 uuid、种子名与关键词）；只要使用自绘符号即 degraded=true，verify 另加 pin_geometry_unresolved（含 unresolved_dense 元件）/component_unplaced diffs 时 b2_pass=false。落位中 DUPLICATE_DESIGNATOR 不得靠重命名位号绕过：保持 PDF 位号集合，由计划层提前过滤重复项。

库索引在 headless 会话冷启动后需要 1 至 3 秒就绪，落位与库检索的 JS 统一先等待 lib_Device.search 可用（最多约 12 秒），超时报 EDA_LIBRARY_NOT_READY（按后端不可用处理）。

## 运行时发现与版本基线

CLI 命令与选项来自 `--help` 解析：probe_env.py 读取 --help 横幅解析版本与 Commands 块，写入 env.json 的 cli_commands；cli_bridge.py 只按 help 列出的实际命令构造调用。发现失败即退出 3，禁止猜测重试。JS 代码以代码文件参数传递（invoke --code-file），--args 传 JSON；命令返回统一信封（ok、value 或 error、logs、durationMs），只看信封顶层 ok 判定成败，信封摘要（名称、代码文件名、session 前缀、ok、退出码、耗时、value 字符数）逐行写入 evidence 目录的 envelopes.jsonl，会话开合写入 session_events.jsonl。

Source API 的**存在性**在运行时探测，**签名**不是运行时发现的，二者都写进证据：

- 存在性：每个用到的 eda.* 方法在调用前用 `typeof obj.fn === 'function'` 探测（cli_bridge.NEED_JS 抛错、SURFACE_SEARCH_JS / SURFACE_GEOMETRY_JS 返回标记），缺失即 EDA_SURFACE_MISSING，按后端不可用归类（退出码 3，kind=unavailable），不落成接口失败 4。覆盖：dmt_Project.createProject / openProject / waitForReady、dmt_Schematic.getAllSchematicsInfo / createSchematic、sch_SourcePrimitiveComponent.add、sch_SourcePin.getGeometry、sch_SourceDocument.waitForPersistReady、sch_SourcePrimitiveWire.add、sch_SourcePrimitiveAttribute.addNetLabel、dmt_EditorControl.openDocument / waitForDocumentReady / activateDocument、sch_Document.waitForAllDocsConsistent、sch_Netlist.getNetlist、lib_Device.search / lib_Device.create、lib_Symbol.getGeometry / lib_Symbol.copy。sys_FileSystem.getProjectsPaths 属可选探针，取不到只跳过 format validate。
- 签名：以客户端 4.1.128 实测固化（下表）。MIN_CLIENT_VERSION = 4.1.118 只约束命令面存在；若目标客户端低于 4.1.128 或方法签名变化，typeof 探针与信封错误会显式失败（退出码 3 或 4），不会静默写错。
- 工程名由 design_ir.run_id 经 sch_plan.project_name 生成（`pdf-sch-<run_id>`），不使用 write_backend 的 --run-id 参数；该参数只决定输出子目录名（`<run_id>_cli/`）与网表文件在其中的存放路径。工程重名时按 `-b`、`-c`…`-f` 后缀重试，实际名记入 backend_report.project.name。

| 方法 | 实测签名（4.1.128） | 用途 |
|---|---|---|
| dmt_Project.createProject | (friendlyName, projectName, undefined, undefined, description) → 工程 uuid；重名返回空 | 建工程 |
| dmt_Project.openProject | (projectId) → 布尔 | 打开工程 |
| dmt_Project.waitForReady | (projectId) | 工程就绪屏障 |
| dmt_Schematic.getAllSchematicsInfo | () → [{uuid, name, page: [{name, uuid}]}] | 选图页/页映射 |
| dmt_Schematic.createSchematic | () → 原理图 uuid（新 schematic 含单个 P1 页） | 为每个 PDF 页补建图页 |
| sch_SourcePrimitiveComponent.add | ({projectId, schematicName, pageName, libraryUuid, name, x, y, designator, properties: {Value, Comment}}) → {ok, value: {primitiveId, designator}} | 落位（name 为库器件名，不可为空；x/y 是器件锚点而非外形中心，需结合 fullBBox 计算） |
| sch_SourceDocument.waitForPersistReady | ({projectId}) → {ok, value: {waitedMs, pendingDocs}} | 落盘屏障 |
| sch_SourcePin.getGeometry | ({projectId, schematicName, pageName, primitiveId}) → [{pinNumber, pinName, x, y, side}] | 引脚坐标唯一来源 |
| sch_SourcePrimitiveWire.add | ({projectId, schematicName, pageName, line, net}) → {ok} | 外伸短线 |
| sch_SourcePrimitiveAttribute.addNetLabel | ({projectId, schematicName, pageName, net, x, y, rotation}) → {ok} | 端点网标 |
| dmt_EditorControl.openDocument | (pageUuid) → tabId | 打开图页 |
| dmt_EditorControl.waitForDocumentReady | (tabId, 60000) | 文档就绪屏障 |
| dmt_EditorControl.activateDocument | (tabId) | 激活图页（否则网表无内容） |
| sch_Document.waitForAllDocsConsistent | ({timeoutMs}) → {ok, timeout} | 文档一致屏障 |
| sch_Netlist.getNetlist | ('Protel2') → 网表文本 | 独立回读来源 |
| lib_Device.search | (keyword, undefined, undefined, undefined, limit, page) → [{name, supplierId, symbolUuid, footprintName, libraryUuid}] | 系统库检索 |
| lib_Symbol.getGeometry | (symbolUuid, libraryUuid) → {fullBBox, bodyBBox, pins: [{pinNumber, pinName, side}], textAnchors} | 库符号引脚与包围盒（布局对齐/避让、自绘种子引脚数校验、落位后 pin_map 回算） |
| lib_Symbol.copy | (symbolUuid, libraryUuid, 目标库uuid, [], 新名) → 新符号 uuid | 把真实系统库通用符号复制进工程库用于自绘补位（4.x 副本带完整图元，改源码方式不可靠，不采用） |
| lib_Device.create | (库uuid, 设备名, [], {symbolUuid, symbolType: 2}, 注释, {designator, addIntoBom, addIntoPcb}) → 设备 uuid | 为工程库自绘符号建设备；sch_SourcePrimitiveComponent.add 以 libraryUuid=工程 uuid + name=设备名落位 |
| sys_FileSystem.getProjectsPaths | () → [工程根目录] | 定位 .esch2 做 format validate（可选） |

等待屏障用途不同，不可互换：等待落盘（waitForPersistReady）、文档一致（waitForAllDocsConsistent）、文档就绪（waitForDocumentReady）、工程就绪（waitForReady）。禁止用固定 sleep 代替屏障。

## 证据与退出码

0 成功（含软降级）；2 输入或文件级硬失败；3 后端不可用（无 CLI、版本不足、命令缺失、符号绑定未解）；4 接口或超时（信封 ok:false 或调用超时）；5 design_ir 违反字段约定或非 BackendError 程序异常，fatal，自动链立即停止。

每次后端调用保存命令摘要、退出码、信封摘要与关键参数到证据目录，参数与证据中不含任何密钥、盘符、安装路径或 URL。standard-json 与 ir-only 也生成报告，明确写出不可编辑、不可回读与未通过，不冒称完成；两者不生成 verify 数据，verify_report.json 由 verify_roundtrip.py 统一写明 verifiable=false 与 backend_unverifiable。
