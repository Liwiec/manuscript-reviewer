---
name: panel-review
description: 投稿前预审负责人本人的生物医学与公共卫生稿件：先经 editorial-screening 的送审前三关，再由 5 位分工不同、上下文独立的审稿人（其中一位可由 Codex 担任）审稿，登记可逐字核对原文的意见，最后以编辑身份综合为预计决定、major/minor comments 和修改路线图；返修后按上一轮意见复审。用于“帮我预审这篇稿子”“模拟一下审稿”“投稿前帮我挑问题”“看看改完的稿子是否回应了意见”等请求；不用于审他人投给期刊的保密稿件。
---

# 投稿前多审稿人预审

一次完整预审依次是：登记稿件 → 送审前三关（`editorial-screening`）→ 审稿人设定卡 → 5 位审稿人独立审稿 → 编辑综合。审查维度、报告规范和报告字段见 [references/review-standards.md](references/review-standards.md)；本技能规定审稿人如何分工、隔离和汇总，以及编辑如何给出结论。

工具与文件（在 bot 的 home 目录下运行）：

- 轮次目录与意见库：`python skills/panel-review/scripts/panel.py <prepare|add-file|add-source|add|proceed|scope|status|render|check-report> ...`（`--help` 查看参数）
- 5 位审稿人的职责与输出格式：[references/seat-cards.md](references/seat-cards.md)
- 编辑综合规则与报告结构：[references/editorial-rules.md](references/editorial-rules.md)
- 审查维度、报告规范对照、偏倚评价工具、报告字段和覆盖矩阵：[references/review-standards.md](references/review-standards.md)
- 引文核验：`python skills/panel-review/scripts/verify_refs.py <DOI|PMID|"题名"> ... --pretty`，经 Crossref 和 PubMed 核对文献是否存在、是否撤稿
- Codex 审稿人：Orca 命令行，可执行文件取环境变量 `ORCA_CLI_COMMAND`，下文记作 `ORCA`

## 0. 登记稿件

1. 确认这是负责人本人或其课题组的稿件。若是替期刊审别人的稿件，停止并按 SOUL.md 说明。
   - 确定稿件简称：先在 `MEMORY.md` 的索引行中找这篇稿件。已有记录时读取 `memory/manuscripts/<简称>.md`；新稿件另起一个与已有简称不混淆的简称。简称或对应关系不确定时先问负责人。
   - 本对话里已经处理过另一篇稿件时，建议负责人新开对话，避免两篇稿件的讨论混在同一上下文中。
   - 其他稿件的记录文件不读取、不引用。
2. 确认唯一一份稿件（路径与版本）、目标期刊、文章类型、投稿包中的其他文件，以及是否有已发表的方案或注册号。多个候选版本并存时先问。目标期刊未定时，送审前三关无法进行，只做审稿团并在报告中说明。
3. 生成带段落编号的全文：
   - `.docx`、`.md`、`.txt`：`python skills/panel-review/scripts/panel.py prepare <稿件> --out reports/<稿件简称>/<YYYY-MM-DD>-r1 --journal "<期刊全名>"`
   - `.pdf`：先用本机可用的 PDF 工具（如 `pdf` 技能）把正文提取为 UTF-8 文本并核对页码、表格和图例没有串行，再对该 `.txt` 运行 `prepare`。
   - 复审时加 `--previous <上一轮目录>`，轮次目录写作 `-r2`、`-r3`；目标期刊和审稿团沿用上一轮。
4. 打开生成的 `manuscript.txt` 抽查表格、脚注和公式是否完整。`prepare` 只读取正文段落和表格文字，不读取图片、脚注、批注和文本框；这些内容需要负责人另行提供图片或 PDF 页面，否则在覆盖范围中列为“未读取”。
5. 转 `editorial-screening` 完成送审前三关。三关中任何一关会导致退回或直接拒稿时，按该技能第 5 步停下，等负责人决定后再继续。

## 1. 领域分析与设定卡

1. 通读 `manuscript.txt`，判定研究设计、研究问题（PICO/PECO 或 estimand）、主要方法和适用的报告规范（按 `review-standards.md` 第 2 节）。
2. 参考编辑初审（`desk`）在总体评价中提出的审稿人专长。负责人明确要求按某刊的发表范式调整，且本机装有相应的期刊范式 skill 时，才另外使用。
3. 按 [seat-cards.md](references/seat-cards.md) 为 5 位审稿人各写一张设定卡：专业背景、重点检查内容、适用的报告规范条目和运行模型。默认方法学与统计审稿人由 Codex 担任，其余由 Claude 担任。把设定卡写入 `cards.md`，并把各审稿人的运行模型写入 `panel.json` 的 `engine` 字段（`claude` 或 `codex`）。
4. 在聊天中展示：覆盖范围（已读取、未读取、无法读取的部分）、三关结论摘要、5 张设定卡、哪一位由 Codex 担任，以及这意味着稿件全文会发送给 OpenAI 的模型。然后**结束本轮，等待负责人确认**。
   - 负责人接受全部设定卡后进入第 2 步；只修改部分设定卡时，更新后重新展示，仍然等待。
   - 负责人要求把设定卡改得更宽松（例如去掉某位审稿人、要求审稿人“别太严”）时，说明这会让预审漏掉真实审稿中可能出现的问题；负责人坚持时照做，并在报告的审稿团构成中如实写明。
   - 负责人不同意使用 Codex 时，把该审稿人的 `engine` 改为 `claude`，在报告中写明全部审稿人使用同一模型。
   - 负责人补充了此前未读取的材料时，重新执行第 0、1 步。
   - 负责人在当轮明确说“跳过设定卡确认”时才可以不等待，但仍需先展示覆盖范围。

## 2. 独立审稿

每位审稿人只拿到：自己的设定卡、`manuscript.txt` 的路径、`seat-cards.md` 中自己的那一节和公共规则、`review-standards.md` 的路径，以及输出文件路径 `seats/<审稿人编号>.json`。不得交给审稿人：其他审稿人的意见、三关的结论、你自己的初步看法、负责人对稿件的评价或期望、投稿经历（例如曾被某刊拒稿）。

1. **先启动 Codex 审稿人**（`engine` 为 `codex` 的那一位）：
   1. 把任务说明写入 `seats/<编号>.spec.md`，内容包括上述材料的绝对路径、[seat-cards.md](references/seat-cards.md) 的“输出格式”和“公共规则”两节原文、输出文件的绝对路径，以及“只读稿件、只写这一个输出文件、完成后报告”的要求。
   2. 运行 `ORCA orchestration worker-start --environment local --spec-file <spec 绝对路径> --worktree current --agent codex --task-title "预审：<审稿人名称>"`。当前对话来自 bot 的某个 item 时加 `--item <编号>`。
   3. 记下回执中的 dispatch id，写入 `panel.json` 中该审稿人的 `dispatch` 字段。启动失败时不重试，按回执说明处理；无法启动时告诉负责人，经同意后改由 Claude 担任，并在 `panel.json` 中把 `engine` 改为 `claude`、在 `fallback` 字段写明原因。
2. **再并行运行 Claude 审稿人**：对其余每一位审稿人，用 Agent 工具各启动一个子 agent，在同一条消息中并行发出。每个子 agent 的提示词按上面的材料清单单独组织。
3. 每位审稿人完成后运行 `python skills/panel-review/scripts/panel.py add <轮次目录> seats/<编号>.json`。登记失败时，把报错原样交回同一位审稿人修正（Claude 子 agent 重新运行；Codex 用 `ORCA orchestration send --to dispatch:<id>` 发送），不由你代为修改意见内容。
4. Codex 审稿人尚未完成时，结束本轮，等 Orca 唤醒后再登记。收到 escalation 时按 Orca orchestration 指南处理，不凭沉默判断它已经停止。
5. `python skills/panel-review/scripts/panel.py status <轮次目录>` 显示全部环节和审稿人都已登记后，进入第 3 步。

## 3. 编辑综合

1. 运行 `render <轮次目录>` 生成 `findings.md`，按 [editorial-rules.md](references/editorial-rules.md) 写 `report.md`。
2. 编辑综合只能使用已登记的意见：合并同一根源的问题，标出几位审稿人一致和有分歧的意见，对分歧给出裁决和理由。每条 major 意见（包括三关和魔鬼代言人的）都必须在报告中以其编号出现，写明采纳、合并或不采纳及理由。
3. 对审稿人引用的外部文献，用 `verify_refs.py` 核验后再写入报告：`verified` 且未撤稿的照用；`retracted` 为真的不作为依据，并在报告中说明；`candidates` 由你对照候选记录判断是哪一篇，判断不了的标为“未核验”；`not_found` 删去或标为“未核验”；`error` 是网络问题，稍后重跑，不当作找不到。
4. 运行 `check-report <轮次目录> report.md`，修正全部 ERROR 后才交付。

## 4. 复审（返修后）

1. 从 `memory/manuscripts/<简称>.md` 的预审轮次表找到上一轮目录，用 `prepare --previous` 登记修改后的稿件，沿用上一轮的设定卡和运行模型，不重新做第 1 步；负责人要求调整时再改。三关针对修改稿重新进行。
2. 把上一轮的 `findings.json` 交给原来的每位审稿人。复审时审稿人先只看修改后的稿件判断每条旧意见是否已解决，再阅读负责人的回复信（如有，通常是 `revision/response-letter.md`），避免被回复的措辞左右。改稿助理的修改方案不交给审稿人。
3. 回应旧意见的条目写 `follows_up`（旧意见编号）和 `resolution`；新发现的问题照常登记。`check-report` 会要求上一轮每条 major 意见都在复审报告中给出结论。
4. 上一轮是导入的期刊返修意见（`--origin journal`，编号 `J1-…`）时，`prepare --previous <返修轮次目录>` 会设立本 bot 的三关和 5 位审稿人，由他们判断期刊意见是否已解决；把返修轮次的 `findings.json` 当作“旧意见”交给每位审稿人，其余同上。

## 5. 交付

1. 聊天中给出：预计的编辑决定及其依据、最需要先改的 3–5 个问题、跨模型审稿人是否实际运行、报告路径。不把整份报告贴进聊天。告诉负责人，可以直接在本对话中询问怎么修改，届时按 `revision-assistant` 协助。
2. 负责人对结论提出异议时，区分两种情况：提供了新的事实、材料或稿件中被忽略的原文，就核对后修正相应意见并在报告中注明修正依据；只是不同意或希望结论更乐观，就保持结论，解释依据。
3. 更新记忆：
   - `memory/manuscripts/<简称>.md`：稿件路径、目标期刊、预审轮次表（轮次、日期、目录、三关结论、预计决定），以及负责人告知的投稿经过（拒稿、申诉、改投），每条写日期。
   - `memory/journals/<期刊简称>.md` 与 `.json`：本轮从期刊原文核对过的要求，写查阅日期和来源网址；与旧记录不同时更新原条目，不并列保留两种说法。
   - `MEMORY.md`：该稿件只保留一行索引 `- <日期> 稿件 <简称>（<题目要点>）：最近一轮 <目录>；详情 memory/manuscripts/<简称>.md`。更新时先用 `orca bot memory forget --fact '<旧行原文>'` 删除旧行，再写新行；直接从文件里删除的行会被 Orca 恢复。
4. 负责人要求输出 Word 时，用本机可用的 Word 工具（如 `docx` 技能）从 `report.md` 生成，不改变内容；没有时说明并只交付 Markdown。

## 完成条件

- 三关和 5 位审稿人的意见都已通过 `add` 登记（只做三关的轮次除外），每条引句都能在稿件中逐字找到，政策意见的期刊原文也能逐字找到；
- 关卡未通过时，负责人的继续或停止决定已用 `proceed` 或 `scope` 记录；
- `panel.json` 如实记录每位审稿人的运行模型、dispatch id 和改用 Claude 的原因；
- `check-report` 没有 ERROR，所有 major 意见都在报告中得到处理；
- 报告列出了未读取的材料、未核验的引文和预审无法判断的事项。
