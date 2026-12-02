"""各个内容来源的抓取函数。

每个函数返回 item 列表，item 是 dict：
    title  标题
    url    链接
    desc   原文摘要/描述（给大模型做摘要用，可以为空）
    extra  显示在标题后面的小字，比如 "★ 1,234 今日" / "320 分"
抓取失败直接抛异常，由 brief.py 统一记录，不影响其他来源。
"""
import html
import json
import os
import re
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta

UA = "Mozilla/5.0 (X11; Linux x86_64) daily-brief/1.0"
TIMEOUT = 20


def http_get(url, headers=None, retries=1):
    h = {"User-Agent": UA}
    if headers:
        h.update(headers)
    last = None
    for _ in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=h)
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return r.read().decode("utf-8", errors="replace")
        except Exception as e:  # noqa: BLE001
            last = e
    raise last


def clean_text(s, limit=300):
    """去掉 HTML 标签、反转义、压空白，截断。"""
    if not s:
        return ""
    s = re.sub(r"<[^>]+>", " ", s)
    s = html.unescape(s)
    s = re.sub(r"\s+", " ", s).strip()
    return s[:limit]


# ---------- GitHub Trending ----------

def parse_trending(page):
    items = []
    for block in page.split('<article class="Box-row">')[1:]:
        m = re.search(r'<h2[^>]*>.*?href="/([^"/]+/[^"/]+)"', block, re.S)
        if not m:
            continue
        repo = m.group(1).strip()
        d = re.search(r'<p class="col-9[^"]*">(.*?)</p>', block, re.S)
        lang = re.search(r'itemprop="programmingLanguage">([^<]+)<', block)
        today = re.search(r'([\d,]+) stars? today', block)
        extra = []
        if lang:
            extra.append(lang.group(1).strip())
        if today:
            extra.append("★ " + today.group(1) + " 今日")
        items.append({
            "title": repo,
            "url": "https://github.com/" + repo,
            "desc": clean_text(d.group(1)) if d else "",
            "extra": " · ".join(extra),
        })
    return items


def github_trending(cfg):
    out, seen = [], set()
    for lang in cfg.get("languages", [""]):
        url = "https://github.com/trending" + (f"/{lang}" if lang else "") + "?since=daily"
        for it in parse_trending(http_get(url)):
            if it["url"] not in seen:
                seen.add(it["url"])
                out.append(it)
    if not out:
        raise RuntimeError("Trending 页面没解析出项目（页面结构可能变了）")
    return out


# ---------- Hacker News（Algolia API）----------

def hackernews(cfg):
    data = json.loads(http_get(
        "https://hn.algolia.com/api/v1/search?tags=front_page&hitsPerPage=50"))
    hits = [h for h in data.get("hits", []) if (h.get("points") or 0) >= cfg.get("min_points", 0)]
    hits.sort(key=lambda h: h.get("points") or 0, reverse=True)
    out = []
    for h in hits:
        hn_link = f"https://news.ycombinator.com/item?id={h['objectID']}"
        out.append({
            "title": h.get("title") or "",
            "url": h.get("url") or hn_link,
            "desc": "",
            "extra": f"{h.get('points', 0)} 分 · {h.get('num_comments') or 0} 评论",
        })
    return out


# ---------- V2EX 热门 ----------

def v2ex(cfg):
    data = json.loads(http_get("https://www.v2ex.com/api/topics/hot.json"))
    out = []
    for t in data:
        node = (t.get("node") or {}).get("title", "")
        out.append({
            "title": t.get("title", ""),
            "url": t.get("url", ""),
            "desc": clean_text(t.get("content", "")),
            "extra": f"V2EX · {node} · {t.get('replies', 0)} 回复",
        })
    return out


# ---------- RSS / Atom ----------

def _local(tag):
    return tag.rsplit("}", 1)[-1]


def parse_feed(text, source_name):
    text = text.lstrip("﻿ \r\n\t")
    root = ET.fromstring(text)
    out = []
    # RSS 2.0：channel/item；Atom：entry
    entries = [e for e in root.iter() if _local(e.tag) in ("item", "entry")]
    for e in entries:
        fields = {}
        for c in e:
            name = _local(c.tag)
            if name == "link":
                href = c.get("href")
                if href and c.get("rel", "alternate") == "alternate":
                    fields.setdefault("link", href)
                elif c.text and c.text.strip():
                    fields.setdefault("link", c.text.strip())
            elif name in ("title", "description", "summary", "content", "encoded"):
                fields.setdefault(name, c.text or "")
        title = clean_text(fields.get("title", ""), 200)
        link = fields.get("link", "")
        if not title or not link:
            continue
        desc = fields.get("description") or fields.get("summary") or fields.get("content") or fields.get("encoded") or ""
        out.append({"title": title, "url": link, "desc": clean_text(desc), "extra": source_name})
    return out


def rss(feed_cfg):
    items = parse_feed(http_get(feed_cfg["url"]), feed_cfg["name"])
    if not items:
        raise RuntimeError("feed 里没解析出条目")
    return items


# ---------- 关注的仓库 ----------

def watched_repo(repo, since):
    """since: aware datetime。返回该仓库 since 之后的新版本和新 issue/PR。"""
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = "Bearer " + token
    api = f"https://api.github.com/repos/{repo}"
    out = []

    def ts(s):
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)

    for r in json.loads(http_get(api + "/releases?per_page=5", headers)):
        t = r.get("published_at")
        if t and ts(t) > since:
            out.append({
                "title": f"{repo} 发布 {r.get('name') or r.get('tag_name')}",
                "url": r.get("html_url", ""),
                "desc": clean_text(r.get("body", ""), 500),
                "extra": "新版本",
            })
    since_s = since.strftime("%Y-%m-%dT%H:%M:%SZ")
    for i in json.loads(http_get(api + f"/issues?state=all&since={since_s}&per_page=30", headers)):
        if ts(i["created_at"]) <= since:
            continue  # since 参数按"更新时间"过滤，这里只要新建的
        kind = "PR" if "pull_request" in i else "Issue"
        out.append({
            "title": f"[{kind}] {i.get('title', '')}",
            "url": i.get("html_url", ""),
            "desc": clean_text(i.get("body") or "", 300),
            "extra": repo,
        })
    return out


def default_since(last_run_iso):
    if last_run_iso:
        try:
            return datetime.fromisoformat(last_run_iso)
        except ValueError:
            pass
    return datetime.now(timezone.utc) - timedelta(hours=24)
