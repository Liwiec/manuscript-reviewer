# 期刊要求档案

每个目标期刊（按稿件类型）一个档案，供 `techcheck.py` 读取，同时作为该刊要求的长期记录。

- `memory/journals/<期刊简称>.json`：机器可读的数值与清单。
- `memory/journals/<期刊简称>.md`：文字说明、政策条款要点、查阅日期和来源网址。

两者只记录从期刊官网或负责人提供的期刊文件中核对过的内容。来源在本轮目录的 `journal/` 下保存原文；档案中的每个数值都要能在其中找到。

## JSON 字段

所有字段都可省略；省略或为 `null` 表示期刊未规定，`techcheck.py` 只报告测量值。

```json
{
  "journal": "BMC Endocrine Disorders",
  "article_type": "Research article",
  "checked": "2026-12-14",
  "sources": ["https://link.springer.com/journal/12902/submission-guidelines/research-article"],
  "abstract_max_words": 350,
  "abstract_headings": ["Background", "Methods", "Results", "Conclusions"],
  "keywords": {"min": 3, "max": 10},
  "main_text_max_words": null,
  "references_max": null,
  "display_items_max": null,
  "required_sections": [
    "Ethics approval and consent to participate",
    "Consent for publication",
    "Availability of data and materials",
    "Competing interests",
    "Funding",
    "Authors' contributions"
  ],
  "required_files": ["manuscript", "cover-letter"]
}
```

- `required_sections`：按期刊原文的章节标题写，`techcheck.py` 查找以该标题开头的短段落。
- `required_files`：取值同 `panel.py add-file --role`。
- 上例中的章节和文件仅示意字段写法；实际档案只写期刊原文中能找到的要求。

## 更新规则

- 查阅日期超过 6 个月，或用于判断是否会被直接拒稿时，重新保存期刊原文并核对档案。
- 与旧档案不同时直接更新，并在 `.md` 中注明变更日期和内容，不并列保留两种说法。
- 期刊对不同稿件类型要求不同时，分别建档，如 `bmc-endo-research-article.json`。

## techcheck.py 的局限

- 章节靠标题识别。结构化摘要没有 `Keywords` 段、且摘要小标题与正文标题同名时，摘要和正文的边界可能识别错误；结果中 `located` 给出了识别到的段落范围，核对后再采用。
- 正文字数不计表格行，计入图表题注；期刊对计数范围另有规定时人工调整。
- 中文按每个汉字计 1 字，英文按单词计；“12,480”计为 1 个词。
