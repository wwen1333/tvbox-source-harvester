#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
聚玩盒子单仓采集 -> 影视仓「多仓」配置

多仓格式（父配置只是一份清单，每个子项各带自己的 spider）：
    {"urls": [{"url": "https://x.json", "name": "幸福年年"}, ...]}
导入后在 App 里选择线路即可，某条线路坏了不影响其它线路。

流程：
  1. 抓 http://juwanhezi.com/jsonlist（首屏 + ajax 翻页），取 name / url / data-status / data-speed
  2. 只留 data-status=0（站点自检正常）且名称/地址不含网盘、猫眼等关键词的线路
  3. 逐条拉取子配置并预检：
       - 必须能解析出 sites（脏 JSON 先做一次清洗）
       - 站点里网盘类占比 > 20% 的整仓剔除
       - 带 spider 的，jar 必须实测能下载（Range 0-2047 + PK 头），否则剔除
         （这类仓选中后就是「jar 加载失败」）
  4. 按站点自检速度排序，写 output/tvbox.json + output/summary.json
"""
import datetime
import json
import os
import re
import ssl
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

LIST_URL = "https://juwanhezi.com/jsonlist"
AJAX_URL = "https://juwanhezi.com/ajax/load"
UA = "Mozilla/5.0 (Linux; Android 12) AppleWebKit/537.36 Chrome/99.0 Mobile Safari/537.36"
PROBE_UA = "okhttp/3.15.1"
NO_VERIFY = ssl.create_default_context()
NO_VERIFY.check_hostname = False
NO_VERIFY.verify_mode = ssl.CERT_NONE

NETDISK_HINTS = ("网盘", "alist", "pikpak", "115", "夸克", "quark", "迅雷", "xunlei",
                 "阿里云盘", "百度网盘", "uc网盘", "cloud.189", "磁力", "ed2k")


def http(url, headers=None, timeout=15):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout, context=NO_VERIFY) as r:
        return r.status, r.read()


ENTRY_RE = re.compile(
    r'<label[^>]*class="col-sm-2 col-form-label"[^>]*>(?P<name>[^<]*)</label>'
    r'.*?<input[^>]*value="(?P<url>[^"]+)"'
    r'.*?data-name="(?P<dname>[^"]*)"\s+data-status="(?P<status>\d+)"\s+data-speed="(?P<speed>\d+)"',
    re.S)


def parse_entries(html):
    out = []
    for m in ENTRY_RE.finditer(html):
        out.append({"name": (m.group("dname") or m.group("name") or "").strip(),
                    "url": m.group("url").replace("&amp;", "&").strip(),
                    "status": int(m.group("status")),
                    "speed": int(m.group("speed"))})
    return out


def collect_list():
    _, body = http(LIST_URL)
    entries = parse_entries(body.decode("utf-8", "ignore"))
    for page in range(2, 20):
        form = urllib.parse.urlencode({"page": "source", "type": "one", "action": "load",
                                       "paged": str(page), "append": "list-home"})
        try:
            req = urllib.request.Request(
                AJAX_URL, data=form.encode(),
                headers={"User-Agent": UA, "X-Requested-With": "XMLHttpRequest",
                         "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                         "Referer": LIST_URL})
            with urllib.request.urlopen(req, timeout=15, context=NO_VERIFY) as r:
                more = parse_entries(r.read().decode("utf-8", "ignore"))
        except Exception as e:
            print("[list] page %d 失败: %s" % (page, e))
            break
        if not more:
            break
        entries.extend(more)
    return entries


def strip_json_noise(text):
    """尽量把脏配置洗成合法 JSON：去 BOM、注释、字符串内裸换行、尾逗号。"""
    text = text.lstrip("\ufeff").strip()
    out, i, n, in_str, esc = [], 0, len(text), False, False
    while i < n:
        ch = text[i]
        if in_str:
            if esc:
                out.append(ch)
                esc = False
            elif ch == "\\":
                out.append(ch)
                esc = True
            elif ch == '"':
                out.append(ch)
                in_str = False
            elif ch in "\r\n":
                out.append("\\n")
            elif ch == "\t":
                out.append("\\t")
            else:
                out.append(ch)
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i)
            i = n if j < 0 else j + 2
            continue
        out.append(ch)
        i += 1
    text = "".join(out)
    res, k, m = [], 0, len(text)
    while k < m:
        if text[k] == ",":
            j = k + 1
            while j < m and text[j] in " \t\r\n":
                j += 1
            if j < m and text[j] in "}]":
                k += 1
                continue
        res.append(text[k])
        k += 1
    return "".join(res)


def load_config(url):
    try:
        _, body = http(url, timeout=15)
    except Exception:
        return None
    text = body.decode("utf-8", "ignore")
    for attempt in (text, strip_json_noise(text)):
        start = attempt.find("{")
        if start < 0:
            continue
        try:
            data = json.loads(attempt[start:])
        except Exception:
            continue
        if isinstance(data, dict):
            return data
    return None


def abs_ref(value, base):
    if not isinstance(value, str) or not value.strip():
        return value
    if value.strip().startswith(("http://", "https://", "csp_", "clan://")):
        return value
    return urllib.parse.urljoin(base, value)


def jar_ok(url, timeout=12):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": PROBE_UA, "Range": "bytes=0-2047"})
        with urllib.request.urlopen(req, timeout=timeout, context=NO_VERIFY) as r:
            return r.status in (200, 206) and r.read(2048)[:4] == b"PK\x03\x04"
    except Exception:
        return False


def blocked(blob, kws):
    low = str(blob).lower()
    return any(k and k in low for k in kws)


def probe(entry, kws, bad_jar_hints=()):
    data = load_config(entry["url"])
    if not data:
        return dict(entry, reason="配置不可解析（加密或非 JSON）")
    sites = [x for x in (data.get("sites") or []) if isinstance(x, dict)]
    if not sites:
        return dict(entry, reason="无站点")
    nd = sum(1 for x in sites if blocked(
        " ".join(str(x.get(k) or "") for k in ("name", "key", "api", "ext", "jar")), NETDISK_HINTS))
    if nd and nd / len(sites) > 0.2:
        return dict(entry, reason="网盘类站点 %d/%d" % (nd, len(sites)))
    spider = str(data.get("spider") or "").split(";md5;")[0].strip()
    if spider:
        spider = abs_ref(spider, entry["url"])
        if any(h and h in spider.lower() for h in bad_jar_hints):
            return dict(entry, reason="jar 会弹「非原版 App」提示")
        if not jar_ok(spider):
            return dict(entry, reason="spider jar 不可下载")
    return dict(entry, sites=len(sites),
                drpy=sum(1 for x in sites if str(x.get("type")) == "3"), spider=spider)


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    os.chdir(base)
    cfg = json.load(open("config.json", encoding="utf-8"))
    kws = [str(k).lower() for k in (cfg.get("blocklist_keywords") or [])]
    bad_jars = [str(k).lower() for k in (cfg.get("exclude_spider_hints") or [])]

    entries = collect_list()
    uniq, seen = [], set()
    for e in entries:
        if not e["url"] or e["url"] in seen or e["status"] != 0:
            continue
        if blocked(e["name"], kws) or blocked(e["url"], kws):
            continue
        seen.add(e["url"])
        uniq.append(e)
    print("[list] 共 %d 条线路，自检正常且非网盘 %d 条" % (len(entries), len(uniq)))

    with ThreadPoolExecutor(max_workers=12) as ex:
        verdicts = list(ex.map(lambda e: probe(e, kws, bad_jars), uniq))

    ok = [v for v in verdicts if "reason" not in v]
    bad = [v for v in verdicts if "reason" in v]
    ok.sort(key=lambda v: v["speed"])
    print("[probe] 通过 %d 条，剔除 %d 条" % (len(ok), len(bad)))

    os.makedirs("output", exist_ok=True)
    json.dump({"urls": [{"url": v["url"], "name": v["name"]} for v in ok]},
              open("output/tvbox.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    summary = {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "format": "多仓（urls 列表）",
        "list_url": LIST_URL,
        "listed": len(entries),
        "normal_non_netdisk": len(uniq),
        "kept": len(ok),
        "dropped": len(bad),
        "items": [{"name": v["name"], "url": v["url"], "speed_ms": v["speed"],
                   "sites": v["sites"], "drpy": v["drpy"], "spider": v["spider"]} for v in ok],
        "rejected": [{"name": v["name"], "url": v["url"], "reason": v["reason"]} for v in bad],
    }
    json.dump(summary, open("output/summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("[out] %d 个单仓 -> output/tvbox.json" % len(ok))
    return 0


if __name__ == "__main__":
    sys.exit(main())
