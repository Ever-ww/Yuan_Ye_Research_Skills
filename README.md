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

默认从 research、academic、science 主题和相关关键词分批检索公开仓库，按提交与路径识别 SKILL.md。每轮优先推进待处理候选，轮询一部分历史来源，逐步补齐简介。限流、检索可见范围、文件大小及时间窗口会影响覆盖率。不可用来源保留旧记录，目录无需等候全部仓库刷新才可使用。

## 本地运行

使用 Python 3.10 或更高版本，无需额外依赖。在仓库根目录执行下列命令。第一条只运行离线测试，第二条只检查精选仓库，第三条执行常规采集。

```sh
python -B -m unittest discover -s tests
python -B collect.py --anonymous --seed-only --limit 6
python -B collect.py
```

本机匿名采集受 GitHub 匿名额度约束。`--anonymous` 会忽略环境中的 GITHUB_TOKEN。指定 `--data-dir` 可将实验数据与发布目录分开。采集器仅从 GitHub 官方 API 获取公开数据，不签出或执行候选仓库代码。

## 参考

参考 [Skills Atlas](https://github.com/devohmycode/skills-atlas) 的离线目录分发方式，使用 GitHub 官方[仓库检索](https://docs.github.com/en/rest/search/search)、[Git 树](https://docs.github.com/en/rest/git/trees)和[临时令牌](https://docs.github.com/en/actions/concepts/security/github_token)。
精选来源包括 [Academic Research](https://github.com/Imbad0202/academic-research-skills)、[TikZ Scientific Figures](https://github.com/PM-Shawn/tikz-scientific-figures)、[K-Dense Scientific Agent Skills](https://github.com/K-Dense-AI/scientific-agent-skills)、[Orchestra Research AI Research Skills](https://github.com/Orchestra-Research/AI-Research-SKILLs)、[IEEE LaTeX Writer](https://github.com/Listen-Sun/ieee-latex-writer) 和 [LaTeX Paper Writer](https://github.com/xu0106/latex-paper-writer-skill)。
