"""体系岗位雷达 · 企业官网直招源

北森招聘门户（*.zhiye.com）的社招列表接口公开可读，返回含岗位职责与任职要求，
补上智联覆盖不到的公司官方渠道。只取标题命中质量/体系关键词的岗位。
"""
from __future__ import annotations

import base64
import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import yaml
from Crypto.Cipher import AES
from Crypto.Util.Padding import unpad

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "docs" / "jobs" / "data.json"
CONFIG_PATH = ROOT / "config" / "jobs.yml"

KEYWORDS = ("体系", "质量", "品质", "审核", "认证", "QA", "QC", "QE", "QS", "SQE", "DQE", "CQE")

PAYLOAD = {
    "Category": [1],
    "DisplayFields": ["Kind", "LocId", "HeadCount", "EndTime", "PostDate", "Salary",
                      "ClassificationOne", "ClassificationTwo", "Classification3",
                      "Degree", "YearsOfWorking"],
    "PageIndex": 0,
    "PageSize": 100,
}

HOME_CITIES = {"成都", "眉山", "德阳", "绵阳", "宜宾", "乐山", "南充",
               "自贡", "泸州", "雅安", "遂宁", "内江"}

SAL_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[-~]\s*(\d+(?:\.\d+)?)\s*(万|K|k|千|元)")


def parse_salary(text: str) -> tuple[float | None, float | None]:
    if not text:
        return None, None
    t = text.replace(" ", "")
    m = SAL_RE.search(t)
    if not m:
        return None, None
    lo, hi, unit = float(m.group(1)), float(m.group(2)), m.group(3)
    if unit == "万":
        return lo * 10, hi * 10
    if unit in ("K", "k", "千"):
        return lo, hi
    return lo / 1000, hi / 1000


def parse_city(loc: str) -> tuple[str, str]:
    parts = [p for p in re.split(r"[·|]", loc or "") if p]
    for p in parts:
        if p.endswith("市") and "省" not in p and len(p) <= 5:
            return p[:-1], loc
    if parts:
        return (parts[0][:-1] if parts[0].endswith("省") else parts[0]), loc
    return "", loc


def post(host: str, payload: dict) -> dict:
    url = f"https://{host}.zhiye.com/api/Jobad/GetJobAdPageList"
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0",
                 "Origin": f"https://{host}.zhiye.com",
                 "Referer": f"https://{host}.zhiye.com/social/jobs"})
    return json.load(urllib.request.urlopen(req, timeout=25))


def fetch_site(name: str, host: str, page_size: int = 100,
               max_pages: int = 40, workers: int = 8) -> list[dict]:
    """先取首页拿总数，其余页并发抓取。"""
    body = dict(PAYLOAD)
    body["PageIndex"] = 0
    body["PageSize"] = page_size
    d = post(host, body)
    rows = list(d.get("Data") or [])
    total = int(d.get("Count") or len(rows))
    pages = min(max((total + page_size - 1) // page_size, 1), max_pages)
    if pages <= 1:
        return rows

    def one(page: int) -> list[dict]:
        b = dict(PAYLOAD)
        b["PageIndex"] = page
        b["PageSize"] = page_size
        try:
            return list(post(host, b).get("Data") or [])
        except Exception:  # noqa: BLE001
            return []

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for chunk in pool.map(one, range(1, pages)):
            rows.extend(chunk)
    return rows


def to_item(row: dict, name: str, host: str) -> dict | None:
    title = (row.get("JobAdName") or "").strip()
    if not title or not any(k in title for k in KEYWORDS):
        return None
    locs = row.get("LocNames") or [""]
    loc = locs[0] if locs else ""
    city, full = parse_city(loc)
    salary = (row.get("Salary") or "").strip()
    smin, smax = parse_salary(salary)
    jid = f"ats-{host}-{row.get('JobAdId')}"
    clean_title = re.sub(r"\s*\([A-Z]\d+\)\s*$", "", title)
    req = (row.get("Require") or "").strip()
    duty = (row.get("Duty") or "").strip()
    return {
        "id": jid,
        "title": clean_title,
        "company": name,
        "salary": salary,
        "salary_min": smin,
        "salary_max": smax,
        "exp": "",
        "edu": (row.get("Degree") or "").strip(),
        "tags": [t for t in [(row.get("ClassificationOne") or "").strip(),
                             (row.get("ClassificationTwo") or "").strip()] if t][:2],
        "city": city,
        "home": city in HOME_CITIES,
        "addr": loc,
        "addr_full": loc,
        "industry": (row.get("ClassificationOne") or "").strip(),
        "nature": "",
        "size": "",
        "url": f"https://{host}.zhiye.com/social/detail?jobAdId={row.get('JobAdId')}",
        "keyword": "企业官网",
        "text": (title + " " + loc + " " + duty[:200]).replace("\n", " "),
        "duty": duty,
        "req": req,
        "source": name,
        "biz_ind": (row.get("ClassificationOne") or "").strip(),
    }


# ---------------- Moka 招聘门户 ----------------
MOKA_IV = "de7c21ed8d6f50fe"
MOKA_KEYWORDS = ("质量", "体系", "品质", "审核", "认证", "QA", "QC", "QE", "SQE", "DQE", "CQE")


def moka_post(base: str, org: str, site: int, kw: str, page: int, size: int) -> dict:
    url = f"{base}/api/outer/ats-apply/website/jobs/v2"
    limit = min(int(size), 50)  # Moka 限制 limit 最大 50
    body = {"siteId": site, "orgId": org, "needStat": True, "locale": "zh-CN",
            "offset": (page - 1) * limit, "limit": limit, "keyword": kw}
    req = urllib.request.Request(
        url, data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "User-Agent": "Mozilla/5.0",
                 "Origin": base, "Referer": f"{base}/social-recruitment/{org}/{site}"})
    d = json.load(urllib.request.urlopen(req, timeout=30))
    if not d.get("necromancer"):
        return d.get("data") or {}
    key = d["necromancer"].encode()
    ct = base64.b64decode(d["data"])
    pt = unpad(AES.new(key, AES.MODE_CBC, MOKA_IV.encode()).decrypt(ct), 16)
    return (json.loads(pt).get("data")) or {}


def fetch_moka(org: str, site: int, base: str, page_size: int = 100,
               max_pages: int = 40, workers: int = 6) -> list[dict]:
    """小站全量抓后按标题过滤；大站按关键词查询再合并，避免拉几千条。"""
    page_size = min(int(page_size), 50)
    head = moka_post(base, org, site, "", 1, 1)
    total = int((head.get("jobStats") or {}).get("total") or 0)
    seen, rows = set(), []

    def collect(kw: str):
        first = moka_post(base, org, site, kw, 1, page_size)
        jobs = list(first.get("jobs") or [])
        t = int((first.get("jobStats") or {}).get("total") or len(jobs))
        pages = min(max((t + page_size - 1) // page_size, 1), max_pages)
        if pages > 1:
            def one(p):
                try:
                    return list(moka_post(base, org, site, kw, p, page_size).get("jobs") or [])
                except Exception:  # noqa: BLE001
                    return []
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for chunk in pool.map(one, range(2, pages + 1)):
                    jobs.extend(chunk)
        for j in jobs:
            jid = j.get("id")
            if jid and jid not in seen:
                seen.add(jid)
                rows.append(j)

    if total <= 300:
        collect("")
    else:
        for kw in MOKA_KEYWORDS:
            try:
                collect(kw)
            except Exception:  # noqa: BLE001
                continue
    return rows


def html_to_text(s: str) -> str:
    if not s:
        return ""
    s = re.sub(r"<(br|/p|/div|/li)[^>]*>", "\n", s, flags=re.I)
    s = re.sub(r"<[^>]+>", "", s)
    s = (s.replace("&nbsp;", " ").replace("&amp;", "&")
          .replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"'))
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\n\s*\n+", "\n", s)
    return s.strip()


def split_duty_req(text: str) -> tuple[str, str]:
    m = re.search(r"(岗位要求|任职要求|任职资格|职位要求|应聘要求|招聘要求)", text)
    if m:
        return text[:m.start()].strip(), text[m.start():].strip()
    return text.strip(), ""


def to_item_moka(job: dict, name: str, org: str, site: int, base: str) -> dict | None:
    title = (job.get("title") or "").strip()
    if not title or not any(k in title for k in KEYWORDS):
        return None
    locs = job.get("locations") or []
    loc0 = locs[0] if locs else {}
    city_raw = (loc0.get("cityName") or "").strip()
    prov = (loc0.get("provinceName") or "").strip()
    city = city_raw[:-1] if city_raw.endswith("市") else city_raw
    loc = f"{prov}·{city_raw}" if prov and city_raw else (city_raw or prov)
    desc = html_to_text(job.get("jobDescription") or "")
    duty, req = split_duty_req(desc)
    jid = job.get("id")
    return {
        "id": f"moka-{org}-{jid}",
        "title": re.sub(r"\s*\([A-Z]\d+\)\s*$", "", title),
        "company": name,
        "salary": "",
        "salary_min": None,
        "salary_max": None,
        "exp": "",
        "edu": "",
        "tags": [],
        "city": city,
        "home": city in HOME_CITIES,
        "addr": loc,
        "addr_full": loc,
        "industry": "",
        "nature": "",
        "size": "",
        "url": f"{base}/social-recruitment/{org}/{site}#/job/{jid}",
        "keyword": "企业官网",
        "text": (title + " " + loc + " " + duty[:200]).replace("\n", " "),
        "duty": duty,
        "req": req,
        "source": name,
        "biz_ind": "",
    }


def main() -> int:
    cfg = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    ats_cfg = cfg.get("ats") or dict()
    sites = ats_cfg.get("sites") or []
    page_size = int(ats_cfg.get("page_size") or 100)
    max_pages = int(ats_cfg.get("max_pages") or 40)
    workers = int(ats_cfg.get("workers") or 8)
    if not sites:
        print("config/jobs.yml 未配置 ats.sites，跳过")
        return 0
    if not DATA_PATH.exists():
        print("缺少 data.json")
        return 1
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    items = data.get("items", [])
    by_id = {x["id"]: x for x in items}
    for x in items:
        x.setdefault("source", "智联")

    added, matched = 0, 0
    for site in sites:
        name, host = site["name"], site["host"]
        try:
            rows = fetch_site(name, host, page_size, max_pages, workers)
        except Exception as e:  # noqa: BLE001
            print(f"  {name} 接口失败：{type(e).__name__}")
            continue
        n = 0
        for row in rows:
            it = to_item(row, name, host)
            if not it:
                continue
            n += 1
            matched += 1
            old = by_id.get(it["id"])
            if old:
                it["first_seen"] = old.get("first_seen", data.get("updated_date", ""))
            else:
                it["first_seen"] = data.get("updated_date", "")
                added += 1
            it["last_seen"] = data.get("updated_date", "")
            it["missing_days"] = 0
            by_id[it["id"]] = it
        print(f"  {name}: 抓 {len(rows)} 个在招岗位，命中质量/体系 {n} 个")

    # Moka 招聘门户（宁德时代 / 吉利 / 天合 / 晶科 / 阳光电源 等）
    moka_cfg = cfg.get("moka") or dict()
    moka_sites = moka_cfg.get("sites") or []
    m_size = int(moka_cfg.get("page_size") or 100)
    m_max = int(moka_cfg.get("max_pages") or 40)
    m_workers = int(moka_cfg.get("workers") or 6)
    for ms in moka_sites:
        name, org, site_id = ms["name"], ms["org"], int(ms["site"])
        base = ms.get("base") or "https://app.mokahr.com"
        try:
            rows = fetch_moka(org, site_id, base, m_size, m_max, m_workers)
        except Exception as e:  # noqa: BLE001
            print(f"  {name}(Moka) 接口失败：{type(e).__name__} {str(e)[:50]}")
            continue
        n = 0
        for row in rows:
            it = to_item_moka(row, name, org, site_id, base)
            if not it:
                continue
            n += 1
            matched += 1
            old = by_id.get(it["id"])
            if old:
                it["first_seen"] = old.get("first_seen", data.get("updated_date", ""))
            else:
                it["first_seen"] = data.get("updated_date", "")
                added += 1
            it["last_seen"] = data.get("updated_date", "")
            it["missing_days"] = 0
            by_id[it["id"]] = it
        print(f"  {name}(Moka): 抓 {len(rows)} 个在招岗位，命中质量/体系 {n} 个")

    data["items"] = sorted(by_id.values(), key=lambda x: x.get("last_seen", ""), reverse=True)
    data["sources"] = 2
    defended = sum(1 for x in data["items"] if x.get("source") != "智联")
    print(f"合并完成：新增 {added} 条，官网来源共 {defended} 条，在库 {len(data['items'])}")
    DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
