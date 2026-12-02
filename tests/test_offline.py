"""离线测试：用假数据替换网络、DeepSeek 和 SMTP，检查整条流程。
运行：python3 tests/test_offline.py"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import brief  # noqa: E402
import llm  # noqa: E402
import sources  # noqa: E402

TRENDING = """
<article class="Box-row">
  <div class="float-right d-flex"><a href="/login?return_to=%2Ffoo%2Fbar">Star</a></div>
  <h2 class="h3 lh-condensed">
    <a data-view-component="true" href="/foo/bar" class="Link">
      <span class="text-normal">foo /</span> bar
    </a>
  </h2>
  <p class="col-9 color-fg-muted my-1 tmp-pr-4">A &amp; B tool for <em>things</em></p>
  <span itemprop="programmingLanguage">Python</span>
  <span class="d-inline-block float-sm-right">1,234 stars today</span>
</article>
<article class="Box-row">
  <h2 class="h3 lh-condensed"><a href="/baz/qux">baz / qux</a></h2>
  <span class="d-inline-block float-sm-right">56 stars today</span>
</article>
"""
HN = json.dumps({"hits": [
    {"objectID": "1", "title": "Show HN: X", "url": "https://x.dev", "points": 300, "num_comments": 50},
    {"objectID": "2", "title": "Low", "url": None, "points": 20, "num_comments": 1},
    {"objectID": "3", "title": "Ask HN: Y", "url": None, "points": 150, "num_comments": 9},
]})
V2EX = json.dumps([{"title": "V 帖子", "url": "https://v2ex.com/t/1", "content": "内容",
                    "replies": 12, "node": {"title": "程序员"}}])
RSS = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>T</title>
<item><title>新闻一</title><link>https://n.com/1</link><description><![CDATA[<p>正文 <b>一</b></p>]]></description></item>
<item><title>新闻二</title><link>https://n.com/2</link></item>
</channel></rss>"""
ATOM = """<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Atom 条目</title><link rel="alternate" href="https://a.com/1"/><summary>摘要</summary></entry>
</feed>"""


def fake_get(url, headers=None, retries=1):
    if "github.com/trending" in url:
        return TRENDING
    if "algolia" in url:
        return HN
    if "v2ex" in url:
        return V2EX
    if "sspai" in url:
        return ATOM
    if "ftchinese" in url:
        raise TimeoutError("timed out")
    if "/releases" in url:
        return json.dumps([{"name": "v2.0", "tag_name": "v2.0", "published_at": "2099-01-01T00:00:00Z",
                            "html_url": "https://github.com/o/r/releases/v2.0", "body": "notes"}])
    if "/issues" in url:
        return json.dumps([
            {"title": "新 bug", "created_at": "2099-01-01T00:00:00Z", "html_url": "https://github.com/o/r/issues/1", "body": "b"},
            {"title": "旧 issue", "created_at": "2000-01-01T00:00:00Z", "html_url": "https://github.com/o/r/issues/0", "body": ""},
            {"title": "新 PR", "created_at": "2099-01-01T00:00:00Z", "html_url": "https://github.com/o/r/pull/2",
             "body": None, "pull_request": {}},
        ])
    return RSS


def fake_chat(cfg, system, user):
    data = json.loads(user)
    if "summaries" in system:
        return {"summaries": {d["id"]: f"摘要：{d['title']}" for d in data}}
    return {"highlights": [f"要点 {i}" for i in range(1, 6)] + ["多出来的"]}


sent = []


def fake_send(subject, html_body, text_body):
    sent.append((subject, html_body, text_body))


def check(cond, msg):
    print(("PASS " if cond else "FAIL ") + msg)
    if not cond:
        check.failed = True


check.failed = False


def main():
    # 解析器单测
    t = sources.parse_trending(TRENDING)
    check([i["title"] for i in t] == ["foo/bar", "baz/qux"], "trending 解析出两个仓库且没被 login 链接干扰")
    check(t[0]["desc"] == "A & B tool for things" and "★ 1,234 今日" in t[0]["extra"], "trending 描述和星数")
    check(len(sources.parse_feed(RSS, "x")) == 2, "RSS 解析")
    check(sources.parse_feed(ATOM, "x")[0]["url"] == "https://a.com/1", "Atom 解析 link href")
    check(sources.parse_feed(RSS, "x")[0]["desc"] == "正文 一", "RSS 描述去标签")

    # 整条流程（在临时目录里跑，不碰真实 state）
    tmp = tempfile.mkdtemp()
    try:
        cfg = json.load(open(os.path.join(ROOT, "config.json"), encoding="utf-8"))
        cfg["watch_repos"] = ["o/r"]
        json.dump(cfg, open(os.path.join(tmp, "config.json"), "w", encoding="utf-8"), ensure_ascii=False)
        brief.HERE = tmp
        brief.STATE_FILE = os.path.join(tmp, "state.json")
        sources.http_get = fake_get
        llm.chat_json = fake_chat
        brief.send_mail = fake_send
        os.environ["DEEPSEEK_API_KEY"] = "test"

        sys.argv = ["brief.py", "--dry-run"]
        check(brief.main() == 0, "dry-run 退出码 0")
        check(os.path.exists(os.path.join(tmp, "out", "preview.html")), "dry-run 生成预览")
        check(not os.path.exists(brief.STATE_FILE), "dry-run 不写 state")
        check(not sent, "dry-run 不发信")

        sys.argv = ["brief.py"]
        check(brief.main() == 0, "正常运行退出码 0")
        subject, body, text = sent[-1]
        check(subject.startswith("每日简报"), "邮件标题")
        check("今日要点" in body and "多出来的" not in body, "要点截到 5 条")
        check("摘要：新闻一" in body, "条目带 AI 摘要")
        check("FT中文网: TimeoutError" in body, "失败来源列在邮件底部")
        check("Low" not in body and "Show HN: X" in body, "HN 按分数过滤")
        check("新 bug" in body and "[PR] 新 PR" in body and "旧 issue" not in body, "关注仓库只要新建的 issue/PR")
        check(body.index("新闻") < body.index("GitHub Trending") < body.index("关注的仓库"), "板块顺序")
        state = json.load(open(brief.STATE_FILE, encoding="utf-8"))
        check("https://x.dev" in state["seen"] and state["last_run"], "state 记录已发条目和运行时间")

        sent.clear()
        brief.main()
        body2 = sent[-1][1] if sent else ""
        check("Show HN: X" not in body2, "第二次运行不重复发已发过的条目")

        # AI 挂掉时退回无摘要版本
        def boom(*a, **k):
            raise RuntimeError("api down")
        llm.chat_json = boom
        os.remove(brief.STATE_FILE)
        sent.clear()
        check(brief.main() == 0 and "AI 摘要" in sent[-1][1], "AI 失败仍然发信，并注明失败")
    finally:
        shutil.rmtree(tmp)

    print("\n全部通过" if not check.failed else "\n有失败")
    return 1 if check.failed else 0


if __name__ == "__main__":
    sys.exit(main())
