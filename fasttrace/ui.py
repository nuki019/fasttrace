"""Self-contained offline report. No user-supplied strings are used as markup."""

from datetime import datetime, timedelta
from html import escape


def sec(num):
    if num is None:
        return "—"
    return f"{num * 1000:.0f} ms" if abs(num) < 1 else f"{num:.2f} s"


def pct(n, d):
    return f"{n / d:.1%}" if d else "—"


def bar(label, x, peak, cls=""):
    width = 0 if not peak else min(100, max(0, 100 * (x or 0) / peak))
    return f'<div class="bar {cls}"><span>{escape(label)}</span><div><b style="width:{width:.2f}%"></b></div><strong>{sec(x)}</strong></div>'


def render(data):
    c = data["codex"]
    a = data["antigravity"]
    w = a["wait"]
    p = data["policy"]
    cx = c["batches"]
    short = c["short"]
    cc = c["counts"]
    q = a["searches"]
    q0 = q["actual"]
    q2 = q["alternatives"]["2"]
    q3 = q["alternatives"]["3"]
    base = sec(p["base"] / 1000)
    early = sec(p["early"] / 1000)
    start = datetime.fromisoformat(data["start"])
    end = datetime.fromisoformat(data["end_exclusive"])
    last = (end - timedelta(seconds=1)).date()
    dates = (
        f"{start:%Y.%m.%d} – {last:%Y.%m.%d}"
        if end.time().isoformat() == "00:00:00"
        else f"{start:%Y.%m.%d %H:%M} – {end:%Y.%m.%d %H:%M}"
    )
    hits = pct(w["long"], w["selected"])
    rows = ""
    for k, (count, n) in sorted(w["by_kind"].items(), key=lambda v: -v[1][0]):
        rows += f"<tr><td>{escape(k)}</td><td>{count:,}</td><td>{n:,}</td><td>{pct(n, count)}</td></tr>"
    why = (
        f"仅有 {c['review']['n']} 次在调用时间窗内匹配到唯一的审核开始和结束事件。审核中位 {sec(c['review']['p50'])}，与额外跨度的绝对差中位 {sec(c['match_error']['p50'])}。时间匹配无法证明因果。"
        if c["review"]["n"]
        else "该窗口没有可唯一匹配的审核事件。工具计时以外的时间可能包括审核、调度及传输。"
    )
    query_rows = ""
    for title, item in [
        ("实测", q0),
        ("模拟并发 2", q2["span"]),
        ("模拟并发 3", q3["span"]),
    ]:
        query_rows += f"<tr><td>{title}</td><td>{sec(item['p50'])}</td><td>{sec(item['p95'])}</td><td>{item['total'] / 60:.1f} 分</td></tr>"
    table = ""
    for d in sorted(set(a["per_day"]) | set(c["per_day"]), reverse=True):
        table += f"<tr><td>{escape(d)}</td><td>{c['per_day'].get(d, 0):,}</td><td>{a['per_day'].get(d, 0):,}</td></tr>"
    warnings = []
    for source, item in [("Codex", cc), ("Antigravity", a["counts"])]:
        for key, title in [
            ("missing", "缺少数据库"),
            ("unreadable", "无法读取数据库"),
            ("unrecognized", "无法解析记录"),
            ("untimed", "缺少时间"),
            ("missing_review_db", "缺少审核日志"),
            ("unreadable_reviews", "无法读取审核日志"),
        ]:
            if item.get(key):
                warnings.append(f"{source} {title} × {item[key]}")
    if not a["tools"]:
        warnings.append("Antigravity 无可用工具记录")
    if not cx["span"]["n"]:
        warnings.append("Codex 无可用 fastsh 批量调用记录")
    notice = '<p class="notice">' + " · ".join(warnings) + "</p>" if warnings else ""
    more = (
        f"""<details><summary>按命令类型查看命中率</summary>
    <table><tr><th>类型</th><th>触发</th><th>超过预算</th><th>命中率</th></tr>{rows}</table></details>"""
        if rows
        else ""
    )
    return (
        STYLE
        + f"""
<body><main>
<header><b><i>⌁</i> FastTrace</b><span>{dates} · 本地时间</span></header>
<div class="intro"><div><small>01 / PERFORMANCE REPORT</small><h1>工具调用耗时</h1>
<p>Codex · {cx["span"]["n"]:,} 次批量调用　 /　 Antigravity · {a["tools"]:,} 次工具执行</p></div>
<span class="pill">本地汇总 · 未重跑命令</span></div>
{notice}
<section class="top">
<article><small>CODEX　/　实测</small><h2>{sec(cx["gap"]["p50"])}</h2>每批工具计时以外的中位耗时</article>
<article><small>FASTWAIT　/　历史回放</small><h2>{hits}</h2>建议提前返回的长命令命中率</article>
<article><small>WEB　/　模拟并发 2</small><h2>{q2["delta_s"] / 60:.1f} <em>分钟</em></h2>搜索组累计跨度差值</article>
</section>
<section class="split">
<article><small>02 / CODEX</small><h3>快速命令在等什么？</h3>
<p>工具计时低于 100 毫秒的 {short["span"]["n"]:,} 次批量调用。横条显示各自中位数。</p>
{bar("调用跨度", short["span"]["p50"], short["span"]["p50"])}
{bar("工具计时", short["tool"]["p50"], short["span"]["p50"], "green")}
{bar("逐次相减", short["gap"]["p50"], short["span"]["p50"], "yellow")}
<p>{why}</p>
<hr><h4>可减少的重复动作</h4>
<p>共读会话 {cc.get("reads", 0):,} 次，其中 <b>{cc.get("blank_running", 0):,}</b> 次仍在运行且没有新增正文。只关心结束状态时，使用 <code>wait_for="@exit"</code> 等待。</p>
<p>上下文压缩 {c["compaction"]["n"]} 次，中位 {sec(c["compaction"]["p50"])}。后台重叠部分需单独判断。</p></article>
<article><small>03 / ANTIGRAVITY</small><h3>搜索能并发多少？</h3>
<p>同一模型步骤发出的 {q["multi_queries"]:,} 次查询，共 {q0["n"]:,} 组。相邻查询有 {q["parallel_pairs"]} 对重叠超过 50 毫秒。</p>
{bar("实测", q0["p50"], q0["p50"])}
{bar("并发 2", q2["span"]["p50"], q0["p50"], "green")}
{bar("并发 3", q3["span"]["p50"], q0["p50"], "green")}
<table><tr><th>调度</th><th>中位</th><th>P95</th><th>累计</th></tr>{query_rows}</table>
<p>保留原始就绪时间、执行次序和每条搜索的耗时。模拟未计入限流、网络争用和查询依赖。</p></article>
</section>
<article class="feature"><small>04 / FASTWAIT</small><h3>什么时候提前转后台？</h3>
<p>{w["eligible"]:,} 次命令设定了 {base} 的等待预算。若同一会话库、同类命令在过去 7 天里最近 3 次都超过预算，则建议等待 {early} 后返回任务编号。</p>
<section class="metrics"><div><strong>{w["selected"]:,}</strong>次建议提前返回</div>
<div><strong>{w["long"]:,}</strong>次超过 {base}</div><div><strong>{w["short"]:,}</strong>次过早转后台</div><div><strong>{w["already_finished"]:,}</strong>次在 {early} 内已结束</div></section>
<p>在建议提前返回的命令中，{w["overlap"]} 次到下一模型步骤时仍在运行。按原记录，最多可把前台返回时间提前 <b>{w["advance_s"] / 60:.1f} 分钟</b>。其中只有 {w["active_followup"]} 次能看到原命令结束前启动了其他工具，实际节省需要在线验证。</p>
{more}</article>
<article class="bottom"><small>05 / COVERAGE</small><h3>样本覆盖</h3>
<p>Codex 批次覆盖 {len(c["per_day"])} 天、{c["threads"]} 个线程。Antigravity 有 {len(a["per_day"])} 天、{a["reports"]} 个有可用步骤的会话库，剔除 {a["counts"].get("duplicates", 0):,} 个重复步骤。</p>
<p>Antigravity 中有 {a["near180"]["n"]} 次 fastsh 调用在 179 至 181 秒之间失败。这个计数按时长及状态筛选，无法单独判定失败原因。</p>
<details><summary>展开每日调用数量</summary><table><tr><th>日期</th><th>Codex 批次</th><th>Antigravity 工具</th></tr>{table}</table></details>
</article>
<footer>FastTrace 0.1　 /　 汇总值可能重叠，不可相加推算节省工时。所有回放仅使用时间记录。</footer>
</main></body></html>"""
    )


STYLE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
<title>FastTrace | 工具调用耗时</title><style>
*{box-sizing:border-box}body{margin:0;background:#f0f3f4;color:#162e37;font:15px/1.68 system-ui,'Microsoft YaHei',sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1140px;padding:0 28px 26px;margin:auto}header,.intro,section{display:flex;gap:18px}
header,.intro{justify-content:space-between;align-items:center}header{border-bottom:1px solid #d1dbde;height:76px;color:#43606c;font-size:13px}
header b{font-size:21px;color:#143b44}i{font:700 30px/1 system-ui;vertical-align:-1px;color:#128173}
.intro{margin:35px 0 25px}h1,h2,h3,h4,p{margin:0}h1{font-size:clamp(29px,4vw,42px);letter-spacing:-1.2px}
h2{font-size:38px;line-height:1.5;margin:9px 0 1px;letter-spacing:-1px}em{font:500 16px system-ui}
h3{font-size:22px;margin:7px 0 6px}h4{font-size:16px}p{color:#536771;margin:5px 0 12px}p b{color:#142f36}
small{color:#147869;font:700 12px/1.5 Consolas,monospace;letter-spacing:1px}.pill{color:#206f61;background:#dceee9;padding:6px 14px;border-radius:28px;font-size:13px}
article{background:white;flex:1;min-width:0;border:1px solid #dfe7e8;border-radius:15px;padding:26px 28px}
.top article{background:#143642;color:#d6e6eb;border:0;font-size:14px}.top article:nth-child(2){background:#116a60}.top small{color:#b4e9d9}.top h2{color:white}
section,.feature{margin-bottom:18px}.bar{display:flex;gap:10px;align-items:center;margin:14px 0;font-size:13px}.bar span{width:63px}
.bar>div{flex:1;border-radius:5px;overflow:hidden;background:#edf1f2;height:12px}.bar b{display:block;background:#325363;height:100%}
.green b{background:#209584}.yellow b{background:#dfa441}.bar strong{min-width:65px;text-align:right}
table{border-collapse:collapse;width:100%;font-size:14px;margin:14px 0 18px}th,td{padding:8px 4px;text-align:right;border-bottom:1px solid #e8edef}td:first-child,th:first-child{text-align:left}th{font-weight:500;color:#53707a}
hr{border:none;border-top:1px solid #e6ebec;margin:22px 0}code{color:#146658;overflow-wrap:anywhere}
.metrics{display:grid;grid-template-columns:repeat(4,1fr);background:#eff7f5;padding:16px 24px;border-radius:10px;color:#4c6867;font-size:14px}
.metrics strong{color:#0e655c;display:block;font-size:26px}summary{cursor:pointer;color:#136f62;font-weight:600}footer{font-size:13px;color:#506972;margin:18px 2px}.notice{padding:12px;background:#fff2d5;color:#6a440a}
@media(max-width:780px){main{padding:0 14px 20px}section,.intro{display:grid;gap:12px}.metrics{grid-template-columns:1fr 1fr;padding:14px}.intro{margin:22px 0}.pill{display:none}article{padding:20px}h2{font-size:32px}header{font-size:11px;height:62px}header b{font-size:16px}table{font-size:12px}}
@media print{body{background:white}main{padding:0}article{break-inside:avoid}.top article,.top small,.top h2{color:#173c43;background:white}.top article{border:1px solid #aaa}.bar{print-color-adjust:exact}}
</style></head>"""
