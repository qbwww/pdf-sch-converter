# 赛事提交说明

赛道为 AI Agent 赛道，话题标签为 #嘉立创EDA AI生态热身赛，README 顶部与底部各出现一次。公开仓库只放赛事要求提交的技能文件、脚本、判定资料、受控样例、测试与证据，立项与开发过程留在本地工作区。

## 赛事项落点

| 编号 | 内容 | 落点 |
|---|---|---|
| A1 | 仓库与项目说明 | 公开仓库 README.md |
| A2 | 连续提交轨迹 | 公开仓库真实 commit 记录 |
| A3 | 技能包结构 | SKILL.md、scripts 目录、references 目录 |
| A4 | 可复现测试案例 | case01 至 case03 与范围外、硬失败共五例 |
| A5 | 多模型验证 | 生产兜底证据与 force-llm 对比证据，见 B11 |
| A6 | 演示视频 | 需本机录制，脚本要点见下 |
| A7 | 话题标签 | README 顶部与底部 |
| A8 | 赛道声明 | README 首段 |
| A9 | 官方提示词实践 | 待用户实测回填 |

## 验收项增量

B8 全自动路径可验证：范围内三个案例端到端零人工干预，证据里 human_actions 为空数组；空校对清单只是必要非充分条件。B9 适用范围可检验：13 项机器判定与损坏 PDF 的退出码 2 负向案例。B10 降级透明性：范围外案例校对清单非空且汇总标 false。B11 模型接入与可复现性：五条合取全部满足才 pass。

B3 符号准确率的分母是 case01 至 case03 累计元件数，约 8 至 10。在该样本量下不低于 95% 等价于符号类别必须全对，不得写成容忍 1 个错误。

## A5 证据六要素

每次模型运行保存：模型名称与版本（取自 API 响应）、测试样例、预期结果、运行命令、原始响应、prompt hash。补充实际结果、退出码与与人工标注的差异。生产兜底证据放 evidence/llm/，force-llm 诊断证据放 evidence/a5/，两处互不覆盖。

## 演示视频要点

零到二十秒说明身份、赛道、话题与诚实边界；二十到六十秒现场探测本机能力，说明命令现场发现；一到两分半跑通范围内案例并展示中间数据；两分半到三分半展示可编辑原理图画面，这是可编辑工程的核心证据；三分半到四分十五展示回读报告与校对清单如何人工确认；四分十五到五点零零展示第二模型对比与限制复述。

## 诚实纪律

不把降级结果写成全自动通过；不把 ir-only 或 standard-json 说成已生成可编辑工程；不把 write_ok 当成 b2_pass（b2_pass 只读 verify_report.json）；不把空校对清单单独当作正确性证明；不编造模型响应、料号或实测结论。未实测项一律标注待实测。

## 退出码与证据落点（0.2.0）

退出码 0 成功（含软降级）、2 文件级硬失败、3 后端不可用、4 接口或超时、5 design_ir 字段约定违规或程序异常（fatal，终止自动链）。证据按来源分开：evidence/case01_live 为真机 cli-source 链路（含 <run_id>_cli/netlist_protel2.txt 与 evidence/cli 信封摘要）、evidence/case01_simple_rc 至 case03_ic_decouple 为离线夹具回归、evidence/case02b_prefix_conflict 与 evidence/bad_scope.json 为负向、evidence/a5 为 force-llm 占位记录（未产生真实模型判定）、evidence/real_client_probe 为真机探测结论。证据文件不得出现盘符、安装路径或 URL。

run_case 的 `--collect` 汇总规则：同一案例同时存在真机目录 `<case>_live`（或 `<caseNN>_live`）与离线目录 `<case>` 时取真机目录为主证据，按目录名优选，不按通过与否筛选。selftest 的夹具回归固定 standard-json 并显式 `--offline`（LCEDA_PRO_CLI 指向不存在路径），不打开客户端会话。
