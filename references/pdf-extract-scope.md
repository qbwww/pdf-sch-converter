# PDF 提取约定与适用范围判定

本文件定义 raw.json 字段、坐标换算与 13 项适用范围判定的机器判据。判定器为 `../scripts/scope_check.py`，报告名为 scope_report.json。报告中只写判定结果与证据，不写任何让人误以为输入合规的修饰语。

## 提取字段

raw.json 顶层含 schema_version、source、extractor、pages、encrypted、text_spans、vector_paths、image_only、file_checks、page_facts。page_facts 为逐页事实数组 [{page, text_chars, vector_items, image_items, rotated, width, height}]。text_spans 每项含 text、bbox（x0,y0,x1,y1）、size、font、page。vector_paths 每项含 kind（segment / rect / dot / polygon / curve）、points、page、closed、filled。

坐标约定：raw.json 与 geometry.json 一律使用**显示坐标**（原点在页面左上、x 向右、y 向下），带 /Rotate 的页面由提取器先经页面旋转矩阵转成显示坐标再输出，几何归一不再做 Y 翻转；单位为 PDF 点。写入阶段由 `sch_plan.plan_placement` 映射到嘉立创 EDA 原理图坐标系（10 mil 单位、原点在 A4 图框左下、x 向右、**y 向上**、图框 1170×825）：已知页尺寸时等比缩放并居中贴合 A4 图框：`s = min(1170/W, 825/H)`、`ox = (1170 − W·s)/2`、`oy = (825 − H·s)/2`，`x_sch = ox + x_pdf·s`、`y_sch = oy + (H − y_pdf)·s`（PDF 顶部的元件落在原理图高 Y 处，宽高比不变）；未知页尺寸时回落为按页聚类 `x = 100 + (x_pdf − min_x) × 100/72`、`y = 100 + (max_y − y_pdf) × 100/72`。1 PDF 点 = 1/72 英寸 = 100/72 个 10 mil 单位。几何判定的 NC 邻近容差为 1.0 单位（即 10 mil）。

extractor 取值为 pymupdf-版本（如 pymupdf-2.2，支持多页与旋转页）或 stdlib-simple-pdf-v1。后者是 PyMuPDF 缺失时的内置受控解析，只处理单页标准字体与简单矢量算符，不声称通用 PDF 覆盖；多页输入在缺少 PyMuPDF 时按提取能力不足处理并提示安装。

## 多页与密集页

- 多页：geometry_normalize.py 对每个页面独立归一，对象 id 带页前缀（如 p2_c3 / p2_w7），coordinates 与 union-find 连通只在本页内生效，绝不跨页误连。geometry.json 顶层 pages 为页数，dense_pages 为密集页列表，page_sizes 为 `[{page, width, height}]`（PDF 点，取自 raw.file_checks.page_facts），供写入阶段按页贴合 A4 图框对齐布局。
- 密集页：某页文本中位字号缩放系数 k = clamp(median_size/12, 0.25, 1.5) 小于 0.75 时判为密集页（典型为 A3 横向、4–5pt 小字号的 CAD 导出）。该页不做逐引脚几何与网络提取，只产出元件清单：位号、值（同行优先、其次位号下方）、封装（C0402/R0603 等封装 token 只作封装，不当作位号）、前缀推断轮廓签名，pins 为空，pin_geometry 为 unresolved_dense；导线取长度 ≥12k 的线元作为候选，网络标签与结点只作清点。下游 net_build 不为其生成网络，ir_build 为每个密集页产出 high 级 pins 校对项，绝不伪造引脚坐标或连接关系。

## 13 项判定

| ID | 条款 | 数据来源 | 机器判据 | 失败级别 |
|---|---|---|---|---|
| A1 | 1 至 16 页、矢量绘制、每页含嵌入文本层 | PDF 文件 + raw.json | pages 在 1..16，page_facts 逐页 text_chars > 0 且 vector_items > 0，image_only 为 false（无逐页事实时回退为文本算子与矢量算子均大于 0） | 硬失败 |
| A2 | 标准字体，位号与参数可提取 | raw.json | 字体不在转曲或豆腐块黑名单；位号命中位号正则；参数按类别命中分类正则集 | 软降级 |
| A3 | 未加密未损坏 | PDF 文件 + 提取状态 | 文件头与 EOF 完整，无 /Encrypt，提取状态为 ok | 硬失败 |
| B1 | 正交布线、端点对齐网格 | geometry.json | 所有导线段水平或垂直，端点落在 10 单位网格的容差内 | 软降级 |
| B2 | 结点明确、无交叉但不连接 | geometry.json | 交叉点必须有 junction 标记或端点重合 | 软降级 |
| B3 | 全局网显式网络标签 | geometry.json | 电源、地、信号名出现在 netlabels 且绑定到导线 | 软降级 |
| B4 | 无层次图、跨页、总线、离图连接符 | raw.json + geometry.json | 关键字与图元类型黑名单命中数为 0 | 软降级 |
| B5 | 无悬空引脚或显式 NC 约定 | geometry.json | 每引脚连通导线，或 1.0 单位内有显式 NC 文本或标准乘号标记 | 软降级 |
| C1 | 位号前缀标准 | geometry.json | 全部位号归一大写后命中统一位号正则 | 软降级 |
| C2 | 标准符号画法、前缀与几何一致、引脚方位可判 | geometry.json + 符号表 | 前缀类别等于几何类别；IC 必须能读出 1 脚圆点或缺口并按符号表规则编号 | 软降级 |
| C3 | 元件落在最小符号表覆盖内 | symbol-table.json + geometry.json | 每条 class 与 pin_count 组合在表内 | 软降级 |
| C4 | 不指定料号或封装 | 调用参数 | 未启用 require-supplier-id（该参数已移除，恒为通过） | 软降级 |
| D1 | 环境可用 | env.json | cli 为 true（客户端 CLI 可用）；否则自动链降级到 standard-json / ir-only | 环境降级 |

A1 与 A3 任一失败即文件级硬失败，退出码 2，只写 scope_report.json，禁止写 raw.json、geometry.json、design_ir.json 或任何工程目录。其余项失败退出码 0，mode 为 degraded，scope_in 为 false，失败 ID 写入 failed_ids，并生成校对清单条目。scope_report.json 的 env 字段只记录 cli 与 client_version，不再记录 Node 与校验器；file_facts 记录 pages、encrypted、corrupt 与 dense_pages。

## 规则版本常量

规则版本字符串为 scope-rules-v3，范围版本为 v0.3-13。位号正则为 ^(LED|J|P|[RCUDLQ])\d+$，大小写不敏感，输出归一大写。参数分类正则集为：电阻 ^\d+(\.\d+)?[kKmMrR]?$，电容 ^\d+(\.\d+)?[pnuμµ]?[Ff]?$，电感 ^\d+(\.\d+)?[pnuμµm]?[Hh]$。μ 为 U+03BC，µ 为 U+00B5，两个码位都纳入。

正则未命中不是硬失败，写入 needs_review 并软降级；报告 evidence 必须记录规则版本与三个正则原文，便于复现。

## B5 判据细节

每个引脚二选一：存在与引脚端点重合或经 junction 标记的导线；或引脚附近（切比雪夫距离不超过 1.0 单位）有内容为 NC 的文本标记或乘号图元。两种都不满足时该项失败，evidence 写明引脚编号与缺失原因。乘号图元由两条长度小于 3 单位、互相交叉且斜率为正负 1 的线段构成。

## C2 判据细节

前缀映射为 R 电阻、C 电容、L 电感、D 二极管、LED 发光二极管、U 集成电路、Q 三极管、J 与 P 连接器。几何类别由轮廓签名推断：矩形二端为电阻，平行板为电容，线圈片段为电感，三角形加竖线为二极管，二极管加双箭头为发光二极管，多引脚矩形为集成电路，三端带基线条为三极管，插座形为连接器。

前缀类别与几何类别不一致即判冲突，属超出范围，交模型兜底并进校对清单。集成电路还需可识别 1 脚圆点或缺口；符号表每项的 pin_numbering_rule 记录编号方位约定，读不出即判超出范围。
