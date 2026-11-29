# tvbox-source-harvester

影视仓 / TVBox 用的**多仓**配置，每天北京时间 05:00 自动更新。

数据来源：[聚玩盒子 单仓清单](https://juwanhezi.com/jsonlist)。只收录站点自检正常的单仓，
每个单仓各自带自己的 spider，父配置本身不做合并——某条线路坏了不会连累其它线路。

## 订阅地址

```
https://raw.githubusercontent.com/wwen1333/tvbox-source-harvester/main/output/tvbox.json
https://cdn.jsdelivr.net/gh/wwen1333/tvbox-source-harvester@main/output/tvbox.json
```

放进影视仓的「配置地址」后，会弹出线路选择框，选一条即可。建议从列表前排开始试
（列表按站点自检速度排序）。

## 输出格式（多仓）

```json
{
  "urls": [
    { "url": "http://150.158.52.248/tgyg/bbm.json", "name": "幸福年年" },
    { "url": "https://www.cttv.vip/ys/json/ctys.json", "name": "刺桐娱乐" }
  ]
}
```

## 筛选规则

1. 只留列表页 `data-status=0`（站点自检正常）的线路，名称/地址命中黑名单关键词的整条扔掉。
2. 逐条拉子配置，能解析出 `sites` 才算数（脏 JSON 会先清注释、字符串内裸换行、尾逗号）。
3. 站点里网盘类（网盘/alist/pikpak/115/夸克/迅雷/猫眼…）占比 > 20% 的整仓剔除。
4. 带 `spider` 的仓，jar 必须实测能下载（`Range: bytes=0-2047` 且返回 `PK\x03\x04`）；
   下载不到的直接剔除——这类仓选中后就是「jar 加载失败」。
   `HeChengChaXiu.jar` 那种会弹「非原版影视/OK影视/EasyBox，网盘播放降级」的 jar 也在黑名单里。
5. 结果按站点自检速度排序。

每轮的明细（通过 / 剔除及原因）在 `output/summary.json`。

## 文件

| 文件 | 作用 |
| --- | --- |
| `compose.py` | 主程序：采集列表 → 预检单仓 → 写多仓配置 |
| `config.json` | 黑名单关键词、jar 黑名单、超时与并发 |
| `.github/workflows/daily.yml` | 每日 05:00（北京）跑一次并提交 `output/` |
| `output/tvbox.json` | 多仓订阅文件 |
| `output/summary.json` | 本轮明细与剔除原因 |

> `harvester.py` / `refresh_manifests.py` / `sanitize.py` 是早期「单仓合并」方案的遗留脚本，已不再执行，
> 保留仅备查。现在的产出只有多仓清单。
