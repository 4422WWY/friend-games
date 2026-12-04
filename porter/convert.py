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
import porter     # noqa: E402
import sitebuild  # noqa: E402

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
        n, total, size = sitebuild.build(link, outdir)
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
