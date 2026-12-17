# 变更说明

## 0.4.0

- 布局对齐 PDF 原理图：`sch_plan.plan_placement` 重写坐标映射。原实现把 PDF 显示坐标（左上原点、y 向下）直接当作嘉立创原理图坐标传入 `sch_SourcePrimitiveComponent.add`，而专业版原理图坐标系为 A4 图框 1170×825 个 10 mil 单位、原点在图框左下、**y 向上**，导致生成原理图相对 PDF 上下镜像。现改为：`geometry.json` 从 raw 的 `page_facts` 透传 `page_sizes`（`[{page,width,height}]`）→ `ir_build` 写入 `source.page_sizes`；`plan_placement` 对每页等比缩放并居中贴合 A4 图框（`s = min(1170/W, 825/H)`、`ox=(1170−W·s)/2`、`oy=(825−H·s)/2`、`x_sch = ox + x_pdf·s`、`y_sch = oy + (H − y_pdf)·s`），不再把 PDF 顶部的元件翻到原理图底部；缺页尺寸的旧 IR 回落为按页聚类、翻转 Y 并以 100/72 单位/点缩放。输出新增 `layout` 元数据（coordinate_system=schematic_x_right_y_up、sheet 1170×825、pages.mode=page_fit/cluster_fit、scale/offset）。
- 符号包围盒居中与重叠避让：`symbol_resolve --mode api` 的 `lib_Symbol.getGeometry` 响应同时采集 `fullBBox/bodyBBox` 为 `symbol_bbox`（`{x1,y1,x2,y2}`，符号自身坐标系、10 mil 单位、相对锚点），经 symbol_refs.json 进 `design_ir.components[].symbol_bbox`（可选字段，旧 IR 兼容）。`plan_placement` 以包围盒中心对齐 PDF 位置计算锚点（`add` 的 x/y 是器件锚点而非外形中心），并对同页已放符号做包围盒碰撞检测：重叠时按欧氏距离从小到大枚举 10 单位网格偏移，取第一个保持 `COLLISION_GAP=10` 间隙且不越出图框的位置，notes 记 `position_collision_shifted`（含 target_x/target_y 与落点 x/y）；无包围盒时用保守默认半宽 20、半高 10。保持相对位置不变的前提下，密集小间距元件不再重叠堆叠且顺序不变。
- 文档与规则同步：SKILL.md 版本 0.4.0，description 补充布局对齐能力，硬规则 3 增加「包围盒仅用于居中/避让，不用于推断引脚号或极性」，修正硬规则 6 中残留的「多页」硬失败表述（1–16 页属范围内）；references/pdf-extract-scope.md 修正坐标约定（raw/geometry 为显示坐标，写入阶段映射到 y 向上原理图坐标）；write-backends.md 更新 plan_placement、`sch_SourcePrimitiveComponent.add` 锚点说明与 `lib_Symbol.getGeometry` 返回字段；ir-schema.md 增加 page_sizes 与 symbol_bbox 字段说明；library-mapping.md 说明 symbol_bbox 仅用于布局。
- 自测与实测：selftest 新增 page_fit 的 Y 翻转/坐标/元数据断言、cluster_fit 元数据断言与包围盒 COLLISION_GAP 断言，`selftest --selftest --fixtures` 四项（unit/idempotency/bad_pdf/fixtures）全绿。真机 case01（4.1.128）：R1/C1 按 PDF 位置落入 A4 图框（layout mode=page_fit、scale=1.95、offset=[0,22.5]），落位 2/2、导线 4、网标 4、回读 pass=true、b2_pass=true、full_auto_pass=true、review 0 项。真机 D133CBS-RiscV-KunLun-Pi（7 页 /Rotate 90，842×595pt→A4）：全部已绑定元件均有 symbol_bbox 并按 page_fit 落位（scale=1.3866、offset=[1.26,0]），密集 R 群经包围盒避让后保持原有上下顺序（notes 记 position_collision_shifted）；7 页全部创建、format validate 7/7 通过（0 error、7 warning、7 info）、placement_matches_netlist=true；未绑定项仍为 unplaceable，`b2_pass=false` 如实降级（本机系统库检索返回的绑定数在多次重跑间有波动：首轮 35 项、复测 14 项，技能从未绑定项一律不写工程）。

## 0.3.0

- 多页支持（1..16 页）：A1 从「单页」放宽为「1..16 页且每页含文本层与矢量图元」，逐页判定并写入 scope_report.file_facts；PDF 内容流解压修正真实 PDF（stream 结尾无换行）与字体/CMap 流跳过；PyMuPDF 提取器重写为按页产出 text_spans/vector_paths（带 page 字段，处理 /Rotate 页面旋转矩阵与 rect/dot/polygon/curve 分类），单页夹具恢复 100% golden。
- 逐页隔离：geometry_normalize 按页独立归一，id 带页前缀（p{n}_cN / p{n}_wN），坐标与连通不跨页泄漏；net_build 的 union-find 以 (page,x,y) 为键；ir/plan/backend 全链路携带 page，多页写入同一工程时为每个 PDF 页创建一个原理图（Schematic1 / Schematic1_1 / Schematic2…），元件落位、getGeometry、布线、逐页激活导出 Protel2 网表后合并落盘与回读校验。
- 密集页诚实降级：中位字号缩放系数 k < 0.75 的页面（如 A3 横向 4–5pt 小字号 CAD 导出）不再盲目提取引脚/网络，改为元件清单模式（位号+值+封装+前缀推断轮廓签名，pins=[]，pin_geometry=unresolved_dense）；封装 token（C0402/R0603 等）不再误认位号，值提取按「同行优先、其次下方」评分；ir_build 强制 needs_review 并为每页生成 high 级 pins 校对项，provenance.degraded=true。
- 写入后端适配密集页部分写入：存在 unresolved_dense 时 preflight 只要求至少 1 个已绑定元件可落位；未绑定项进 placement.unplaceable 与校对清单；密集页元件只放符号本体不布线，write_ok=true 但 degraded=true、b2_pass 仍由 verify_report 判定为 false，缺失位号如实记 designator_missing。
- 符号绑定修正：symbol_resolve 的计划表/关键词归属/几何响应统一以元件 id 为键（跨页或同页重名位号不窜用），关键词检索按 ≤20 个/批分次 invoke 避免单请求超时；表模式携带 package/page/pin_geometry；pin_maps 在计划器与后端以元件 id 优先（兼容位号键）。
- 夹具回归修复：钢板/极板检测恢复按垂直极板限定并使用成对相似长度、与位号轴对齐的判定，长导线不再撑大符号体框；多边形符号只吸收与多边形相邻的条状笔画；C1 等电容不再把邻近电阻的值或 30 单位导线当作自身引脚/极板。selftest --fixtures 四项全绿（unit/idempotency/bad_pdf/fixtures）。
- 文档与版本同步至 0.3.0：SKILL.md、README.md、references/pdf-extract-scope.md（A1 多页与密集页）、write-backends.md（逐页建页/网表逐页导出合并/部分写入）、ir-schema.md（page/package/pin_geometry/unresolved_dense）、library-mapping.md（id 键与分批检索）；规则版本 scope-rules-v3、范围版本 v0.3-13。
- 真机实测：D133CBS-RiscV-KunLun-Pi-原理图.pdf（7 页 A3 /Rotate 90，153 元件清单）写入工程 pdf-sch-d133cbs，7 个图页全部创建，format validate 7/7 通过，35 个唯一绑定元件落位，逐页网表合并回读 35 位号与落位一致，b2_pass=false 且校对清单 267 项逐项可查。

## 0.2.0

- 写入后端按真机 4.1.128 的 Source API 重写 cli-source：独立 headless 会话内 createProject → openProject →（无页才）createSchematic → sch_SourcePrimitiveComponent.add（≤25/批）→ waitForPersistReady → 逐器件 sch_SourcePin.getGeometry → 网标法布线（每脚外伸 30 单位 + addNetLabel，≤60/批）→ open/activate 图页 → waitForAllDocsConsistent → sch_Netlist.getNetlist('Protel2')。新增 scripts/cli_bridge.py（唯一 CLI I/O 层：open/invoke/session close --destroy，信封取 stdout 末行 JSON 并查顶层 ok，证据只写摘要与相对文件名）与 scripts/sch_plan.py（纯函数 plan_placement / build_pin_map / plan_wiring，离线可单测、同输入字节一致）。
- eprj3-direct 后端下线（删除 backend_eprj3_direct.py），auto 链改为 cli-source → standard-json → ir-only；移除 Node 与官方校验器依赖探测，范围判定 D1 只看 CLI 是否可用；format validate 仅在 cli-source 会话关闭后作为可选门。
- 符号绑定：symbol_resolve.py 新增 --mode api（默认仍是 --mode table 离线语义不变）。env.cli 为真时 run_case 追加该步：系统库检索 → 确定性过滤（非空 symbolUuid/libraryUuid/supplierId、类别正则、封装含 package、名称/封装含值 token）→ 唯一解才绑定（多候选但 symbolUuid 唯一取 supplierId 最小）；0 或歧义记为 library_no_match / library_ambiguous / value_missing 进校对清单并标 degraded，绝不猜料号；pin_map 数量相等取编号恒等，二极管/LED/三极管只认语义引脚名，解不出进 review 且不写工程。--require-supplier-id 参数移除；references/symbol-table.json 降为检索提示表（关键词模板、类别过滤、引脚别名）。
- IR 坐标形状统一为 {"x","y"}（netlabels 与 components/pins 一致，只在 ir_build 转换一次）；validate_ir 在 ir_build 末尾与 write_backend 入口各跑一次，违规退出码 5，禁止双形状兼容；新增 scrub_paths 脱敏盘符、安装路径与 URL。
- b2_pass 的唯一权威改为 verify_report.json（b2_pass = write_ok and verifiable and pass）。backend_report.b2_pass 恒为 null 并带 b2_pass_authority；写阶段只写 write_ok；只有 cli-source 做独立回读（解析 Protel2 网表，与经 pin_map 映射后的 IR 网表和位号逐条 diff）；standard-json 与 ir-only 一律 verifiable=false、diffs 记 backend_unverifiable，不再回读自己写出的文件自证。
- 失败分类与退出码：后端异常统一为 BackendError(code, kind)；非 BackendError 异常记 code 5、kind program 并立即终止 auto 链；skipped[] 每项带 code 与 kind；run_case 把 write 阶段退出 3 视为降级继续跑 verify/review，退出 5 才中断流水线。新增退出码 5 口径（IR 字段约定违规或程序错误，fatal），README 验收表与 SKILL.md 同步写入。
- 环境与证据卫生：env.json 升级 schema 1.1（cli_command 基名、cli_source 分类、client_version、cli_commands 命令清单、capabilities；不存任何绝对路径）；probe_env.py 不再无条件调用 --version（当前客户端只认 --help 横幅里的版本，仅在横幅缺失时才回退 --version）；capabilities 不再把「有 CLI」误报为可写。
- 自测隔离：selftest.py 新增 --out（默认系统临时目录），不再向技能目录 out/ 或 evidence/ 写入；--fixtures 只跑离线夹具（standard-json 后端）并把产物留在 --out 下；新增 validate_ir / position_xy / scrub_paths / build_pin_map / plan_placement / plan_wiring / parse_protel2 的单元断言。
- 真机实测（专业版 4.1.128）：发现库索引在 headless 会话冷启动后需要 1 至 3 秒就绪，写入与检索的 JS 统一先等待库就绪；case01 端到端通过（落位 2/2、导线 4、网标 4、回读位号 C1/R1 与网络 VCC/GND 一致、b2_pass=true、review 空清单）。
- 复测整改：run_case 新增 `--offline`（把 LCEDA_PRO_CLI 指向不存在路径并跳过库绑定步骤），selftest 夹具回归子进程强制离线，全程不打开客户端会话，连跑两次整个输出目录逐字节一致；Source API 方法存在性补齐 `typeof` 探针（Wire.add、Attribute.addNetLabel、EditorControl.openDocument / waitForDocumentReady / activateDocument、Document.waitForAllDocsConsistent、Netlist.getNetlist，外加 lib_Device.search 与 lib_Symbol.getGeometry），缺失归类为不可用（退出码 3）；文档口径改为「CLI 命令与选项来自 `--help` 解析，方法存在性用 `typeof` 探针，方法签名以 4.1.128 实测固化」并在 references/write-backends.md 列出固化签名表与版本边界；scrub_paths 调整顺序（先字面量替换、后盘符正则），消除含空格安装路径的截断残留；review_sheet 按 skipped.kind 映射严重度（program / ir_invalid → high，binding_unresolved → med，unavailable / interface / timeout → low），接口类失败 reason 带 interface failure 前缀；build_pin_map 极性类在无角色表（pin_numbering_rule 缺失或未知）时直接 unresolved，绝不回落编号恒等；工程重名自动按 `-b` 至 `-f` 后缀重试；README 写明 run_case `--collect` 按目录名优选 `*_live` 主证据的规则。

## 0.1.0

- 初始实现：17 个命令行脚本与 4 个写入后端，覆盖范围判定、提取、几何归一、符号解析、网络构建、规则优先决策、装配、写入、回读、校对清单与复现汇总。
- 术语统一：公开产物使用「适用范围 / 超出范围」，判定项编号保持 13 项与 A1 至 A3 硬失败语义不变。
- 决策分层：默认 auto-first 规则直通零模型调用；force-llm 为文档化的一等诊断模式，证据只写 evidence/a5。
- 自带最小符号表，默认零网络、零 BETA 库调用；指定料号时才查库，查不到返回空列表。
- 失败纪律：文件级硬失败退出码 2 且只写范围报告；软降级进校对清单；后端降级显式标 degraded。

## 待实测

- 本机客户端版本、CLI 可用性已实测（4.1.128，evidence/real_client_probe）；官方练习提示词内容回填后更新验收表。
- 模型接入需要用户提供兼容 OpenAI 接口的凭证；无凭证时脚本显式记录失败，不生成伪造响应。
