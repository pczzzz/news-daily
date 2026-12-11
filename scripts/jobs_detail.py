"""体系岗位雷达 · 详情补全

打开智联移动端职位详情页，抓取工作地址、岗位职责、任职要求、公司规模与行业，
写回 docs/jobs/data.json（已有详情的岗位跳过，避免重复抓取）。
"""
from __future__ import annotations

import json
import yaml
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "docs" / "jobs" / "data.json"

UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) "
      "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/16.0 Mobile/15E148 Safari/604.1")

DUTY_KEYS = ("任职要求", "任职资格", "岗位要求", "任职条件", "职位要求", "资格要求", "人员要求")


def parse_detail(txt: str) -> dict:
    out = {"addr_full": "", "duty": "", "req": "", "scale": "", "biz": ""}
    m = re.search(r"工作地址\s*\n+\s*([^\n]+)", txt)
    if m:
        out["addr_full"] = m.group(1).strip()

    m = re.search(r"职位描述\s*\n+(.+?)(?:查看更多职位描述|以担保或任何理由|认证资质|$)", txt, re.S)
    desc = m.group(1).strip() if m else ""
    desc = re.sub(r"\n{3,}", "\n", desc)
    if desc:
        cut = -1
        for k in DUTY_KEYS:
            i = desc.find(k)
            if i > 0:
                cut = i if cut < 0 else min(cut, i)
        if cut > 0:
            out["duty"] = desc[:cut].strip().strip("：: ").strip()
            out["req"] = desc[cut:].strip()
        else:
            out["duty"] = desc

    m = re.search(r"(民营|国企|上市公司|外资|合资|股份制|事业单位|其他)\s*·\s*([^·\n]+)\s*·\s*([^\n]+)", txt)
    if m:
        out["biz"] = m.group(1)
        out["scale"] = m.group(2).strip()
        out["biz_ind"] = m.group(3).split(",")[0].strip()
    return out


def fetch_detail(page, url: str) -> dict:
    page.goto(url, timeout=40000, wait_until="domcontentloaded")
    page.wait_for_timeout(2200)
    try:
        btn = page.query_selector("text=查看更多职位描述")
        if btn:
            btn.click(timeout=2500)
            page.wait_for_timeout(1000)
    except Exception:  # noqa: BLE001
        pass
    return parse_detail(page.inner_text("body"))


def main() -> int:
    if not DATA_PATH.exists():
        print("缺少 data.json")
        return 1
    data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
    items = data.get("items", [])
    todo = [x for x in items if x.get("url") and not x.get("duty")]
    limit = int(os.environ.get("DETAIL_LIMIT", "0"))
    if limit:
        todo = todo[:limit]
    # 按匹配分从高到低抓，先补齐强匹配和值得投的岗位
    try:
        sys.path.insert(0, str(ROOT / "scripts"))
        import jobs_build as jb
        cfg = yaml.safe_load((ROOT / "config" / "jobs.yml").read_text(encoding="utf-8")) or dict()
        prof = cfg.get("profile") or dict()
        mc = cfg.get("match") or dict()
        w = mc.get("weights") or dict()
        scored = dict()
        for x in items:
            try:
                scored[x["id"]] = jb.score_job(x, cfg, prof, w).get("score", 0)
            except Exception:
                scored[x["id"]] = 0
        todo.sort(key=lambda x: -scored.get(x["id"], 0))
        min_score = int(os.environ.get("DETAIL_MIN_SCORE", "0"))
        if min_score:
            todo = [x for x in todo if scored.get(x["id"], 0) >= min_score]
        print("按匹配分排序，最低分阈值 %d" % min_score)
    except Exception as e:
        print("排序失败，按原顺序：%s" % e)
    print(f"待补详情 {len(todo)} 条（在库 {len(items)}）")
    if not todo:
        return 0

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("缺少 playwright", file=sys.stderr)
        return 1

    chrome = os.environ.get("CHROME_PATH")
    ok = fail = 0
    with sync_playwright() as p:
        kwargs = {"headless": True, "args": ["--disable-blink-features=AutomationControlled"]}
        if chrome:
            kwargs["executable_path"] = chrome
        browser = p.chromium.launch(**kwargs)
        ctx = browser.new_context(user_agent=UA, locale="zh-CN",
                                  viewport={"width": 414, "height": 900}, is_mobile=True)
        n_pages = int(os.environ.get("PAGES", "4"))
        pages = [ctx.new_page() for _ in range(n_pages)]
        for i, it in enumerate(todo):
            pg = pages[i % n_pages]
            try:
                d = fetch_detail(pg, it["url"])
                if d.get("duty") or d.get("addr_full"):
                    it.update({k: v for k, v in d.items() if v})
                    ok += 1
                else:
                    fail += 1
            except Exception as e:  # noqa: BLE001
                fail += 1
                print(f"  失败 {it.get('title','')[:12]}: {type(e).__name__}")
            if (i + 1) % 20 == 0:
                print(f"  进度 {i + 1}/{len(todo)}，成功 {ok}")
                DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        browser.close()

    data["detail_updated"] = True
    DATA_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"完成：成功 {ok}，失败 {fail}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
