#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
清洗：
1) 剔除必须依赖 spider jar 解析的站点，只保留纯 HTTP API 站点（type 0/1）；
2) 同一个 API（忽略 http/https 差异）的多条重复条目去重；
3) 从 spider_jars 候选里挑一个当前真能下载的 jar 写进 spider 字段。

为什么第 3 步还要写 spider：影视仓加载配置时会直接初始化 JsLoader，
spider 为空或 jar 拉不下来都会弹「jar加载失败」，跟有没有 type 3 站点无关。
站点本身仍是纯 HTTP API，不靠 jar 解析，这个 spider 只是让 App 能正常初始化。
"""
import json
import os
import re
import ssl
import sys
import urllib.request
from collections import Counter

API_SUFFIX = (".js", ".jar", ".py", ".pyc", ".so", ".dex")
SPIDER_TYPES = {"3", "4", "5"}
NO_VERIFY = ssl.create_default_context()
NO_VERIFY.check_hostname = False
NO_VERIFY.verify_mode = ssl.CERT_NONE


def spider_ok(url, timeout=10):
    """确认 spider jar 真能下回来且是 zip（jar）格式，避免写进配置却加载失败。"""
    try:
        req = urllib.request.Request(url, headers={
            "User-Agent": "okhttp/3.15.1", "Range": "bytes=0-2047"})
        with urllib.request.urlopen(req, timeout=timeout, context=NO_VERIFY) as r:
            head = r.read(2048)
            return r.status in (200, 206) and head[:4] == b"PK\x03\x04"
    except Exception:
        return False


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

    # 影视仓加载配置时就会初始化 spider（JsLoader），spider 为空或 jar 拉不下来都弹
    # 「jar加载失败」。这里从候选里挑一个当前真能下载的 jar 写进去。
    chosen_spider = ""
    if kept and not any(needs_spider(s) for s in kept):
        current = str(cfg.get("spider") or "").strip()
        for cand in list(cfg.get("spider_jars") or []):
            cand = str(cand).strip()
            if not cand.startswith(("http://", "https://")):
                continue
            if spider_ok(cand):
                chosen_spider = cand
                break
        if not chosen_spider and current.startswith(("http://", "https://")) and spider_ok(current):
            chosen_spider = current
    if chosen_spider:
        cfg["spider"] = chosen_spider
    elif not any(needs_spider(s) for s in kept):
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
            "rule": "免 jar 站点 + 同 API 去重 + 可加载 spider",
            "spider": chosen_spider,
            "removed": len(removed),
            "dropped_same_api": len(api_dups),
            "kept_sites": len(kept),
            "type_breakdown": dict(Counter(str(s.get("type")) for s in kept)),
        }
        with open(sum_path, "w", encoding="utf-8") as f:
            json.dump(summary, f, ensure_ascii=False, indent=2)

    print("[sanitize] spider(可加载) = %s" % (chosen_spider or "无"))
    print("[sanitize] 原 %d 条站点，剔除需 jar 的 %d 条，同 API 去重 %d 条，保留 %d 条"
          % (len(sites), len(removed), len(api_dups), len(kept)))
    for r in removed[:5]:
        print("   -", r["name"], "|", r["reason"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
