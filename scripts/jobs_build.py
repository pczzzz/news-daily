"""体系岗位雷达 · 打分与页面生成

读 docs/jobs/data.json → 计算匹配度 → 生成 docs/jobs/index.html
匹配模型针对「三体系 + CCAA + 绿带 + 3 年体系全流程 + 四川」这一画像定制。
"""
from __future__ import annotations

import html
import json
import re
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "jobs.yml"
DATA_PATH = ROOT / "docs" / "jobs" / "data.json"
HTML_PATH = ROOT / "docs" / "jobs" / "index.html"

CD_CORE = ("武侯", "锦江", "青羊", "金牛", "成华", "高新", "天府")
CD_FAR = ("郫都", "龙泉驿", "双流", "温江", "新都", "青白江", "蒲江", "简阳",
          "彭州", "都江堰", "崇州", "邛崃", "大邑", "金堂", "新津")

# 行业归一化：命中顺序即优先级
IND_RULES = [
    ("新能源", ("新能源", "光伏", "太阳能", "电池", "储能", "锂电", "动力电池", "风电")),
    ("电子半导体", ("半导体", "芯片", "集成电路", "电子", "显示", "光电", "PCB", "元器件")),
    ("汽车零部件", ("汽车", "汽配", "整车", "车灯", "车载")),
    ("医疗器械", ("医疗器械", "医疗", "医药", "生物")),
    ("机械装备", ("机械", "设备", "自动化", "机器人", "装备", "精密", "模具", "机床")),
    ("材料化工", ("材料", "化工", "冶金", "钢铁", "有色", "塑胶", "橡胶", "涂料")),
    ("军工航天", ("航天", "航空", "军工", "船舶", "兵器", "国防")),
]


def norm_industry(job: dict) -> str:
    blob = " ".join(str(job.get(k, "")) for k in ("biz_ind", "industry", "text", "company"))
    for name, keys in IND_RULES:
        if any(k in blob for k in keys):
            return name
    if any(k in blob for k in ("检测", "认证", "咨询", "服务")):
        return "检测认证"
    return "其他行业"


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
    blob = (job.get("industry", "") + " " + job.get("text", "") + " " + job.get("company", "")
            + " " + str(job.get("biz_ind", "")))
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
    out.update({"score": score, "reasons": reasons[:4], "ind_class": norm_industry(job),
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
.wrap{max-width:1180px;margin:0 auto;padding:28px 20px 80px}
h1{font-size:27px;margin:0 0 6px;letter-spacing:.5px}
h1 .dot{color:var(--accent)}
.meta{color:var(--muted);font-size:13.5px;margin-bottom:22px}
.meta a{color:var(--accent);text-decoration:none}
.cards{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:0 0 20px}
.stat{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:14px 16px}
.stat b{display:block;font-size:25px;line-height:1.2}
.stat span{font-size:12.5px;color:var(--muted)}
.stat.s1 b{color:var(--accent)} .stat.s2 b{color:var(--mid)} .stat.s3 b{color:var(--muted)}
.filterbox{background:var(--card);border:1px solid var(--line);border-radius:12px;
           padding:14px 16px 6px;margin-bottom:24px}
.frow{display:flex;align-items:flex-start;gap:10px;margin-bottom:10px;flex-wrap:wrap}
.flabel{font-size:12.5px;color:var(--muted);flex:0 0 44px;padding-top:6px}
.chip{border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:999px;
      padding:5px 12px;font-size:13px;cursor:pointer;transition:.15s;margin-bottom:4px}
.chip:hover{border-color:var(--accent)}
.chip.on{background:var(--accent);border-color:var(--accent);color:#fff}
.chip i{font-style:normal;opacity:.65;margin-left:4px;font-size:12px}
.search{flex:1;min-width:180px;border:1px solid var(--line);background:var(--card);color:var(--fg);
        border-radius:8px;padding:7px 11px;font-size:13.5px;outline:none}
.search:focus{border-color:var(--accent)}
h2{font-size:18px;margin:30px 0 14px;padding-left:11px;border-left:4px solid var(--accent);
   display:flex;align-items:center;gap:10px}
h2 .h2cnt{font-size:12px;font-weight:500;color:var(--muted);background:var(--soft);
          padding:2px 9px;border-radius:999px;border:1px solid var(--line)}
.job{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px 18px;
     margin-bottom:12px;display:grid;grid-template-columns:minmax(0,340px) minmax(0,1fr);
     gap:0 20px;transition:.15s;content-visibility:auto;contain-intrinsic-size:auto 190px}
.job:hover{border-color:var(--accent);box-shadow:0 2px 14px rgba(194,65,12,.07)}
.colL{display:flex;gap:14px;min-width:0}
.ring{flex:0 0 58px;width:58px;height:58px;border-radius:50%;display:flex;align-items:center;
      justify-content:center;font-weight:700;font-size:16px;color:var(--accent);
      background:conic-gradient(var(--accent) calc(var(--p) * 1%), var(--soft) 0);position:relative}
.ring i{position:absolute;inset:5px;background:var(--card);border-radius:50%;display:flex;
        align-items:center;justify-content:center;font-style:normal}
.lbody{min-width:0;flex:1}
.t{font-size:16.5px;font-weight:700;color:var(--fg);text-decoration:none;line-height:1.45;display:inline-block}
.t:hover{color:var(--accent)}
.t .new{font-size:11px;font-weight:600;color:#fff;background:var(--accent);
        border-radius:4px;padding:1px 5px;margin-left:6px;vertical-align:2px}
.co{color:var(--muted);font-size:13px;margin-top:3px}
.pay{color:var(--accent);font-weight:700;font-size:14.5px;margin-left:6px;white-space:nowrap}
.tags{margin-top:7px;display:flex;flex-wrap:wrap;gap:6px}
.tag{font-size:11.5px;color:var(--muted);background:var(--soft);border-radius:5px;padding:2px 7px}
.tag.ind{color:var(--accent);background:var(--accent-soft)}
.tag.src{color:var(--good);border:1px solid var(--good);background:transparent}
.why{margin-top:7px;font-size:12.5px;color:var(--good);line-height:1.6}
.why span{display:inline-block;margin-right:9px}
.colR{border-left:1px solid var(--line);padding-left:20px;min-width:0}
.addr{font-size:12.5px;color:var(--muted);margin-bottom:8px}
.addr b{color:var(--fg);font-weight:600}
.block{margin-bottom:6px}
.block .k{font-size:12px;font-weight:600;color:var(--accent);letter-spacing:.3px}
.txt{white-space:pre-line;font-size:12.8px;color:var(--muted);line-height:1.7;
     display:-webkit-box;-webkit-line-clamp:4;-webkit-box-orient:vertical;overflow:hidden}
.txt.open{-webkit-line-clamp:unset;display:block}
.more{border:0;background:none;color:var(--accent);font-size:12.5px;cursor:pointer;padding:2px 0}
.nodetail{font-size:12.5px;color:var(--muted)}
.empty{color:var(--muted);font-size:14px;padding:20px 0}
.panel{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:18px 20px;
       margin-top:34px;font-size:14px;color:var(--muted);line-height:1.8}
.panel b{color:var(--fg)}
.panel a{color:var(--accent)}
.quick{display:flex;gap:10px;flex-wrap:wrap;margin-top:12px}
.quick a{font-size:13px;text-decoration:none;border:1px solid var(--line);border-radius:8px;
         padding:7px 12px;color:var(--fg)}
.quick a:hover{border-color:var(--accent);color:var(--accent)}
.switchbar{position:fixed;top:14px;right:18px;z-index:90;display:flex;gap:4px;
  background:var(--card);border:1px solid var(--line);border-radius:999px;padding:4px;
  box-shadow:0 8px 26px rgba(0,0,0,.10)}
.switchbar a{display:flex;align-items:center;gap:7px;padding:9px 17px;border-radius:999px;
  text-decoration:none;color:var(--muted);font-size:14.5px;font-weight:600;transition:.16s;white-space:nowrap}
.switchbar a svg{width:19px;height:19px;flex:0 0 19px}
.switchbar a:hover{color:var(--fg);background:var(--soft)}
.switchbar a.cur{background:var(--accent);color:#fff;box-shadow:0 3px 12px rgba(194,65,12,.28)}
.actions{display:flex;align-items:center;gap:12px;flex-wrap:wrap;margin:0 0 18px}
.btn-refresh{display:inline-flex;align-items:center;gap:8px;border:1px solid var(--accent);
  background:var(--accent);color:#fff;border-radius:999px;padding:10px 20px;font-size:14px;
  font-weight:600;cursor:pointer;font-family:inherit;transition:.16s;
  box-shadow:0 4px 14px rgba(194,65,12,.24)}
.btn-refresh:hover{filter:brightness(1.06)}
.btn-refresh:active{transform:translateY(1px)}
.btn-refresh svg{width:17px;height:17px}
.btn-refresh.loading svg{animation:spin 1s linear infinite}
@keyframes spin{to{transform:rotate(360deg)}}
.hint{font-size:13px;color:var(--muted)}
.hint a{color:var(--accent)}
@media (max-width:640px){.switchbar{top:auto;bottom:14px;right:50%;transform:translateX(50%)}}
@media (max-width:860px){
  .cards{grid-template-columns:repeat(2,1fr)}
  .job{grid-template-columns:1fr}
  .colR{border-left:0;border-top:1px solid var(--line);padding-left:0;padding-top:12px;margin-top:12px}
}
</style>
</head>
<body>
<div class="switchbar">
  <a href="../index.html"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M4 5h13a2 2 0 0 1 2 2v12H6a2 2 0 0 1-2-2V5z"/><path d="M19 9h1a1 1 0 0 1 1 1v7a2 2 0 0 1-2 2"/><path d="M8 9h6M8 13h6M8 17h4"/></svg>资讯日报</a>
  <a class="cur" href="index.html"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round"><circle cx="12" cy="12" r="8.5"/><circle cx="12" cy="12" r="3.2"/><path d="M12 3.5v3M12 17.5v3M3.5 12h3M17.5 12h3"/></svg>岗位雷达</a>
</div>

<div class="wrap">
  <h1>体系岗位雷达<span class="dot">.</span></h1>
  <div class="meta">更新于 __UPDATED__　·　覆盖 __OKC__ 个城市 · __OKC2__ 个数据源　·　在库 __TOTAL__ 条
    </div>

  <div class="actions">
    <button class="btn-refresh" id="refreshBtn"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M21 12a9 9 0 1 1-3.2-6.9"/><path d="M21 3v6h-6"/></svg>刷新数据</button>
    <span class="hint" id="refreshHint">数据更新于 __UPDATED__　·　云端每天 06:20 自动跑一次，官网岗位会自动进库</span>
  </div>
  __WARN__

  <div class="cards">
    <div class="stat s1"><b>__N_STRONG__</b><span>强匹配（≥__T1__ 分）</span></div>
    <div class="stat s2"><b>__N_WORTH__</b><span>值得投（__T2__–__T1L__ 分）</span></div>
    <div class="stat s3"><b>__N_WATCH__</b><span>观望（&lt;__T2__ 分）</span></div>
    <div class="stat"><b>__N_HOME__</b><span>四川境内</span></div>
  </div>

  <div class="filterbox">
    <div class="frow"><span class="flabel">地区</span>__REGION_CHIPS__</div>
    <div class="frow"><span class="flabel">行业</span>__IND_CHIPS__</div>
    <div class="frow"><span class="flabel">搜索</span>
      <input class="search" id="q" placeholder="输入公司、岗位关键词，如 通威、体系、眉山">
      <button class="chip" id="reset" style="margin-left:auto">重置</button>
    </div>
  </div>

  <div id="list">__BODY__</div>

  <div class="panel">
    <b>这份清单怎么来的</b><br>
    匹配分按你的画像算：三体系（9001/14001/45001）+ CCAA 审核员 + 六西格玛绿带 + 3 年体系全流程 + 眉山出发的通勤半径。
    方向权重最高，其次地区、经验、行业、薪资；带「GJB / IATF16949 / 13485 / GMP」的岗位会扣分，因为这些体系你目前没有实操积累，面试容易被问穿。<br><br>
    <b>数据说明</b><br>
    岗位来自智联招聘移动端公开职位页，每天北京时间 06:20 自动刷新；工作地址、岗位职责、任职要求逐条进详情页抓取，只做整理与打分。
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
var state = { region: 'all', ind: 'all', q: '' };
function visible(j) {
  var r = state.region, i = state.ind, q = state.q;
  if (r !== 'all') {
    if (r === '四川') { if (j.dataset.home !== '1') return false; }
    else if (r === '外地') { if (j.dataset.home !== '0') return false; }
    else if (j.dataset.city !== r) return false;
  }
  if (i !== 'all' && j.dataset.ind !== i) return false;
  if (q) {
    var t = (j.dataset.hay || '').toLowerCase();
    if (t.indexOf(q) < 0) return false;
  }
  return true;
}
function apply() {
  var n = 0;
  document.querySelectorAll('.job').forEach(function (j) {
    var ok = visible(j);
    j.style.display = ok ? '' : 'none';
    if (ok) n++;
  });
  document.querySelectorAll('h2[data-group]').forEach(function (h) {
    var c = 0, el = h.nextElementSibling;
    while (el && el.classList.contains('job')) { if (el.style.display !== 'none') c++; el = el.nextElementSibling; }
    var badge = h.querySelector('.h2cnt');
    if (badge) badge.textContent = c + ' 条';
    h.style.display = c ? '' : 'none';
  });
  var tip = document.getElementById('cnt');
  if (tip) tip.textContent = n;
}
document.querySelectorAll('.chip[data-region]').forEach(function (c) {
  c.addEventListener('click', function () {
    document.querySelectorAll('.chip[data-region]').forEach(function (x) { x.classList.remove('on'); });
    c.classList.add('on'); state.region = c.dataset.region; apply();
  });
});
document.querySelectorAll('.chip[data-ind]').forEach(function (c) {
  c.addEventListener('click', function () {
    document.querySelectorAll('.chip[data-ind]').forEach(function (x) { x.classList.remove('on'); });
    c.classList.add('on'); state.ind = c.dataset.ind; apply();
  });
});
var q = document.getElementById('q');
if (q) q.addEventListener('input', function () { state.q = this.value.trim(); apply(); });
var rs = document.getElementById('reset');
if (rs) rs.addEventListener('click', function () {
  state = { region: 'all', ind: 'all', q: '' };
  if (q) q.value = '';
  document.querySelectorAll('.chip').forEach(function (x) { x.classList.remove('on'); });
  document.querySelectorAll('.chip[data-region="all"], .chip[data-ind="all"]').forEach(function (x) { x.classList.add('on'); });
  apply();
});
var rb = document.getElementById('refreshBtn');
if (rb) rb.addEventListener('click', function () {
  window.open('https://github.com/pczzzz/news-daily/actions/workflows/jobs.yml', '_blank');
  rb.classList.add('loading');
  var h = document.getElementById('refreshHint');
  h.innerHTML = '已打开更新入口：点右侧 <b>Run workflow</b>，等它跑完（约 3 分钟）本页会自动刷新。';
  setTimeout(function () { location.reload(); }, 200000);
});
document.addEventListener('click', function (e) {
  if (e.target.classList.contains('more')) {
    var box = e.target.parentNode.querySelector('.txt');
    var open = box.classList.toggle('open');
    e.target.textContent = open ? '收起' : '展开全文';
  }
});
</script>
</body>
</html>
"""


def esc(s) -> str:
    return html.escape(str(s or ""))


def chips(rows, key, label_all, attr, total, state_all="all"):
    out = [f'<button class="chip on" data-{attr}="{state_all}">{label_all}<i>{total}</i></button>']
    for name, n in rows:
        out.append(f'<button class="chip" data-{attr}="{esc(name)}">{esc(name)}<i>{n}</i></button>')
    return "".join(out)


def render(jobs, meta, tiers) -> str:
    t1 = tiers.get("strong", 85)
    t2 = tiers.get("worth", 72)
    groups = [
        ("strong", f"强匹配（≥{t1} 分）", [j for j in jobs if j["score"] >= t1]),
        ("worth", f"值得投（{t2}–{t1 - 1} 分）", [j for j in jobs if t2 <= j["score"] < t1]),
        ("watch", f"观望（&lt;{t2} 分）", [j for j in jobs if j["score"] < t2]),
    ]
    today = meta.get("updated_date", "")

    # 地区 chips：四川城市按数量，外地合并
    home_cities = {}
    remote_n = 0
    for j in jobs:
        if j.get("home"):
            home_cities[j["city"]] = home_cities.get(j["city"], 0) + 1
        else:
            remote_n += 1
    region_rows = [(c, n) for c, n in sorted(home_cities.items(), key=lambda t: -t[1])]
    if remote_n:
        region_rows.append(("外地", remote_n))
    region_html = chips(region_rows, "city", "全部", "region", len(jobs))

    ind_count = {}
    for j in jobs:
        ind_count[j["ind_class"]] = ind_count.get(j["ind_class"], 0) + 1
    ind_rows = [(k, v) for k, v in sorted(ind_count.items(), key=lambda t: -t[1]) if v >= 2]
    ind_html = chips(ind_rows, "ind", "全部", "ind", len(jobs))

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
            tags = [t for t in j.get("tags", []) if t][:3]
            if j.get("exp"):
                tags.insert(0, j["exp"])
            if j.get("edu"):
                tags.insert(1, j["edu"])
            if missing >= 2:
                tags.append(f"{missing} 天未见")
            if j.get("biz_ind"):
                tags.append(str(j["biz_ind"])[:14])
            tag_html = "".join(f'<span class="tag">{esc(t)}</span>' for t in tags[:6])
            ind_tag = f'<span class="tag ind">{esc(j["ind_class"])}</span>'
            src = j.get("source") or "智联"
            src_tag = '' if src == "智联" else f'<span class="tag src">{esc(src)}官网</span>'
            why_html = "".join(f"<span>· {esc(r)}</span>" for r in j.get("reasons", [])[:2])
            new_badge = '<span class="new">新</span>' if is_new else ""
            addr = j.get("addr_full") or j.get("addr") or j.get("city", "")
            duty = j.get("duty") or ""
            req = j.get("req") or ""
            right = [f'<div class="addr"><b>工作地址</b>　{esc(addr)}</div>']
            if duty:
                right.append('<div class="block"><div class="k">岗位职责</div>'
                             f'<div class="txt">{esc(duty)}</div></div>')
            if req:
                right.append('<div class="block"><div class="k">任职要求</div>'
                             f'<div class="txt">{esc(req)}</div></div>')
            if duty or req:
                right.append('<button class="more">展开全文</button>')
            if not duty and not req:
                right.append('<div class="nodetail">暂无详细描述，点标题看原页面</div>')
            hay = (j.get("title", "") + " " + j.get("company", "") + " " + j.get("city", "")
                   + " " + j.get("ind_class", "") + " " + duty[:120] + " " + req[:120])
            blocks.append(
                f'<div class="job" data-home="{1 if j.get("home") else 0}" data-new="{1 if is_new else 0}"'
                f' data-city="{esc(j.get("city", ""))}" data-ind="{esc(j["ind_class"])}"'
                f' data-hay="{esc(hay)}">'
                f'<div class="colL"><div class="ring" style="--p:{j["score"]}"><i>{j["score"]}</i></div>'
                f'<div class="lbody">'
                f'<a class="t" href="{esc(j.get("url", ""))}" target="_blank" rel="noopener">{esc(j["title"])}{new_badge}</a>'
                f'<div class="co">{esc(j.get("company", ""))} · {esc(j.get("addr") or j.get("city", ""))}'
                f'<span class="pay">{esc(j.get("salary") or "面议")}</span></div>'
                f'<div class="tags">{ind_tag}{src_tag}{tag_html}</div>'
                f'<div class="why">{why_html}</div>'
                f'</div></div>'
                f'<div class="colR">{"".join(right)}</div>'
                f'</div>'
            )
    body = "\n".join(blocks) or '<div class="empty">没有符合条件的岗位，换个筛选试试。</div>'
    n_home = sum(1 for j in jobs if j.get("home"))

    warn = ""
    if meta.get("last_attempt_failed"):
        warn = ('<div class="warn" style="background:var(--accent-soft);border:1px solid var(--accent);'
                'color:var(--accent);border-radius:10px;padding:10px 14px;font-size:13.5px;margin:-8px 0 20px">'
                '最近一次自动抓取没拿到数据（' + esc(meta.get("last_attempt", "")) + '），以下是 '
                + esc(meta.get("updated", "")) + ' 的存量岗位，下次会自动重试。</div>')

    return (TEMPLATE
            .replace("__WARN__", warn)
            .replace("__REGION_CHIPS__", region_html)
            .replace("__IND_CHIPS__", ind_html)
            .replace("__UPDATED__", esc(meta.get("updated", "")))
            .replace("__OKC__", str(meta.get("cities_ok", 0)))
            .replace("__OKC2__", str(meta.get("sources", 1)))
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
        "sources": data.get("sources", 1),
        "last_attempt_failed": bool(data.get("last_attempt_failed")),
        "last_attempt": data.get("last_attempt", ""),
    }
    html_txt = render(jobs, meta, tiers)
    HTML_PATH.parent.mkdir(parents=True, exist_ok=True)
    HTML_PATH.write_text(html_txt, encoding="utf-8")
    has_detail = sum(1 for j in jobs if j.get("duty"))
    print(f"页面已生成：{HTML_PATH}（{len(jobs)} 条岗位，{has_detail} 条含详情）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
