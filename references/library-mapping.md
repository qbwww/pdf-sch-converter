# 最小符号表与库查询

本项目只输出可编辑原理图。符号表（references/symbol-table.json）已降为检索提示表：它不再作为料号来源，只提供类别判定、检索关键词模板、类别过滤正则与引脚名别名；真实料号只在 CLI 可用时从系统库检索得到，绑定不唯一就进校对清单，绝不猜。

## 符号表结构

符号表位于 references 目录下的 symbol-table.json，不计入 Markdown 篇数预算。顶层含 table_kind（search_hint_table）、table_version、rule_version、search_package_default（0603）、search_limit、search_page、search_templates、class_filter、pin_name_aliases、rule_semantic_roles、prefix_class_map、outline_class_map、symbols。symbols 每项含 symbol_class、pin_count、symbol_key、symbol_name、pin_geometry_template、pin_numbering_rule、outline_signature。

最小覆盖范围：resistor、capacitor、inductor、diode、led 各 2 脚；ic 覆盖 6、8、14、16 脚；transistor 3 脚；connector 覆盖 2、3、4 脚。

pin_numbering_rule 必须写明编号方位约定。二端元件按水平方向从 1 到 2；集成电路以 1 脚圆点或缺口为起点，逆时针方向编号；连接器从标记端起顺序编号。读不出编号方位的集成电路判为超出范围，软降级进校对清单，因为网络一致性无法保障。

## 前缀映射

R 到 resistor，C 到 capacitor，L 到 inductor，D 到 diode，LED 到 led，U 到 ic，Q 到 transistor，J 与 P 到 connector。前缀归一大写后匹配。前缀类别与几何类别不一致即为冲突，超出适用范围，交模型兜底。

## 几何类别映射

矩形二端为 resistor；平行板为 capacitor；线圈片段为 inductor；三角形加竖线为 diode；二极管加双箭头为 led；多引脚矩形为 ic；三端带基线条为 transistor；插座形为 connector。轮廓签名由几何归一脚本生成，只作为候选信号写入 raw 与 geometry 数据，不在装配阶段当作唯一裁决。

## 库检索与绑定纪律（--mode api）

1. 触发条件：env.json 的 cli 为 true 时，run_case 在 --mode table 之后追加 symbol_resolve.py --mode api；退出码 0（全部绑定）、3（CLI 不可用或未绑全）、4（接口失败）都不中断流水线，未绑定项进校对清单并标 degraded。--mode table 仍是默认离线路径，语义不变。
2. 检索关键词：由 search_templates 按类别生成（如电阻 `{value} {package} 1%`），值 token 由 value_norm 归一（10k、330R、100nF、10uF）；空值或首轮无可接受候选才回落下一个模板。空值直接记 value_missing。封装 token 按元件自身 package 字段传入模板，缺失时回落 search_package_default。密集页元件同样按此路径绑定（有值有封装可唯一命中即绑定），但密集页无引脚几何，pin_map 为空，绑定只用于放置符号本体。
3. 确定性过滤：候选必须同时满足非空 symbolUuid、非空 libraryUuid、非空 supplierId；通过类别 include/exclude 正则（名称与封装分别匹配）；封装含 package token；名称或封装含值 token；关键词含 package 时名称也须含 package。过滤后按 supplierId、名称排序。
4. 写入侧补充：检索按 `search_%02d` 分批，每次 invoke 最多 20 个去重关键词，结果按 keyword 合并；避免上百个关键词塞进单次 invoke 触发请求超时。计划表与几何结果以元件 id（几何对象唯一编号）为键，位号仅作展示，跨页或同页重复位号不会互相覆盖绑定。表模式输出同步携带 package/page/pin_geometry 字段，供 api 模式按元件生成关键词与审核清单。
4. 唯一解才绑定：恰好 1 个候选记 single_winner；多候选但 symbolUuid 唯一记 same_symbol 并取 supplierId 最小；0 个记 library_no_match；多个不同 symbolUuid 记 library_ambiguous。后两者都进校对清单，不写 library_binding。
5. pin_map：用 lib_Symbol.getGeometry 取库符号引脚名。数量或编号集合相等且非极性类别取编号恒等；diode、led、transistor 只按 pin_name_aliases 与 rule_semantic_roles 做语义名映射（库符号编号可能相反），库引脚名无法对齐时判 pin_unmatched，绝不按左右位置猜极性；解不出属高危项（review high）且该器件不写入工程。同一几何响应里的 fullBBox/bodyBBox 写入 item.symbol_bbox（{x1,y1,x2,y2}，10 mil 单位，相对锚点），仅用于 plan_placement 的居中与重叠避让，绝不用于引脚号或极性判断。
6. 证据：检索与几何查询各一次 invoke，代码文件与信封摘要写入 --evidence-dir（默认 <out 目录>/symbol_api_evidence，run_case 传 <out>/evidence/symbol_api）。

候选结果中的 supplierId、uuid、name、footprint 原样保留，来自真实响应；查询失败返回空绑定并把 degraded 设为 true。禁止任何形式的料号编造：脚本不生成占位供应商编号，不把符号名当料号，不把示例值写进生产数据。未选中候选时 chosen_candidate 保持 null，由人工在 EDA 中选择。
