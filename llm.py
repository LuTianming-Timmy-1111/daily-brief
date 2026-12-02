"""调 DeepSeek（OpenAI 兼容接口）生成中文摘要和今日要点。
任何一步失败都返回空结果，由调用方退回到不带摘要的版本。"""
import json
import os
import urllib.request

TIMEOUT = 90


def chat_json(cfg, system, user):
    key = os.environ.get("DEEPSEEK_API_KEY")
    if not key:
        raise RuntimeError("没有设置 DEEPSEEK_API_KEY")
    body = json.dumps({
        "model": cfg.get("model", "deepseek-chat"),
        "messages": [{"role": "system", "content": system},
                     {"role": "user", "content": user}],
        "temperature": 0.3,
        "response_format": {"type": "json_object"},
    }).encode()
    req = urllib.request.Request(
        cfg.get("base_url", "https://api.deepseek.com").rstrip("/") + "/chat/completions",
        data=body,
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + key},
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        data = json.loads(r.read().decode())
    return json.loads(data["choices"][0]["message"]["content"])


SUMMARY_SYSTEM = (
    "你是一名中文简报编辑。用户会给你一组条目（JSON），每条有 id、title、desc。"
    "为每条写一句简体中文摘要，不超过 45 个字，说清楚“这是什么/发生了什么/为什么值得看”，"
    "不要重复标题原文，不要加评价性形容词。英文条目也用中文写。"
    "desc 为空时根据标题推断，推断不了就如实写“标题：……（中文翻译）”。"
    '只输出 JSON：{"summaries": {"<id>": "<摘要>", ...}}'
)

HIGHLIGHT_SYSTEM = (
    "你是一名中文简报主编。用户会给你今天简报的全部条目（板块、标题、摘要）。"
    "挑出最值得一看的 {n} 件事，每件一句简体中文，不超过 40 个字，覆盖不同板块，"
    "新闻和金融类事实要严格按条目内容写，不要补充条目里没有的信息。"
    '只输出 JSON：{{"highlights": ["...", "..."]}}'
)


def summarize(cfg, items):
    """items: list of dict。返回 {index: 摘要}。"""
    payload = [{"id": str(i), "title": it["title"], "desc": it.get("desc", "")}
               for i, it in enumerate(items)]
    res = chat_json(cfg, SUMMARY_SYSTEM, json.dumps(payload, ensure_ascii=False))
    s = res.get("summaries", {})
    return {int(k): v for k, v in s.items() if str(k).isdigit() and isinstance(v, str)}


def highlights(cfg, sections):
    """sections: [(板块名, [item...])]。返回字符串列表。"""
    flat = []
    for name, items in sections:
        for it in items:
            flat.append({"section": name, "title": it["title"], "summary": it.get("summary", "")})
    n = cfg.get("highlights", 5)
    res = chat_json(cfg, HIGHLIGHT_SYSTEM.format(n=n), json.dumps(flat, ensure_ascii=False))
    return [h for h in res.get("highlights", []) if isinstance(h, str)][:n]
