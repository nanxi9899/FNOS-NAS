#!/usr/bin/env python3
"""入口包装：汇总仓库全部 Release 资产后调用 rebuild_docs.main()"""
import importlib.util, os, sys

path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "rebuild_docs.py")
spec = importlib.util.spec_from_file_location("rebuild_docs", path)
rb = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rb)

_orig_api = rb.api


def api(url, method="GET", body=None):
    if method == "PATCH" and f"/releases/{rb.TAG}" in url:
        rel = _orig_api(f"https://api.github.com/repos/{rb.REPO}/releases/tags/{rb.TAG}")
        url = f"https://api.github.com/repos/{rb.REPO}/releases/{rel['id']}"
    return _orig_api(url, method, body)


rb.api = api


def rel_assets():
    rels = rb.api(f"https://api.github.com/repos/{rb.REPO}/releases?per_page=100")
    out = []
    for rel in rels:
        rid, page = rel["id"], 1
        while True:
            batch = rb.api(f"https://api.github.com/repos/{rb.REPO}/releases/{rid}/assets?per_page=100&page={page}")
            if not batch:
                break
            out += batch
            page += 1
    print(f"releases={len(rels)} / 资产 {len(out)} 个")
    return out


rb.rel_assets = rel_assets
rb.main()
