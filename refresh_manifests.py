#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每天自动采集聚玩盒子 https://juwanhezi.com/jsonlist 上的「单仓」接口地址。

页面首屏只渲染 20 条，其余靠 POST /ajax/load 翻页（page=source, type=one）。
本脚本把全部条目取完，只保留站点自检为「正常」的线路，按响应速度排序，
写进 config.json 的 manifests 字段（同时留一份 manifests_auto.json 便于追溯）。
harvester.py 随后会逐条抓取这些单仓并测速。
"""
import html
import json
import os
import re
import sys
import urllib.parse
import urllib.request

SITE = "https://juwanhezi.com"
LIST_PAGE = SITE + "/jsonlist"
AJAX = SITE + "/ajax/load"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
MAX_PAGES = 12

BLOCK = ("网盘", "云盘", "夸克", "阿里", "百度", "天翼", "迅雷", "115", "pikpak",
         "磁力", "猫眼", "maoyan", "alist", "小雅")


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    return urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "ignore")


def fetch_page(paged):
    data = urllib.parse.urlencode({
        "page": "source", "type": "one", "action": "load",
        "paged": paged, "append": "list-home",
    }).encode()
    req = urllib.request.Request(AJAX, data=data, headers={
        "User-Agent": UA, "Referer": LIST_PAGE,
        "X-Requested-With": "XMLHttpRequest",
        "Content-Type": "application/x-www-form-urlencoded",
    })
    return urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "ignore")


def parse(page_html):
    rows = []
    for block in re.split(r'<div class="py-2 row border-bottom">', page_html)[1:]:
        m_val = re.search(r'class="form-control"[^>]*value="([^"]+)"', block)
        if not m_val:
            continue
        m_lab = re.search(r'col-form-label">(.*?)</label>', block, re.S)
        m_st = re.search(r'data-status="(\d+)"', block)
        m_sp = re.search(r'data-speed="(\d+)"', block)
        rows.append({
            "name": html.unescape(re.sub(r"<[^>]+>", "", m_lab.group(1)).strip()) if m_lab else "",
            "url": html.unescape(m_val.group(1).strip()),
            "status": m_st.group(1) if m_st else "",
            "speed": int(m_sp.group(1)) if m_sp else None,
        })
    return rows


def collect():
    rows = parse(fetch(LIST_PAGE))
    print("[refresh] 第 1 页 %d 条" % len(rows))
    for paged in range(2, MAX_PAGES + 1):
        try:
            body = fetch_page(paged)
        except Exception as e:
            print("[refresh] 第 %d 页失败：%s" % (paged, type(e).__name__))
            break
        if not body.strip():
            break
        page_rows = parse(body)
        if not page_rows:
            break
        print("[refresh] 第 %d 页 %d 条" % (paged, len(page_rows)))
        rows.extend(page_rows)
    seen, uniq = set(), []
    for r in rows:
        if not r["url"]:
            continue
        # 同一地址可能以中文原文 / percent 编码两种形态出现，统一按解码后的形式去重
        key = urllib.parse.unquote(r["url"]).lower().rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        uniq.append(r)
    return uniq


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    os.chdir(base)
    rows = collect()
    usable = [r for r in rows
              if r["status"] == "0"
              and r["url"].startswith(("http://", "https://"))
              and not any(k in r["name"].lower() for k in BLOCK)]
    usable.sort(key=lambda r: (r["speed"] is None, r["speed"] or 0))
    urls = [r["url"] for r in usable]
    print("[refresh] 共 %d 条，去重后 %d 条，自检正常且非网盘 %d 条"
          % (len(rows), len(rows), len(urls)))

    if not urls:
        print("[refresh] 没采到可用地址，保留 config.json 原样")
        return 1

    with open("manifests_auto.json", "w", encoding="utf-8") as f:
        json.dump({"source": LIST_PAGE, "count": len(usable), "entries": usable},
                  f, ensure_ascii=False, indent=2)

    with open("config.json", "r", encoding="utf-8") as f:
        cfg = json.load(f)
    cfg["manifests"] = urls
    cfg["discover_repos"] = []
    cfg["max_manifests"] = max(200, len(urls) * 2)
    with open("config.json", "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

    print("[refresh] 已写入 config.json，manifests = %d 条" % len(urls))
    for r in usable[:5]:
        print("   -", r["name"], "|", r["speed"], "ms |", r["url"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
