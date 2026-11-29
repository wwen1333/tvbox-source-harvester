#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
组装最终配置：一个「主仓」+ 合并来的纯 CMS 源。

为什么要主仓：影视仓（TVBox 系）的首页推荐、分类菜单、播放解析，靠的都是
type:3 的 drpy / csp 站点，而这些站点必须配同一个 spider jar。不同仓的 jar 里的
类名不同，一个配置只能有一个 spider，所以只能选一个仓当主仓，把它的站点和 jar
整体保留；其它仓里不依赖 jar 的纯 CMS 站点（type 0/1）再合并进来。

主仓选择：候选清单里逐个下载，校验 spider jar 真能下回来且是 zip（PK 开头），
在能用的里面选站点最多的那个。
"""
import json
import os
import re
import ssl
import sys
import urllib.parse
import urllib.request
from collections import Counter

UA = "okhttp/3.15.1"
NO_VERIFY = ssl.create_default_context()
NO_VERIFY.check_hostname = False
NO_VERIFY.verify_mode = ssl.CERT_NONE


def fetch(url, limit=600000):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=20, context=NO_VERIFY) as r:
        return r.read(limit)


def jar_ok(url, timeout=12):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Range": "bytes=0-2047"})
        with urllib.request.urlopen(req, timeout=timeout, context=NO_VERIFY) as r:
            return r.status in (200, 206) and r.read(2048)[:4] == b"PK\x03\x04"
    except Exception:
        return False


def abs_ref(value, base):
    if not isinstance(value, str):
        return value
    s = value.strip()
    if not s or s.startswith(("http://", "https://", "csp_", "clan://")):
        return value
    return urllib.parse.urljoin(base, s)


def api_key(api):
    a = re.sub(r"^https?://", "", str(api or "").strip().lower())
    return re.sub(r"[?&]ac=list$", "", a).rstrip("/")


def site_sig(s):
    """CMS 站点按 API 去重；drpy / csp 站点共用同一个 api 路径，必须按 key 去重，
    否则上百个 drpy 站点会被压成一条。"""
    t = str(s.get("type") if s.get("type") is not None else "0").strip()
    if t in ("0", "1"):
        return "api:" + api_key(s.get("api"))
    return "k:" + str(s.get("key") or s.get("name") or "").strip().lower()


def blocked(site, kws):
    blob = " ".join(str(site.get(k) or "") for k in
                    ("name", "key", "api", "ext", "jar", "playerType")).lower()
    return any(k and k in blob for k in kws)


def load_manifest(url):
    data = json.loads(fetch(url).decode("utf-8", "ignore").lstrip("\ufeff").strip())
    if not isinstance(data, dict):
        return None
    sites = data.get("sites") or []
    spider = str(data.get("spider") or "").split(";md5;")[0].strip()
    spider_abs = abs_ref(spider, url) if spider else ""
    return {"url": url, "data": data, "sites": sites, "spider": spider_abs}


def main():
    base = os.path.dirname(os.path.abspath(__file__))
    os.chdir(base)
    cfg = json.load(open("config.json", encoding="utf-8"))
    kws = [str(k).lower() for k in cfg.get("blocklist_keywords") or []]

    harv_path = os.path.join("output", "tvbox.json")
    cms_sites = []
    harv_lives = []
    if os.path.exists(harv_path):
        harv = json.load(open(harv_path, encoding="utf-8"))
        harv_lives = harv.get("lives") or []
        for s in harv.get("sites") or []:
            t = str(s.get("type") if s.get("type") is not None else "0").strip()
            api = str(s.get("api") or "").strip()
            if t in ("0", "1") and api.lower().startswith(("http://", "https://")) \
                    and not str(s.get("jar") or "").strip() and not blocked(s, kws):
                cms_sites.append(dict(s))
        print("[compose] harvester 侧 CMS 源 %d 条" % len(cms_sites))

    candidates = list(cfg.get("primary_candidates") or []) + list(cfg.get("manifests") or [])
    seen_url, best, scanned = set(), None, 0
    for url in candidates:
        if url in seen_url:
            continue
        seen_url.add(url)
        try:
            m = load_manifest(url)
        except Exception:
            continue
        if not m or not m["sites"]:
            continue
        scanned += 1
        t3 = sum(1 for s in m["sites"] if str(s.get("type")) == "3")
        if t3 == 0:
            continue
        if m["spider"] and jar_ok(m["spider"]):
            score = (len(m["sites"]), t3)
            print("[compose] 候选 %d sites / %d drpy | jar OK | %s" % (len(m["sites"]), t3, url[:58]))
            if best is None or score > best[0]:
                best = (score, m)
        if scanned >= 12 and best is not None:
            break

    if best is None:
        print("[compose] 没找到 jar 可用的主仓，保持 harvester 原输出")
        return 0

    primary = best[1]
    print("[compose] 主仓选定: %s" % primary["url"])
    print("[compose] spider: %s" % primary["spider"][:90])

    p_sites, seen_sig = [], set()
    for s in primary["sites"]:
        if not isinstance(s, dict):
            continue
        s = dict(s)
        for k in ("api", "jar", "spider"):
            if k in s:
                s[k] = abs_ref(s.get(k), primary["url"])
        if isinstance(s.get("ext"), str):
            s["ext"] = abs_ref(s["ext"], primary["url"])
        if blocked(s, kws):
            continue
        sig = site_sig(s)
        if sig in seen_sig:
            continue
        seen_sig.add(sig)
        s["name"] = s.get("name") or s.get("key") or ""
        p_sites.append(s)

    merged = list(p_sites)
    for s in cms_sites:
        sig = site_sig(s)
        k = api_key(s.get("api"))
        if not k or sig in seen_sig:
            continue
        seen_sig.add(sig)
        merged.append(s)

    max_sites = int(cfg.get("max_sites") or 0)
    if max_sites > 0:
        merged = merged[:max_sites]

    out = {"spider": primary["spider"]}
    src = primary["data"]
    for key in ("parses", "flags", "rules", "wallpaper", "logo"):
        val = src.get(key)
        if val:
            out[key] = val
    out["sites"] = merged

    seen_live, lives = set(), []
    for lv in list(src.get("lives") or []) + list(harv_lives):
        if not isinstance(lv, dict):
            continue
        u = str(lv.get("url") or "").strip()
        if not u or u in seen_live or blocked(lv, kws):
            continue
        seen_live.add(u)
        lives.append(dict(lv))
    if lives:
        out["lives"] = lives

    json.dump(out, open(harv_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    types = Counter(str(s.get("type")) for s in merged)
    sum_path = os.path.join("output", "summary.json")
    if os.path.exists(sum_path):
        summary = json.load(open(sum_path, encoding="utf-8"))
        summary["compose"] = {
            "rule": "主仓(含 spider + drpy 站点) + 其它仓测速通过的 CMS 源",
            "primary": primary["url"],
            "spider": primary["spider"],
            "primary_sites": len(p_sites),
            "merged_cms": len(merged) - len(p_sites),
            "kept_sites": len(merged),
            "type_breakdown": dict(types),
        }
        json.dump(summary, open(sum_path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    print("[compose] 主仓站点 %d + 并入 CMS %d = %d 条，类型 %s"
          % (len(p_sites), len(merged) - len(p_sites), len(merged), dict(types)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
