# -*- coding: utf-8 -*-
"""
AI 小游戏「搬运工」 —— 把海外 AI 生成的小游戏链接，变成国内手机能直接打开的链接。

用法：
    双击 一键转换.bat            # 交互式，粘贴链接
    porter.py <链接>             # 直接带链接
    porter.py <本地.html>        # 处理本地文件并上线

它做的事：
    1. muse.ai 分享页 → 找出真正的游戏地址（Meta Muse / Hatch 的 space_url）
    2. 跟上 302 + replay __Host-cf_space_read cookie，把游戏 HTML 抓下来
    3. Google Fonts 内嵌（国内加载不出来）、大图压缩（平台有大小限制）
    4. 发布到腾讯 EdgeOne Pages 免账号通道，拿到国内可直连的链接
"""

import base64
import io
import json
import os
import random
import re
import socket
import ssl
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BROWSER_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
             "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1")

CTX = ssl.create_default_context()
HERE = os.path.dirname(os.path.abspath(__file__))
OUT_DIR = os.path.join(HERE, "已转换")


# ---------------------------------------------------------------- 网络层
def log(msg=""):
    print(msg, flush=True)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def request(url, ua=BROWSER_UA, referer=None, headers=None, follow=True,
            timeout=40, method=None, data=None):
    """发一个请求，永远返回 (status, headers, body)，不抛 HTTPError。"""
    h = {"User-Agent": ua, "Accept": "text/html,application/xhtml+xml,*/*",
         "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
    if referer:
        h["Referer"] = referer
    if headers:
        h.update(headers)
    handlers = [urllib.request.HTTPSHandler(context=CTX)]
    if not follow:
        handlers.append(_NoRedirect())
    opener = urllib.request.build_opener(*handlers)
    req = urllib.request.Request(url, headers=h, data=data, method=method)
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        try:
            body = e.read()
        except Exception:
            body = b""
        return e.code, dict(e.headers), body


def request_retry(url, tries=4, **kw):
    last = None
    for i in range(tries):
        try:
            return request(url, **kw)
        except (ssl.SSLError, socket.timeout, urllib.error.URLError, ConnectionError, OSError) as e:
            last = e
            time.sleep(0.8 * (i + 1))
    raise SystemExit("网络连不上（%s）。多半是对方限流，过几分钟再试，或换手机热点试试。"
                     % type(last).__name__)


# ---------------------------------------------------------------- ① 找真身
def resolve_target(arg):
    arg = arg.strip().strip('"').strip("'")
    if os.path.isfile(arg):
        return "file", os.path.abspath(arg)
    if not re.match(r"^https?://", arg):
        raise SystemExit("既不是链接也不是本地文件：\n  " + arg)
    if "metaaiusercontent.com" in arg:
        return "url", arg

    m = re.search(r"muse\.ai/s/([^/?#]+)/([^/?#]+)", arg)
    if m:
        slug, key = m.group(1), m.group(2)
        log("① 识别到 Muse 分享页，正在找真正的游戏地址…")
        st, _, body = request_retry(f"https://muse.ai/s/{slug}/{key}", referer="https://muse.ai/")
        text = body.decode("utf-8", "replace")
        # 注意：Next.js 的 flight 数据里 & 被转义成 \u0026，正则必须能跨过去，
        # 否则会把 share_key 截掉（那就会一直 401）。
        m2 = re.search(r'"space_url\\*":\\*"(https://(?:[^"\\]|\\u0026)+)', text)
        if not m2:
            m2 = re.search(r'(https://[a-z0-9]+\.cf\.metaaiusercontent\.com/index\.html\?(?:[^"\\]|\\u0026)+)', text)
        if not m2:
            raise SystemExit("分享页里没找到游戏地址。可能它不是 Meta Muse 的作品，或者链接已失效。")
        target = m2.group(1).replace("\\u0026", "&").replace("\\/", "/")
        log("   找到：" + target[:96] + "…")
        return "url", target

    log("① 不是 Muse 分享页，当普通网页处理…")
    return "url", arg


# ---------------------------------------------------------------- ② 抓本体
def _is_game(body):
    return len(body) > 5000 and (b"<html" in body.lower() or b"<!doctype" in body.lower())


def fetch_game(url, tries=5):
    """Meta 的分享内容守护得很绕，最后是靠这三步拿到的：

       1. GET 分享地址 → 302，Location 里带 ?hatch_read=<签名>
       2. 从 Location 取出签名 JWT
       3. GET /index.html，带 header  x-hatch-share-read: <JWT>
          并且 Referer 必须是那个签名地址 —— 两个一起才放行，缺一个就 401

    这个头正是页面里那个 service worker 干的事，我们直接手工做一遍。
    """
    log("② 正在下载游戏本体…")
    parsed = urllib.parse.urlparse(url)
    origin = "%s://%s" % (parsed.scheme, parsed.netloc)

    for i in range(tries):
        try:
            st, hd, body = request(url, ua=MOBILE_UA, referer="https://muse.ai/", follow=False)
        except (ssl.SSLError, socket.timeout, urllib.error.URLError, ConnectionError, OSError):
            time.sleep(1.0 + i)
            continue

        if st == 200 and _is_game(body):
            log("   下载完成：%d 字节" % len(body))
            _FETCH_CTX.update({"origin": origin, "headers": {}, "signed": url, "page_url": url})
            return body.decode("utf-8", "replace")

        loc = hd.get("Location") or hd.get("location") or ""
        text = body.decode("utf-8", "replace") if body else ""
        if not loc and text:  # 200 回来的引导页，签名藏在脚本里
            m = re.search(r'hatch_read=([^"\'&\s]+)', text)
            if m:
                loc = origin + "/index.html?hatch_read=" + m.group(1)

        m = re.search(r"hatch_read=([^&\"'\s]+)", loc)
        if m:
            jwt = m.group(1)
            signed = loc if loc.startswith("http") else origin + "/index.html?hatch_read=" + jwt
            try:
                st2, _, body2 = request(origin + "/index.html", ua=MOBILE_UA,
                                        headers={"x-hatch-share-read": jwt, "Referer": signed})
            except (ssl.SSLError, socket.timeout, urllib.error.URLError, ConnectionError, OSError):
                time.sleep(1.0 + i)
                continue
            if st2 == 200 and _is_game(body2):
                log("   下载完成：%d 字节" % len(body2))
                _FETCH_CTX.update({"origin": origin, "headers": {"x-hatch-share-read": jwt},
                                   "signed": signed, "page_url": origin + "/index.html"})
                return body2.decode("utf-8", "replace")
            log("   第 %d 次没成功（%s），重试…" % (i + 1, st2))

        time.sleep(1.0 + i)

    raise SystemExit("没拿到游戏本体（对方可能限流了）。\n"
                     "隔几分钟再试一次，或者把链接发我，我换个网络环境抓。")


# ---------------------------------------------------------------- ③ 修页面
FONT_LINK_RE = re.compile(r'<link[^>]+href="(https://fonts\.googleapis\.com/css2?\?[^"]+)"[^>]*>', re.I)
PRECONNECT_RE = re.compile(r'\s*<link[^>]+rel="preconnect"[^>]*fonts\.(googleapis|gstatic)\.com[^>]*>', re.I)
FACE_BLOCK_RE = re.compile(r"/\*\s*([a-z0-9-]+)\s*\*/\s*@font-face\s*\{(.*?)\}", re.S)
B64_RE = re.compile(r"data:image/(webp|png|jpeg|jpg|gif);base64,([A-Za-z0-9+/=]{40,})")


def _charset_for(html):
    """挑出页面真正用到的字符，用来裁剪字体（字体小一点，省下的额度全给图片）。"""
    import html as _html
    txt = re.sub(r"<script.*?</script>|<style.*?</style>", " ", html, flags=re.S | re.I)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = _html.unescape(txt)
    chars = {chr(c) for c in range(32, 127)}
    chars |= set("×·—–…、，。；：！？“”‘’（）【】《》±°")
    chars |= {c for c in txt if not c.isspace()}
    return "".join(sorted(chars))


def inline_fonts(html):
    urls = FONT_LINK_RE.findall(html)
    if not urls:
        return html, 0
    log("③ 发现 %d 个 Google 字体链接，正在按字符裁剪后内嵌…" % len(urls))
    from concurrent.futures import ThreadPoolExecutor
    cache_file = os.path.join(HERE, ".font-cache.json")
    try:
        with open(cache_file, encoding="utf-8") as f:
            disk = json.load(f)
    except Exception:
        disk = {}

    subset = urllib.parse.quote(_charset_for(html), safe="")

    def fetch(u):
        if u in disk:
            return base64.b64decode(disk[u])
        try:
            st, _, b = request(u, ua=BROWSER_UA, timeout=20)
            if st == 200 and b:
                disk[u] = base64.b64encode(b).decode()
                return b
        except Exception:
            pass
        return b""

    css_urls = []
    for u in urls:
        if "text=" not in u:
            u = u + ("&" if "?" in u else "?") + "text=" + subset
        css_urls.append(u)

    css_list = list(ThreadPoolExecutor(max_workers=3).map(fetch, css_urls))

    faces_spec, srcs = [], []
    for cssb in css_list:
        if not cssb:
            continue
        css = cssb.decode("utf-8", "replace")
        blocks = re.findall(r"@font-face\s*\{(.*?)\}", css, re.S)
        picked = []
        for blk in blocks:
            ur = re.search(r"unicode-range:\s*([^;]+);", blk)
            rng = ur.group(1) if ur else ""
            if not rng or "20-7e" in rng or "0000-00ff" in rng.lower() or "u+0-ff" in rng.lower():
                picked.append(blk)
        if not picked:               # 变体字体没有 unicode-range，就全要
            picked = blocks
        for blk in picked:
            fam = re.search(r"font-family:\s*'([^']+)'", blk)
            wt = re.search(r"font-weight:\s*(\d+)", blk)
            u = re.search(r"url\((https://[^)]+)\)", blk)
            if not (fam and u):
                continue
            faces_spec.append((fam.group(1), wt.group(1) if wt else "400", u.group(1)))
            if u.group(1) not in srcs:
                srcs.append(u.group(1))

    if not srcs:
        html = PRECONNECT_RE.sub("", html)
        html = FONT_LINK_RE.sub("", html)
        return html, 0

    data = list(ThreadPoolExecutor(max_workers=4).map(fetch, srcs))
    cache = {s: base64.b64encode(d).decode() for s, d in zip(srcs, data) if d}
    faces = ["@font-face{font-family:'%s';font-style:normal;font-weight:%s;font-display:swap;"
             "src:url(data:font/woff2;base64,%s) format('woff2');}" % (fam, wt, cache[src])
             for fam, wt, src in faces_spec if src in cache]

    html = PRECONNECT_RE.sub("", html)
    html = FONT_LINK_RE.sub("", html)
    try:
        with open(cache_file, "w", encoding="utf-8") as f:
            json.dump(disk, f)
    except Exception:
        pass
    if faces:
        html = html.replace("</head>", "<style>/* fonts inlined */\n" + "\n".join(faces) + "\n</style>\n</head>", 1)
        kb = sum(len(x) for x in cache.values()) // 1024
        log("   已内嵌 %d 个字体（%dKB，裁剪前约 40KB）" % (len(faces), kb))
    return html, len(faces)


def shrink_images(html, budget=18000, force=False):
    """EdgeOne 的免费通道会拒绝「内嵌 base64 图片总量过大 + 有脚本」的页面。

    实测能过的分界线大约在 25KB 左右（base64 字符数），所以这里按「总量预算」压，
    一次压到位，避免发一次被拒再重发一次（那样要多花十几秒）。
    """
    blobs = B64_RE.findall(html)
    if not blobs:
        return html, 0
    total = sum(len(b) for _, b in blobs)
    if total <= budget and not force:
        return html, 0
    try:
        from PIL import Image
    except ImportError:
        log("   ⚠ 没装 Pillow，跳过压图")
        return html, 0

    log("③ 内嵌图片共 %dKB，压缩到 %dKB 以内…" % (total // 1024, budget // 1024))
    # 按原图大小按比例分配预算，细节多的那张不会被压得太狠
    caps = {}
    for fmt, b64 in blobs:
        caps[b64] = max(5000, int(budget * len(b64) / total))

    def encode(im, fmt, q):
        buf = io.BytesIO()
        if fmt == "png":
            im.save(buf, "PNG", compress_level=6)
        elif fmt in ("jpeg", "jpg"):
            im.convert("RGB").save(buf, "JPEG", quality=q)
        else:
            im.save(buf, "WEBP", quality=q, method=4)
        return base64.b64encode(buf.getvalue()).decode()

    changed = 0
    for fmt, b64 in set(blobs):
        cap = caps.get(b64, budget)
        if len(b64) <= cap:
            continue
        try:
            im = Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGBA")
        except Exception:
            continue
        orig = im.size
        best = None
        # 关键：先保住分辨率，从原尺寸往下走；同一尺寸先试高画质再试低画质。
        # （以前的顺序是先缩到 256px 再压，拼图这类"图就是内容"的游戏会糊成一片。）
        for scale in (1.0, 0.92, 0.85, 0.78, 0.7, 0.62, 0.55, 0.48, 0.42, 0.36, 0.3):
            w, h = max(1, int(im.size[0] * scale)), max(1, int(im.size[1] * scale))
            cand = im if scale == 1.0 else im.resize((w, h), Image.LANCZOS)
            for q in (82, 70, 58):
                nb = encode(cand, fmt, q)
                if len(nb) <= cap:
                    best = (nb, (w, h), q)
                    break
            if best:
                break
            if w <= 64:
                break
        if best:
            html = html.replace(b64, best[0])
            changed += 1
            log("   %dx%d → %dx%d（画质 %d，%dKB → %dKB）"
                % (orig[0], orig[1], best[1][0], best[1][1], best[2],
                   len(b64) // 1024, len(best[0]) // 1024))
    return html, changed


def tidy(html):
    html = re.sub(r'\s*<link[^>]+rel="manifest"[^>]*>', "", html, flags=re.I)
    html = re.sub(r'\s*<link[^>]+rel="apple-touch-icon"[^>]*>', "", html, flags=re.I)
    if not re.search(r'<meta[^>]+name="viewport"', html, re.I):
        html = html.replace("<head>", '<head>\n<meta name="viewport" content="width=device-width,'
                                      'initial-scale=1,viewport-fit=cover" />', 1)
    return html


# 抓取上下文（给 inline_assets 用）
_FETCH_CTX = {}


def inline_assets(html):
    """有些游戏的头像/贴图不是内嵌的，而是同一个空间里的单独文件
    （<img src="face.webp">、CSS 里的 url(face.png)，或者 JS 里的 "face.webp"）。
    在原站能加载，搬到单文件托管就 404 —— 页面上就显示成"问号"。
    这里把这类素材全部抓下来内嵌。"""
    ctx = _FETCH_CTX
    if not ctx:
        return html, 0
    origin, headers, signed = ctx.get("origin"), ctx.get("headers") or {}, ctx.get("signed") or ""
    page_url = ctx.get("page_url") or (origin + "/index.html")
    origin_host = urllib.parse.urlparse(origin).netloc

    def usable(u):
        if not u or len(u) > 400:
            return False
        if u.startswith(("data:", "#", "mailto:", "javascript:", "blob:", "about:", "chrome")):
            return False
        if u.startswith("//"):
            return True
        m = re.match(r"^https?://", u, re.I)
        if m:
            host = urllib.parse.urlparse(u).netloc
            return host == origin_host or host.endswith("metaaiusercontent.com")
        return True

    cands = []
    for m in re.finditer(r'(?:src|poster|data-src)\s*=\s*"([^"]{1,400})"', html, re.I):
        cands.append(m.group(1))
    for m in re.finditer(r'href\s*=\s*"([^"]{1,400}\.(?:css|png|jpe?g|webp|gif|svg|ico|woff2?))"',
                         html, re.I):
        cands.append(m.group(1))
    for m in re.finditer(r'url\(\s*["\']?([^"\')]{1,400}?)["\']?\s*\)', html):
        cands.append(m.group(1))
    # JS 里以字符串形式引用的素材（头像常常是这么用的）
    for m in re.finditer(r'(["\'])([^"\'\n]{1,300}?\.(?:webp|png|jpe?g|gif|svg|mp3|wav|ogg|m4a|mp4|woff2?|ttf|otf))\1',
                         html, re.I):
        cands.append(m.group(2))

    cands = [c.strip() for c in dict.fromkeys(cands) if usable(c.strip())]
    if not cands:
        return html, 0

    log("③ 发现 %d 个外部素材（头像/贴图/音效），正在一起打包…" % len(cands))
    got, failed = 0, []
    for u in cands:
        full = urllib.parse.urljoin(page_url, "https:" + u if u.startswith("//") else u)
        if not full.startswith("http"):
            continue
        try:
            st, hd, body = request(full, ua=MOBILE_UA, referer=signed, headers=headers)
        except Exception as e:
            failed.append(u)
            continue
        if st != 200 or not body or len(body) > 3_000_000:
            failed.append(u)
            continue
        mime = (hd.get("Content-Type") or "").split(";")[0].strip()
        if not mime or mime.startswith("text/") or mime == "application/octet-stream":
            ext = os.path.splitext(urllib.parse.urlparse(full).path)[1].lower().lstrip(".")
            mime = {"webp": "image/webp", "png": "image/png", "jpg": "image/jpeg",
                    "jpeg": "image/jpeg", "gif": "image/gif", "svg": "image/svg+xml",
                    "mp3": "audio/mpeg", "wav": "audio/wav", "ogg": "audio/ogg",
                    "m4a": "audio/mp4", "mp4": "video/mp4", "woff2": "font/woff2",
                    "ttf": "font/ttf", "otf": "font/otf"}.get(ext, "application/octet-stream")
        data = "data:%s;base64,%s" % (mime, base64.b64encode(body).decode())
        before = html
        for pat, rep in (('"%s"' % u, '"%s"' % data), ("'%s'" % u, "'%s'" % data),
                         ("url(%s)" % u, "url(%s)" % data)):
            html = html.replace(pat, rep)
        if html != before:
            got += 1
            log("   + %s（%dKB）" % (u[:56], len(body) // 1024))
    if failed:
        log("   %d 个素材没抓到：%s" % (len(failed), ", ".join(x[:30] for x in failed[:3])))
    if got:
        log("   已打包 %d 个素材" % got)
    return html, got


def polish(html):
    html, _ = inline_fonts(html)
    html, _ = inline_assets(html)
    # 免费通道对"整页 base64 总量"有上限（约 100KB）。字体已经裁得很小，
    # 剩下的额度全部让给图片 —— 拼图这类游戏才不会糊。
    font_b64 = sum(len(x) for x in re.findall(r"data:(?:font|application)/[a-z0-9.+-]+;base64,([^\"')]+)", html))
    budget = max(9000, min(60000, 96000 - font_b64))
    html, _ = shrink_images(html, budget=budget)
    html = tidy(html)
    ext = re.findall(r'(?:src|href)="(https?://[^"]+)"', html)
    if ext:
        log("   提醒：页面还引用了 %d 个外部资源（%s…），国内可能加载慢" % (len(ext), ext[0][:50]))
    # 诊断：还有没被内嵌的本地引用（这种上线后就是"问号/空白"）
    left = [u for u in re.findall(r'(?:src|poster)\s*=\s*"([^"]+)"', html)
            if not u.startswith(("data:", "http", "//", "#"))]
    if left:
        log("   ⚠ 还有 %d 个本地文件没打包成功：%s" % (len(left), ", ".join(x[:40] for x in left[:4])))
    dyn = re.findall(r'["\']([^"\']{1,80}\.(?:webp|png|jpe?g|gif|mp3|wav))["\']', html)
    if dyn:
        log("   注意：脚本里仍引用 %s（如果界面还有问号，把它发我）" % ", ".join(dyn[:3]))
    return html


# ---------------------------------------------------------------- ④ 上线
def _img_b64_total(html):
    return sum(len(x) for x in re.findall(r"data:image/[a-z0-9.+-]+;base64,([^\"')]+)", html))


def deploy(html, attempt=0):
    """发布到 EdgeOne。

    这个免费通道对「整页 base64 总量」有上限，超了就以 policy 为由拒绝，
    而且阈值不太稳定。所以做成阶梯：被拒就按比例再压一轮重发，最多四次。
    """
    log("④ 正在发布到腾讯 EdgeOne%s…" % ("" if attempt == 0 else "（第 %d 次尝试）" % (attempt + 1)))
    st, _, b = request_retry("https://mcp.edgeone.site/get_base_url", timeout=30)
    base = json.loads(b.decode("utf-8"))["baseUrl"]
    payload = json.dumps({"value": html}).encode()
    st, hd, body = request_retry(
        base, method="POST", data=payload, timeout=180,
        headers={"Content-Type": "application/json",
                 "X-Installation-ID": "%016x" % random.getrandbits(64),
                 "Origin": "https://mcp.edgeone.site",
                 "Referer": "https://mcp.edgeone.site/"})
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except Exception:
        raise SystemExit("发布失败：HTTP %s" % st)
    if "url" in data:
        return data["url"]
    err = str(data.get("error", data))
    if "policy" in err.lower():
        cur = _img_b64_total(html)
        if attempt < 3 and cur > 4000:
            target = int(cur * (0.55 if attempt == 0 else 0.6))
            log("   平台说太大（图片 base64 %dKB），压到 %dKB 再试…" % (cur // 1024, target // 1024))
            html2, _ = shrink_images(html, budget=target, force=True)
            return deploy(html2, attempt + 1)
        raise SystemExit("发布被拒（压到最小也不行）：\n  " + err[:240] +
                         "\n\n备选：把生成的 HTML 拖到 https://pages.edgeone.ai/zh/drop 手动发布。")
    raise SystemExit("发布失败：\n  " + err[:300])


def make_qr(url, path):
    try:
        q = ("https://api.qrserver.com/v1/create-qr-code/?size=460x460&margin=14&data="
             + urllib.parse.quote(url, safe=""))
        st, _, data = request_retry(q, timeout=25)
        if st == 200 and data:
            with open(path, "wb") as f:
                f.write(data)
            return path
    except Exception:
        pass
    return None


# ---------------------------------------------------------------- 剪贴板 / 输入
def _clip_win32():
    """直接读 Windows 剪贴板（不弹任何窗口）。"""
    try:
        import ctypes
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        if not u32.OpenClipboard(None):
            return ""
        try:
            h = u32.GetClipboardData(13)          # CF_UNICODETEXT
            if not h:
                return ""
            p = k32.GlobalLock(h)
            if not p:
                return ""
            try:
                return ctypes.wstring_at(p)
            finally:
                k32.GlobalUnlock(h)
        finally:
            u32.CloseClipboard()
    except Exception:
        return ""


def _clip_powershell():
    """备用：用 PowerShell 把剪贴板写到临时文件再读（绕开管道限制）。"""
    try:
        import subprocess
        import tempfile
        tmp = os.path.join(tempfile.gettempdir(), "porter_clip_%d.txt" % os.getpid())
        ps = ("$c = Get-Clipboard -Raw; if ($c) { [IO.File]::WriteAllText('%s', $c, "
              "[Text.Encoding]::UTF8) }" % tmp.replace("'", "''"))
        subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", ps],
                       timeout=25, creationflags=0x08000000)
        if os.path.exists(tmp):
            with open(tmp, encoding="utf-8-sig", errors="replace") as f:
                t = f.read()
            try:
                os.remove(tmp)
            except Exception:
                pass
            return t
    except Exception:
        pass
    return ""


def read_clipboard():
    t = _clip_win32()
    if not t or not re.search(r"https?://", t):
        t2 = _clip_powershell()
        if t2:
            t = t2
    return t


def extract_url(text):
    """从一堆文字里挑出链接；优先挑 Muse / Meta 那种，避免拿到别的网址。"""
    if not text:
        return ""
    found = [u.rstrip(".,;)】》」'\"") for u in re.findall(r"https?://[^\s<>\"']+", text)]
    if not found:
        return ""
    for u in found:
        if re.search(r"(muse\.ai|metaaiusercontent\.com)", u):
            return u
    return found[0]


def ask_link():
    """按优先级找链接：链接.txt → 剪贴板 → 手动输入。"""
    txt_file = os.path.join(HERE, "链接.txt")
    if os.path.exists(txt_file):
        try:
            with open(txt_file, encoding="utf-8-sig", errors="replace") as f:
                u = extract_url(f.read())
            if u:
                log("① 从「链接.txt」里读到了链接")
                return u
        except Exception:
            pass

    u = extract_url(read_clipboard())
    if u:
        log("① 从剪贴板里读到了链接：" + u[:70] + ("…" if len(u) > 70 else ""))
        return u

    log("")
    log("  ⚠ 没在剪贴板里找到链接。")
    log("    请先在微信/浏览器里把游戏链接「复制」一下，再重新双击本程序；")
    log("    或者把链接粘贴到本文件夹的「链接.txt」里保存后再双击。")
    log("")
    try:
        typed = input("  也可以直接在这里粘（不行就按回车退出）：").strip()
    except Exception:
        typed = ""
    return extract_url(typed)


# ---------------------------------------------------------------- 主流程
def main():
    global _T0
    _T0 = time.time()
    arg = sys.argv[1] if len(sys.argv) > 1 else ""
    if not arg:
        log("=" * 60)
        log("  AI 小游戏搬运工  ·  海外链接 → 国内手机能开的链接")
        log("=" * 60)
        log("")
        arg = ask_link()
        if not arg:
            log("")
            log("没有拿到链接，已退出。")
            return

    kind, payload = resolve_target(arg)
    t_resolve = time.time()
    if kind == "file":
        log("② 读取本地文件…")
        with open(payload, "r", encoding="utf-8", errors="replace") as f:
            html = f.read()
        name = os.path.splitext(os.path.basename(payload))[0][:24] or "game"
    else:
        html = fetch_game(payload)
        name = "game"
    t_fetch = time.time()

    before = len(html)
    html = polish(html)
    t_polish = time.time()
    log("   页面大小：%dKB → %dKB" % (before // 1024, len(html) // 1024))

    os.makedirs(OUT_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    local_copy = os.path.join(OUT_DIR, "%s-%s.html" % (name, stamp))
    with open(local_copy, "w", encoding="utf-8", newline="\n") as f:
        f.write(html)

    url = deploy(html)
    t_deploy = time.time()

    log("")
    log("=" * 60)
    log("  好了！国内手机直接打开：")
    log("")
    log("  " + url)
    log("")
    log("=" * 60)
    try:
        import subprocess
        subprocess.run("clip", input=url.encode("utf-16-le"), shell=True, check=False)
        log("  链接已复制到剪贴板，直接粘到微信/QQ 里发出去就行。")
    except Exception:
        pass
    qr = make_qr(url, os.path.join(OUT_DIR, "%s-%s-二维码.png" % (name, stamp)))
    if qr:
        log("  二维码：" + qr)
    log("  本地备份：" + local_copy)
    log("")
    log("  耗时：找地址 %.1fs / 下载 %.1fs / 修复 %.1fs / 发布 %.1fs"
        % (t_resolve - _T0, t_fetch - t_resolve, t_polish - t_fetch, t_deploy - t_polish))
    log("  小提示：页面右下角有个「使用 Pages 部署」标签，点 × 关掉就不挡手了。")


if __name__ == "__main__":
    try:
        main()
    except SystemExit as e:
        if str(e):
            log("")
            log(str(e))
    except KeyboardInterrupt:
        log("\n已取消。")
    except Exception as e:
        log("")
        log("出错了：%s: %s" % (type(e).__name__, e))
    finally:
        if os.name == "nt" and len(sys.argv) <= 1:
            try:
                input("\n按回车关闭…")
            except Exception:
                pass
