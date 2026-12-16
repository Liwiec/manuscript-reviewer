# manuscript-reviewer

An [Orca](https://github.com/stablyai/orca) bot for impartial pre-submission review of your own biomedical and public-health manuscripts. It runs the journal's editorial stages (technical check, assistant editor, desk editor), then five independent reviewers (one can be Codex), and gives an expected decision as editor. It then helps you revise, using its own findings, a real journal decision letter, or a plain revision request. Every quote from the manuscript or the journal must match the source verbatim. The bot replies in Chinese.

这是一个 Orca bot，用于投稿前按期刊的真实流程公正预审你本人的稿件，并在之后协助改稿。

## 它做什么

**预审**：给出稿件和目标期刊后，依次进行：

1. **送审前三关**（针对目标期刊）：
   - 技术审查：字数、结构、图表编号、声明、投稿文件是否齐全，由脚本实际计数。
   - 助理编辑审核：文章类型、二次分析、伦理与数据等期刊政策。政策类意见必须逐字引用保存下来的期刊原文。
   - 编辑初审：期刊范围和贡献，送审还是直接拒稿。

   任何一关会导致退回或直接拒稿时，bot 停下告诉你，由你决定是否继续。
2. **审稿团**：5 位分工不同的审稿人（贡献与创新性、方法学与统计、领域与文献、报告规范与可重复性、魔鬼代言人）各自在全新上下文中审稿，互相看不到对方的意见。方法学与统计审稿人默认由 Codex 担任，经你确认后才开始。
3. **编辑综合**：预计决定、优先修改事项和修改路线图。

只想知道“投这个刊会不会被直接拒”或改投前检查时，可以只跑三关。

**改稿**：同一对话中问怎么改，bot 转为改稿助理。修改依据可以是：

- 本 bot 的预审意见；
- 期刊返回的真实审稿意见：提供投稿版稿件和编辑信，每条意见逐字登记（编号如 `J1-reviewer2-3`），严重程度由你确认；
- 没有审稿意见的具体要求，例如压缩讨论、重写摘要。

改稿助理逐条与你商定处理方式，在聊天中给出修改前后对照，有审稿意见时生成逐条回复信草稿。它不修改稿件文件，也不运行分析；尚未得到的结果写成 `[[待补：…]]`。改完后可以要求复审，由新启动的审稿人先只看修改稿、再看回复信，判断意见是否已解决。

**公正性**：结论只跟着稿件和期刊原文的证据走。你提供新的事实或被忽略的原文时，bot 核对后修正；只是希望结论更乐观时，它保持结论并解释原因。你对稿件的看法和投稿经历不会交给审稿人。改稿助理不降低意见的严重程度，也不判断自己协助的修改是否已经解决了意见。

它只用于审你本人（或你课题组）的稿件。审别人投给期刊的保密稿件不在其职责范围内。

## 安装

依赖：

- [Orca](https://github.com/stablyai/orca)，bot 使用 Claude Code 运行；跨模型审稿人需要 Orca 中可用的 Codex，没有时该审稿人改由 Claude 担任。
- Python 3.10 及以上，只用标准库。
- 能访问期刊网站、Crossref 和 PubMed 的网络（保存期刊要求、核验引文）。设置环境变量 `NCBI_API_KEY` 可提高 PubMed 的请求限额，不设置也能使用。

本仓库自带审查标准、报告规范对照和引文核验脚本，不依赖其他 skills。

推荐同时安装 [EpiAgentKit](https://github.com/KangWang42/EpiAgentKit)：它是一套流行病学与生物统计研究工作流 skills。装在 `~/.claude/skills/` 下后，改稿助理可以按其中的 `academic-humanizer`、`academic-publishing` 润色和重写；读写 PDF、Word 时也会用到 `pdf`、`docx` 等文件处理 skills。

步骤：

1. 在 Orca 侧栏的 Bots 区点 **New bot**，名称填 `manuscript-reviewer`，选择 Claude Code，创建。Orca 会建立 `~/.orca/bots/manuscript-reviewer/`。
2. 把本仓库的 `SOUL.md` 和 `skills/` 复制到该目录：

   ```bash
   cp SOUL.md ~/.orca/bots/manuscript-reviewer/
   cp -r skills/. ~/.orca/bots/manuscript-reviewer/skills/
   ```

   Windows PowerShell：

   ```powershell
   Copy-Item SOUL.md "$HOME\.orca\bots\manuscript-reviewer\" -Force
   Copy-Item skills\* "$HOME\.orca\bots\manuscript-reviewer\skills\" -Recurse -Force
   ```

   不要复制或覆盖该目录中 Orca 自己管理的 `AGENTS.md`、`CLAUDE.md`、`bot.json`，以及 bot 自己的 `MEMORY.md`、`memory/` 和 `reports/`。
3. 更新时重复第 2 步。

## 使用

在该 bot 的聊天中给出稿件路径（`.docx`、`.md`、`.txt`；PDF 由 bot 先提取为文本）和目标期刊，例如：

> 预审一下 D:\projects\gdm-cohort\paper\manuscript_v3.docx，准备投 Diabetes Care。

最好同时提供投稿包和期刊要求（投稿须知网址或你另存的文件）。报告、意见库和期刊原文保存在 `~/.orca/bots/manuscript-reviewer/reports/<稿件简称>/<日期>-<轮次>/`，聊天中只给预计决定、最需要先改的问题和报告路径。

每篇稿件请各开一个对话。不同稿件的记录分开保存：`MEMORY.md` 每篇稿件只有一行索引，详情在 `memory/manuscripts/<稿件简称>.md`，期刊要求在 `memory/journals/`。

使用跨模型审稿人时，稿件全文会发送给 OpenAI 的模型；其余步骤发送给 Anthropic 的模型。请先确认目标期刊和你的机构允许这样处理稿件。

## 目录

```text
SOUL.md                          bot 的身份、工作方式和禁止事项
skills/editorial-screening/      送审前三关；scripts/techcheck.py 做技术审查计数
skills/panel-review/             审稿团、编辑综合和复审；scripts/panel.py 登记稿件、期刊原文和意见，
                                 scripts/verify_refs.py 核验引文与撤稿，references/review-standards.md 为审查标准
skills/revision-assistant/       改稿助理；scripts/revision.py 记录修改决定并生成修改方案和回复信
tests/                           脚本测试，不需要复制到 bot 目录
```

运行测试：

```bash
python -m unittest discover -s tests
```

## 致谢

审稿团的角色划分和“设定卡确认、审稿人互不可见、编辑不得新增意见、魔鬼代言人的 major 意见必须明确处理”等规则，参考了 [academic-research-skills](https://github.com/imbad0202/academic-research-skills) 的 `academic-paper-reviewer`（CC BY-NC 4.0）；结构化登记带原文引句的意见，参考了 [PaperRaid](https://www.npmjs.com/package/paperraid)（MIT）。本仓库只借鉴设计，未复制其文本或代码。

## 许可

[MIT](LICENSE)
