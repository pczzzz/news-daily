"""体系岗位雷达 · 抓取器

从智联招聘移动端公开职位页（m.zhaopin.com/{城市}/{关键词}/）抓取岗位卡片。
用 Playwright 渲染，绕过页面的人机校验脚本；不登录、不携带任何账号凭据。

输出：docs/jobs/data.json（含历史合并与在库状态）
"""
from __future__ import annotations

import json
import os
import re
import sys
from datetime import date, datetime
from zoneinfo import ZoneInfo
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config" / "jobs.yml"
DATA_PATH = ROOT / "docs" / "jobs" / "data.json"

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1")

EXTRACT_JS = """() => [...document.querySelectorAll('.van-position-card')].map(c => {
  const q = s => { const e = c.querySelector(s); return e ? e.innerText.trim() : ''; };
  const a = c.querySelector('.van-position-card__job-title');
  return {
    title: q('.van-position-card__job-title'),
    url: a ? a.href : '',
    salary: q('.van-position-card__salary'),
    labels: [...c.querySelectorAll('.van-position-card__invite-label')].map(e => e.innerText.trim()),
    company: q('.van-position-card__company-name') || q('.van-position-card__row-third'),
    addr: q('.van-position-card__row-address'),
    text: c.innerText.replace(/\\n/g, ' / ')
  };
})"""

SALARY_RE = re.compile(r"(\d+(?:\.\d+)?)\s*[-~]\s*(\d+(?:\.\d+)?)\s*(万|k|K|千|元)?")


def parse_salary(text: str) -> tuple[float | None, float | None]:
    """把 '8000-12000元' / '1.5-2万' / '12-15k·14薪' 解析成 K/月"""
    if not text:
        return None, None
    t = text.replace(" ", "").replace("·", " ")
    m = SALARY_RE.search(t)
    if not m:
        return None, None
    lo, hi, unit = float(m.group(1)), float(m.group(2)), m.group(3)
    if unit == "万":
        return lo * 10, hi * 10
    if unit in ("k", "K", "千"):
        return lo, hi
    # 纯数字按元处理
    return lo / 1000, hi / 1000


def job_id(url: str) -> str:
    m = re.search(r"/jobs/([A-Za-z0-9]+)\.htm", url or "")
    return m.group(1) if m else (url or "")


def split_fields(text: str) -> dict:
    """从卡片纯文本里推断行业、企业性质、规模"""
    parts = [p.strip() for p in text.split("/") if p.strip()]
    info = {"industry": "", "nature": "", "size": ""}
    for p in parts:
        if not info["size"] and re.fullmatch(r"\d+-\d+人|\d+人以上|少于\d+人", p):
            info["size"] = p
        elif not info["nature"] and p in ("民营", "国企", "上市公司", "外资", "合资", "股份制", "事业单位", "其他"):
            info["nature"] = p
        elif not info["industry"] and ("/" in p or p.endswith("业")) and "·" not in p:
            info["industry"] = p
    return info


def fetch_city(page, url: str) -> list[dict]:
    resp = page.goto(url, timeout=30000, wait_until="domcontentloaded")
    page.wait_for_timeout(6000)
    cards = page.evaluate(EXTRACT_JS)
    if not cards:
        status = resp.status if resp else "?"
        try:
            head = page.content()[:200].replace("\n", " ")
        except Exception:  # noqa: BLE001
            head = ""
        print("    [空] status=%s title=%r %s" % (status, page.title()[:30], head))
    return cards


def main() -> int:
    cfg = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    fcfg = cfg.get("fetch", {}) or {}
    cities = fcfg.get("cities", []) or []
    slug = fcfg.get("keyword_slug", "zhiliangtixigongchengshi")
    label = fcfg.get("keyword_label", "质量体系工程师")
    base = fcfg.get("base_url", "https://m.zhaopin.com/{city}/{keyword}/")

    now_cn = datetime.now(ZoneInfo("Asia/Shanghai"))
    today = now_cn.date().isoformat()
    old = {}
    if DATA_PATH.exists():
        try:
            prev = json.loads(DATA_PATH.read_text(encoding="utf-8"))
            for it in prev.get("items", []):
                old[it["id"]] = it
        except Exception as e:  # noqa: BLE001
            print(f"旧数据读取失败，忽略：{e}")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("缺少 playwright，请先 pip install playwright", file=sys.stderr)
        return 1

    chrome = os.environ.get("CHROME_PATH")
    items: dict[str, dict] = {}
    ok_cities, fail_cities = [], []

    with sync_playwright() as p:
        launch_kwargs = {"headless": True, "args": ["--disable-blink-features=AutomationControlled"]}
        if chrome:
            launch_kwargs["executable_path"] = chrome
        browser = p.chromium.launch(**launch_kwargs)
        ctx = browser.new_context(user_agent=UA, locale="zh-CN",
                                  viewport={"width": 414, "height": 900}, is_mobile=True)
        page = ctx.new_page()
        for c in cities:
            url = base.format(city=c["slug"], keyword=slug)
            cards = []
            for attempt in range(1 + int(fcfg.get("retries", 1))):
                try:
                    cards = fetch_city(page, url)
                    if cards:
                        break
                except Exception as e:  # noqa: BLE001
                    print(f"  {c['name']} 第{attempt + 1}次失败：{type(e).__name__}")
            if not cards:
                fail_cities.append(c["name"])
                continue
            ok_cities.append(c["name"])
            for card in cards:
                jid = job_id(card.get("url", ""))
                if not jid:
                    continue
                smin, smax = parse_salary(card.get("salary", ""))
                labels = card.get("labels", []) or []
                exp = next((l for l in labels if "年" in l or "经验" in l), "")
                edu = next((l for l in labels if l in ("本科", "大专", "硕士", "博士", "学历不限", "中专")), "")
                tags = [l for l in labels if l not in (exp, edu)]
                extra = split_fields(card.get("text", ""))
                rec = {
                    "id": jid,
                    "title": card.get("title", ""),
                    "company": card.get("company", ""),
                    "salary": card.get("salary", ""),
                    "salary_min": smin,
                    "salary_max": smax,
                    "exp": exp,
                    "edu": edu,
                    "tags": tags,
                    "city": c["name"],
                    "home": bool(c.get("home")),
                    "addr": card.get("addr", ""),
                    "industry": extra["industry"],
                    "nature": extra["nature"],
                    "size": extra["size"],
                    "url": card.get("url", "").split("?")[0],
                    "keyword": label,
                    "text": card.get("text", ""),
                }
                if jid in items:
                    continue
                prev = old.get(jid)
                rec["first_seen"] = prev.get("first_seen", today) if prev else today
                rec["last_seen"] = today
                rec["missing_days"] = 0
                items[jid] = rec
            print(f"  {c['name']}: {len(cards)} 条（累计 {len(items)}）")
        browser.close()

    # 未再抓到的历史岗位：标记缺失天数
    for jid, prev in old.items():
        if jid in items:
            continue
        prev = dict(prev)
        prev["missing_days"] = int(prev.get("missing_days", 0)) + 1
        prev["last_seen"] = prev.get("last_seen", today)
        items[jid] = prev

    # 全部失败：保留上次成功的数据与统计，只记失败时间，避免页面显示 0/24
    if not ok_cities and old and DATA_PATH.exists():
        try:
            keep = json.loads(DATA_PATH.read_text(encoding="utf-8"))
            keep["last_attempt"] = now_cn.strftime("%Y-%m-%d %H:%M")
            keep["last_attempt_failed"] = True
            DATA_PATH.write_text(json.dumps(keep, ensure_ascii=False, indent=1), encoding="utf-8")
            print("本次全部城市抓取失败，已保留上次数据；失败时间已记录")
            return 1
        except Exception as e:  # noqa: BLE001
            print("保留旧数据失败：%s" % e)

    payload = {
        "updated": now_cn.strftime("%Y-%m-%d %H:%M"),
        "last_attempt_failed": False,
        "updated_date": today,
        "source": "智联招聘（移动端公开职位页）",
        "keyword": label,
        "stats": {
            "total": len(items),
            "cities_ok": len(ok_cities),
            "cities_fail": len(fail_cities),
            "failed_cities": fail_cities,
        },
        "items": sorted(items.values(), key=lambda x: x.get("last_seen", ""), reverse=True),
    }
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    DATA_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"完成：{len(items)} 条在库，成功 {len(ok_cities)} 个城市，失败 {len(fail_cities)} 个")
    if fail_cities:
        print("失败城市：" + "、".join(fail_cities))
    if not ok_cities:
        print("本次全部城市抓取失败，已保留历史数据")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
