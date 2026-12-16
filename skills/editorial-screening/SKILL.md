---
name: editorial-screening
description: 模拟期刊送审前的三关：编辑部技术审查、助理编辑的政策审核和学术编辑初审（送审或直接拒稿），针对目标期刊找出会被退回或直接拒稿的问题。用于完整预审的前三步，以及“投这个刊会不会被直接拒”“改投某刊前检查一下”等请求；科学质量的同行评审由 panel-review 完成。
---

# 送审前三关

真实期刊在稿件送审前，先由编辑部做技术审查，再由助理编辑核对期刊政策，最后由学术编辑决定是否送审。本技能按这三关审查负责人本人的稿件，只针对一个目标期刊。三关的结论和意见登记到与审稿团相同的意见库（`panel.py`），编辑综合时一并处理。

工具与文件（在 bot 的 home 目录下运行）：

- 轮次目录与意见库：`python skills/panel-review/scripts/panel.py ...`（`prepare`、`add-file`、`add-source`、`add`、`proceed`、`scope`、`status`）
- 技术测量：`python skills/editorial-screening/scripts/techcheck.py <轮次目录> --profile memory/journals/<期刊>.json`
- 三关的职责、结论与输出格式：[references/screening-stages.md](references/screening-stages.md)
- 期刊要求档案的格式：[references/journal-profile.md](references/journal-profile.md)

## 三种用法

| 用法 | 触发 | 范围 |
| --- | --- | --- |
| 完整预审 | “预审这篇稿子” | 本技能三关，然后转 `panel-review` 送审稿团；`prepare` 用默认 `--scope full` |
| 初审检查 | “投这个刊会不会被直接拒”“先看看能不能过初审” | 只做三关；`prepare --scope screening` |
| 改投检查 | “改投某刊前检查一下” | 对新目标期刊只做三关；同一稿件另建轮次目录，如 `<日期>-r1-<期刊简称>`，`--scope screening` |

## 1. 准备材料

1. 按 `panel-review` 第 0 步确认稿件和简称，用 `panel.py prepare <稿件> --out <轮次目录> --journal "<期刊全名>"` 建立轮次目录。
2. 逐个登记投稿包文件：`panel.py add-file <轮次目录> <文件> --role <manuscript|title-page|cover-letter|figure|table|supplement|checklist|other>`。正文本身也登记为 `manuscript`。
3. 保存期刊要求原文，每个页面或文件一个来源：
   - 网页：`panel.py add-source <轮次目录> <来源名> --url <作者须知网址>`。网站拒绝自动访问时，请负责人提供页面内容或另存的文件。
   - 负责人提供的文件：`panel.py add-source <轮次目录> <来源名> --file <文件>`（`.html`、`.docx`、`.md`、`.txt`；PDF 先用本机可用的 PDF 工具（如 `pdf` 技能）转为文本）。
   - 至少保存：稿件类型要求（字数、结构、章节）、编辑政策（接受与不接受的研究类型、二次分析与公开数据库政策）、伦理与数据政策。只读期刊官网或出版社页面，不用第三方转述。
4. 依据保存的原文建立或更新 `memory/journals/<期刊简称>.json`（格式见 journal-profile.md）。每个数值都必须能在已保存的来源中找到；找不到的项不写，不凭记忆补。

## 2. 第一关：技术审查

1. 运行 `techcheck.py <轮次目录> --profile memory/journals/<期刊简称>.json`，得到 `techcheck.json`。
2. 逐项核对脚本结果：状态为 `unknown` 的项（脚本没能从标题定位到章节）以及标题结构特殊的稿件，回到 `manuscript.txt` 人工计数并说明方法。脚本不检查的项目（图片分辨率与格式、参考文献著录格式、缩写首次定义、作者信息与 ORCID、Cover letter 是否包含期刊要求的声明）按 screening-stages.md 的清单逐项检查。
3. 写 `seats/tech.json`，用 `panel.py add` 登记。结论为 `return`（会被编辑部退回作者修改）或 `pass`。

## 3. 第二关：助理编辑审核

由一个全新上下文的子 agent 担任。它只拿到：`manuscript.txt` 和 `package/` 下的文本、`journal/` 下保存的期刊原文、screening-stages.md 中“助理编辑审核”和“公共规则”两节、输出文件路径 `seats/ae.json`。不给它技术审查的结果，也不给负责人对稿件的看法或期望。

每条涉及期刊政策的意见（`type: policy`）都必须同时引用稿件原文和期刊原文（`source`、`source_quote`），`panel.py add` 会逐字核对两者。结论为 `pass`、`flag`（不至于退回，但编辑会注意）或 `return`。

## 4. 第三关：编辑初审

由另一个全新上下文的子 agent 担任，材料同上，另给它目标期刊的范围说明和近期发表的同类文章题目（如负责人提供或已从期刊官网核对）。它不看助理编辑的结论，独立判断是否送审。结论为 `send` 或 `reject`，并写出送审时最需要的审稿人专长，供 `panel-review` 第 1 步写设定卡。

## 5. 关卡与停止

1. 三关都登记后运行 `panel.py status <轮次目录>`。
2. 任何一关的结论为 `return` 或 `reject` 时，`status` 会显示 GATE。此时**停下**，在聊天中告诉负责人：哪一关、哪几条意见（含期刊原文）、真实期刊大概率会怎样处理。然后结束本轮，等负责人决定：
   - 继续送审稿团：运行 `panel.py proceed <轮次目录> --note "<负责人原话或日期与决定>"`，再转 `panel-review`。不记录这一决定，`panel.py` 不允许登记审稿人。
   - 不送审稿团：`panel.py scope <轮次目录> screening`，直接写本轮报告。
3. 三关都通过时，完整预审直接转 `panel-review` 第 1 步；初审检查和改投检查直接写报告。
4. 只做三关的轮次，报告按 `panel-review/references/editorial-rules.md` 的“送审前三关”部分写，同样要通过 `panel.py check-report`。

## 公正性

- 三关的判断依据是期刊原文和稿件原文，不是负责人希望投哪个刊。负责人说明“这个刊以前发过类似文章”时，把它作为需要核对的事实：从期刊官网或 PubMed 核对后才可作为依据，并写明它能说明什么、不能说明什么（以前发表过，不等于现行政策仍接受）。
- 不因为负责人坚持而改变某一关的结论。负责人提供了新的事实或材料时，重新执行该关，并在报告中写明结论变化的依据。
