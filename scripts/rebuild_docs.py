#!/usr/bin/env python3
"""从 GitHub Release 资产重建 README.md 与 index.html（去重 / A–Z 排序 / 搜索 / 排序筛选 / 统计）
用法: python3 scripts/rebuild_docs.py [--commit]
环境: GH_TOKEN, GH_REPO(可选), FPK_TAG(可选), SYNC_DATE(可选)
"""
import os, sys, json, re, subprocess, urllib.request
from datetime import datetime, timezone

REPO = os.environ.get("GH_REPO", "wkz503/FNOS-NAS")
TOKEN = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
TAG = os.environ.get("FPK_TAG", "fnos-2026.11.27")
TODAY = (os.environ.get("SYNC_DATE") or datetime.now(timezone.utc).strftime("%Y-%m-%d"))[:10]
NSRC = len(json.load(open("sources.json", encoding="utf-8"))) if os.path.exists("sources.json") else 111

CSS = """
:root{--bg:#0f1419;--card:#1a2129;--hover:#222c37;--bd:#2b3642;--tx:#e6edf3;--mu:#8b98a5;--ac:#4aa8ff;--ac2:#2d7fd6;--tb:#253040;--tt:#9fc4e8}
*{box-sizing:border-box;margin:0;padding:0}
body{background:var(--bg);color:var(--tx);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;line-height:1.5;padding:0 0 60px}
.wrap{max-width:960px;margin:0 auto;padding:0 20px}
header{padding:44px 0 22px;text-align:center}
header h1{font-size:28px;font-weight:700;letter-spacing:.5px}header h1 span{color:var(--ac)}
header p{color:var(--mu);font-size:14px;margin-top:8px}
.stats{display:inline-flex;gap:18px;margin-top:14px;font-size:13px;color:var(--mu)}.stats b{color:var(--tx);font-weight:600}
.searchbox{position:sticky;top:0;z-index:10;background:linear-gradient(var(--bg) 70%,transparent);padding:14px 0 10px}
.search-input{position:relative}
.search-input input{width:100%;padding:15px 18px 15px 48px;font-size:16px;color:var(--tx);background:var(--card);border:1px solid var(--bd);border-radius:12px;outline:none;transition:.2s;box-shadow:0 4px 20px rgba(0,0,0,.25)}
.search-input input:focus{border-color:var(--ac);box-shadow:0 0 0 3px rgba(74,168,255,.15)}
.search-input svg{position:absolute;left:16px;top:50%;transform:translateY(-50%);width:20px;height:20px;stroke:var(--mu)}
.clear{position:absolute;right:14px;top:50%;transform:translateY(-50%);background:none;border:none;color:var(--mu);font-size:22px;cursor:pointer;display:none;line-height:1}
.hint{text-align:center;color:var(--mu);font-size:12px;margin-top:10px}
.chips{display:flex;gap:8px;margin:12px 2px 0;flex-wrap:wrap}
.chip{font-size:12px;padding:5px 11px;border-radius:20px;background:var(--tb);color:var(--tt);border:1px solid var(--bd);cursor:pointer;transition:.15s}
.chip:hover{border-color:var(--ac)}.chip.on{background:var(--ac2);color:#fff;border-color:var(--ac2)}
.toolbar{display:flex;gap:10px;align-items:center;justify-content:space-between;margin:12px 2px 6px;flex-wrap:wrap}
.toolbar .left{color:var(--mu);font-size:13px}
.toolbar select{background:var(--card);color:var(--tx);border:1px solid var(--bd);border-radius:8px;padding:8px 10px;font-size:13px;outline:none;cursor:pointer}
.toolbar select:focus{border-color:var(--ac)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(290px,1fr));gap:12px}
.card{background:var(--card);border:1px solid var(--bd);border-radius:12px;padding:15px 16px;transition:.15s}
.card:hover{background:var(--hover);border-color:#3a4858;transform:translateY(-2px)}
.card .app{font-size:15px;font-weight:600;word-break:break-all}
.card .fname{font-size:11px;color:var(--mu);margin-top:4px;word-break:break-all;font-family:ui-monospace,Menlo,Consolas,monospace}
.meta{display:flex;align-items:center;gap:8px;margin-top:12px;flex-wrap:wrap}
.tag{font-size:11px;padding:3px 9px;border-radius:20px;background:var(--tb);color:var(--tt);font-weight:500}
.tag.arch{background:#2a3b34;color:#8fd6ab}.tag.ver{background:#3b3328;color:#e8c48f}
.size{font-size:12px;color:var(--mu);margin-left:auto}
.dl{display:inline-block;margin-top:13px;width:100%;text-align:center;padding:9px;border-radius:8px;background:var(--ac2);color:#fff;text-decoration:none;font-size:13px;font-weight:600}
.dl:hover{background:var(--ac)}
.empty{text-align:center;color:var(--mu);padding:60px 0;font-size:15px;display:none}.empty .big{font-size:40px;margin-bottom:12px;opacity:.5}
mark{background:rgba(74,168,255,.28);color:#cfe8ff;border-radius:3px;padding:0 2px}
footer{text-align:center;color:var(--mu);font-size:12px;margin-top:50px;padding-top:20px;border-top:1px solid var(--bd)}
footer a{color:var(--ac);text-decoration:none}
"""

JS = """
const DATA = __DATA__;
const $q=document.getElementById('q'),$grid=document.getElementById('grid'),$empty=document.getElementById('empty'),
      $info=document.getElementById('info'),$clear=document.getElementById('clear'),$sort=document.getElementById('sort');
let state={kw:'',arch:'',sort:'name-asc'};
function esc(s){return String(s).replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'})[c]);}
function hl(t,kws){let o=esc(t);kws.forEach(k=>{if(!k)return;const r=new RegExp('('+k.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')+')','ig');o=o.replace(r,'<mark>$1</mark>');});return o;}
function archKey(a){a=(a||'').toLowerCase();if(!a)return 'none';
  if(['x86','x86_64','amd64','x64','386'].includes(a))return 'x86';
  if(['arm','arm64','aarch64'].includes(a))return 'arm';return a;}
function apply(){
  const kws=state.kw.trim().toLowerCase().split(/\s+/).filter(Boolean);
  let list=DATA.filter(d=>{
    if(state.arch&&archKey(d.arch)!==state.arch)return false;
    if(!kws.length)return true;
    const h=(d.name+' '+d.app+' '+d.arch+' '+d.ver).toLowerCase();
    return kws.every(k=>h.includes(k));
  });
  const s=state.sort;
  if(s==='name-asc')list.sort((a,b)=>a.name.toLowerCase().localeCompare(b.name.toLowerCase()));
  else if(s==='name-desc')list.sort((a,b)=>b.name.toLowerCase().localeCompare(a.name.toLowerCase()));
  else if(s==='size-desc')list.sort((a,b)=>b.bytes-a.bytes);
  else if(s==='size-asc')list.sort((a,b)=>a.bytes-b.bytes);
  else if(s==='app-asc')list.sort((a,b)=>(a.app||a.name).localeCompare(b.app||b.name)||a.name.localeCompare(b.name));
  $grid.innerHTML=list.map(d=>`<div class="card">
      <div class="app">${hl(d.app||d.name,kws)}</div>
      <div class="fname">${hl(d.name,kws)}</div>
      <div class="meta">${d.arch?`<span class="tag arch">${esc(d.arch)}</span>`:''}${d.ver?`<span class="tag ver">${esc(d.ver)}</span>`:''}<span class="size">${esc(d.size)}</span></div>
      <a class="dl" href="${esc(d.url)}" target="_blank" rel="noopener">下载</a></div>`).join('');
  const gb=list.reduce((n,d)=>n+(d.bytes||0),0)/1073741824;
  $info.textContent=list.length===DATA.length?`共 ${list.length} 个安装包 · ${gb.toFixed(2)} GB`:`筛选出 ${list.length} / 共 ${DATA.length} 个 · ${gb.toFixed(2)} GB`;
  $empty.style.display=list.length?'none':'block';
  $clear.style.display=state.kw?'block':'none';
}
let tm=null;
$q.addEventListener('input',()=>{clearTimeout(tm);tm=setTimeout(()=>{state.kw=$q.value;apply();},90);});
$clear.addEventListener('click',()=>{$q.value='';state.kw='';apply();$q.focus();});
$sort.addEventListener('change',()=>{state.sort=$sort.value;apply();});
document.getElementById('chips').addEventListener('click',e=>{const c=e.target.closest('.chip');if(!c)return;
  document.querySelectorAll('.chip').forEach(x=>x.classList.remove('on'));c.classList.add('on');state.arch=c.dataset.arch;apply();});
document.addEventListener('keydown',e=>{if(e.key==='/'&&document.activeElement!==$q){e.preventDefault();$q.focus();}
  if(e.key==='Escape'){$q.value='';state.kw='';apply();}});
apply();
"""

BODY = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>飞牛套件大全 · FPK 搜索</title>
<style>__CSS__</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>飞牛套件大全 · <span>FPK 搜索</span></h1>
    <p>fnOS 第三方 FPK 安装包合集 · 输入名称即时筛选</p>
    <div class="stats">
      <span>共 <b>__NB__</b> 个安装包</span>
      <span><b>__APPS__</b> 款应用</span>
      <span><b>__GB__</b></span>
    </div>
  </header>

  <div class="searchbox">
    <div class="search-input">
      <svg viewBox="0 0 24 24" fill="none" stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"/><path d="M21 21l-4-4"/></svg>
      <input type="text" id="q" placeholder="搜索软件名、文件名或架构，例如 alist / cloudreve / arm" autocomplete="off" autofocus>
      <button class="clear" id="clear" title="清空">×</button>
    </div>
    <div class="hint">支持应用名、文件名、架构搜索 · 多个关键词用空格分隔 · 按 / 快速聚焦，Esc 清空</div>
    <div class="chips" id="chips">
      <div class="chip on" data-arch="">全部架构</div>
      <div class="chip" data-arch="arm">arm</div>
      <div class="chip" data-arch="x86">x86</div>
      <div class="chip" data-arch="all">all</div>
      <div class="chip" data-arch="none">未标架构</div>
    </div>
  </div>

  <div class="toolbar">
    <div class="left" id="info">共 __NB__ 个安装包</div>
    <select id="sort">
      <option value="name-asc">名称 A → Z</option>
      <option value="name-desc">名称 Z → A</option>
      <option value="size-desc">体积 大 → 小</option>
      <option value="size-asc">体积 小 → 大</option>
      <option value="app-asc">按应用名归拢</option>
    </select>
  </div>

  <div class="grid" id="grid"></div>
  <div class="empty" id="empty"><div class="big">🔍</div><div>没有找到匹配的软件，换个关键词试试</div></div>

  <footer>数据来自 <a href="https://github.com/__REPO__" target="_blank">FNOS-NAS</a> · 均为未签名包，安装前请在 fnOS 应用中心开启「允许安装第三方应用」</footer>
</div>
<script>__JS__</script>
</body>
</html>
"""


def api(url, method="GET", body=None):
    req = urllib.request.Request(url, method=method, headers={
        "Authorization": f"Bearer {TOKEN}", "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28"})
    if body is not None:
        req.data = json.dumps(body).encode()
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=60) as r:
        return json.loads(r.read().decode())


def rel_assets():
    out, page = [], 1
    while True:
        batch = api(f"https://api.github.com/repos/{REPO}/releases/{TAG}/assets?per_page=100&page={page}")
        if not batch:
            break
        out += batch
        page += 1
    return out


def size_md(b):
    if b >= 1024 ** 3: return f"{b/1024**3:.2f}GB"
    if b >= 1024 ** 2: return f"{b/1024**2:.1f}MB"
    return f"{max(1, round(b/1024))}KB"


ARCH_RE = re.compile(r"[._-](x86_64|x86|amd64|x64|386|aarch64|arm64|arm|all)(?=[._-]|$)", re.I)


def parse(name):
    base = re.sub(r"\.fpk$", "", name, flags=re.I)
    arch = ""
    m = ARCH_RE.search(base)
    if m:
        arch = m.group(1)
        base = base[:m.start()] + base[m.end():]
    app = re.split(r"[._-]v?\d", base)[0].strip("._-").lower() or base.lower()
    mv = re.search(r"(\d+(?:\.\d+){0,3})", base)
    return app, arch, (mv.group(1) if mv else "")


def main():
    best = {}
    for a in rel_assets():
        n = a["name"]
        if best.get(n, {}).get("bytes", -1) >= a["size"]:
            continue
        best[n] = {"name": n, "bytes": a["size"], "url": a["browser_download_url"]}
    data = []
    for n in sorted(best, key=str.lower):
        d = best[n]
        app, arch, ver = parse(n)
        data.append({"name": n, "app": app, "arch": arch, "ver": ver,
                     "size": size_md(d["bytes"]), "bytes": d["bytes"], "url": d["url"]})
    nb, apps = len(data), len({d["app"] for d in data})
    gb = sum(d["bytes"] for d in data) / 1024 ** 3
    print(f"资产 {nb} 个 / 应用 {apps} 款 / {gb:.2f} GB")

    html = (BODY.replace("__CSS__", CSS).replace("__REPO__", REPO)
                .replace("__JS__", JS.replace("__DATA__", json.dumps(data, ensure_ascii=False)))
                .replace("__NB__", str(nb)).replace("__APPS__", str(apps))
                .replace("__GB__", f"{gb:.2f} GB"))
    open("index.html", "w", encoding="utf-8").write(html)

    secs = {}
    for d in data:
        s = d["name"][0].upper()
        secs.setdefault(s if s.isalnum() else "#", []).append(d)
    for s in secs:
        secs[s].sort(key=lambda x: x["name"].lower())
    out = [
        "# 飞牛三方套件大全", "",
        f"飞牛 NAS（fnOS）第三方 FPK 套件合集。这里汇总了共 **{nb} 个**侧载安装包（约 **{gb:.2f} GB**），覆盖影音（Emby、Jellyfin）、网盘挂载（CloudDrive、CloudSaver）、下载（Aria2、qBittorrent）、Docker 与开发环境（Java、Node.js、Python、Code-Server）、网络工具（EasyTier、DDNS-GO、AdGuard）以及各类游戏和实用小工具。套件来自 {NSRC} 个上游仓库，持续跟踪同步更新，尽量做到飞牛上常用的套件这里都有。", "",
        f"- **套件数量**：{nb} 个（{apps} 款软件）",
        f"- **占用空间**：{gb:.2f} GB",
        f"- **同步日期**：{TODAY}",
        f"- **下载**：全部发布在 [Releases](https://github.com/{REPO}/releases)（单页上限 1000 个，按批分布；下方清单为各文件直链，按文件名 A–Z 排列）",
        "- **在线搜索**：[打开 FPK 搜索页面](https://wkz503.github.io/FNOS-NAS/) —— 输入软件名即时筛选，支持按名称/体积/架构排序，一键下载",
        "- **同步规则**：同一应用同一架构只保留最新编译版，旧版自动删除；不同架构（arm / x86 / all）各保留一份",
        f"- **上游源清单**：[查看 {NSRC} 个套件源](SOURCES.md)（`sources.json` 为机器可读列表，供后续同步升级复用）", "",
        "均为未签名包，安装前需在 fnOS 应用中心打开「允许安装第三方应用」。", "",
    ]
    for s in sorted(secs, key=lambda x: (x.isdigit() is False, x)):
        out += [f"## {s}", "", "| 文件 | 体积 |", "| --- | --- |"]
        out += [f"| [{d['name']}]({d['url']}) | {d['size']} |" for d in secs[s]]
        out.append("")
    open("README.md", "w", encoding="utf-8").write("\n".join(out))
    print("README 数据行", sum(1 for l in out if l.startswith("| [")))

    try:
        body = (f"飞牛 fnOS 第三方 FPK 套件合集，由 **{NSRC} 个上游源**汇总更新。\n\n"
                f"- 套件总数：**{nb} 个**（{apps} 款软件）\n"
                f"- 总大小：约 **{gb:.2f} GB**\n"
                f"- 同步日期：{TODAY}\n"
                f"- 因 GitHub 单 Release 上限 1000 个资产，全部套件分布在 [全部发布页](https://github.com/{REPO}/releases)；"
                f"每个文件的直链见 [README](https://github.com/{REPO}#readme) 与 [在线搜索页](https://wkz503.github.io/FNOS-NAS/)。\n")
        api(f"https://api.github.com/repos/{REPO}/releases/{TAG}", "PATCH",
            {"name": f"飞牛三方套件大全 · {nb} 个套件 · {gb:.2f} GB · {TODAY} 同步",
             "body": body})
        print("release 标题已更新")
    except Exception as e:
        print("release 标题更新失败:", e)
    desc = f"飞牛 fnOS 第三方 FPK 套件合集：{nb} 个安装包 / {apps} 款软件 / {gb:.1f} GB，持续跟踪 {NSRC} 个上游仓库同步，附在线搜索页。"
    try:
        api(f"https://api.github.com/repos/{REPO}", "PATCH", {"description": desc})
        print("仓库简介已更新:", desc)
    except Exception as e:
        print("仓库简介更新失败（需 admin 权限）:", e)

    if "--commit" in sys.argv:
        subprocess.run(["git", "config", "user.name", "fnos-sync-bot"], check=True)
        subprocess.run(["git", "config", "user.email", "actions@users.noreply.github.com"], check=True)
        subprocess.run(["git", "add", "README.md", "index.html"], check=True)
        if subprocess.run(["git", "diff", "--cached", "--quiet"]).returncode == 0:
            print("文档无变化，跳过提交")
            return
        subprocess.run(["git", "commit", "-m", f"重建文档：{nb} 个套件 / {gb:.2f} GB"], check=True)
        subprocess.run(["git", "push"], check=True)
        print("已提交")


if __name__ == "__main__":
    main()
