# 影视仓接口自动抓取（每日一次 · 自动测速 · 去网盘与猫眼 · 免 jar）

源来自 **聚玩盒子单仓清单**（https://juwanhezi.com/jsonlist）：程序每天自动重新采集该页面的
全部线路（页面首屏只渲染 20 条，其余走 AJAX 翻页），只留下站点自检为「正常」的单仓地址，
再逐条抓取、递归展开、去重、测速，剔除**网盘类**与**猫眼**类资源，
只留下 **HTTP 正常 + 响应 < 800ms + 内容能解析** 的源，最后合并成一份可直接导入影视仓的配置。

最后还有一道**免 jar 清洗**：只保留纯 HTTP API 站点（`type` 为 0/1），把 `type:3`、
`api` 是 `csp_` 类名或 `.js` / `.jar`、自带 `jar` 字段的站点全部剔掉，并对同一个 API 的多条
重复条目去重，整份配置不需要加载任何 spider jar，从根上避免影视仓报「jar加载失败」。

## 订阅地址

部署完成（本仓库 `wwen1333/tvbox-source-harvester`，分支 `main`），配置会每天自动更新到 `output/tvbox.json`：

```
# 原始地址（推荐，更新最快）
https://raw.githubusercontent.com/wwen1333/tvbox-source-harvester/main/output/tvbox.json

# jsDelivr 加速（国内访问 raw 慢或被墙时用这个，有缓存延迟）
https://cdn.jsdelivr.net/gh/wwen1333/tvbox-source-harvester@main/output/tvbox.json
```

打开影视仓 → 设置 → 配置地址，粘贴上面任一链接即可，之后每天自动刷新。

## 为什么不会报「jar加载失败」

影视仓导入一份含 `type:3` 站点、却拿不到可用 spider jar 的配置时，会直接弹出「jar加载失败」，
整份配置都用不了。所以 `sanitize.py` 在提交前统一做一次清洗，剔除以下站点：

- `type` 为 `3` / `4` / `5`（依赖 spider 解析）
- `api` 不是 `http(s)` 地址（`csp_XXX` 这类类名）
- `api` 是脚本（以 `.js` / `.jar` / `.py` 结尾）
- 自带 `jar` 字段（指向某个具体 jar）

剩下的全是标准 CMS 接口（`type:1` JSON、`type:0` XML），影视仓、TVBox、各种魔改版都能直接吃，
`output/tvbox.json` 里的 `spider` 字段也会被删掉，不会再指向一个可能已经失效的 jar。
另外同一个 API 常被不同配置登记成多个名字（比如同一个 `bfzyapi.com` 出现 4、5 次），
这些重复条目也会被合并成一条，省得搜索时同一个片源反复出现。

如果你自己的影视仓自带可用的 spider，想保留 jar 类站点，删掉 workflow 里的 `Jar-free sanitize` 步骤即可。

## 源从哪来

`https://juwanhezi.com/jsonlist` 的「单仓」清单。该页面首屏只渲染 20 条，其余由 `POST /ajax/load`
翻页返回，`refresh_manifests.py` 会一直翻到没有新条目为止（目前 78 条线路上下）。每次采集会：

- 只保留站点自检标记为「正常」的线路（异常的那些通常 403/404/超时，拉也是白拉）
- 按页面给出的响应速度从快到慢排序写进 `config.json`
- 完整明细留在 `manifests_auto.json`，方便看出哪条被跳过

## 每天什么时候跑

`.github/workflows/daily.yml` 里 `cron: "0 21 * * *"`，即 **北京时间每天 05:00**。
也可以在仓库 Actions 页面点 `Run workflow` 手动立刻跑一次。每次运行的顺序是：

1. `refresh_manifests.py` 重新采集 jsonlist 的单仓清单（只取「正常」线路），写进 `config.json`
2. `harvester.py` 逐条抓取、展开、过滤、测速、合并
3. `sanitize.py` 免 jar 清洗 + 同 API 去重
4. 有变化就自动提交 `output/`、`config.json`、`manifests_auto.json`

## 目录结构

```
refresh_manifests.py         采集 juwanhezi.com/jsonlist 的单仓清单，写进 config.json
manifests_auto.json          本次采集到的线路明细（名称/速度/自检状态），便于追溯
harvester.py                 抓取 / 过滤 / 测速 / 合并，全部标准库，零依赖
sanitize.py                  免 jar 清洗 + 同 API 去重
config.json                  阈值、黑名单关键词、manifests（由采集脚本自动写入）
sources.txt                  自己额外加的接口地址（一行一个，会和采集结果一起参与）
output/tvbox.json            清洗后的可用配置（订阅地址指向它）
output/report.csv            每条源的测速明细：延迟、HTTP 状态、判定、剔除原因
output/summary.json          本轮统计：清单成功数、候选数、各状态数量、清洗后剩余、订阅链接
.github/workflows/daily.yml  每日定时任务
```

## 自己加源

编辑 `sources.txt`，一行一个，三种写法都认（会叠加在采集结果之上）：

```
https://example.com/tvbox.json          # 单仓
某多仓|https://example.com/dcang.json    # 多仓，程序会自己递归进子仓
https://example.com/list.txt            # 纯地址清单
```

提交后会自动触发一次运行；也可以去 Actions 点 `Run workflow`。

## 调整口径

`config.json` 里常用项：

| 字段 | 含义 | 默认 |
| --- | --- | --- |
| `test.max_latency_ms` | 超过多少毫秒算“慢” | 800 |
| `request.attempts` | 每条源探测几次（取最优） | 2 |
| `request.workers` | 测速并发数 | 16 |
| `request.probe_timeout` | 单次探测超时（秒） | 8 |
| `blocklist_keywords` | 命中即剔除的关键词 | 网盘/夸克/阿里云盘/115/迅雷/猫眼… |
| `max_sites` | 测速通过后最多保留多少条（0 = 不截断，交给清洗） | 0 |
| `min_keep` | 清洗后可用源少于这个数就不覆盖上一份配置 | 5 |
| `include_lives` | 是否一起收直播源 | true |

剔除规则：站点名、key、api、ext 任一处命中关键词就丢，所以想额外屏蔽某个资源（比如再屏蔽
某个站长名字），往 `blocklist_keywords` 里加一行就行。

## 本地跑（推荐，测速最准）

```powershell
python refresh_manifests.py
python harvester.py --config config.json --sources sources.txt --repo OWNER/REPO
python sanitize.py
```

- `--no-test` 只抓取不过滤测速（快，但慢源/死源会留下）
- `--allow-empty` 可用源不足 `min_keep` 时也强制写出配置
- `--repo` 只用于在 summary 里拼订阅链接；Actions 里会自动读 `GITHUB_REPOSITORY`

## 已知限制

1. **Actions 的机器在境外**，国内接口在那边可能大面积超时或 403，测出来的“不可访问”不代表你本机看不到。
   想要贴近实际体验的延迟，用本机跑同一份脚本，或把 `sources.txt` 换成境外可达的源。
2. 尺子是**接口连通性**：CMS 类源探测 `?ac=list`，返回可用 JSON 才算通过。
   连通不代表每条片源都能播，个别源可能搜到片但播放失败。
3. 大量源在 800ms 内不达标属于正常现象，`max_latency_ms` 调到 1200 会明显多留一部分。
4. 免 jar 清洗会让站点数明显少于原始候选数：`type:3` 的 drpy / csp 站点本来就是影视仓崩溃的主要来源。
5. 采集页的「正常/异常」是站点自检的瞬时结果，后续会变化；每天都会重新采一次，所以死源会被自动换掉。
