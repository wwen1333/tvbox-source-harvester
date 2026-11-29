# 影视仓接口自动抓取（每日一次 · 自动测速 · 去网盘与猫妖）

每天自动抓取若干个影视仓 / TVBox 接口，递归展开多仓里的子仓，剔除**网盘类**与**猫妖**类资源，
并发的给每条源测速，只留下 **HTTP 正常 + 响应 < 800ms + 内容能解析** 的源，最后合并成一份
可直接导入影视仓的配置。

## 订阅地址

部署完成（本仓库 `wwen1333/tvbox-source-harvester`，分支 `main`），配置会每天自动更新到 `output/tvbox.json`：

```
# 原始地址（推荐，更新最快）
https://raw.githubusercontent.com/wwen1333/tvbox-source-harvester/main/output/tvbox.json

# jsDelivr 加速（国内访问 raw 慢或被墙时用这个，有缓存延迟）
https://cdn.jsdelivr.net/gh/wwen1333/tvbox-source-harvester@main/output/tvbox.json
```

打开影视仓 → 设置 → 配置地址，粘贴上面任一链接即可，之后每天自动刷新。

## 每天什么时候跑

`.github/workflows/daily.yml` 里 `cron: "0 21 * * *"`，即 **北京时间每天 05:00**。
也可以在仓库 Actions 页面点 `Run workflow` 手动立刻跑一次。

## 目录结构

```
harvester.py                 抓取 / 过滤 / 测速 / 合并，全部标准库，零依赖
config.json                  内置清单、阈值、黑名单关键词
sources.txt                  自己加的接口地址（一行一个）
output/tvbox.json            合并后的可用配置（订阅地址指向它）
output/report.csv            每条源的测速明细：延迟、HTTP 状态、判定、剔除原因
output/summary.json          本轮统计：清单成功数、候选数、各状态数量、订阅链接
.github/workflows/daily.yml  每日定时任务
```

## 自己加源

编辑 `sources.txt`，一行一个，三种写法都认：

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
| `blocklist_keywords` | 命中即剔除的关键词 | 网盘/夸克/阿里云盘/115/迅雷/猫妖… |
| `max_sites` | 最终最多保留多少条（按延迟从快到慢截断） | 80 |
| `min_keep` | 可用源少于这个数就不覆盖上一份配置 | 5 |
| `include_lives` | 是否一起收直播源 | true |

剔除规则：站点名、key、api、ext 任一处命中关键词就丢，所以想额外屏蔽某个资源（比如再屏蔽
某个站长名字），往 `blocklist_keywords` 里加一行就行。

## 本地跑（推荐，测速最准）

```powershell
python harvester.py --config config.json --sources sources.txt --repo OWNER/REPO
```

- `--no-test` 只抓取不过滤测速（快，但慢源/死源会留下）
- `--allow-empty` 可用源不足 `min_keep` 时也强制写出配置
- `--repo` 只用于在 summary 里拼订阅链接；Actions 里会自动读 `GITHUB_REPOSITORY`

## 已知限制

1. **Actions 的机器在境外**，国内接口在那边可能大面积超时或 403，测出来的“不可访问”不代表你本机看不到。
   想要贴近实际体验的延迟，用本机跑同一份脚本，或把 `sources.txt` 换成境外可达的源。
2. 尺子是**接口连通性**：CMS 类源探测 `?ac=list`，jar 类源探测 jar 文件头 2KB。
   连通不代表每条片源都能播，个别源可能搜到片但播放失败。
3. 大量源在 800ms 内不达标属于正常现象，`max_latency_ms` 调到 1200 会明显多留一部分。
