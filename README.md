# daily-brief

每天早上把新闻、金融、GitHub Trending、Hacker News、中文技术社区和关注仓库的动态汇总成一封邮件。用 DeepSeek 给每条写一句中文摘要，再挑出当天的 5 个要点。邮件走 QQ 邮箱发送，会在微信里收到提醒。

只用 Python 标准库，服务器上不用装任何包。

## 文件

| 文件 | 作用 |
|---|---|
| `brief.py` | 主流程：抓取 → 去重 → 摘要 → 渲染 → 发信 |
| `sources.py` | 各来源的抓取和解析 |
| `llm.py` | DeepSeek 摘要和今日要点 |
| `config.json` | 来源、条数、板块顺序、关注的仓库 |
| `run_brief.sh` | cron 入口，日志写到 `logs/brief.log` |
| `.env.example` | 密钥模板（真正的 `.env` 只放在服务器上） |
| `tests/test_offline.py` | 离线测试，不联网 |

## 命令

```bash
python3 tests/test_offline.py   # 离线测试
./run_brief.sh --dry-run        # 真实抓取，只生成 out/preview.html，不发信
./run_brief.sh --no-ai          # 不调 DeepSeek
./run_brief.sh                  # 正常运行
```

## 设计要点

- 每个来源各自独立，一个挂了不影响其他的，失败的来源列在邮件底部。
- 已经发过的链接记在 `state.json` 里，7 天内不会重复发送；`--dry-run` 不会更新这份记录。
- 关注仓库按上次运行之后的时间判断，只收新发布的版本和新建的 issue/PR。
- DeepSeek 调用失败时照常发信，只是不带摘要。
- 摘要由模型生成，新闻和金融的内容以原文为准。

## 改配置

- 加减 RSS：编辑 `config.json` 里的 `rss` 列表，`section` 填已有板块名就会并进去，填新名字就会新开一个板块。
- 关注仓库：把 `watch_repos` 里的 `OWNER/REPO` 换成真实的仓库名，比如 `someone/coopanion`。
- 板块顺序：调整 `section_order`。
