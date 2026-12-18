# 最小符号表与库查询

本项目只输出可编辑原理图。符号表（references/symbol-table.json）是检索提示与自绘种子表：它不作为料号来源，只提供类别判定、检索关键词模板、类别过滤正则、引脚名别名，以及 custom_symbols（各类别通用自绘符号的默认引脚数、位号前缀与通用系统符号种子关键词）。

## 符号表结构

符号表位于 references 目录下的 symbol-table.json，不计入 Markdown 篇数预算。顶层含 table_kind（search_hint_table）、table_version、rule_version、search_package_default（0603）、search_limit、search_page、search_templates、custom_symbols、class_filter、pin_name_aliases、rule_semantic_roles、prefix_class_map、outline_class_map、symbols。custom_symbols 每类含 pin_count（通用符号默认脚数）、prefix（位号前缀）、seed_keywords（可从系统库复制到项目库的真实通用符号检索词，支持 {package}/{pin_count} 占位）。symbols 每项含 symbol_class、pin_count、symbol_key、symbol_name、pin_geometry_template、pin_numbering_rule、outline_signature。

最小覆盖范围：resistor、capacitor、inductor、diode、led 各 2 脚；ic 覆盖 6、8、14、16 脚；transistor 3 脚；connector 覆盖 2、3、4 脚。

pin_numbering_rule 必须写明编号方位约定。二端元件按水平方向从 1 到 2；集成电路以 1 脚圆点或缺口为起点，逆时针方向编号；连接器从标记端起顺序编号。读不出编号方位的集成电路判为超出范围，软降级进校对清单，因为网络一致性无法保障。

## 前缀映射

R 到 resistor，C 到 capacitor，L 到 inductor，D 到 diode，LED 到 led，U 到 ic，Q 到 transistor，J 与 P 到 connector。前缀归一大写后匹配。前缀类别与几何类别不一致即为冲突，超出适用范围，交模型兜底。

## 几何类别映射

矩形二端为 resistor；平行板为 capacitor；线圈片段为 inductor；三角形加竖线为 diode；二极管加双箭头为 led；多引脚矩形为 ic；三端带基线条为 transistor；插座形为 connector。轮廓签名由几何归一脚本生成，只作为候选信号写入 raw 与 geometry 数据，不在装配阶段当作唯一裁决。

## 库检索与绑定纪律（--mode api）

1. 触发条件：env.json 的 cli 为 true 时，run_case 在 --mode table 之后追加 symbol_resolve.py --mode api；退出码 0（全部元件均由系统库唯一绑定）、3（系统库库不可用、存在未解项，或使用了封装匹配/项目库自绘降级）、4（接口失败）都不中断流水线，未解或自绘项进校对清单并标 degraded。--mode table 仍是默认离线路径，语义不变。
2. 三级绑定次序（逐项独立判定，前一级不成立才进入下一级）：
   - ① 值+封装唯一命中：检索关键词由 search_templates 按类别生成（如电阻 `{value} {package} 1%`），值 token 由 value_norm 归一（10k、330R、100nF、10uF）；空值或首轮无可接受候选才回落下一个模板。封装 token 按元件自身 package 字段传入模板，缺失时回落 search_package_default。候选须同时满足非空 symbolUuid、libraryUuid、supplierId；通过类别 include/exclude 正则（名称与封装分别匹配）；封装含 package token；名称或封装含值 token；关键词含 package 时名称也须含 package。过滤后按 supplierId、名称排序；恰好 1 个候选记 single_winner，多候选但 symbolUuid 唯一记 same_symbol 并取 supplierId 最小；0 个或不同 symbolUuid 多个（library_ambiguous）进入下一级。密集页元件同样参与本路径，命中即绑定；密集页无引脚几何，pin_map 为空，绑定只用于放置符号本体。
   - ② 仅封装匹配（footprint_match）：第 ① 级无命中或被判歧义且元件有 package 时，按类别前缀+封装生成检索词（R/C/L/LED 用 `R0402` 这类带前缀词，其余用封装本身如 `SOD-123`）查系统库；候选需 symbolUuid/libraryUuid/supplierId 非空、通过类别 include/exclude 正则、且真实 footprintName 规范化后包含原理图封装 token。不要求值 token；多个同类候选按「footprint 精确等于前缀+封装优先 → footprint 越短越优先 → supplierId → name → symbolUuid」确定性取第一个，selection_basis=footprint_match。落位时 Value/Comment 一律填原理图值（不是库器件默认值）；supplierId 仍来自真实响应，不猜料号。
   - ③ 项目库自绘符号补位（custom_symbol）：①②都无候选时（含密集页常见空封装/空值），按类别使用 symbol-table.custom_symbols：pin_count 优先取元件几何引脚数，几何未解析（密集页）时取类别默认脚数；seed_keywords 过滤掉 {package} 为空模板后生成真实系统库检索词。写入阶段在工程库内 `lib_Symbol.copy(系统通用符号, 系统库, 工程uuid, [], 自定义名)` → `lib_Device.create(工程uuid, 设备名, [], {symbolUuid, symbolType:2}, 注释, {designator,addIntoBom,addIntoPcb})`，再按 libraryUuid=工程uuid 用 `sch_SourcePrimitiveComponent.add` 落位，Value/Comment 仍由原理图填写。复制前必须用 `lib_Symbol.getGeometry` 校验种子符号实际引脚数等于目标 pin_count（绝不把 16 脚排母当 2P 摆放）；找不到匹配脚数的种子就保留未解项。符号/设备名固定 `PDF2SCH_CUSTOM_<CLASS>_<N>P`（同类同脚数共享一个工程库副本，不逐器件复制）。此类项 library_binding.source=custom_symbol、library_uuid="@project"（写入时解析为工程 uuid）、symbol_uuid=""、supplier_id=""（绝不编造），逐项 needs_review 并标 degraded；仅放置符号本体、不布线（其连通性不在 IR pin_map 约定内，回读以 pin_unmapped/pin_missing 如实列出），人工核对后替换为正式库器件。
3. 检索分批：按 `search_%02d` 分批，每次 invoke 最多 20 个去重关键词，结果按 keyword 合并；避免上百个关键词塞进单次 invoke 触发请求超时。计划表与几何结果以元件 id（几何对象唯一编号）为键，位号仅作展示，跨页或同页重复位号不会互相覆盖绑定。表模式输出同步携带 package/page/pin_geometry 字段，供 api 模式按元件生成关键词与审核清单。同一图页内重复位号在落位计划阶段保留首个，其余记 unplaceable(reason=duplicate_designator_on_page) 并进校对清单/回读 diff，不生成重名图元、不重命名位号。
4. pin_map：用 lib_Symbol.getGeometry 取库符号引脚名（仅系统库绑定）。数量或编号集合相等且非极性类别取编号恒等；diode、led、transistor 只按 pin_name_aliases 与 rule_semantic_roles 做语义名映射（库符号编号可能相反），库引脚名无法对齐时判 pin_unmatched，绝不按左右位置猜极性；解不出属高危项（review high）且该器件不写入工程。同一几何响应里的 fullBBox/bodyBBox 写入 item.symbol_bbox（{x1,y1,x2,y2}，10 mil 单位，相对锚点），仅用于 plan_placement 的居中与重叠避让，绝不用于引脚号或极性判断。密集页 pin_map 保持空，不参与布线；自绘符号不生成 pin_map，不参与布线。
5. 证据：检索、几何查询与自绘符号创建结果均有记录，代码文件与信封摘要写入 --evidence-dir（默认 <out 目录>/symbol_api_evidence，run_case 传 <out>/evidence/symbol_api）；写入侧自绘副本符号/设备 uuid、种子名与关键词记入 backend_report.custom_symbols。

候选结果中的 supplierId、uuid、name、footprint 原样保留，来自真实响应；查询失败返回空绑定并把 degraded 设为 true。禁止任何形式的料号编造：脚本不生成占位供应商编号，不把符号名当料号，不把示例值写进生产数据。未选中候选时 chosen_candidate 保持 null，由人工在 EDA 中选择。系统库检索只返回前若干页/前 limit 条，因此第 ① 级未命中不等于系统库没有该器件，这正是增加封装匹配和项目库自绘兜底的原因；两类降级都逐项可查、可人工替换。
