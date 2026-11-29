# tvbox-source-harvester

影视仓 / TVBox 用配置，每天北京时间 05:00 自动更新。

从[聚玩盒子 单仓清单](https://juwanhezi.com/jsonlist)里选一个自检正常、jar 实测可下载的单仓做底，
把站点拉下来自己筛：**带 4K 的全部删掉，只留「秒播」和「APP」两类站点**。

## 订阅地址

主配置（秒播 + APP）：

```
https://raw.githubusercontent.com/wwen1333/tvbox-source-harvester/main/output/tvbox.json
```

APP 专版（只要 APP 站点）：

```
https://raw.githubusercontent.com/wwen1333/tvbox-source-harvester/main/output/tvbox-app.json
```

> jsDelivr 的 `cdn.jsdelivr.net/gh/<repo>@main` 有缓存，改完不会立刻生效，用 raw 这条最稳。

## 筛选规则

1. 只留列表页 `data-status=0`（站点自检正常）的线路，名称/地址命中网盘、猫眼等关键词的整条扔掉。
2. 逐条拉子配置，能解析出 `sites` 才算候选（脏 JSON 先清 BOM、注释、字符串内裸换行、尾逗号）。
3. 站点里网盘类（网盘/alist/pikpak/115/夸克/迅雷/磁力）占比 > 20% 的整仓剔除。
4. spider jar 必须实测能下载（`Range: bytes=0-2047` 且返回 `PK` 文件头）；`HeChengChaXiu.jar`
   这种会弹「非原版影视/OK影视/EasyBox，网盘播放降级」的 jar 直接拉黑。
5. 站点名带 `4k` 的一律删除；只保留名字含「秒播」或「APP」（不区分大小写）的站点。
6. 过滤后「秒播」和「APP」两类都有、条数最多的仓做基准仓（同一套站点只能用同一个 jar）。

每轮结果明细（选了哪个仓、各仓过滤后条数、被剔除原因）写在 `output/summary.json`。

## 文件

| 文件 | 作用 |
| --- | --- |
| `compose.py` | 主程序：采集列表 → 预检单仓 → 按站点过滤 → 写配置 |
| `config.json` | 黑名单关键词、jar 黑名单、超时与并发 |
| `.github/workflows/daily.yml` | 每日 05:00（北京）跑一次并提交 `output/` |
| `output/tvbox.json` | 主配置（秒播 + APP） |
| `output/tvbox-app.json` | APP 专版（只要 APP 站点） |
| `output/summary.json` | 本轮明细与剔除原因 |

> `harvester.py` / `refresh_manifests.py` / `sanitize.py` 是早期脚本，已不再执行，保留仅备查。
