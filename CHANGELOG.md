# 变更说明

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
