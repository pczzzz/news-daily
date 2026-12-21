#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""用 GitHub Git Data API 直接提交文件，绕开 git push 的 fetch/rebase 流程。

为什么不用 git push：仓库每天的日报 workflow 会自动往 main 推 commit，
本地 push 前必须先 fetch + rebase；而本机 git 协议经常超时或 reset，
导致 push 一直 rejected（fetch first）。API 方式是一次 HTTPS 请求，
天然基于远程最新 commit，不存在 rejected。

用法：
    python scripts/push_jobs.py                 # 推送 docs/jobs 下改动过的文件
    python scripts/push_jobs.py --all           # 推送 docs/jobs/data.json 和 index.html
    python scripts/push_jobs.py -m "自定义说明"  # 指定 commit 说明
"""

import base64
import hashlib
import json
import os
import subprocess
import sys
import time

import requests

REPO = "pczzzz/news-daily"
BRANCH = "main"
API = "https://api.github.com"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_FILES = ["docs/jobs/data.json", "docs/jobs/index.html"]


def get_token():
    """优先环境变量，其次 Windows 凭据管理器里的 git 凭据。"""
    for key in ("GH_TOKEN", "GITHUB_TOKEN"):
        val = os.environ.get(key, "").strip()
        if val:
            return val
    try:
        out = subprocess.run(
            ["git", "credential", "fill"],
            input="protocol=https\nhost=github.com\n\n",
            capture_output=True, text=True, cwd=ROOT, timeout=20,
        ).stdout
        for line in out.splitlines():
            if line.startswith("password="):
                return line[len("password="):].strip()
    except Exception:
        pass
    return ""


def api(method, path, token, **kw):
    url = path if path.startswith("http") else API + path
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    timeout = kw.pop("timeout", 60)
    r = requests.request(method, url, headers=headers, timeout=timeout, **kw)
    return r


def remote_head(token):
    r = api("GET", f"/repos/{REPO}/git/ref/heads/{BRANCH}", token)
    if r.status_code != 200:
        raise RuntimeError(f"取远程分支失败 {r.status_code}: {r.text[:200]}")
    return r.json()["object"]["sha"]


def git(*args):
    return subprocess.run(["git"] + list(args), cwd=ROOT,
                          capture_output=True, text=True, timeout=60).stdout.strip()


def blob_sha(data):
    """Git 对象 id：sha1('blob <len>\0' + content)。用来判断文件是否真的变了。"""
    head = b"blob %d\0" % len(data)
    return hashlib.sha1(head + data).hexdigest()


def remote_file_sha(path, token, attempts=3):
    """读远程文件 sha；网络抖动时重试，彻底失败返回 None（视为有变化，交给 push 重试）。"""
    for i in range(attempts):
        try:
            r = api("GET", f"/repos/{REPO}/contents/{path}?ref={BRANCH}", token, timeout=30)
            if r.status_code == 200:
                return r.json().get("sha")
            if r.status_code == 404:
                return None
        except Exception:  # noqa: BLE001
            pass
        if i < attempts - 1:
            time.sleep(2 * (i + 1))
    return None


def collect_files(all_flag):
    if all_flag:
        names = DEFAULT_FILES
    else:
        names = []
        out = git("status", "--porcelain", "--", "docs/jobs")
        for line in out.splitlines():
            p = line[3:].strip().strip('"')
            if p and p.endswith((".json", ".html")):
                names.append(p)
        if not names:
            names = DEFAULT_FILES
    files = []
    for rel in names:
        full = os.path.join(ROOT, rel.replace("/", os.sep))
        if os.path.exists(full):
            files.append((rel, full))
    return files


def push(files, message, token, attempts=3):
    for i in range(1, attempts + 1):
        try:
            base = remote_head(token)
            r = api("GET", f"/repos/{REPO}/git/commits/{base}", token)
            if r.status_code != 200:
                raise RuntimeError(f"取父提交失败 {r.status_code}")
            base_tree = r.json()["tree"]["sha"]

            tree_items = []
            for rel, full in files:
                with open(full, "rb") as f:
                    content = base64.b64encode(f.read()).decode()
                rb = api("POST", f"/repos/{REPO}/git/blobs", token,
                         json={"content": content, "encoding": "base64"})
                if rb.status_code != 201:
                    raise RuntimeError(f"上传 {rel} 失败 {rb.status_code}: {rb.text[:200]}")
                tree_items.append({
                    "path": rel, "mode": "100644", "type": "blob",
                    "sha": rb.json()["sha"],
                })

            rt = api("POST", f"/repos/{REPO}/git/trees", token,
                     json={"base_tree": base_tree, "tree": tree_items})
            if rt.status_code != 201:
                raise RuntimeError(f"建 tree 失败 {rt.status_code}: {rt.text[:200]}")

            rc = api("POST", f"/repos/{REPO}/git/commits", token,
                     json={"message": message, "tree": rt.json()["sha"],
                           "parents": [base]})
            if rc.status_code != 201:
                raise RuntimeError(f"建 commit 失败 {rc.status_code}: {rc.text[:200]}")
            new_sha = rc.json()["sha"]

            rp = api("PATCH", f"/repos/{REPO}/git/refs/heads/{BRANCH}", token,
                     json={"sha": new_sha, "force": False})
            if rp.status_code != 200:
                raise RuntimeError(f"更新分支失败 {rp.status_code}: {rp.text[:200]}")
            return new_sha
        except Exception as e:
            print(f"  第 {i} 次推送失败：{type(e).__name__} {e}")
            if i < attempts:
                time.sleep(3 * i)
    return None


def sync_local(new_sha):
    """把本地分支对齐到刚推的 commit，避免下次 git 状态分叉。"""
    try:
        git("update-ref", f"refs/remotes/origin/{BRANCH}", new_sha)
        git("reset", "--soft", new_sha)
        return True
    except Exception:
        return False


def main():
    all_flag = "--all" in sys.argv
    message = "chore: 更新岗位雷达"
    if "-m" in sys.argv:
        idx = sys.argv.index("-m")
        if idx + 1 < len(sys.argv):
            message = sys.argv[idx + 1]

    token = get_token()
    if not token:
        print("找不到 GitHub 凭据，无法推送")
        return 2

    files = collect_files(all_flag)
    if not files:
        print("没有要推送的文件")
        return 1

    changed = []
    for rel, full in files:
        with open(full, "rb") as f:
            data = f.read()
        if blob_sha(data) != remote_file_sha(rel, token):
            changed.append((rel, full))
    if not changed:
        print("线上内容已经是最新的，不需要重复推送")
        return 0
    files = changed
    print("准备推送：" + "、".join(rel for rel, _ in files))

    new_sha = push(files, message, token)
    if not new_sha:
        print("推送失败，请检查网络后重试")
        return 1

    sync_local(new_sha)
    print(f"推送成功 {new_sha[:7]}")
    print(f"https://github.com/{REPO}/commit/{new_sha}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
