#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
聚玩盒子单仓 -> 影视仓配置（秒播 + APP + 分类齐全的采集站）

两件事：
  A. 站点筛选：把底仓的站点拉下来，删掉全部 4K，只留名字含「秒播」或「APP」的。
  B. 补分类：影视仓首页头部那排分类是「当前源自带的 class」，秒播/APP 源只有几类，
     所以从所有单仓里收集纯采集站（type 0/1），挑类目多、点开有内容、没有擦边类目的
     放到 sites 最前面，首页分类就多了。

为什么不能直接改多仓子仓：子仓内容是对方站点的，我们改不了，只能自己拉下来重组。
"""
import datetime
import json
import os
import re
import ssl
import sys
import time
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

# 只留一个字面“伦理片”的站还能忍（主流 29~39 类）；出现擦边/三级/写真/里番这类就整站不要
HARD_BANNED_CLASS = ("理论片", "擦边", "三级", "写真", "两性", "福利", "情色", "成人",
                     "里番", "4k", "网盘", "磁力", "网赚")
CMS_MIN_CLASSES = 12
CMS_MAX_ELAPSED_MS = 1500
CMS_MIN_ITEMS = 10
CMS_MAX_DETAIL_MS = 4500
CMS_PICK = 3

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
        more = []
        for attempt in range(3):
            try:
                req = urllib.request.Request(
                    AJAX_URL, data=form.encode(),
                    headers={"User-Agent": UA, "X-Requested-With": "XMLHttpRequest",
                             "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
                             "Referer": LIST_URL})
                with urllib.request.urlopen(req, timeout=15, context=NO_VERIFY) as r:
                    more = parse_entries(r.read().decode("utf-8", "ignore"))
                break
            except Exception as e:
                print("[list] page %d 第 %d 次失败: %s" % (page, attempt + 1, e))
                time.sleep(1 + attempt)
        if not more:
            break
        entries.extend(more)
    return entries


def strip_json_noise(text):
    """把脏配置洗成合法 JSON：去 BOM、注释、字符串内裸换行、尾逗号。"""
    text = text.lstrip(chr(0xFEFF)).strip()
    out, i, n, in_str, esc = [], 0, len(text), False, False
    while i < n:
        ch = text[i]
        if in_str:
            if esc:
                out.append(ch)
                esc = False
            elif ch == chr(92):
                out.append(ch)
                esc = True
            elif ch == '"':
                out.append(ch)
                in_str = False
            elif ch in (chr(13), chr(10)):
                out.append(chr(92) + "n")
            elif ch == chr(9):
                out.append(chr(92) + "t")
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
            j = text.find(chr(10), i)
            i = n if j < 0 else j
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i)
            i = n if j < 0 else j + 2
            continue
        out.append(ch)
        i += 1
    joined = "".join(out)
    res, k, m = [], 0, len(joined)
    while k < m:
        if joined[k] == ",":
            j = k + 1
            while j < m and joined[j] in (chr(32), chr(9), chr(13), chr(10)):
                j += 1
            if j < m and joined[j] in "}]":
                k += 1
                continue
        res.append(joined[k])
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
            return r.status in (200, 206) and r.read(4) == b"PK" + bytes([3, 4])
    except Exception:
        return False


def blocked(blob, kws):
    low = str(blob).lower()
    return any(k and k in low for k in kws)


def is_fourk(site):
    return "4k" in str(site.get("name") or "").lower()


def is_miaobo(site):
    return "秒播" in str(site.get("name") or "")


def is_app(site):
    return "app" in str(site.get("name") or "").lower()


def evaluate(entry, kws, bad_jar_hints):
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
    if not spider:
        return dict(entry, reason="没有 spider，站点跑不起来")
    spider = abs_ref(spider, entry["url"])
    if any(h and h in spider.lower() for h in bad_jar_hints):
        return dict(entry, reason="jar 会弹「非原版 App」提示")
    if not jar_ok(spider):
        return dict(entry, reason="spider jar 不可下载")

    cms = [dict(x) for x in sites
           if str(x.get("type") if x.get("type") is not None else "0") in ("0", "1")
           and str(x.get("api") or "").strip().lower().startswith(("http://", "https://"))
           and not str(x.get("jar") or "").strip()
           and not blocked(str(x.get("name")) + " " + str(x.get("api")), NETDISK_HINTS)]
    kept = [s for s in sites if not is_fourk(s) and (is_miaobo(s) or is_app(s))]
    data["sites"] = kept
    return dict(entry, spider=spider, config=data, cms=cms, sites=len(sites), kept=len(kept),
                miaobo=sum(1 for s in kept if is_miaobo(s)),
                app=sum(1 for s in kept if is_app(s)),
                dropped_4k=sum(1 for s in sites if is_fourk(s)))


def api_clean(api):
    return re.sub(r"^https?://", "", str(api or "").strip().lower()).rstrip("/")


def cms_classes(api):
    """拉 CMS 的 ac=class，返回 (类目名列表, 耗时ms)。"""
    base = str(api).strip()
    for ac in ("class", "list"):
        url = base + (("" if "?" in base else "?") + "ac=" + ac)
        t0 = time.time()
        data = None
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, headers={"User-Agent": PROBE_UA})
                with urllib.request.urlopen(req, timeout=8, context=NO_VERIFY) as r:
                    data = json.loads(r.read().decode("utf-8", "ignore"))
                break
            except Exception:
                time.sleep(0.6)
        if not isinstance(data, dict):
            continue
        names = [str(c.get("type_name") or "").strip() for c in (data.get("class") or [])
                 if isinstance(c, dict)]
        names = [n for n in names if n]
        if names:
            return names, int((time.time() - t0) * 1000)
    return None, 0


def cms_detail(api):
    """拉一次分类首页列表，返回 (条数, 耗时ms)。优先 detail，退回 videolist/list。"""
    base = str(api).strip()
    best = (0, 99999)
    for ac in ("ac=detail&pg=1", "ac=videolist&pg=1", "ac=list&pg=1"):
        url = base + (("&" if "?" in base else "?") + ac)
        t0 = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": PROBE_UA})
            with urllib.request.urlopen(req, timeout=10, context=NO_VERIFY) as r:
                data = json.loads(r.read().decode("utf-8", "ignore"))
        except Exception:
            continue
        n = len(data.get("list") or []) if isinstance(data, dict) else 0
        ms = int((time.time() - t0) * 1000)
        if n >= CMS_MIN_ITEMS and ms < best[1]:
            best = (n, ms)
            break
    return best


def pick_cms_sources(verdicts):
    """从所有单仓里收集纯采集站，挑类目多、点开有内容、没有擦边类目的几个。"""
    uniq, seen = [], set()
    for v in verdicts:
        for s in v.get("cms") or []:
            a = api_clean(s.get("api"))
            if not a or a in seen:
                continue
            seen.add(a)
            uniq.append(s)
    print("[cms] 候选采集站 %d 个，开始测类目" % len(uniq))
    if not uniq:
        return []

    def check(s, min_classes, max_ms):
        api = str(s.get("api")).strip()
        names, ms = cms_classes(api)
        if not names or len(names) < min_classes or ms > max_ms:
            return None
        low = " ".join(names).lower()
        if any(b in low for b in HARD_BANNED_CLASS):
            return None
        if not any(w in low for w in ("电影", "剧", "动漫")):
            return None
        # 关键：分类点开必须有内容。像 xy.183933.xyz 那类站 ac=class 有类目、
        # ac=detail 却返回空列表，表现就是“头部菜单有分类、点进去没数据”。
        items, det_ms = cms_detail(api)
        if items < CMS_MIN_ITEMS or det_ms > CMS_MAX_DETAIL_MS:
            print("[cms] 跳过 %s：%d 类但列表只拿到 %d 条 / %dms"
                  % (s.get("name"), len(names), items, det_ms))
            return None
        out = dict(s)
        out["class_count"] = len(names)
        out["elapsed_ms"] = ms
        out["class_names"] = names
        out["items"] = items
        out["detail_ms"] = det_ms
        return out

    with ThreadPoolExecutor(max_workers=12) as ex:
        rows = [r for r in ex.map(lambda s: check(s, CMS_MIN_CLASSES, CMS_MAX_ELAPSED_MS), uniq) if r]
    if not rows:
        print("[cms] 严格条件没挑到，放宽到 >=10 类 / <=2500ms")
        with ThreadPoolExecutor(max_workers=8) as ex:
            rows = [r for r in ex.map(lambda s: check(s, 10, 2500), uniq) if r]
    rows.sort(key=lambda r: (r["detail_ms"], -r["class_count"]))
    # 同一套类目的站（同一家采集，只是域名不同）只留一个，别在首页刷三个一样的分类条
    picked, seen_sig = [], set()
    for r in rows:
        sig = "|".join(sorted(r["class_names"]))
        if sig in seen_sig:
            continue
        seen_sig.add(sig)
        picked.append(r)
        if len(picked) >= CMS_PICK:
            break
    for r in picked:
        print("[cms] 选中 %s：%d 个类目 / %dms，首页 %d 条"
              % (r.get("name"), r["class_count"], r["elapsed_ms"], r["items"]))
    return picked


def write_config(path, spider, data, sites):
    out = {"spider": spider}
    for key in ("parses", "flags", "rules", "wallpaper", "logo"):
        if data.get(key):
            out[key] = data[key]
    out["sites"] = sites
    if data.get("lives"):
        out["lives"] = data["lives"]
    json.dump(out, open(path, "w", encoding="utf-8"), ensure_ascii=False, indent=2)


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
        verdicts = list(ex.map(lambda e: evaluate(e, kws, bad_jars), uniq))

    ok = [v for v in verdicts if "reason" not in v and v["kept"] > 0]
    bad = [v for v in verdicts if "reason" in v or v["kept"] == 0]
    for v in verdicts:
        if "reason" not in v and v["kept"] == 0:
            v["reason"] = "过滤后没有秒播/APP 站点"

    both = [v for v in ok if v["miaobo"] and v["app"]]
    both.sort(key=lambda v: (-v["kept"], v["speed"]))
    pool = both or ok
    if not pool:
        print("[err] 没有可用基准仓")
        return 1
    best = pool[0]

    cms_picked = pick_cms_sources(verdicts)
    drop_keys = ("class_count", "elapsed_ms", "class_names", "items", "detail_ms")
    cms_sites = [{k: val for k, val in r.items() if k not in drop_keys} for r in cms_picked]
    main_sites = cms_sites + list(best["config"]["sites"])

    os.makedirs("output", exist_ok=True)
    write_config("output/tvbox.json", best["spider"], best["config"], main_sites)

    appv = sorted([v for v in ok if v["app"]], key=lambda v: (-v["app"], v["speed"]))
    variants = []
    if appv:
        a = appv[0]
        a_sites = [s for s in a["config"]["sites"] if is_app(s)]
        write_config("output/tvbox-app.json", a["spider"], a["config"], a_sites)
        variants.append({"file": "output/tvbox-app.json", "base": a["url"],
                          "name": a["name"], "sites": len(a_sites)})

    summary = {
        "generated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "format": "单仓（秒播 + APP 站点，已删 4K）+ 分类采集站",
        "list_url": LIST_URL,
        "listed": len(entries),
        "normal_non_netdisk": len(uniq),
        "candidates": len(ok),
        "chosen": {"name": best["name"], "url": best["url"], "spider": best["spider"],
                   "sites_total": best["sites"], "kept": best["kept"],
                   "miaobo": best["miaobo"], "app": best["app"],
                   "dropped_4k": best["dropped_4k"]},
        "cms_sources": [{"name": r.get("name"), "api": r.get("api"),
                         "classes": r["class_count"], "elapsed_ms": r["elapsed_ms"],
                         "items": r["items"], "detail_ms": r["detail_ms"],
                         "class_names": r["class_names"]} for r in cms_picked],
        "variants": variants,
        "ranking": [{"name": v["name"], "url": v["url"], "kept": v["kept"],
                     "miaobo": v["miaobo"], "app": v["app"],
                     "dropped_4k": v["dropped_4k"], "speed_ms": v["speed"]} for v in
                    sorted(ok, key=lambda v: -v["kept"])],
        "rejected": [{"name": v["name"], "url": v["url"], "reason": v["reason"]} for v in bad],
    }
    json.dump(summary, open("output/summary.json", "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("[out] 基准仓 %s：%d 条（秒播 %d / APP %d，删 4K %d）+ 分类站 %d 个，共 %d 条站点"
          % (best["name"], best["kept"], best["miaobo"], best["app"], best["dropped_4k"],
             len(cms_sites), len(main_sites)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
