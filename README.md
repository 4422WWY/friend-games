# WHACK-A-ME 自托管版

原链接：https://muse.ai/s/whack-a-me-xwr6xphxoxuxjxoxgxu/sa84U1IruVR53n30r0sQVIvKbrOxNvuVi-TZs_j4scM

## 这个文件夹里是什么

| 文件 | 用途 |
|---|---|
| index.html | 游戏本体，单文件、零外链（字体已内嵌），断网也能玩 |
| manifest.json + icon-*.png | 加桌面图标用的 PWA 清单 |
| sw.js | 离线缓存（首次打开后可离线玩） |
| apple-touch-icon.png | iPhone 加到主屏幕的图标 |

whack-a-me-单文件版.html（上一级目录）是可以直接双击打开的单文件版本。

## 公网地址（已上线）

**https://mcp.edgeone.site/share/3bGM-eJ5nKUIEJoSJTB_F**

EdgeOne Pages（腾讯）免费 KV 托管，国内 0.2 秒打开，无需备案、无需账号。
页面右下角会有一个“使用 Pages 部署”的小黑标，点 × 关掉即可。

## 已经在本地跑起来了

- 电脑：http://127.0.0.1:8765/
- 手机（同一 Wi-Fi）：http://192.168.1.52:8765/

以后想再开，双击 启动游戏服务器.bat。

## 部署到公网（可选）

把 whack-a-me-site 整个文件夹（或 whack-a-me-site.zip）传到任意静态托管即可，
它是纯静态的，不需要后端、不需要数据库。

国内推荐顺序：
1. 腾讯云 EdgeOne Pages（免费档，自动给子域名，国内 CDN，免备案）
2. 阿里云 / 腾讯云 对象存储 + 自定义域名（注意：默认域名打开 HTML 会被强制下载，必须绑域名）
3. GitHub Pages（能开但国内偏慢）

不要用 Vercel（国内基本打不开）、Cloudflare Pages（pages.dev 在你这个网络 DNS 就解析不了）。
