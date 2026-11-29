#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
影视仓 / TVBox 接口每日抓取器

流程：
  1. 读取接口清单（内置聚合源 + sources.txt 用户清单 + 可选 jsDelivr 仓库自动发现）
  2. 递归展开 多仓(urls) / 单仓(sites) / 纯文本清单 / HTML 页面
  3. 剔除网盘类站与「猫眼」类资源（关键词命中即丢弃）
  4. 并发测速：每条源探测 2 次取最优，要求 HTTP 2xx/3xx、耗时 < 阈值、响应可解析
  5. 合并输出可直接导入影视仓的 tvbox.json，并给出 CSV 报表与 summary.json

零第三方依赖，仅标准库。退出码：0 正常；1 可用源少于 min_keep（此时不覆盖上一份好配置）。
"""

import argparse
import concurrent.futures
import csv
import gzip
import io
import json
import os
import re
import socket
import ssl
import sys
import threading
import time
import urllib.parse
import urllib.request
import zlib
from collections import Counter, defaultdict

DEFAULT_UA = "okhttp/3.15.1"
# 部分源使用自签证书或握手异常，测速允许跳过证书校验（仅抓取配置与探活，不传敏感数据）
SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

HTML_LIKE = (b"<!doctype", b"<html", b"<head", b"<body")
BINARY_MAGIC = (b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"%PDF", b"\x00\x00\x00")


# ---------------------------------------------------------------- 工具函数
def ascii_url(url):
    """把含中文域名 / 中文路径 / 空格的 URL 转成 urllib 可用形式。"""
    p = urllib.parse.urlsplit(url.strip())
    host = p.hostname or ""
    try:
        host.encode("ascii")
    except UnicodeEncodeError:
        try:
            host = host.encode("idna").decode()
        except Exception:
            return url.strip()
    netloc = host
    if p.port:
        netloc = f"{netloc}:{p.port}"
    if p.username:
        cred = p.username + (":" + p.password if p.password else "")
        netloc = f"{cred}@{netloc}"
    path = urllib.parse.quote(p.path, safe="/%:@&=+$,;~!*'()[]")
    query = urllib.parse.quote(p.query, safe="=&%:@+$,;~!*'()[]/?")
    return urllib.parse.urlunsplit((p.scheme, netloc, path, query, p.fragment))


def strip_md5(spider):
    """spider 形如 url;md5;hash，取前半部分。"""
    if not spider:
        return ""
    s = str(spider).strip()
    for sep in (";md5;", ";json;", ";base64;"):
        if sep in s:
            return s.split(sep, 1)[0].strip()
    return s


def norm_text(*parts):
    return " ".join(str(p) for p in parts if p).lower()


JUNK_URL = re.compile(r"(;md5;|;json;|;base64;|\{wd\}|\{cateId\}|\{name\}|127\.0\.0\.1|localhost|/file/)")


def looks_like_manifest(url):
    """是否是值得递归展开的接口地址（排除 jar/js/图片/分享组件/本地路径）。"""
    if not isinstance(url, str):
        return False
    u = url.strip()
    if not u.startswith(("http://", "https://")):
        return False
    if JUNK_URL.search(u):
        return False
    path = urllib.parse.urlsplit(u).path.lower()
    if path.endswith((".jar", ".js", ".py", ".ico", ".png", ".jpg", ".gif", ".css", ".json.js")):
        return False
    return True


def _maybe_url(value, base):
    """把 ./jar/x.jar 这类相对引用补成绝对地址；csp_ 之类的类名原样保留。"""
    if not isinstance(value, str):
        return value
    s = value.strip()
    if not s or s.startswith(("http://", "https://", "data:", "csp_", "clan://")):
        return value
    head = s.split("?")[0]
    if s.startswith(("./", "../", "/")) or re.search(r"\.(jar|json|txt|m3u|m3u8|js|py)$", head):
        return urllib.parse.urljoin(base, s)
    return value


def resolve_refs(item, base):
    """站点/接口里的 api、jar、spider 相对路径按清单地址绝对化。"""
    for k in ("api", "jar", "spider", "_spider"):
        if k in item:
            item[k] = _maybe_url(item.get(k), base)
    return item


# ---------------------------------------------------------------- 脏 JSON 修复
def _clean_json_text(s):
    """去掉 // 行注释、/* */ 块注释与尾随逗号（都在字符串之外才处理）。"""
    out = []
    i, n = 0, len(s)
    in_str = False
    quote = ""
    esc = False
    while i < n:
        ch = s[i]
        if in_str:
            if ch == "\n":
                out.append("\\n")
                i += 1
                continue
            if ch == "\r":
                out.append("\\r")
                i += 1
                continue
            if ch == "\t":
                out.append("\\t")
                i += 1
                continue
            if ord(ch) < 0x20:
                out.append("\\u%04x" % ord(ch))
                i += 1
                continue
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == quote:
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str, quote = True, ch
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and s[i + 1] == "/":
            j = s.find("\n", i)
            if j == -1:
                break
            i = j
            continue
        if ch == "/" and i + 1 < n and s[i + 1] == "*":
            j = s.find("*/", i + 2)
            if j == -1:
                break
            i = j + 2
            continue
        if ch == ",":
            j = i + 1
            while j < n and s[j] in " \t\r\n":
                j += 1
            if j < n and s[j] in "}]":
                i += 1
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def loads_lenient(text):
    """宽松解析 JSON：容忍 BOM、注释、尾随逗号、前后杂物。解析不出来返回 None。"""
    if not text:
        return None
    text = text.lstrip("\ufeff").strip()
    for candidate in (text, None):
        if candidate is None:
            break
        try:
            return json.loads(candidate)
        except Exception:
            pass
    fixed = _clean_json_text(text)
    try:
        return json.loads(fixed)
    except Exception:
        pass
    start, end = fixed.find("{"), fixed.rfind("}")
    if start >= 0 and end > start:
        try:
            return json.loads(fixed[start:end + 1])
        except Exception:
            pass
    start, end = fixed.find("["), fixed.rfind("]")
    if start >= 0 and end > start:
        try:
            return json.loads(fixed[start:end + 1])
        except Exception:
            pass
    return None


# ---------------------------------------------------------------- HTTP
def http_get(url, timeout, ua, headers=None, max_bytes=65536):
    """返回 (status, body_bytes, ms)。失败抛异常。"""
    req = urllib.request.Request(
        ascii_url(url),
        headers={
            "User-Agent": ua,
            "Accept": "*/*",
            "Accept-Encoding": "identity",
            **(headers or {}),
        },
    )
    t0 = time.perf_counter()
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as r:
        raw = r.read(max_bytes)
        enc = (r.headers.get("Content-Encoding") or "").lower()
        if enc == "gzip":
            try:
                raw = gzip.decompress(raw)
            except Exception:
                pass
        elif enc == "deflate":
            try:
                raw = zlib.decompress(raw, -zlib.MAX_WBITS)
            except Exception:
                pass
        return r.status, raw, (time.perf_counter() - t0) * 1000.0


def looks_usable(body, min_bytes, allow_binary=False):
    """响应体是否像一份可用数据（而不是登录页 / 错误图 / 空壳）。"""
    if not body or len(body) < min_bytes:
        return False
    head = body[:256].lstrip().lower()
    if not allow_binary:
        if head.startswith(HTML_LIKE):
            return False
        if any(body[:8].startswith(m) for m in BINARY_MAGIC):
            return False
    return True


# ---------------------------------------------------------------- 抓取清单
class Harvester:
    def __init__(self, cfg):
        self.cfg = cfg
        req = cfg.get("request", {})
        self.timeout = float(req.get("timeout", 12))
        self.attempts = max(1, int(req.get("attempts", 2)))
        self.workers = max(1, int(req.get("workers", 16)))
        self.ua = req.get("user_agent") or DEFAULT_UA
        test = cfg.get("test", {})
        self.max_latency = float(test.get("max_latency_ms", 800))
        self.lives_max_latency = float(test.get("lives_max_latency_ms", 1500))
        self.min_body = int(test.get("min_body_bytes", 120))
        self.probe_timeout = float(req.get("probe_timeout", 8))
        self.ua_pool = [
            self.ua,
            "Mozilla/5.0 (Linux; Android 10; TV BOX) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/96.0.4664.104 Safari/537.36",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36",
        ]
        self.max_depth = int(cfg.get("max_depth", 3))
        self.max_manifests = int(cfg.get("max_manifests", 60))
        self.keywords = [k.lower() for k in cfg.get("blocklist_keywords", [])]
        self.include_lives = bool(cfg.get("include_lives", True))

        self.visited = set()
        self.lock = threading.Lock()
        self.manifest_ok = 0
        self.manifest_fail = []
        self.sites = []          # 原始候选站点
        self.lives = []
        self.blocked = []        # 被关键词剔除
        self.discovered_urls = []
        self._probe_cache = {}
        self._cache_lock = threading.Lock()

    # ---- 清单展开
    def fetch(self, url):
        last_err = ""
        for i in range(self.attempts):
            try:
                status, body, ms = http_get(url, self.timeout, self.ua, max_bytes=400000)
                if status >= 400:
                    last_err = f"HTTP {status}"
                    continue
                return body, ms, ""
            except Exception as e:
                last_err = f"{type(e).__name__}: {str(e)[:80]}"
        return None, 0.0, last_err

    def harvest_url(self, url, depth=0, name_hint=""):
        url = (url or "").strip()
        if not url or depth > self.max_depth or not looks_like_manifest(url):
            return
        with self.lock:
            if url in self.visited or len(self.visited) >= self.max_manifests:
                return
            self.visited.add(url)

        body, ms, err = self.fetch(url)
        if body is None:
            with self.lock:
                self.manifest_fail.append({"url": url, "error": err})
            return

        text = body.decode("utf-8", "ignore").lstrip("\ufeff").strip()
        data = loads_lenient(text)

        # 1) JSON：多仓 / 单仓 / 纯 URL 数组
        if isinstance(data, dict):
            with self.lock:
                self.manifest_ok += 1
            spider = _maybe_url(strip_md5(data.get("spider") or ""), url)
            if isinstance(data.get("urls"), list):
                for item in data["urls"]:
                    if isinstance(item, dict) and item.get("url"):
                        self.harvest_url(str(item["url"]), depth + 1, item.get("name", ""))
                    elif isinstance(item, str):
                        self.harvest_url(item, depth + 1)
            for s in data.get("sites") or []:
                if isinstance(s, dict):
                    s = resolve_refs(dict(s), url)
                    s["_src"] = url
                    s["_spider"] = spider
                    s["_src_name"] = name_hint
                    with self.lock:
                        self.sites.append(s)
            for lv in data.get("lives") or []:
                if isinstance(lv, dict) and lv.get("url"):
                    lv = resolve_refs(dict(lv), url)
                    lv["_src"] = url
                    with self.lock:
                        self.lives.append(lv)
            return

        if isinstance(data, list):
            with self.lock:
                self.manifest_ok += 1
            for item in data:
                if isinstance(item, str):
                    self.harvest_url(item, depth + 1)
                elif isinstance(item, dict) and item.get("url"):
                    self.harvest_url(str(item["url"]), depth + 1, item.get("name", ""))
            return

        # 2) 纯文本清单：整体得像“一行一个地址”，否则说明是解析失败的 JSON，不要硬抓里面的链接
        if "{" in text[:3000] or "}" in text[:3000]:
            with self.lock:
                self.manifest_fail.append({"url": url, "error": "JSON 解析失败"})
            return
        lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.strip().startswith(("#", "//"))]
        candidates = []
        for line in lines:
            m = re.search(r"(https?://[^\s,|\"']+)", line)
            if m and looks_like_manifest(m.group(1)):
                candidates.append(m.group(1))
        if candidates and len(candidates) / max(1, len(lines)) >= 0.6:
            with self.lock:
                self.manifest_ok += 1
            for u in candidates[:20]:
                self.harvest_url(u, depth + 1)
            return

        # 3) HTML 页面：抓其中的 .json/.txt 链接（最多 3 个）
        if b"<html" in body[:2000].lower() or b"href=" in body[:2000].lower():
            hrefs = re.findall(r'href=["\']([^"\']+\.(?:json|txt|m3u))["\']', text, re.I)
            if hrefs:
                with self.lock:
                    self.manifest_ok += 1
                for h in hrefs[:3]:
                    self.harvest_url(urllib.parse.urljoin(url, h), depth + 1)
                return

        with self.lock:
            self.manifest_fail.append({"url": url, "error": "无法识别的格式"})

    # ---- 过滤
    def is_blocked(self, site):
        blob = norm_text(
            site.get("name"), site.get("key"), site.get("api"), site.get("ext"),
            site.get("jar"), site.get("playerType"),
        )
        for kw in self.keywords:
            if kw and kw in blob:
                return kw
        return ""

    def collect(self, urls):
        top = sorted({u.strip() for u in urls if looks_like_manifest((u or "").strip())})
        print(f"[harvest] 顶层清单 {len(top)} 条，并发展开（最多 {self.max_manifests} 个节点）")
        if top:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(top))) as pool:
                list(pool.map(lambda u: self.harvest_url(u, 0), top))
        # 去重（key 优先，其次 name+api）
        seen = set()
        kept = []
        for s in self.sites:
            name = str(s.get("name") or "").strip()
            api = str(s.get("api") or "").strip()
            if not name and not api:
                continue
            sig = (str(s.get("key") or name).strip().lower(), api.lower())
            if sig in seen:
                continue
            seen.add(sig)
            kept.append(s)
        self.sites = kept

    # ---- 测速
    def probe_plan(self, site):
        """返回 (模式, 主探测URL, 备用URL)。模式: api / jar / spider / None"""
        api = str(site.get("api") or "").strip()
        jar = str(site.get("jar") or "").strip()
        spider = strip_md5(site.get("_spider") or "")
        if jar.startswith(("http://", "https://")):
            return "jar", jar, None
        if api.startswith(("http://", "https://")):
            if api.split("?")[0].lower().endswith(".jar"):
                return "jar", api, None
            if "ac=" in api or "?" in api:
                return "api", api, None
            sep = "&" if "?" in api else "?"
            return "api", api + sep + "ac=list", api
        if spider.startswith(("http://", "https://")):
            return "spider", spider, None
        return None, None, None

    def _probe_once(self, mode, url, ua):
        headers = None
        if mode == "jar":
            headers = {"Range": "bytes=0-2047"}
        status, body, ms = http_get(
            url, self.probe_timeout, ua, headers=headers,
            max_bytes=65536 if mode != "jar" else 2048,
        )
        if not looks_usable(body, 24 if mode == "jar" else self.min_body, allow_binary=(mode == "jar")):
            raise ValueError("响应不可解析")
        return status, ms

    def measure(self, site):
        mode, primary, fallback = self.probe_plan(site)
        if not primary:
            return {"keep": False, "status": "untestable", "latency": None,
                    "method": "none", "reason": "没有可探测地址"}
        cache_key = (mode, primary, fallback or "")
        with self._cache_lock:
            cached = self._probe_cache.get(cache_key)
        if cached is not None:
            return dict(cached)
        targets = [primary] + ([fallback] if fallback else [])
        best = None
        errors = []
        for target in targets:
            for i in range(self.attempts):
                try:
                    status, ms = self._probe_once(mode, target, self.ua_pool[i % len(self.ua_pool)])
                    if best is None or ms < best[1]:
                        best = (status, ms, target)
                    break  # 该目标成功一次即可
                except Exception as e:
                    msg = str(e)[:60]
                    errors.append(msg)
                    if "getaddrinfo" in msg or "Name or service not known" in msg:
                        break  # DNS 都不通，重试无意义
                    time.sleep(2.0 if "429" in msg else 0.2)
            if best is not None:
                break
        if best is None:
            result = {"keep": False, "status": "fail", "latency": None, "method": mode,
                      "reason": "无法访问(" + (errors[-1] if errors else "err") + ")"}
        else:
            status, ms, _ = best
            if ms > self.max_latency:
                result = {"keep": False, "status": "slow", "latency": round(ms), "method": mode,
                          "reason": f"耗时 {round(ms)}ms 超过 {int(self.max_latency)}ms"}
            else:
                result = {"keep": True, "status": "ok", "latency": round(ms), "method": mode, "reason": ""}
        with self._cache_lock:
            self._probe_cache[cache_key] = dict(result)
        return result

    def run_tests(self, items):
        results = {}
        with concurrent.futures.ThreadPoolExecutor(max_workers=self.workers) as pool:
            futs = {pool.submit(self.measure, s): i for i, s in enumerate(items)}
            for fut in concurrent.futures.as_completed(futs):
                i = futs[fut]
                try:
                    results[i] = fut.result()
                except Exception as e:
                    results[i] = {"keep": False, "status": "fail", "latency": None,
                                  "method": "?", "reason": type(e).__name__}
        return [results.get(i, {"keep": False, "status": "fail", "latency": None,
                                "method": "?", "reason": "no-result"}) for i in range(len(items))]


def _probe_live(url, timeout, ua, limit):
    """直播源探活：能拉到播放列表且不超时即视为可用。"""
    try:
        status, body, ms = http_get(url, timeout, ua, max_bytes=65536)
        if status < 400 and ms <= limit and looks_usable(body, 60):
            return True, round(ms)
    except Exception:
        pass
    return False, None


# ---------------------------------------------------------------- 主流程
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--sources", default="sources.txt")
    ap.add_argument("--no-test", action="store_true", help="跳过测速（仅抓取与过滤）")
    ap.add_argument("--allow-empty", action="store_true", help="可用源不足 min_keep 时仍写出配置")
    ap.add_argument("--repo", default="", help="owner/repo，用于生成订阅链接")
    args = ap.parse_args()

    here = os.path.dirname(os.path.abspath(__file__))
    os.chdir(here)

    with open(args.config, "r", encoding="utf-8") as f:
        cfg = json.load(f)

    urls = list(cfg.get("manifests") or [])
    # 用户清单
    if os.path.exists(args.sources):
        with open(args.sources, "r", encoding="utf-8") as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if not line or line.startswith("//"):
                    continue
                if "|" in line:
                    line = line.split("|")[-1].strip()
                if line.startswith(("http://", "https://")):
                    urls.append(line)
    # 自动发现（jsDelivr 列目录）
    for repo in cfg.get("discover_repos") or []:
        try:
            path, branch = (repo.split("@", 1) + ["main"])[:2] if "@" in repo else (repo, "main")
            pkg = f"https://data.jsdelivr.com/v1/packages/gh/{path}@{branch}"
            _, body, _ = http_get(pkg, 15, DEFAULT_UA, max_bytes=400000)
            meta = json.loads(body.decode("utf-8", "ignore"))
            found = []

            def walk(node):
                if isinstance(node, dict):
                    if node.get("type") == "file" and str(node.get("name", "")).lower().endswith(
                        (".json", ".txt")
                    ):
                        found.append(node.get("name"))
                    for f in node.get("files") or []:
                        walk(f)

            walk(meta)
            for fn in found[:8]:
                if not str(fn).startswith("/"):
                    fn = "/" + str(fn)
                urls.append(f"https://cdn.jsdelivr.net/gh/{path}@{branch}{fn}")
        except Exception as e:
            print(f"[discover] {repo} 失败：{type(e).__name__}", file=sys.stderr)

    t_start = time.time()
    h = Harvester(cfg)
    print(f"[harvest] 待抓取清单 {len(urls)} 条")
    h.collect(urls)

    # 过滤
    candidates = []
    for s in h.sites:
        kw = h.is_blocked(s)
        if kw:
            h.blocked.append(dict(s, _blocked_by=kw))
        else:
            candidates.append(s)

    print(f"[harvest] 清单成功 {h.manifest_ok} / 失败 {len(h.manifest_fail)}；"
          f"候选站点 {len(h.sites)}，命中黑名单 {len(h.blocked)}，待测 {len(candidates)}")

    # 测速
    if args.no_test:
        results = [{"keep": True, "status": "skip", "latency": None, "method": "skip", "reason": ""}
                   for _ in candidates]
    else:
        print(f"[test] 并发测速 {len(candidates)} 条，阈值 {int(h.max_latency)}ms，每条约 {h.attempts} 次")
        results = h.run_tests(candidates)

    # 同 key 只留最快
    best_by_key = {}
    for s, r in zip(candidates, results):
        if not r["keep"]:
            continue
        k = str(s.get("key") or s.get("name")).strip().lower()
        cur = best_by_key.get(k)
        if cur is None or (r["latency"] or 0) < (cur[1]["latency"] or 1e9):
            best_by_key[k] = (s, r)

    kept_sites = [pair[0] for pair in best_by_key.values()]
    kept_sites.sort(
        key=lambda s: (
            best_by_key[str(s.get("key") or s.get("name")).strip().lower()][1]["latency"] or 1e9,
            str(s.get("name") or ""),
        )
    )

    # 全局 spider：选覆盖站点最多的那个
    spider_vote = Counter()
    for s in kept_sites:
        sp = strip_md5(s.get("_spider") or "")
        if sp.startswith(("http://", "https://")):
            spider_vote[sp] += 1
    global_spider = spider_vote.most_common(1)[0][0] if spider_vote else ""

    # csp 类站点（api 不是 URL）必须与本配置 spider 一致，否则无法工作
    dropped_spider = []
    final_sites = []
    for s in kept_sites:
        api = str(s.get("api") or "").strip()
        jar = str(s.get("jar") or "").strip()
        if not api.startswith(("http://", "https://")) and not jar.startswith(("http://", "https://")):
            if strip_md5(s.get("_spider") or "") != global_spider:
                dropped_spider.append(s)
                continue
        final_sites.append(s)

    max_sites = int(cfg.get("max_sites", 80))
    if max_sites > 0:
        final_sites = final_sites[:max_sites]

    # 只有确实有站点依赖全局 spider 时才写进配置，避免塞一个用不上（甚至已失效）的 jar
    needs_spider = any(
        not str(s.get("api") or "").strip().startswith(("http://", "https://"))
        and not str(s.get("jar") or "").strip().startswith(("http://", "https://"))
        for s in final_sites
    )
    if not needs_spider:
        global_spider = ""

    # lives
    kept_lives = []
    if h.include_lives:
        seen = set()
        live_candidates = []
        for lv in h.lives:
            u = str(lv.get("url") or "").strip()
            if not u or u in seen:
                continue
            seen.add(u)
            blob = norm_text(lv.get("name"), u)
            if any(kw in blob for kw in h.keywords):
                continue
            live_candidates.append(lv)
        if live_candidates and not args.no_test:
            kept_lives_raw = []
            with concurrent.futures.ThreadPoolExecutor(max_workers=h.workers) as pool:
                futs = [
                    pool.submit(_probe_live, lv.get("url"), h.timeout, h.ua, h.lives_max_latency)
                    for lv in live_candidates
                ]
                for lv, fut in zip(live_candidates, futs):
                    try:
                        ok, ms = fut.result()
                    except Exception:
                        ok, ms = False, None
                    if ok:
                        kept_lives_raw.append(dict(lv, _latency=ms))
            kept_lives = kept_lives_raw
        elif live_candidates:
            kept_lives = live_candidates

    # 组装配置
    out_cfg = {}
    if global_spider:
        out_cfg["spider"] = global_spider
    primary = next((s for s in kept_sites if s.get("_src")), None)
    src_cfg_cache = {}
    for key_name in ("parses", "flags", "wallpaper", "rules"):
        val = None
        if primary:
            src = primary.get("_src")
            if src not in src_cfg_cache:
                body, _, _ = h.fetch(src) if src else (None, 0, "")
                src_cfg_cache[src] = loads_lenient((body or b"").decode("utf-8", "ignore")) or {}
            val = (src_cfg_cache.get(src) or {}).get(key_name)
        if key_name == "rules" and isinstance(val, list) and len(json.dumps(val, ensure_ascii=False)) > 20000:
            val = None
        if val:
            out_cfg[key_name] = val

    clean_sites = []
    for s in final_sites:
        item = {k: v for k, v in s.items() if not k.startswith("_")}
        r = best_by_key[str(s.get("key") or s.get("name")).strip().lower()][1]
        item["name"] = item.get("name") or s.get("key") or ""
        clean_sites.append(item)
    out_cfg["sites"] = clean_sites
    if kept_lives:
        out_cfg["lives"] = [{k: v for k, v in lv.items() if not k.startswith("_")} for lv in kept_lives]

    # 统计
    stats = Counter(r["status"] for r in results)
    kept_keys = {str(s.get("key") or s.get("name")).strip().lower() for s in final_sites}
    slow = sum(1 for s, r in zip(candidates, results)
               if r["status"] == "slow")
    fail = sum(1 for s, r in zip(candidates, results) if r["status"] == "fail")
    untestable = sum(1 for s, r in zip(candidates, results) if r["status"] == "untestable")

    # 输出目录
    outdir = cfg.get("output", {}).get("dir", "output")
    os.makedirs(outdir, exist_ok=True)
    cfg_path = os.path.join(outdir, cfg.get("output", {}).get("config", "tvbox.json").replace("output/", ""))
    report_path = os.path.join(outdir, cfg.get("output", {}).get("report", "report.csv").replace("output/", ""))
    summary_path = os.path.join(outdir, cfg.get("output", {}).get("summary", "summary.json").replace("output/", ""))

    min_keep = int(cfg.get("min_keep", 5))
    ok_enough = len(final_sites) >= min_keep
    wrote_config = ok_enough or args.allow_empty

    repo = args.repo or os.environ.get("GITHUB_REPOSITORY") or cfg.get("repo", "")
    sub = {}
    if repo:
        branch = cfg.get("branch", "main")
        rel = os.path.relpath(cfg_path, ".").replace(os.sep, "/")
        sub["raw"] = f"https://raw.githubusercontent.com/{repo}/{branch}/{rel}"
        sub["jsdelivr"] = f"https://cdn.jsdelivr.net/gh/{repo}@{branch}/{rel}"

    if wrote_config:
        with open(cfg_path, "w", encoding="utf-8") as f:
            json.dump(out_cfg, f, ensure_ascii=False, indent=2)
    else:
        print(f"[warn] 可用源仅 {len(final_sites)} 条（< min_keep={min_keep}），保留上一份配置不覆盖")

    # CSV 报表
    with open(report_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["序号", "名称", "key", "type", "探测方式", "延迟ms", "HTTP", "判定", "保留", "原因", "API", "来源清单"])
        idx = 0
        for s, r in zip(candidates, results):
            idx += 1
            w.writerow([
                idx, s.get("name", ""), s.get("key", ""), s.get("type", ""), r["method"],
                r["latency"] if r["latency"] is not None else "",
                r["status"], r["status"], "是" if r["keep"] else "否", r["reason"],
                (s.get("api") or "")[:160], s.get("_src", ""),
            ])
        for s in h.blocked:
            idx += 1
            w.writerow([idx, s.get("name", ""), s.get("key", ""), s.get("type", ""),
                        "-", "", "", "blacklist", "否", f"命中关键词「{s.get('_blocked_by')}」",
                        (s.get("api") or "")[:160], s.get("_src", "")])
        for s in dropped_spider:
            idx += 1
            w.writerow([idx, s.get("name", ""), s.get("key", ""), s.get("type", ""),
                        "-", "", "", "spider-mismatch", "否", "依赖的 spider 与本配置不一致",
                        (s.get("api") or "")[:160], s.get("_src", "")])

    summary = {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime()),
        "run_seconds": round(time.time() - t_start, 1),
        "thresholds": {"max_latency_ms": h.max_latency, "attempts": h.attempts,
                       "probe_workers": h.workers},
        "manifests": {"total": len(h.visited), "ok": h.manifest_ok,
                      "failed": len(h.manifest_fail),
                      "failed_list": sorted(h.manifest_fail, key=lambda x: x.get("url", ""))},
        "candidates": len(h.sites),
        "blocked_by_keyword": len(h.blocked),
        "tested": len(candidates),
        "test_ok": stats.get("ok", 0) + (len(candidates) if args.no_test else 0),
        "too_slow": slow,
        "unreachable": fail,
        "untestable": untestable,
        "duplicate_or_slower": max(0, stats.get("ok", 0) - len(final_sites)),
        "dropped_by_spider": len(dropped_spider),
        "kept_sites": len(final_sites),
        "kept_lives": len(kept_lives),
        "type_breakdown": dict(Counter(str(s.get("type")) for s in final_sites)),
        "subscription": sub,
        "status": "ok" if ok_enough else "insufficient",
    }
    with open(summary_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, ensure_ascii=False, indent=2)

    print("\n==== 结果 ====")
    print(f"清单：成功 {h.manifest_ok}，失败 {len(h.manifest_fail)}")
    print(f"候选 {len(h.sites)} → 黑名单剔除 {len(h.blocked)} → 测速 {len(candidates)}")
    print(f"测速结果：可用 {stats.get('ok', 0)}，慢 {slow}，不可访问 {fail}，无法探测 {untestable}")
    print(f"最终保留站点 {len(final_sites)} 条，直播源 {len(kept_lives)} 条")
    if sub:
        print(f"订阅(raw)：{sub['raw']}")
    print(f"产物：{cfg_path} / {report_path} / {summary_path}")

    if not ok_enough:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
