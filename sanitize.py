#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
免 jar 清洗：把 output/tvbox.json 里必须依赖 spider jar 的站点剔除。

影视仓 / TVBox 在导入一份含 type:3（或 api 为 csp_ 类名 / .js / .jar）站点、
却没有可用 spider 的配置时，会直接报「jar加载失败」，整份配置不可用。
本脚本只保留「纯 HTTP API」站点（type 0/1 且 api 是 http/https 地址），
并对同一 API（忽略 http/https 差异）的多条重复条目去重。
"""
import json
import os
import re
import sys
from collections import Counter

API_SUFFIX = (".js", ".jar", ".py", ".pyc", ".so", ".dex")
SPIDER_TYPES = {"3", "4", "5"}


def needs_spider(site):
    t = str(site.get("type") if site.get("type") is not None else "0").strip()
    api = str(site.get("api") or "").strip()
    if t in SPIDER_TYPES:
        return "type=" + t + " 需 spider"
    if str(site.get("jar") or "").strip():
        return "自带 jar"
    if not api.lower().startswith(("http://", "https://")):
        return "api 非 http 地址"
    path = api.split("?")[0].lower()
    if path.endswith(API_SUFFIX):
        return "api 是脚本"
    return ""


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    cfg_path = os.path.join(base, "output", "tvbox.json")
    sum_path = os.path.join(base, "output", "summary.json")
    if not os.path.exists(cfg_path):
        print("[sanitize] 未找到 output/tvbox.json，跳过")
        return 0
    with open(cfg_path, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    sites = cfg.get("sites") or []
    kept, removed = [], []
    for s in sites:
        reason = needs_spider(s)
        if reason:
            removed.append({"name": s.get("name"), "key": s.get("key"), "reason": reason})
        else:
            kept.append(s)

    # 同一 API 被多个配置登记成不同名字时只留一条（保留排序在前的，即最快的一条）；
    # 比较时忽略 http/https 与末尾斜杠，避免同一接口的两种写法都留下
    seen_api, kept_unique, api_dups = set(), [], []
    for s in kept:
        key = re.sub(r"^https?://", "", str(s.get("api") or "").strip().lower())
        key = re.sub(r"[?&]ac=list$", "", key).rstrip("/")
        if not key:
            kept_unique.append(s)
            continue
        if key in seen_api:
            api_dups.append(s.get("name"))
            continue
        seen_api.add(key)
        kept_unique.append(s)
    kept = kept_unique

    cfg["sites"] = kept
    # 没有依赖 spider 的站点了，就别再写 spider 字段（指向失效 jar 会让 App 反复报错）
    if kept and not any(needs_spider(s) for s in kept):
        cfg.pop("spider", None)
    # parses 里的 jar 引用一并清掉（部分解析器也依赖 jar）
    for p in cfg.get("parses") or []:
        if isinstance(p, dict) and str(p.get("url") or "").lower().endswith(API_SUFFIX):
            p["url"] = ""

    with open(cfg_path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

    if os.path.exists(sum_path):
        with open(sum_path, "r", encoding="utf-8") as f:
            summary = json.load(f)
        summary["sanitize"] = {
            "rule": "免 jar + 同 API 去重（忽略 http/https）",
            "removed": len(removed),
            "dropped_same_api": len(api_dups),
            "kept_sites": len(kept),
            "type_breakdown": dict(Counter(str(s.get("type")) for s in kept)),
        }
        with open(sum_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)

    print("[sanitize] 原 %d 条站点，剔除需 jar 的 %d 条，同 API 去重 %d 条，保留 %d 条"
          % (len(sites), len(removed), len(api_dups), len(kept)))
    for r in removed[:5]:
        print("   -", r["name"], "|", r["reason"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
