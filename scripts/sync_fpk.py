#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FNOS-NAS 全量 FPK 同步脚本
规则：
- 同一应用 + 同一架构：只留最新编译版（升级替换，旧文件删掉）
- 同一应用 + 不同架构：全部保留（arm / x86 / all 各一份）
- 文件名不带版本号的包：上传上游最新版并删掉原无版本号包
- GitHub 单 Release 上限 1000 个资产，满后自动新建扩展 Release
上传幂等：同名资产已存在按已上传处理；删旧失败记为待清理，不回滚。
默认 dry-run。
"""
import argparse, hashlib, json, os, re, subprocess, sys, time
import urllib.parse, urllib.request, urllib.error

REPO = os.environ.get("REPO", "nanxi9899/FNOS-NAS")
TAG = os.environ.get("TAG", "fnos-2026.11.27")
MAX_ASSETS = 1000
RELEASES = []   # [{tag, id, assets}]
ALL_ASSETS = []
TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
API = "https://api.github.com"
UA = "fnos-nas-sync/1.8"

ARCH_TOKENS = {"arm", "arm64", "aarch64", "x86", "x86_64", "amd64", "all", "x64", "386"}
SKIP_PATTERNS = re.compile(r"(^|[-_.])(test|demo|sample|example|tmp|temp)([-_.]|$)", re.I)


def api(path, method="GET", data=None, raw=False, upload_file=None):
    url = path if path.startswith("http") else API + path
    headers = {"Authorization": "Bearer " + TOKEN, "Accept": "application/vnd.github+json",
               "X-GitHub-Api-Version": "2022-11-28", "User-Agent": UA}
    body = None
    if upload_file:
        headers["Content-Type"] = "application/octet-stream"
        body = open(upload_file, "rb").read()
    elif data is not None:
        body = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    for attempt in range(4):
        try:
            with urllib.request.urlopen(req, timeout=180) as r:
                payload = r.read()
                return payload if raw else json.loads(payload.decode() or "{}")
        except urllib.error.HTTPError as e:
            msg = e.read().decode("utf-8", "ignore")[:300]
            if e.code in (500, 502, 503, 504) and attempt < 3:
                time.sleep(3 * (attempt + 1)); continue
            if e.code in (403, 429) and attempt < 3:      # 二级限流
                time.sleep(15 * (attempt + 1)); continue
            raise RuntimeError(f"{method} {url} -> {e.code} {msg}") from None
        except Exception:
            if attempt < 3:
                time.sleep(3 * (attempt + 1)); continue
            raise
    raise RuntimeError("unreachable")


def download(url, dest):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/octet-stream"})
    with urllib.request.urlopen(req, timeout=600) as r, open(dest, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    return os.path.getsize(dest)


def arch_norm(a):
    """架构归一：x86_64/amd64/x64 归为 x86；arm64/aarch64 归为 arm；all 单独保留"""
    a = (a or "").lower()
    if a in ("x86_64", "amd64", "x64", "386", "x86"):
        return "x86"
    if a in ("arm64", "aarch64", "arm"):
        return "arm"
    return a


def parse_name(fn):
    n = re.sub(r"\.fpk$", "", fn, flags=re.I).replace("_", "-")
    toks = [t for t in n.split("-") if t]
    arch = ""
    if toks and toks[-1].lower() in ARCH_TOKENS:
        arch = toks[-1].lower(); toks = toks[:-1]
    vi = None
    for i, t in enumerate(toks):
        if re.match(r"^[vV]?\d+(?:\.\d+){1,3}(?:[-.]?[a-zA-Z0-9]+)?$", t) or \
           re.match(r"^\d{4}\.\d{2}\.\d{2}$", t):
            vi = i; break
    if vi is None:
        # 无版本号：再试一下「点号版本尾巴」写法，如 fndepot.v0.4.6
        base = "-".join(toks).lower()
        m = re.search(r"[._]v?(\d+(?:\.\d+){1,3})$", base)
        if m:
            return base[:m.start()].rstrip("-").lower(), arch, m.group(1)
        return base, arch, ""
    return "-".join(toks[:vi]).lower(), arch, toks[vi].lstrip("vV")


def vkey(v):
    out = []
    for p in re.split(r"[.\-]", v or ""):
        m = re.match(r"^(\d+)(.*)$", p)
        out.append((int(m.group(1)), m.group(2).lower()) if m else (-1, p.lower()))
    return out


def fmt_size(n):
    if n >= 1 << 30:
        return f"{n / (1 << 30):.2f}GB"
    if n >= 1 << 20:
        return f"{n / (1 << 20):.1f}MB"
    return f"{max(1, round(n / 1024))}KB"


def size_md(n):
    if n >= 1 << 20:
        return f"{n / (1 << 20):.1f} MB"
    return f"{max(1, round(n / 1024))} KB"


def current_assets():
    """汇总仓库全部 Release 资产，规避 GitHub 单 Release 1000 资产上限"""
    rels = api(f"/repos/{REPO}/releases?per_page=100")
    RELEASES.clear()
    all_assets = []
    for rel in rels:
        rid, page, assets = rel["id"], 1, []
        while True:
            batch = api(f"/repos/{REPO}/releases/{rid}/assets?per_page=100&page={page}")
            if not batch:
                break
            assets += batch
            page += 1
        RELEASES.append({"tag": rel["tag_name"], "id": rid, "assets": assets})
        all_assets += assets
    ALL_ASSETS[:] = all_assets
    return RELEASES, all_assets


def pick_release():
    """选一个未满 1000 资产的 Release；全满则新建一个扩展 Release"""
    for r in RELEASES:
        if len(r["assets"]) < MAX_ASSETS:
            return r
    base = TAG.split("-part")[0]
    n = 2
    while any(r["tag"] == f"{base}-part{n}" for r in RELEASES):
        n += 1
    tag = f"{base}-part{n}"
    body = (f"飞牛三方套件大全 · 扩展发布页 {n}（`{tag}`）\\n\\n"
            "GitHub 限制单个 Release 最多 1000 个资产，本页承接先前发布页放不下的套件。\\n\\n"
            f"- 完整清单与每个文件的实际直链：[README](https://github.com/{REPO}#readme)\\n"
            f"- 在线搜索：[FPK 搜索页](https://wkz503.github.io/FNOS-NAS/)\\n"
            f"- 全部发布页：[Releases](https://github.com/{REPO}/releases)\\n"
            "- 安装提示：均为未签名包，安装前请在 fnOS 应用中心开启「允许安装第三方应用」。\\n")
    rel = api(f"/repos/{REPO}/releases", method="POST",
              data={"tag_name": tag,
                    "name": f"飞牛三方套件大全 · 扩展发布页 {n}",
                    "body": body})
    entry = {"tag": tag, "id": rel["id"], "assets": []}
    RELEASES.append(entry)
    print(f"已创建扩展 Release：{tag}")
    return entry


def dl_url(name):
    for a in ALL_ASSETS:
        if a["name"] == name and a.get("browser_download_url"):
            return a["browser_download_url"]
    tag = next((r["tag"] for r in RELEASES if any(a["name"] == name for a in r["assets"])), TAG)
    return f"https://github.com/{REPO}/releases/download/{tag}/{name}"


def upstream_index(sources, depth=3):
    """每个上游源最多翻 depth 页（每页 100 个 Release）；同应用同架构只留最新版"""
    best = {}
    for i, repo in enumerate(sources, 1):
        for page in range(1, depth + 1):
            try:
                rels = api(f"/repos/{repo}/releases?per_page=100&page={page}")
            except RuntimeError as e:
                print(f"[warn] {repo} page{page}: {e}", file=sys.stderr); break
            if not rels:
                break
            for rel in rels:
                if rel.get("draft"):
                    continue
                for a in rel.get("assets", []):
                    name = a.get("name", "")
                    if not name.lower().endswith(".fpk"):
                        continue
                    base, arch, ver = parse_name(name)
                    k = (base, arch_norm(arch)) if ver else (base, arch_norm(arch), "nv")
                    if k not in best or (ver and vkey(ver) > vkey(best[k][4])):
                        best[k] = (name, a.get("size", 0),
                                   a.get("browser_download_url") or a.get("url"), repo, ver)
            if len(rels) < 100:
                break
        if i % 20 == 0:
            print(f"... 已扫描 {i}/{len(sources)} 个上游源，索引 {len(best)} 条")
    return best


def build_plan(assets, best, add_new=False):
    """返回 (updates, adds, coexists, skipped, unmatched)"""
    updates, adds, coexists, skipped, unmatched = [], [], [], [], []
    seen_keys = set()
    existing_names = {a["name"] for a in assets}
    seen_norm = set()
    for a in assets:
        _b, _a, _v = parse_name(a["name"])
        seen_norm.add((_b.split(".")[0], arch_norm(_a)))

    for a in assets:
        name = a["name"]
        base, arch, ver = parse_name(name)
        an = arch_norm(arch)
        seen_keys.add((base, an))
        cand = best.get((base, an)) if ver else (best.get((base, an)) or best.get((base, an, "nv")))
        if not ver:
            if not cand:
                unmatched.append(name); continue
            new_name, new_size, url, repo, new_ver = cand
            if new_name == name or new_name in existing_names:
                continue
            coexists.append({"action": "update", "coexist": True, "old_name": name, "old_id": a["id"],
                             "old_size": a.get("size", 0), "new_name": new_name,
                             "new_size": new_size, "url": url, "repo": repo,
                             "old_ver": "", "new_ver": new_ver})
            existing_names.add(new_name)
            continue
        if not cand:
            unmatched.append(name); continue
        new_name, new_size, url, repo, new_ver = cand
        if vkey(new_ver) > vkey(ver):
            updates.append({"action": "update", "old_name": name, "old_id": a["id"],
                            "old_size": a.get("size", 0), "new_name": new_name,
                            "new_size": new_size, "url": url, "repo": repo,
                            "old_ver": ver, "new_ver": new_ver})

    if add_new:
        for k, (name, size, url, repo, ver) in best.items():
            b0, a0 = k[0].split(".")[0], k[1]
            if (k[0], a0) in seen_keys:
                continue
            if (b0, a0) in seen_norm:
                skipped.append(name)
                continue
            if name in existing_names:
                continue
            if SKIP_PATTERNS.search(name):
                continue
            adds.append({"action": "add", "coexist": False, "old_name": "", "old_id": 0,
                         "old_size": 0, "new_name": name, "new_size": size, "url": url,
                         "repo": repo, "old_ver": "", "new_ver": ver})
            existing_names.add(name)
    return updates, adds, coexists, skipped, unmatched


def in_batch(name, batch, batches):
    if batches <= 1:
        return True
    return int(hashlib.md5(name.encode()).hexdigest(), 16) % batches == batch


def update_readme(path, applied):
    txt = open(path, encoding="utf-8").read()
    for it in applied:
        if it["action"] != "update":
            continue
        old, new = it["old_name"], it["new_name"]
        if old not in txt:
            continue
        lines = txt.split("\n")
        for i, line in enumerate(lines):
            if f"[{old}](" in line:
                lines[i] = line.replace(f"[{old}](", f"[{new}](").replace(f"/{old})", f"/{new})")
                lines[i] = re.sub(r"\]\(https://github\.com/[^\s)]+/releases/download/[^/]+/[^)]+\)",
                                  f"]({dl_url(new)})", lines[i])
                lines[i] = re.sub(r"\|\s*[\d.]+\s*[KMG]B\s*\|\s*$",
                                  f"| {fmt_size(it['new_size'])} |", lines[i])
        txt = "\n".join(lines)
    open(path, "w", encoding="utf-8").write(txt)


def add_to_readme(path, added):
    if not added:
        return
    txt = open(path, encoding="utf-8").read()
    lines = txt.split("\n")
    by_sec = {}
    for it in added:
        sec = it["new_name"][0].upper()
        sec = sec if sec.isalnum() else "#"
        by_sec.setdefault(sec, []).append(it)

    for sec, items in by_sec.items():
        head = f"## {sec}"
        try:
            h = lines.index(head)
        except ValueError:
            lines += ["", head, "", "| 文件 | 体积 |", "| --- | --- |"]
            h = len(lines) - 4
        start = None
        for i in range(h + 1, len(lines)):
            if lines[i].startswith("## "):
                break
            if lines[i].startswith("| [") and lines[i].rstrip().endswith("|"):
                start = i if start is None else start
        if start is None:
            insert_at = h + 1
            while insert_at < len(lines) and not lines[insert_at].startswith("## "):
                insert_at += 1
            block = ["", "| 文件 | 体积 |", "| --- | --- |"]
            block += [f"| [{it['new_name']}]({dl_url(it['new_name'])}) | {fmt_size(it['new_size'])} |" for it in items]
            lines[insert_at:insert_at] = block
        else:
            end = start
            while end + 1 < len(lines) and lines[end + 1].startswith("|"):
                end += 1
            rows = [l for l in lines[start:end + 1]]
            for it in items:
                rows.append(f"| [{it['new_name']}]({dl_url(it['new_name'])}) | {fmt_size(it['new_size'])} |")
            body = [r for r in rows if r.startswith("| [")]
            body.sort(key=lambda r: r.split("](")[0].lstrip("| [").lower())
            lines[start:end + 1] = body
    open(path, "w", encoding="utf-8").write("\n".join(lines))


def update_index(path, applied):
    txt = open(path, encoding="utf-8").read()
    m = re.search(r"const DATA = (\[.*?\]);", txt, re.S)
    if not m:
        print("[warn] index.html 里没找到 DATA 数组，跳过", file=sys.stderr)
        return
    data = json.loads(m.group(1))
    idx = {row.get("name"): row for row in data}
    for it in applied:
        base, arch, ver = parse_name(it["new_name"])
        row = idx.get(it["old_name"]) if it["action"] == "update" else None
        if row is None:
            row = {}
            data.append(row)
        row.update({"name": it["new_name"], "app": base, "arch": arch, "ver": ver,
                    "size": size_md(it["new_size"]), "bytes": it["new_size"],
                    "url": dl_url(it["new_name"])})
    data.sort(key=lambda r: r.get("name", "").lower())
    txt = txt[:m.start(1)] + json.dumps(data, ensure_ascii=False) + txt[m.end(1):]
    open(path, "w", encoding="utf-8").write(txt)


def git_commit(paths, message):
    subprocess.run(["git", "config", "user.name", "fnos-sync-bot"], check=True)
    subprocess.run(["git", "config", "user.email", "actions@users.noreply.github.com"], check=True)
    subprocess.run(["git", "add", *paths], check=True)
    if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
        print("文档无变化，跳过提交"); return
    subprocess.run(["git", "commit", "-m", message], check=True)
    subprocess.run(["git", "push"], check=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["dry-run", "apply"], default="dry-run")
    ap.add_argument("--batch", type=int, default=0)
    ap.add_argument("--batches", type=int, default=1)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--depth", type=int, default=3)
    ap.add_argument("--add-new", action="store_true")
    ap.add_argument("--report", default="sync-report.md")
    args = ap.parse_args()

    if not TOKEN:
        sys.exit("缺少 GH_TOKEN / GITHUB_TOKEN")

    print(f"== {REPO} / {TAG} / {args.mode} / depth={args.depth} / add-new={args.add_new} ==")
    rels, assets = current_assets()
    print(f"当前资产 {len(assets)} 个（分布于 {len(rels)} 个 Release）")

    sources = json.load(open("sources.json", encoding="utf-8"))
    best = upstream_index(sources, args.depth)
    updates, adds, coexists, skipped, unmatched = build_plan(assets, best, args.add_new)
    updates.sort(key=lambda x: -x["old_size"])
    adds.sort(key=lambda x: -x["new_size"])
    coexists.sort(key=lambda x: -x["new_size"])
    up_new = sum(p["new_size"] for p in updates)
    add_new = sum(p["new_size"] for p in adds)
    co_new = sum(p["new_size"] for p in coexists)
    print(f"索引 {len(best)} 条 | 升级 {len(updates)} 个({fmt_size(up_new)}) | "
          f"新增 {len(adds)} 个({fmt_size(add_new)}) | 共存 {len(coexists)} 个({fmt_size(co_new)}) | "
          f"跳过重复 {len(skipped)} | 无对应上游 {len(unmatched)}")

    plan = updates + adds + coexists
    todo = [p for p in plan if in_batch(p["new_name"], args.batch, args.batches)]
    if args.limit:
        todo = todo[: args.limit]

    lines = [f"# FPK 同步报告（{args.mode}）", "",
             f"- 仓库：`{REPO}` 标签：`{', '.join(r['tag'] for r in RELEASES)}`",
             f"- 当前资产：{len(assets)} 个",
             f"- 上游索引：{len(best)} 条",
             f"- 待升级：{len(updates)} 个（新体积合计 {fmt_size(up_new)}）",
             f"- 待新增：{len(adds)} 个（合计 {fmt_size(add_new)}）" if args.add_new else "- 待新增：本次未启用 --add-new",
             f"- 无版本号旧包替换：{len(coexists)} 个（合计 {fmt_size(co_new)}，旧文件删除）",
             f"- 同名同架构已存在而跳过：{len(skipped)} 个",
             f"- 无上游对应：{len(unmatched)} 个",
             f"- 本批（{args.batch}/{args.batches}）：{len(todo)} 个", ""]
    for label, rows in (("升级", updates), ("新增", adds), ("无版本号旧包替换", coexists)):
        if not rows:
            continue
        lines += [f"## {label}", "", "| 旧文件 | 新文件 | 旧体积 | 新体积 | 上游 |", "|---|---|---|---|---|"]
        for p in rows[:400]:
            lines.append(f"| {p['old_name'] or '-'} | {p['new_name']} | "
                         f"{fmt_size(p['old_size']) if p['old_size'] else '-'} | "
                         f"{fmt_size(p['new_size'])} | {p['repo']} |")
        if len(rows) > 400:
            lines.append(f"| … 其余 {len(rows) - 400} 条省略 | | | | |")
        lines.append("")
    if skipped:
        lines += ["## 跳过（同名同架构已在仓库里）", ""]
        lines += [f"- {n}" for n in skipped[:200]]
        lines.append("")
    report = "\n".join(lines) + "\n"
    open(args.report, "w", encoding="utf-8").write(report)
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8").write(report)

    if args.mode == "dry-run":
        print(report[:3000])
        print("dry-run 结束，未改动任何资产")
        return

    applied, failed, pending = [], [], []
    os.makedirs("_dl", exist_ok=True)
    for idx, p in enumerate(todo, 1):
        print(f"[{idx}/{len(todo)}] {p['action']}: {p['new_name']} 下载中…")
        tmp = os.path.join("_dl", p["new_name"])
        try:
            got = download(p["url"], tmp)
            if p["new_size"] and got != p["new_size"]:
                raise RuntimeError(f"大小不符: 下载 {got} / 期望 {p['new_size']}")
            print(f"\t下载完成 {fmt_size(got)}，开始上传")
            target = pick_release()
            try:
                upl = api(f"https://uploads.github.com/repos/{REPO}/releases/{target['id']}/assets"
                          f"?name={urllib.parse.quote(p['new_name'])}", method="POST", upload_file=tmp)
                target["assets"].append({"name": p["new_name"], "size": p["new_size"],
                                         "id": upl.get("id"), "browser_download_url": upl.get("browser_download_url")})
                ALL_ASSETS.append(target["assets"][-1])
            except RuntimeError as ue:
                if "-> 422" not in str(ue):
                    raise
                print("\t同名资产已存在，按已上传处理")
            hit = [a for a in ALL_ASSETS if a["name"] == p["new_name"]]
            if not hit or (p["new_size"] and abs(hit[0]["size"] - p["new_size"]) > 1024):
                _, now = current_assets()
                hit = [a for a in now if a["name"] == p["new_name"]]
                if not hit or (p["new_size"] and abs(hit[0]["size"] - p["new_size"]) > 1024):
                    raise RuntimeError("上传校验失败，新资产不存在或体积不符")
            if p["action"] == "update" and p["old_name"] != p["new_name"]:
                try:
                    api(f"/repos/{REPO}/releases/assets/{p['old_id']}", method="DELETE")
                    for r in RELEASES:
                        r["assets"] = [a for a in r["assets"] if a.get("id") != p["old_id"]]
                    ALL_ASSETS[:] = [a for a in ALL_ASSETS if a.get("id") != p["old_id"]]
                    print("\t已删除旧文件 " + p["old_name"])
                except Exception as de:
                    print(f"\t[清理待补] 新版已就位，但删旧失败: {de}", file=sys.stderr)
                    pending.append(p["old_name"])
            applied.append(p)
        except Exception as e:
            print(f"\t[失败] {e}", file=sys.stderr)
            failed.append((p["new_name"], str(e)))
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)

    if applied:
        update_readme("README.md", applied)
        add_to_readme("README.md", [p for p in applied if p["action"] == "add"])
        update_index("index.html", applied)
        n_up = sum(1 for p in applied if p["action"] == "update")
        n_add = len(applied) - n_up
        git_commit(["README.md", "index.html"],
                   f"同步 FPK：升级 {n_up} 个、新增 {n_add} 个（batch {args.batch}/{args.batches}）")

    print(f"\n完成：成功 {len(applied)}，失败 {len(failed)}，待清理旧文件 {len(pending)}")
    for n in pending:
        print("  待清理:", n)
    for n, e in failed:
        print("  -", n, e)
    if failed:
        sys.exit(1)


if __name__ == "__main__":
    main()
