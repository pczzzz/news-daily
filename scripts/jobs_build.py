"""体系岗位雷达 · 打分与页面生成

读 docs/jobs/data.json → 计算匹配度 → 生成 docs/jobs/index.html
匹配模型针对「三体系 + CCAA + 绿带 + 3 年体系全流程 + 四川」这一画像定制。
"""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "jobs.yml"
DATA_PATH = ROOT / "docs" / "jobs" / "data.json"
HTML_PATH = ROOT / "docs" / "jobs" / "index.html"

# 成都主城 / 远郊，用于细分通勤成本
CD_CORE = ("武侯", "锦江", "青羊", "金牛", "成华", "高新", "天府")
CD_FAR = ("郫都", "龙泉驿", "双流", "温江", "新都", "青白江", "蒲江", "简阳",
          "彭州", "都江堰", "崇州", "邛崃", "大邑", "金堂", "新津")


def exp_score(exp: str) -> int:
    if not exp:
        return 12
    m = re.search(r"(\d+)\s*-\s*(\d+)", exp)
    if m:
        lo = int(m.group(1))
        if lo <= 1:
            return 13
        if lo <= 3:
            return 15
        if lo <= 5:
            return 10
        return 6
    if "不限" in exp:
        return 12
    return 11


def salary_score(lo, hi) -> int:
    top = hi or lo
    if not top:
        return 8
    if top >= 20:
        return 15
    if top >= 15:
        return 13
    if top >= 12:
        return 11
    if top >= 8:
        return 9
    if top >= 6:
        return 6
    return 3


def direction_score(job, profile) -> tuple[int, list[str]]:
    title = job.get("title", "")
    blob = title + " " + " ".join(job.get("tags", []))
    skills = [s for s in profile.get("skills", []) if s.lower() in blob.lower()]
    weak = [s for s in profile.get("weak_systems", []) if s.lower() in blob.lower()]

    if "体系" in title and "工程师" in title:
        base, why = 30, "体系工程师，完全对口"
    elif "体系" in title:
        base, why = 28, "体系岗，方向对口"
    elif "审核" in title or "认证" in title:
        base, why = 26, "审核/认证方向，CCAA 可用得上"
    elif "质量" in title:
        base, why = 20, "质量岗，体系能力可迁移"
    elif "管理" in title:
        base, why = 18, "管理岗，体系思维可用"
    else:
        base, why = 10, "非体系主岗"

    base = min(30, base + min(4, len(skills)))
    if weak:
        base = max(0, base - 5 * len(weak))
        why += "；需补 " + "、".join(weak)
    reasons = [why]
    if skills:
        reasons.append("已覆盖 " + "、".join(skills[:4]))
    return base, reasons


def region_score(job, cfg) -> tuple[int, list[str]]:
    mcfg = cfg.get("match") or {}
    th = mcfg.get("remote_salary_bonus_threshold", 15)
    bonus = mcfg.get("remote_salary_bonus", 6)
    city = job.get("city", "")
    addr = job.get("addr", "")
    top = job.get("salary_max") or job.get("salary_min") or 0

    if city == "眉山":
        return 25, ["本地通勤"]
    if city == "成都":
        if any(k in addr for k in CD_FAR):
            return 20, ["成都远郊，通勤约 1 小时"]
        return 23, ["成都主城，通勤可接受"]
    if job.get("home"):
        return 18, [f"{city}，省内"]
    if top >= th:
        return min(25, 6 + bonus), [f"{city}，外地但薪资达标"]
    return 6, [f"{city}，外地"]


def industry_score(job, profile) -> tuple[int, list[str]]:
    blob = (job.get("industry", "") + " " + job.get("text", "") + " " + job.get("company", ""))
    strong = [s for s in profile.get("strong_industries", []) if s in blob]
    if strong:
        return 15, ["行业对口：" + "、".join(strong[:2])]
    if any(k in blob for k in ("半导体", "电子", "芯片")):
        return 13, ["电子/半导体，检测与体系相通"]
    if any(k in blob for k in ("制造", "机械", "设备", "材料")):
        return 11, ["制造业背景可迁移"]
    return 6, []


def score_job(job, cfg, profile, weights) -> dict:
    d, r1 = direction_score(job, profile)
    rg, r2 = region_score(job, cfg)
    ex = exp_score(job.get("exp", ""))
    ind, r3 = industry_score(job, profile)
    sal = salary_score(job.get("salary_min"), job.get("salary_max"))

    total = (d * weights.get("direction", 30) / 30
             + rg * weights.get("region", 25) / 25
             + ex * weights.get("experience", 15) / 15
             + ind * weights.get("industry", 15) / 15
             + sal * weights.get("salary", 15) / 15)
    score = max(0, min(100, int(round(total))))
    reasons = r1 + r2 + r3
    if sal >= 13:
        reasons.append("薪资有竞争力")
    blob = job.get("text", "") + " ".join(job.get("tags", []))
    if "六西格玛" in blob:
        reasons.append("明确要六西格玛")
    out = dict(job)
    out.update({"score": score, "reasons": reasons[:4],
                "dims": {"方向": d, "地区": rg, "经验": ex, "行业": ind, "薪资": sal}})
    return out


TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>体系岗位雷达 · __UPDATED__</title>
<style>
:root{--fg:#1c1917;--muted:#78716c;--bg:#faf9f7;--card:#fff;--line:#e7e5e4;
      --accent:#c2410c;--accent-soft:#fff1e7;--good:#15803d;--mid:#b45309;--soft:#f5f5f4;}
@media (prefers-color-scheme:dark){:root{--fg:#e7e5e4;--muted:#a8a29e;--bg:#0f0e0d;--card:#1c1a19;
      --line:#33302d;--accent:#fb923c;--accent-soft:#2a1c12;--good:#4ade80;--mid:#fbbf24;--soft:#262322;}}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
     font:16px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.wrap{max-width:1080px;margin:0 auto;padding:28px 20px 80px}
h1{font-size:27px;margin:0 0 6px;letter-spacing:.5px}
h1 .dot{color:var(--accent)}
.meta{color:var(--muted);font-size:13.5px;margin-bottom:22px}
.meta a{color:var(--accent);text-decoration:none}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:0 0 26px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.stat b{display:block;font-size:25px;line-height:1.2}
.stat span{font-size:12.5px;color:var(--muted)}
.stat.s1 b{color:var(--accent)} .stat.s2 b{color:var(--mid)} .stat.s3 b{color:var(--muted)}
.filters{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:22px}
.chip{border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:999px;
      padding:6px 14px;font-size:13.5px;cursor:pointer;transition:.15s}
.chip:hover{border-color:var(--accent)}
.chip.on{background:var(--accent);border-color:var(--accent);color:#fff}
h2{font-size:18px;margin:32px 0 14px;padding-left:11px;border-left:4px solid var(--accent);
   display:flex;align-items:center;gap:10px}
h2 .h2cnt{font-size:12px;font-weight:500;color:var(--muted);background:var(--soft);
          padding:2px 9px;border-radius:999px;border:1px solid var(--line)}
.job{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;
     margin-bottom:12px;display:flex;gap:16px;transition:.15s}
.job:hover{border-color:var(--accent);box-shadow:0 2px 14px rgba(194,65,12,.07)}
.job .body{flex:1;min-width:0}
.job .t{font-size:17px;font-weight:700;color:var(--fg);text-decoration:none;line-height:1.45}
.job .t:hover{color:var(--accent)}
.job .t .new{font-size:11px;font-weight:600;color:#fff;background:var(--accent);
             border-radius:4px;padding:1px 5px;margin-left:7px;vertical-align:2px}
.job .co{color:var(--muted);font-size:13.5px;margin-top:4px}
.job .pay{color:var(--accent);font-weight:700;font-size:15px;white-space:nowrap;margin-left:6px}
.job .tags{margin-top:8px;display:flex;flex-wrap:wrap;gap:6px}
.job .tag{font-size:12px;color:var(--muted);background:var(--soft);border-radius:5px;padding:2px 8px}
.job .why{margin-top:9px;font-size:13px;color:var(--good)}
.job .why span{display:inline-block;margin-right:10px;white-space:nowrap}
.ring{flex:0 0 62px;width:62px;height:62px;border-radius:50%;display:flex;align-items:center;
      justify-content:center;font-weight:700;font-size:17px;color:var(--accent);
      background:conic-gradient(var(--accent) calc(var(--p) * 1%), var(--soft) 0);position:relative}
.ring i{position:absolute;inset:5px;background:var(--card);border-radius:50%;display:flex;
        align-items:center;justify-content:center;font-style:normal}
.warn{background:var(--accent-soft);border:1px solid var(--accent);color:var(--accent);border-radius:10px;padding:10px 14px;font-size:13.5px;margin:-8px 0 20px}
.empty{color:var(--muted);font-size:14px;padding:20px 0}
.panel{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px;
       margin-top:34px;font-size:14px;color:var(--muted);line-height:1.8}
.panel b{color:var(--fg)}
.panel a{color:var(--accent)}
.quick{display:flex;gap:10px;flex-wrap:wrap;margin-top:12px}
.quick a{font-size:13px;text-decoration:none;border:1px solid var(--line);border-radius:8px;
         padding:7px 12px;color:var(--fg)}
.quick a:hover{border-color:var(--accent);color:var(--accent)}
@media (max-width:720px){
  .cards{grid-template-columns:repeat(2,1fr)}
  .job{flex-direction:column-reverse;gap:10px}
  .ring{width:52px;height:52px;flex-basis:52px;font-size:15px}
}
</style>
</head>
<body>
<div class="wrap">
  <h1>体系岗位雷达<span class="dot">.</span></h1>
  <div class="meta">更新于 __UPDATED__　·　抓取 __OKC__ 个城市（失败 __FAILC__）·　在库 __TOTAL__ 条
    　·　<a href="../index.html">← 回资讯日报</a></div>

  __WARN__

  <div class="cards">
    <div class="stat s1"><b>__N_STRONG__</b><span>强匹配（≥__T1__ 分）</span></div>
    <div class="stat s2"><b>__N_WORTH__</b><span>值得投（__T2__–__T1L__ 分）</span></div>
    <div class="stat s3"><b>__N_WATCH__</b><span>观望（&lt;__T2__ 分）</span></div>
    <div class="stat"><b>__N_HOME__</b><span>四川境内</span></div>
  </div>

  <div class="filters">
    <button class="chip on" data-f="all">全部</button>
    <button class="chip" data-f="home">只看四川</button>
    <button class="chip" data-f="remote">外地（高薪）</button>
    <button class="chip" data-f="new">今日新增</button>
  </div>

  <div id="list">__BODY__</div>

  <div class="panel">
    <b>这份清单怎么来的</b><br>
    匹配分按你的画像算：三体系（9001/14001/45001）+ CCAA 审核员 + 六西格玛绿带 + 3 年体系全流程 + 眉山出发的通勤半径。
    方向权重最高，其次地区、经验、行业、薪资；带「GJB / IATF16949 / 13485 / GMP」的岗位会扣分，因为这些体系你目前没有实操积累，面试容易被问穿。<br><br>
    <b>数据说明</b><br>
    岗位来自智联招聘移动端公开职位页，每天北京时间 06:20 自动刷新，只做整理与打分，点击标题直达原始职位页。
    「N 天未见」表示该岗位已连续 N 次抓取没有出现，可能已下架。<br><br>
    <b>自己再搜一轮</b>
    <div class="quick">
      <a href="https://www.zhaopin.com/sou/jl801/kw01O00U80EO0R5/p1" target="_blank">智联 · 成都体系工程师</a>
      <a href="https://www.zhipin.com/web/geek/job?query=%E4%BD%93%E7%B3%BB%E5%B7%A5%E7%A8%8B%E5%B8%88&city=101270100" target="_blank">BOSS · 成都体系工程师</a>
      <a href="https://www.liepin.com/zhaopin/?key=%E8%B4%A8%E9%87%8F%E4%BD%93%E7%B3%BB%E5%B7%A5%E7%A8%8B%E5%B8%88" target="_blank">猎聘 · 质量体系工程师</a>
      <a href="https://hr.bjx.com.cn/" target="_blank">北极星 · 光伏垂直</a>
    </div>
  </div>
</div>
<script>
document.querySelectorAll('.chip').forEach(function(c){
  c.addEventListener('click', function(){
    document.querySelectorAll('.chip').forEach(function(x){x.classList.remove('on');});
    c.classList.add('on');
    var f=c.dataset.f;
    document.querySelectorAll('.job').forEach(function(j){
      var show = f==='all' || (f==='home'&&j.dataset.home==='1') ||
                 (f==='remote'&&j.dataset.home==='0') || (f==='new'&&j.dataset.new==='1');
      j.style.display = show ? '' : 'none';
    });
    document.querySelectorAll('h2[data-group]').forEach(function(h){
      var n=0, el=h.nextElementSibling;
      while(el && el.classList.contains('job')){ if(el.style.display!=='none') n++; el=el.nextElementSibling; }
      h.style.display = n? '' : 'none';
    });
  });
});
</script>
</body>
</html>
"""


def render(jobs, meta, tiers) -> str:
    t1 = tiers.get("strong", 85)
    t2 = tiers.get("worth", 72)
    groups = [
        ("strong", f"强匹配（≥{t1} 分）", [j for j in jobs if j["score"] >= t1]),
        ("worth", f"值得投（{t2}–{t1 - 1} 分）", [j for j in jobs if t2 <= j["score"] < t1]),
        ("watch", f"观望（&lt;{t2} 分）", [j for j in jobs if j["score"] < t2]),
    ]
    today = meta.get("updated_date", "")
    blocks = []
    for gid, title, rows in groups:
        if not rows:
            continue
        rows = sorted(rows, key=lambda x: (-x["score"], -(x.get("salary_max") or 0)))
        blocks.append(f'<h2 data-group="{gid}" id="{gid}">{title}'
                      f'<span class="h2cnt">{len(rows)} 条</span></h2>')
        for j in rows:
            is_new = j.get("first_seen") == today
            missing = int(j.get("missing_days", 0))
            tags = [t for t in j.get("tags", []) if t][:4]
            if j.get("exp"):
                tags.insert(0, j["exp"])
            if j.get("edu"):
                tags.insert(1, j["edu"])
            if missing >= 2:
                tags.append(f"{missing} 天未见")
            tag_html = "".join(f'<span class="tag">{t}</span>' for t in tags)
            why_html = "".join(f"<span>· {r}</span>" for r in j.get("reasons", [])[:3])
            new_badge = '<span class="new">新</span>' if is_new else ""
            blocks.append(
                f'<div class="job" data-home="{1 if j.get("home") else 0}"'
                f' data-new="{1 if is_new else 0}">'
                f'<div class="ring" style="--p:{j["score"]}"><i>{j["score"]}</i></div>'
                f'<div class="body">'
                f'<a class="t" href="{j["url"]}" target="_blank" rel="noopener">{j["title"]}{new_badge}</a>'
                f'<div class="co">{j["company"]} · {j["addr"] or j["city"]}'
                f'<span class="pay">{j.get("salary") or "面议"}</span></div>'
                f'<div class="tags">{tag_html}</div>'
                f'<div class="why">{why_html}</div>'
                f'</div></div>'
            )
    body = "\n".join(blocks) or '<div class="empty">今天没有抓到岗位，可能是数据源临时不可用，稍后会重试。</div>'
    n_home = sum(1 for j in jobs if j.get("home"))
    warn = ""
    if meta.get("last_attempt_failed"):
        warn = ('<div class="warn">最近一次自动抓取没拿到数据（' + str(meta.get("last_attempt", ""))
                + '），以下是 ' + str(meta.get("updated", "")) + ' 的存量岗位，下次会自动重试。</div>')
    return (TEMPLATE
            .replace("__WARN__", warn)
            .replace("__UPDATED__", meta.get("updated", ""))
            .replace("__OKC__", str(meta.get("cities_ok", 0)))
            .replace("__FAILC__", str(meta.get("cities_fail", 0)))
            .replace("__TOTAL__", str(len(jobs)))
            .replace("__N_STRONG__", str(len(groups[0][2])))
            .replace("__N_WORTH__", str(len(groups[1][2])))
            .replace("__N_WATCH__", str(len(groups[2][2])))
            .replace("__N_HOME__", str(n_home))
            .replace("__T1__", str(t1))
            .replace("__T1L__", str(t1 - 1))
            .replace("__T2__", str(t2))
            .replace("__BODY__", body))


def main() -> int:
    cfg = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    if not DATA_PATH.exists():
        print("缺少 docs/jobs/data.json，先跑 jobs_fetch.py")
        return 1
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    profile = cfg.get("profile") or {}
    match_cfg = cfg.get("match") or {}
    tiers = match_cfg.get("tiers") or {}
    weights = match_cfg.get("weights") or {}

    jobs = [score_job(j, cfg, profile, weights) for j in data.get("items", [])]
    jobs = [j for j in jobs if int(j.get("missing_days", 0)) <= 6]

    stats = data.get("stats") or {}
    meta = {
        "updated": data.get("updated", ""),
        "updated_date": data.get("updated_date", date.today().isoformat()),
        "cities_ok": stats.get("cities_ok", 0),
        "cities_fail": stats.get("cities_fail", 0),
        "last_attempt_failed": bool(data.get("last_attempt_failed")),
        "last_attempt": data.get("last_attempt", ""),
    }
    html = render(jobs, meta, tiers)
    HTML_PATH.parent.mkdir(parents=True, exist_ok=True)
    HTML_PATH.write_text(html, encoding="utf-8")
    print(f"页面已生成：{HTML_PATH}（{len(jobs)} 条岗位）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
