# 影视仓接口自动抓取（每日一次 · 主仓 + 合并 CMS · 自动测速 · 去网盘与猫眼）

源来自 **聚玩盒子单仓清单**（https://juwanhezi.com/jsonlist）。程序每天重新采集该页面的全部线路
（首屏只渲染 20 条，其余走 AJAX 翻页），只保留站点自检为「正常」的单仓，按速度排序后逐条抓取、过滤、测速。

最终配置的组装方式是 **「一个主仓 + 合并来的 CMS 源」**：

- **主仓**：从候选里挑一个 spider jar 真能下载的仓，把它整份保留（含 `spider` 和它的 `type:3` drpy / csp 站点）。
  影视仓的首页推荐、分类菜单、播放解析都靠这类站点，纯 CMS 配置首页一定是空的。
- **合并**：其它仓里不依赖 jar 的纯 CMS 站点（`type` 0/1、`api` 是 http 地址）经过测速后合并进来。
- **过滤**：站点名 / key / api / ext / jar 命中网盘、猫眼等关键词的直接剔除。

## 订阅地址

```
# 原始地址（推荐，更新最快）
https://raw.githubusercontent.com/wwen1333/tvbox-source-harvester/main/output/tvbox.json

# jsDelivr 加速（国内访问 raw 慢时用，有缓存延迟）
https://cdn.jsdelivr.net/gh/wwen1333/tvbox-source-harvester@main/output/tvbox.json
```

影视仓 → 设置 → 配置地址，粘贴上面任一链接；之后每天自动刷新。

## 关于弹窗和 jar

影视仓加载配置时会初始化 spider（`JsLoader`），配置里 `spider` 为空或那个 jar 拉不下来，
就会直接弹「jar加载失败」。不同仓的 jar 里类名不同，一份配置只能有一个 spider，
所以只能选一个仓当主仓、连它的站点一起用——这也是不能简单把所有仓的站点堆在一起的原因。

配置里出现的「本接口完全免费…」这类弹窗，是这个主仓的 jar 作者自己写的水印，
不是报错，也不影响播放；`compose.py` 每次都会验证 jar 真能下载（HTTP 2xx + `PK` 开头），拉不下来就换下一个主仓。

## 每天什么时候跑

`.github/workflows/daily.yml` 里 `cron: "0 21 * * *"`，即 **北京时间每天 05:00**，也可以手动点 `Run workflow`：

1. `refresh_manifests.py` 重采 jsonlist 单仓清单（只取「正常」线路），写进 `config.json`
2. `harvester.py` 逐条抓取、展开、过滤、测速，产出候选 CMS 源
3. `compose.py` 选主仓（jar 可下载 + 站点最多）并合并 CMS 源
4. 有变化就自动提交 `output/`、`config.json`、`manifests_auto.json`

## 目录结构

```
refresh_manifests.py         采集 juwanhezi.com/jsonlist 的单仓清单
harvester.py                 抓取 / 过滤 / 测速，产出纯 CMS 候选
compose.py                   选主仓（含 spider + drpy 站点）+ 合并 CMS 源，写最终配置
sanitize.py                  早期「免 jar」方案的清洗脚本，现已不参与流程（保留备查）
config.json                  阈值、黑名单关键词、manifests、primary_candidates
manifests_auto.json          本次采集到的线路明细（名称 / 速度 / 自检状态）
output/tvbox.json            最终配置（订阅地址指向它）
output/report.csv            每条 CMS 源的测速明细
output/summary.json          本轮统计：主仓、spider、各类型条数、订阅链接
```

## 换主仓 / 加源

- 想固定用某个仓当主仓：把它的地址放到 `config.json` 的 `primary_candidates` 最前面（程序仍会校验 jar）。
- 想额外加源：写进 `sources.txt`，一行一个，单仓 / 多仓 / 纯地址清单都认，会叠加在采集结果之上。
- 想换测速口径：`test.max_latency_ms`（默认 800）、`request.attempts`（默认 2）。

## 已知限制

1. **GitHub Actions 的机器在境外**，国内接口在那边可能超时或 403，测出来的「不可访问」不代表你本机看不到。
2. 测速只验证接口连通性（CMS 探测 `?ac=list`、jar 探测文件头），连通不代表每条片源都能播。
3. 主仓的 drpy 站点不参与测速（它们靠 js 规则解析），所以主仓本身的稳定性取决于它所在的仓。
4. 采集页的「正常/异常」是站点自检的瞬时结果，每天会重采一次，死源会被自动换掉。
