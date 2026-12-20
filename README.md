# YY Research Skills

[![Refresh public research skills](https://github.com/Ever-ww/Yuan_Ye_Research_Skills/actions/workflows/sync.yml/badge.svg)](https://github.com/Ever-ww/Yuan_Ye_Research_Skills/actions/workflows/sync.yml)

这是 YY-Research 科研技能广场的公共目录。用户可以在 YY 的「设置 → Skills → 公共技能索引」中填写 `Ever-ww/Yuan_Ye_Research_Skills`，保存后点击「同步公共索引」。普通浏览和本地搜索无需个人 Token。

## 发布内容

- [manifest.json](data/manifest.json) 记录格式版本、生成时间、技能数、压缩大小和 SHA-256。
- [catalog.json.gz](data/catalog.json.gz) 只含公开仓库和技能元数据。解压为 UTF-8 JSON，根字段为 `schema`、`generatedAt`、`repos`。每个仓库记录来源、分支、提交、许可证、更新日期、Star、Fork、主题及技能目录。客户端只在校验通过后更新本机索引。
- [state.json](data/state.json) 保存采集游标和待处理的公开仓库，客户端无需下载。
- 这里不托管第三方技能包、论文或用户笔记。预览和下载来自原作者仓库。第三方技能的许可和使用条件以各自上游说明为准。收录不代表安全背书。

## 自动更新

[GitHub Actions](.github/workflows/sync.yml) 每天在 UTC 18:17（北京时间次日 02:17）安排运行，也可在 Actions 页手动触发。实际运行时间可能有延迟。采集任务使用内置的只读 `GITHUB_TOKEN`。发布任务仅将三个数据文件提交到 main 分支，无变化时不提交。无需在仓库中添加个人密钥。

默认每轮最多检查 **300 个仓库**，其中最多约五分之一的名额用于轮询旧仓库，待处理新仓库较少时用空余名额刷新更多旧仓库。采集器轮换 35 组中英文查询，包括科研、文献综述、论文写作、LaTeX、引文、绘图、实验设计、统计分析和面向智能体的技能。每轮最多检索 18 页，跨主题交替取候选，按仓库去重。近期确认不含可用技能的仓库会在有新推送后重新检查。

优先核实是否有符合要求的 `SKILL.md`，然后用剩余额度逐仓轮换读取真实的名称与简介。每仓每轮最多读取 10 份，未完成部分留待后续轮询。每轮设置 12 分钟和 930 次请求的本地预算，还会按 GitHub 回报的可用额度提前停止。无令牌时降为最多 48 次请求、6 页搜索和每仓 2 份简介。检查数量不等于新增收录数量。限流、检索可见范围、文件大小及时间窗口都会影响实际结果。已有有效快照时，即使本轮只能推进检索游标或候选队列，也会保留采集进度和上一版目录。

新候选优先检查仓库名或主题中明确提到科研及技能的项目，同时为排队最久的候选保留约四分之一的检查名额。未入选的候选保留到后续批次。运行日志分别报告新增技能包、移除的包、没有符合条件的技能文件及暂时不可用的仓库数量。

## 本地运行

使用 Python 3.10 或更高版本，无需额外依赖。在仓库根目录执行下列命令。第一条只运行离线测试，第二条只检查精选仓库，第三条执行常规采集。

```sh
python -B -m unittest discover -s tests
python -B collect.py --anonymous --seed-only --limit 6
python -B collect.py
```

本机匿名采集受 GitHub 匿名额度约束。`--anonymous` 会忽略环境中的 GITHUB_TOKEN。指定 `--data-dir` 可将实验数据与发布目录分开。可通过 `--limit` 指定 1 至 500 的检查上限，仍受请求和时间预算约束。采集器仅从 GitHub 官方 API 获取公开数据，不签出或执行候选仓库代码。

## 参考

参考 [Skills Atlas](https://github.com/devohmycode/skills-atlas) 的离线目录分发方式，使用 GitHub 官方[仓库检索](https://docs.github.com/en/rest/search/search)、[Git 树](https://docs.github.com/en/rest/git/trees)和[临时令牌](https://docs.github.com/en/actions/concepts/security/github_token)。
精选来源包括 [Academic Research](https://github.com/Imbad0202/academic-research-skills)、[TikZ Scientific Figures](https://github.com/PM-Shawn/tikz-scientific-figures)、[K-Dense Scientific Agent Skills](https://github.com/K-Dense-AI/scientific-agent-skills)、[Orchestra Research AI Research Skills](https://github.com/Orchestra-Research/AI-Research-SKILLs)、[IEEE LaTeX Writer](https://github.com/Listen-Sun/ieee-latex-writer) 和 [LaTeX Paper Writer](https://github.com/xu0106/latex-paper-writer-skill)。
