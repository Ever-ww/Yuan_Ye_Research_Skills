# YY Research Skills

[![Refresh public research skills](https://github.com/Ever-ww/Yuan_Ye_Research_Skills/actions/workflows/sync.yml/badge.svg)](https://github.com/Ever-ww/Yuan_Ye_Research_Skills/actions/workflows/sync.yml)

这是 YY-Research 科研技能广场的公共目录。用户可以在 YY 的「设置 → Skills → 公共技能索引」中填写 `Ever-ww/Yuan_Ye_Research_Skills`，保存后点击「同步公共索引」。普通浏览和本地搜索无需个人 Token。

## 发布内容

- [manifest.json](data/manifest.json) 记录格式版本、生成时间、技能数、压缩大小和 SHA-256。
- [catalog.json.gz](data/catalog.json.gz) 只含公开仓库和技能元数据。解压为 UTF-8 JSON，根字段为 `schema`、`generatedAt`、`repos`。每个仓库记录来源、分支、提交、许可证、更新日期、Star、Fork、主题及技能目录。客户端只在校验通过后更新本机索引。
- [state.json](data/state.json) 保存采集游标和待处理的公开仓库，客户端无需下载。
- 这里不托管第三方技能包、论文或用户笔记。预览和下载来自原作者仓库。第三方技能的许可和使用条件以各自上游说明为准。收录不代表安全背书。

## 科研技能的收录范围

每个仓库只展示一张卡片。`research_scope.py` 按公开元数据做规则筛选，不调用模型。专门科研技能库保留配套技能，标记为 `scope: full`。应用、混合库逐项检查技能名称、末级目录和已有简介，标记为 `scope: research`。没有符合条件的技能时不展示该仓库。测试夹具和示例目录跳过。

导航指向具体技能时，记录对应 `SKILL.md` 路径，只有该路径在仓库的有效提交中存在时才可收录。导航链接、仓库作者名和单个标签都不能单独让整个应用入选。旧目录会在下次采集时重新筛选，同时收缩待补全队列。规则可能遗漏名称和简介不明确的技能。

## 每小时更新

[GitHub Actions](.github/workflows/sync.yml) 按 UTC 每小时第 17 分钟调度，也可手动触发。GitHub 忙时可能延迟。采集步骤使用只读 `GITHUB_TOKEN`，发布步骤仅在 main 分支提交三个数据文件。无需额外服务器或个人密钥。

- 启动时查询 [GitHub 额度](https://docs.github.com/en/rest/rate-limit/rate-limit)，运行中按响应头下调可用量。常规请求和搜索分别保留总额度的 10%，向上取整。无法确认额度时停止。达到搜索上限后仍可消化已有队列。
- 使用可用常规请求的约 60% 发现新仓库、25% 补技能名称和简介、15% 复查旧仓库。剩余请求可调剂，正在检查的单个仓库可能跨越分配边界。目录中的名称、简介和路径用于 YY 本地分类及中英文检索。每轮最长 30 分钟，不固定限制仓库个数。
- 轮换 35 组中英文检索条件，按时间窗翻页，合并重复候选。优先处理科研技能，给排队最久的候选留出名额。已知没有可用技能的仓库在新推送后重新检查。旧仓库未发生变化时跳过重复提交、目录树及已读技能文件。升级前未记录的待查文件需要首次补齐目录树。
- 保留队列、检索窗口、导航来源、仓库刷新位置、正在检查的提交、逐文件补全进度和失败重试信息。遇到额度保护、正常超时或可处理的停止信号，保存可用结果。运行中约每 90 秒在运行器内保存进度，发布成功后后续任务才可读取。若运行器被强制销毁，下一次从最近一次已发布进度恢复。
- 清单的 `generatedAt` 表示目录内容更新时间。`checkedAt`、`nextRunAt`、`runStatus` 表示最近一轮时间、下次预计时间及结果。`packages`、`count`、`pending`、`described` 表示仓库数、技能条目数、候选队列长度与非空技能简介数。无内容变更时仅更新状态和清单。
- 仍遵守 YY 客户端的安全校验。单仓库最多 1,024 项，单份快照最多 25,000 个包和 100,000 项技能，压缩前后分别不超过 96 MiB 和 24 MiB。超出条目容量的候选会延后，已收录仓库继续维护。一个技能包对应一个仓库，跨仓库的同名技能可能重复。

## 导航来源

除了 GitHub 仓库检索，采集器还会在补充队列时轮流读取以下开源导航的公开 README。只提取符合格式的仓库地址，忽略第三方网站和可执行内容。候选仍需验证公开性、默认分支、提交和 `SKILL.md` 路径。

- [Awesome Research Skills](https://github.com/neverbiasu/awesome-research-skills)
- [Awesome Academic Research Skills](https://github.com/Jason-Mar1/awesome-academic-research-skills)
- [Awesome Academic Skills](https://github.com/O0000-code/awesome-academic-skills)
- [Awesome Paper Research Skills](https://github.com/fengmo11/awesome-paper-research-skills)
- [Awesome Scientific Skills](https://github.com/InternScience/Awesome-Scientific-Skills)

## 本地运行

使用 Python 3.10 或更高版本，无需额外依赖。在仓库根目录执行以下命令。第一条只运行离线测试，第二条在独立目录检查精选仓库，第三条按实际额度运行小时采集。

```sh
python -B -m unittest discover -s tests
python -B collect.py --anonymous --seed-only --limit 6 --data-dir .venv/test-index
python -B collect.py
```

`--anonymous` 忽略环境中的 GITHUB_TOKEN。可用 `--data-dir` 指定其他目录。可选的 `--limit` 用于本地小批调试，限制本次检查仓库数，线上工作流不传此参数。采集器只请求 GitHub 官方 API，禁止签出或执行候选仓库的代码。
