# 最小符号表与库查询

本项目只输出可编辑原理图，不需要封装与立创编号。默认路径使用随包自带的符号表，零网络请求、零 BETA 接口调用；只有用户显式指定料号或封装时才查询库，查不到返回空列表并进校对清单。

## 符号表结构

符号表位于 references 目录下的 symbol-table.json，不计入 Markdown 篇数预算。顶层含 table_version、rule_version、prefix_class_map、outline_class_map、symbols。symbols 每项含 symbol_class、pin_count、symbol_key、symbol_name、pin_geometry_template、pin_numbering_rule、outline_signature。

最小覆盖范围：resistor、capacitor、inductor、diode、led 各 2 脚；ic 覆盖 6、8、14、16 脚；transistor 3 脚；connector 覆盖 2、3、4 脚。

pin_numbering_rule 必须写明编号方位约定。二端元件按水平方向从 1 到 2；集成电路以 1 脚圆点或缺口为起点，逆时针方向编号；连接器从标记端起顺序编号。读不出编号方位的集成电路判为超出范围，软降级进校对清单，因为网络一致性无法保障。

## 前缀映射

R 到 resistor，C 到 capacitor，L 到 inductor，D 到 diode，LED 到 led，U 到 ic，Q 到 transistor，J 与 P 到 connector。前缀归一大写后匹配。前缀类别与几何类别不一致即为冲突，超出适用范围，交模型兜底。

## 几何类别映射

矩形二端为 resistor；平行板为 capacitor；线圈片段为 inductor；三角形加竖线为 diode；二极管加双箭头为 led；多引脚矩形为 ic；三端带基线条为 transistor；插座形为 connector。轮廓签名由几何归一脚本生成，只作为候选信号写入 raw 与 geometry 数据，不在装配阶段当作唯一裁决。

## 库查询纪律

仅在 --require-supplier-id 启用时切到 api 模式。查询前必须通过客户端运行时文档发现接口签名，禁止按记忆拼参数。候选结果中的 supplierId、uuid、name、footprint 原样保留，来自真实响应；查询失败返回空列表并把 degraded 设为 true。

禁止任何形式的料号编造：脚本不生成占位供应商编号，不把符号名当料号，不把示例值写进生产数据。未选中候选时 chosen_candidate 保持 null，由人工在 EDA 中选择。
