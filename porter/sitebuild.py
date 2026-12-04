# -*- coding: utf-8 -*-
"""
把 muse 游戏抓成一个「真静态站点」目录。

关键点（踩过坑）：
  · 素材必须**保持原始相对路径**。很多游戏是在 JS 里拼路径
    （'assets/' + name + '.webp'），你要是把文件名改掉，
    运行时拼出来的还是旧路径 → 图片 404 → 显示问号。
  · 只有「绝对地址」和「带查询串的地址」需要改写成相对路径。
"""

import hashlib
import os
import re

import porter

ASSET_ATTR = re.compile(r'(?:src|href|poster|data-src)\s*=\s*"([^"]{1,400})"', re.I)
CSS_URL = re.compile(r'url\(\s*["\']?([^"\')]{1,400}?)["\']?\s*\)', re.I)
QUOTED = re.compile(r'(["\'])([^"\'\n]{1,300}?\.(?:webp|png|jpe?g|gif|svg|mp3|wav|ogg|m4a|mp4|woff2?|ttf|otf|css|js))\1', re.I)
SAFE_PATH = re.compile(r"^[A-Za-z0-9_\-./%]+$")


def _ok_ref(u, host):
    if not u or len(u) > 400:
        return False
    if not SAFE_PATH.match(u.split("?")[0]):
        return False
    if u.startswith(("data:", "#", "mailto:", "javascript:", "blob:", "about:")):
        return False
    if u.startswith("//"):
        return True
    if re.match(r"^https?://", u, re.I):
        h = u.split("/")[2]
        return h == host or h.endswith("metaaiusercontent.com")
    return True


def _local_path(u):
    """原样保留相对路径，去掉查询串和开头的 ./ 或 /"""
    p = u.split("?")[0].split("#")[0]
    p = p.replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    p = p.lstrip("/")
    return p


def build(link, outdir):
    kind, target = porter.resolve_target(link)
    if kind != "url":
        raise SystemExit("只支持链接")

    html = porter.fetch_game(target)
    ctx = porter._FETCH_CTX
    host = target.split("/")[2]
    base = target.rsplit("/", 1)[0]

    porter.log("③ 收集素材…")
    cands = []
    for m in ASSET_ATTR.finditer(html):
        cands.append(m.group(1))
    for m in CSS_URL.finditer(html):
        cands.append(m.group(1))
    for m in QUOTED.finditer(html):
        cands.append(m.group(2))
    cands = [c.strip() for c in dict.fromkeys(cands) if _ok_ref(c.strip(), host)]

    os.makedirs(outdir, exist_ok=True)
    saved, total = [], 0
    for u in cands:
        full = u if u.startswith("http") else base + "/" + u.lstrip("./")
        if full.startswith("//"):
            full = "https:" + full
        rel = _local_path(u)
        if not rel or ".." in rel.split("/"):
            continue
        try:
            st, hd, body = porter.request(full, ua=porter.MOBILE_UA,
                                          referer=ctx.get("signed", ""),
                                          headers=ctx.get("headers") or {}, timeout=40)
        except Exception as e:
            porter.log("   ✗ %s (%s)" % (u[:50], type(e).__name__))
            continue
        if st != 200 or not body:
            porter.log("   ✗ %s (HTTP %s)" % (u[:50], st))
            continue
        p = os.path.join(outdir, rel.replace("/", os.sep))
        os.makedirs(os.path.dirname(p) or outdir, exist_ok=True)
        with open(p, "wb") as f:
            f.write(body)
        total += len(body)
        saved.append((u, rel))
        porter.log("   ✓ %-45s %6dKB" % (rel[:45], len(body) // 1024))

    # 只改「绝对地址 / 带查询串」的引用；相对路径原样保留
    for u, rel in saved:
        if u != rel:
            for pat in ('"%s"' % u, "'%s'" % u, "url(%s)" % u, "url('%s')" % u, 'url("%s")' % u):
                html = html.replace(pat, pat.replace(u, rel))

    porter.log("③ 字体内嵌…")
    html, _ = porter.inline_fonts(html)
    html = porter.tidy(html)

    with open(os.path.join(outdir, "index.html"), "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    return len(saved), total, len(html)
