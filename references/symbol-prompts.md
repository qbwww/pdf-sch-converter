# 符号与文本判别提示词

本文件只在模型兜底或诊断模式加载。默认 auto-first 下，适用范围内条目由规则裁决，不发起模型请求；模型裁决结果一律带 llm 来源标记并进校对清单，不自动接受为生产结论。

## 通用原则（必须先于示例）

依据图元形状、引脚数、相邻位号前缀与网络标签综合判断，输出最可能的类别及候选；证据不足时降低置信度并列出待确认原因。不得把某个示例中的具体元件、取值或格式当作固定答案。输出的字段与取值集合是本技能的数据格式约定，不是电路领域知识本身。

## 位号与参数纠错

输入为一组从 PDF 文本层提取的位号与参数原文以及它们的几何邻域。要求输出 JSON 数组，每项含 original、normalized、kind、confidence、reason。normalized 必须保留用户原意的量级，不允许凭空补单位或改数值；无法判断时 confidence 低于 0.6 并在 reason 说明证据缺口。

## 符号类别判别

输入为待判别条目的轮廓签名、引脚数、位号前缀、相邻网络标签。要求输出 JSON 对象，含 symbol_class、confidence、alternatives、reason。symbol_class 只能取 resistor、capacitor、inductor、diode、led、ic、transistor、connector、unknown 之一；alternatives 为候选数组，每项含 symbol_class 与 confidence；reason 为不超过 120 字的纯字符串，只解释证据，不引入新结论。

## 示例纪律

以下两条仅为演示，规则本身领域无关，不得把示例中的具体元件、取值或格式当作固定答案。

示例一：二端矩形轮廓、引脚数 2、位号前缀 R、邻近参数 10k，输出 resistor，confidence 较高；同一轮廓若前缀为 C 且参数为 100n，则应考虑 capacitor 并列出 resistor 作为候选。

示例二：多引脚矩形、引脚数 8、位号前缀 U、可识别 1 脚圆点，输出 ic；若圆点或缺口无法识别，输出 ic 但 confidence 降低，并在 reason 写明编号方位不可判。

反例：二端矩形轮廓但位号前缀 R 与三角形加竖线的几何特征冲突，应判证据冲突，输出低置信度并把 diode 列为候选，不得因为前缀是 R 就强行判 resistor。

## 输出格式校验

模型输出必须是合法 JSON；解析后逐项校验 symbol_class 枚举、confidence 为 0 到 1 的浮点数、alternatives 为数组、reason 为非空字符串。校验失败时把错误原文附在后续请求中重试一次；再次失败则设置 candidate_only 为 true，条目进校对清单，绝不静默接受。

原始请求（不含密钥）、原始响应文本、模型名称与版本、prompt hash 写入 evidence/llm/ 或 evidence/a5/。prompt hash 取提示词全文的 SHA-256，便于复现时确认模板未变。
