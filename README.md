# YY Research Skills · 公共科研技能索引

[![采集状态](https://github.com/Ever-ww/Yuan_Ye_Research_Skills/actions/workflows/sync.yml/badge.svg)](https://github.com/Ever-ww/Yuan_Ye_Research_Skills/actions/workflows/sync.yml)

[YY 科研工作台](https://github.com/Ever-ww/Yuan_Ye_Research) · [下载 Windows 便携包](https://github.com/Ever-ww/Yuan_Ye_Research/releases/latest) · [Skills 使用指南](https://github.com/Ever-ww/Yuan_Ye_Research/blob/main/backend/src/skills/README.md) · [最新索引统计](data/manifest.json)

这里为 **YY-Research 的 Skills 广场**提供可搜索的科研技能目录。采集器从 GitHub 公开仓库查找 `SKILL.md`，筛选科研相关条目，定时发布目录。YY 在本机搜索，用户预览或下载时再从原作者仓库获取内容。

## 在 YY 中使用

1. 按[快速开始](https://github.com/Ever-ww/Yuan_Ye_Research#快速开始)启动 YY，打开左侧 **Skills**。默认已接入本索引，无需部署采集器、创建 Bot 或填写个人 GitHub Token。
2. 搜索「文献综述」「参考文献」或「LaTeX 画图」。每个仓库显示为一张卡片。打开卡片阅读 README，在「技能清单」查看具体指令和配套文件。
3. 核对来源和权限后，选择单项或下载整包。下载后再[为项目或助手启用技能](https://github.com/Ever-ww/Yuan_Ye_Research/blob/main/backend/src/skills/README.md#为不同工具启用技能)。下载本身不会执行脚本或启用技能。

**更新目录**　默认在 Skills 服务启动时检查一次，之后每小时检查。在「设置 → Skills → 公共技能索引」点「立即同步」可获取最新已发布目录。此操作不会触发云端采集。曾更改索引源的用户可以填回 `Ever-ww/Yuan_Ye_Research_Skills`，点击「保存索引设置」再同步。

**安全与许可**　索引只发布公开元数据，不托管第三方技能包、论文或个人笔记。收录、Star 数和「小技」审查都不能保证安全。启用前请核对上游许可证、指令、脚本和依赖，留意读取密钥、发送文件或执行命令的请求。

## 许可与移除

GitHub 未给出明确许可标识时，使用收录提交的根级 LICENSE、LICENCE、COPYING 等文件交叉核对，缺失时再尝试 README、SKILL.md、package.json 中的明确声明。按 Git blob 校验内容，仅发布许可标识、核对状态和相对路径。多项冲突、附加限制或自定义文本保留待核对状态。仓库级标识不代替单个技能及素材的许可。

历史空白项随每小时任务分批核查，最多使用本轮可用额度的 10%。同一提交复用结果，提交变更时重新检查，暂时读取失败的条目稍后重试。

公开可见不代表可以任意转载。未识别许可、条款待核对、非商用和禁止分享演绎作品等受限项目只保留名称、路径、来源、版本、主题和统计等事实信息，不发布仓库简介或从技能提取的描述。仓库许可证只用于初筛，子目录可能另有条款。请在使用、修改或再分发前核查对应文件。

权利人可[提交移除申请](https://github.com/Ever-ww/Yuan_Ye_Research_Skills/issues/new?title=Index%20removal)，注明仓库地址、受影响条目和申请理由。不要在公开页面提交身份证件、密钥或未公开材料。维护者确认后将对应的 `owner/repo` 写入 [排除清单](excluded-repositories.txt)。下次发布时清除当前目录记录并阻止重新收录。已下载副本和历史提交不会自动消失。

## 收录规则

- **专门的科研技能库**　尽量保留整包和配套技能。完整收录时标为 `scope: full`。
- **应用或混合仓库**　按技能名称、末级目录和已有简介逐项筛选。只收录部分技能时标为 `scope: research`。此时「下载全部」只覆盖清单中的技能及其配套文件。
- **路径核验**　导航若指向某个技能，采集器会核对指定提交中是否存在对应的 `SKILL.md`。跳过测试夹具和示例目录。没有符合条件的技能时，广场不展示该仓库。

[筛选规则](research_scope.py)仅使用公开元数据，不调用模型。作者名、单个标签或导航推荐都不足以让整个应用入选。名称或简介不明确时可能漏收。已知仓库地址时，可直接在 YY 的 Skills 广场导入。

## 查看更新与接入数据

[采集记录](https://github.com/Ever-ww/Yuan_Ye_Research_Skills/actions/workflows/sync.yml)显示任务是否运行成功。[最新清单](data/manifest.json)记录本轮检查时间和实际目录更新时间。两者可能不同，例如检查后没有发现新内容。

| 文件 | 内容 | 使用方 |
| --- | --- | --- |
| [manifest.json](data/manifest.json) | 版本、统计、压缩字节数和 SHA-256 | 客户端先检查清单 |
| [catalog.json.gz](data/catalog.json.gz) | Gzip 压缩的 UTF-8 JSON，根字段为 `schema`、`generatedAt`、`repos` | 客户端按需获取，校验后导入 |
| [state.json](data/state.json) | 搜索窗口、待检查仓库、补全进度和重试记录 | 采集器续跑，客户端无需下载 |

**统计口径**　`packages` 为仓库数，`count` 为技能条目数，`pending` 为待检查仓库数，`described` 为已有简介的技能数。不同仓库可能收录同名技能。

**更新时间**　`generatedAt` 表示目录内容更新时间，`checkedAt` 表示最近一次采集检查时间，`nextRunAt` 是下次计划时间。`runStatus` 为 `partial` 时表示本轮只完成了部分工作。

<details>
<summary>开发者接入和容量限制</summary>

建议从同一 Git 提交读取清单和压缩包，避免更新时混用两个版本。先核对清单的 `schema`、压缩文件的 `bytes` 和 `sha256`，再限制解压大小并核对目录版本、`generatedAt` 和技能总数。校验失败时保留上一份可用目录。可参考 [collect.py 中的 load 函数](collect.py)。

每个仓库记录来源、分支、提交、许可证、更新时间、Star、Fork、主题及技能目录。单仓库最多 1,024 项，单份目录最多 25,000 个包、100,000 项技能，原始 JSON 上限 96 MiB，压缩包上限 24 MiB。超出容量的候选延后处理。

</details>

## 采集与发布

[GitHub Actions 工作流](.github/workflows/sync.yml)计划在每小时第 17 分钟运行，也可手动触发。实际启动时间可能延迟。采集步骤使用只读的 `GITHUB_TOKEN`，先运行离线测试，再请求 GitHub 官方 API。采集器不会签出或执行候选仓库的代码。发布步骤只向 `main` 提交上述三个数据文件的变化。

<details>
<summary>检索来源、请求额度和中断恢复</summary>

[采集器](collect.py)轮换 35 组中英文查询，按时间窗口翻页、去重，并从下列导航的公开 README 提取仓库地址。候选仍需核验仓库公开性、默认分支、提交和技能路径。

- [Awesome Research Skills](https://github.com/neverbiasu/awesome-research-skills)
- [Awesome Academic Research Skills](https://github.com/Jason-Mar1/awesome-academic-research-skills)
- [Awesome Academic Skills](https://github.com/O0000-code/awesome-academic-skills)
- [Awesome Paper Research Skills](https://github.com/fengmo11/awesome-paper-research-skills)
- [Awesome Scientific Skills](https://github.com/InternScience/Awesome-Scientific-Skills)

每轮采集最长 30 分钟，检查的仓库数随[可用请求额度](https://docs.github.com/en/rest/rate-limit/rate-limit)变化。常规请求和搜索请求各预留总额度的 10%，无法确认额度时停止。常规请求约 60% 用于发现新仓库、25% 补全名称与简介、15% 复查已有仓库，余量可调剂。搜索额度不足时仍可处理待查队列。仓库没有新推送时跳过重复读取。

运行中约每 90 秒在运行器内保存进度。遇到额度保护、正常超时或可处理的停止信号，采集器保存可用结果。若运行器被强制销毁，下一轮从最近一次成功发布的进度恢复。

</details>

## 本地开发

仅维护采集器时需要 Python 3.10 或更高版本，使用标准库即可。在仓库根目录执行离线测试。

```sh
python -B -m unittest discover -s tests
```

小批量试采集会访问 GitHub。以下命令忽略环境中的 `GITHUB_TOKEN`，只检查预选仓库，最多检查 6 个，并将输出写入独立目录。

```sh
python -B collect.py --anonymous --seed-only --limit 6 --data-dir .venv/test-index
```

执行 `python -B collect.py` 会按实际额度运行一轮采集并更新仓库内的 `data/`。可用 `--data-dir` 改变输出位置。线上工作流不传 `--limit`。
