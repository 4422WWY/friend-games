# -*- coding: utf-8 -*-
"""
GitHub Actions 里跑的转换脚本。
用法（在仓库根目录）：python porter/convert.py "<muse 链接>"
产物： games/<slug>/  和  last.json
"""

import hashlib
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import porter  # noqa: E402

ASSET_ATTR = re.compile(r'(?:src|href|poster|data-src)\s*=\s*"([^"]{1,400})"', re.I)
CSS_URL = re.compile(r'url\(\s*["\']?([^"\')]{1,400}?)["\']?\s*\)', re.I)
QUOTED = re.compile(r'(["\'])([^"\'\n]{1,300}?\.(?:webp|png|jpe?g|gif|svg|mp3|wav|ogg|m4a|mp4|woff2?|ttf|otf|css|js))\1', re.I)

PAGES_BASE = os.environ.get("PAGES_BASE", "https://4422wwy.github.io/friend-games")


def slug_of(link):
    m = re.search(r"muse\.ai/s/([a-z0-9\-]+)/", link)
    if m:
        s = re.sub(r"[^a-z0-9\-]", "-", m.group(1).lower())[:40].strip("-")
        if s:
            return s
    m2 = re.search(r"hatch_share=([a-z0-9\-]+)", link)
    if m2:
        return m2.group(1)[:40]
    return "game-" + hashlib.md5(link.encode()).hexdigest()[:6]


def is_local(u, host):
    if not u or len(u) > 400:
        return False
    if u.startswith(("data:", "#", "mailto:", "javascript:", "blob:", "about:")):
        return False
    if u.startswith("//"):
        return True
    if re.match(r"^https?://", u, re.I):
        h = u.split("/")[2]
        return h == host or h.endswith("metaaiusercontent.com")
    return True


def build(link, outdir):
    kind, target = porter.resolve_target(link)
    if kind != "url":
        raise SystemExit("只支持链接")
    html = porter.fetch_game(target)
    ctx = porter._FETCH_CTX
    host = target.split("/")[2]

    porter.log("③ 收集素材…")
    cands = []
    for m in ASSET_ATTR.finditer(html):
        cands.append(m.group(1))
    for m in CSS_URL.finditer(html):
        cands.append(m.group(1))
    for m in QUOTED.finditer(html):
        cands.append(m.group(2))
    cands = [c.strip() for c in dict.fromkeys(cands) if is_local(c.strip(), host)]

    os.makedirs(outdir, exist_ok=True)
    saved, total = [], 0
    for u in cands:
        full = u if u.startswith("http") else target.rsplit("/", 1)[0] + "/" + u.lstrip("./")
        try:
            st, hd, body = porter.request(full, ua=porter.MOBILE_UA,
                                          referer=ctx.get("signed", ""),
                                          headers=ctx.get("headers") or {}, timeout=40)
        except Exception:
            continue
        if st != 200 or not body:
            porter.log("   ✗ %s (HTTP %s)" % (u[:50], st))
            continue
        base = os.path.basename(u.split("?")[0]) or "asset"
        name = "%s-%s" % (hashlib.md5(u.encode()).hexdigest()[:6], base)
        rel = "assets/" + name
        p = os.path.join(outdir, "assets", name)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(body)
        total += len(body)
        saved.append((u, rel))
        porter.log("   ✓ %-45s %6dKB" % (u[:45], len(body) // 1024))

    for u, rel in saved:
        for pat in ('"%s"' % u, "'%s'" % u, "url(%s)" % u, "url('%s')" % u, 'url("%s")' % u):
            html = html.replace(pat, pat.replace(u, rel))

    porter.log("③ 字体内嵌…")
    html, _ = porter.inline_fonts(html)
    html = porter.tidy(html)

    with open(os.path.join(outdir, "index.html"), "w", encoding="utf-8", newline="\n") as f:
        f.write(html)
    return len(saved), total, len(html)


def main():
    if len(sys.argv) < 2:
        raise SystemExit("用法：python convert.py <链接>")
    link = sys.argv[1].strip()
    slug = slug_of(link)
    outdir = os.path.join(REPO, "games", slug)

    porter.log("链接：%s" % link[:90])
    porter.log("目录：games/%s" % slug)

    status, message = "ok", ""
    try:
        n, total, size = build(link, outdir)
        porter.log("完成：%d 个素材 %.1fMB，页面 %dKB" % (n, total / 1048576, size // 1024))
    except SystemExit as e:
        status, message = "error", str(e)
    except Exception as e:
        status, message = "error", "%s: %s" % (type(e).__name__, e)

    info = {"link": link, "slug": slug, "status": status, "message": message,
            "url": "%s/games/%s/" % (PAGES_BASE.rstrip("/"), slug),
            "time": int(time.time())}
    with open(os.path.join(REPO, "last.json"), "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=2)
    porter.log(json.dumps(info, ensure_ascii=False))
    if status != "ok":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
