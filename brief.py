#!/usr/bin/env python3
"""每日简报：抓取 → 去重 → DeepSeek 摘要 → 渲染 HTML → QQ 邮箱发送。

用法：
    python3 brief.py              正常运行（发邮件、更新 state.json）
    python3 brief.py --dry-run    只生成 out/preview.html，不发邮件、不更新去重记录
    python3 brief.py --no-ai      不调 DeepSeek（只发标题和原文摘要）
退出码：0 成功；1 所有来源都失败或发信失败。
"""
import argparse
import html
import json
import os
import smtplib
import sys
import traceback
from datetime import datetime, timezone, timedelta
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.header import Header
from email.utils import formataddr

try:
    from zoneinfo import ZoneInfo
    BJ = ZoneInfo("Asia/Shanghai")
except Exception:  # noqa: BLE001
    BJ = timezone(timedelta(hours=8))

import sources
import llm

HERE = os.path.dirname(os.path.abspath(__file__))
STATE_FILE = os.path.join(HERE, "state.json")
WEEKDAY = "一二三四五六日"


def log(msg):
    print(f"[{datetime.now(BJ):%Y-%m-%d %H:%M:%S}] {msg}", flush=True)


def load_env(path):
    """读 KEY=VALUE 格式的 .env，不覆盖已有环境变量。"""
    if not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def load_state():
    try:
        with open(STATE_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {"seen": {}, "last_run": None}


def save_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=1)
    os.replace(tmp, STATE_FILE)


# ---------- 抓取 ----------

def collect(cfg, state):
    """返回 ({板块名: [item]}, [错误信息])。"""
    sections, errors = {}, []

    def add(section, items, limit):
        """每个来源取前 limit 条没发过的，追加到对应板块。"""
        bucket = sections.setdefault(section, [])
        have = {it["url"] for it in bucket}
        fresh = [it for it in items if it["url"] not in state["seen"] and it["url"] not in have]
        bucket.extend(fresh[:limit])

    def run(label, section, fn, limit):
        try:
            items = fn()
            add(section, items, limit)
            log(f"OK   {label}: 抓到 {len(items)} 条")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{label}: {type(e).__name__}: {e}")
            log(f"FAIL {label}: {type(e).__name__}: {e}")

    g = cfg.get("github_trending", {})
    if g.get("enabled"):
        run("GitHub Trending", "GitHub Trending", lambda: sources.github_trending(g), g.get("limit", 8))
    h = cfg.get("hackernews", {})
    if h.get("enabled"):
        run("Hacker News", "Hacker News", lambda: sources.hackernews(h), h.get("limit", 10))
    v = cfg.get("v2ex", {})
    if v.get("enabled"):
        run("V2EX", "中文技术", lambda: sources.v2ex(v), v.get("limit", 6))
    for feed in cfg.get("rss", []):
        run(feed["name"], feed["section"], lambda f=feed: sources.rss(f), feed.get("limit", 5))

    since = sources.default_since(state.get("last_run"))
    for repo in cfg.get("watch_repos", []):
        if "/" not in repo or repo.startswith("OWNER/"):
            continue
        # 仓库动态按时间判断新旧，不走 seen 去重，也不限条数
        try:
            items = sources.watched_repo(repo, since)
            sections.setdefault("关注的仓库", []).extend(items)
            log(f"OK   {repo}: {len(items)} 条新动态")
        except Exception as e:  # noqa: BLE001
            errors.append(f"{repo}: {type(e).__name__}: {e}")
            log(f"FAIL {repo}: {type(e).__name__}: {e}")

    return {k: v for k, v in sections.items() if v}, errors


def ordered(cfg, sections):
    order = cfg.get("section_order", [])
    names = [n for n in order if n in sections] + [n for n in sections if n not in order]
    return [(n, sections[n]) for n in names]


# ---------- 摘要 ----------

def add_summaries(cfg, secs, errors):
    for name, items in secs:
        try:
            got = llm.summarize(cfg, items)
            for i, it in enumerate(items):
                if got.get(i):
                    it["summary"] = got[i]
            log(f"AI   {name}: {len(got)}/{len(items)} 条摘要")
        except Exception as e:  # noqa: BLE001
            errors.append(f"AI 摘要（{name}）: {type(e).__name__}: {e}")
            log(f"FAIL AI 摘要（{name}）: {e}")
    try:
        return llm.highlights(cfg, secs)
    except Exception as e:  # noqa: BLE001
        errors.append(f"AI 要点: {type(e).__name__}: {e}")
        log(f"FAIL AI 要点: {e}")
        return []


# ---------- 渲染 ----------

def esc(s):
    return html.escape(s or "", quote=True)


def render_html(title, highlights, secs, errors):
    p = []
    p.append('<div style="max-width:680px;margin:0 auto;font-family:-apple-system,\'PingFang SC\',\'Microsoft YaHei\',sans-serif;'
             'color:#2b2622;background:#faf7f2;padding:20px 18px;line-height:1.6">')
    p.append(f'<h1 style="font-size:20px;margin:0 0 14px;color:#b5532f">{esc(title)}</h1>')
    if highlights:
        p.append('<div style="background:#fff;border-left:4px solid #b5532f;padding:10px 14px;margin-bottom:18px">'
                 '<div style="font-weight:bold;margin-bottom:4px">今日要点</div><ol style="margin:0;padding-left:20px">')
        for h in highlights:
            p.append(f"<li>{esc(h)}</li>")
        p.append("</ol></div>")
    for name, items in secs:
        p.append(f'<h2 style="font-size:16px;margin:20px 0 6px;padding-bottom:4px;border-bottom:1px solid #e6ddd0">'
                 f'{esc(name)} <span style="color:#9a8f82;font-weight:normal;font-size:13px">{len(items)}</span></h2>')
        for it in items:
            line2 = it.get("summary") or it.get("desc", "")[:120]
            p.append('<div style="margin:8px 0">')
            p.append(f'<a href="{esc(it["url"])}" style="color:#2b2622;font-weight:600;text-decoration:none">{esc(it["title"])}</a>')
            if it.get("extra"):
                p.append(f' <span style="color:#9a8f82;font-size:12px">{esc(it["extra"])}</span>')
            if line2:
                p.append(f'<div style="color:#5c544b;font-size:14px">{esc(line2)}</div>')
            p.append("</div>")
    if errors:
        p.append('<div style="margin-top:20px;color:#9a8f82;font-size:12px"><b>本次失败的来源</b><br>'
                 + "<br>".join(esc(e) for e in errors) + "</div>")
    p.append('<div style="margin-top:16px;color:#b8ad9f;font-size:12px">daily-brief · 摘要由 DeepSeek 生成，以原文为准</div>')
    p.append("</div>")
    return "\n".join(p)


def render_text(title, highlights, secs):
    lines = [title, ""]
    if highlights:
        lines.append("【今日要点】")
        lines += [f"{i}. {h}" for i, h in enumerate(highlights, 1)]
        lines.append("")
    for name, items in secs:
        lines.append(f"【{name}】")
        for it in items:
            lines.append(f"- {it['title']}  {it['url']}")
            if it.get("summary"):
                lines.append(f"  {it['summary']}")
        lines.append("")
    return "\n".join(lines)


# ---------- 发信 ----------

def send_mail(subject, html_body, text_body):
    host = os.environ.get("SMTP_HOST", "smtp.qq.com")
    port = int(os.environ.get("SMTP_PORT", "465"))
    user = os.environ["SMTP_USER"]
    pwd = os.environ["SMTP_PASS"]
    to = os.environ.get("MAIL_TO", user)
    msg = MIMEMultipart("alternative")
    msg["Subject"] = Header(subject, "utf-8")
    msg["From"] = formataddr(("每日简报", user))
    msg["To"] = to
    msg.attach(MIMEText(text_body, "plain", "utf-8"))
    msg.attach(MIMEText(html_body, "html", "utf-8"))
    with smtplib.SMTP_SSL(host, port, timeout=30) as s:
        s.login(user, pwd)
        s.sendmail(user, [a.strip() for a in to.split(",")], msg.as_string())


# ---------- 主流程 ----------

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--no-ai", action="store_true")
    args = ap.parse_args()

    load_env(os.path.join(HERE, ".env"))
    with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    state = load_state()

    sections, errors = collect(cfg, state)
    secs = ordered(cfg, sections)
    total = sum(len(v) for _, v in secs)
    if total == 0:
        log("所有来源都没有新内容或全部失败，不发信")
        return 1 if errors else 0

    highlights = []
    if cfg.get("llm", {}).get("enabled") and not args.no_ai:
        highlights = add_summaries(cfg["llm"], secs, errors)

    now = datetime.now(BJ)
    title = f"每日简报 {now:%m/%d} 周{WEEKDAY[now.weekday()]}"
    html_body = render_html(title, highlights, secs, errors)
    text_body = render_text(title, highlights, secs)

    if args.dry_run:
        os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
        path = os.path.join(HERE, "out", "preview.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write("<meta charset='utf-8'>" + html_body)
        log(f"DRY  共 {total} 条，预览已写到 {path}（未发信、未更新去重记录）")
        return 0

    try:
        send_mail(title, html_body, text_body)
    except Exception as e:  # noqa: BLE001
        log(f"FAIL 发信: {type(e).__name__}: {e}")
        return 1

    today = now.strftime("%Y-%m-%d")
    for _, items in secs:
        for it in items:
            state["seen"][it["url"]] = today
    cutoff = (now - timedelta(days=cfg.get("dedup_days", 7))).strftime("%Y-%m-%d")
    state["seen"] = {u: d for u, d in state["seen"].items() if d >= cutoff}
    state["last_run"] = datetime.now(timezone.utc).isoformat()
    save_state(state)
    log(f"SENT 共 {total} 条，{len(errors)} 个来源失败")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(1)
