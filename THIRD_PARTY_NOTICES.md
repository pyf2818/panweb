# 第三方组件声明

panweb 本体使用 Python 标准库，并在运行时/发布产物中包含以下第三方组件：

## cloudflared

- 项目：Cloudflare Tunnel 客户端（`cloudflared`）
- 版权：Cloudflare, Inc.
- 许可证：Apache License 2.0
- 来源：https://github.com/cloudflare/cloudflared
- 说明：`panweb install-app` 会把本机已安装的 cloudflared 二进制复制进 `.app`。
  Apache-2.0 全文与署名声明随包放在 `assets/third_party/cloudflared/`，
  App 内同样位于 `Contents/Resources/third_party/cloudflared/`；
  zipapp 内位于 `third_party/cloudflared/`。

## QR Code Generator for JavaScript

- 作者：Kazuhiko Arase
- 许可证：MIT License
- 来源：http://www.d-project.com/
- 说明：源码位于 `ui/vendor/qrcode.js`，构建时内联进 `ui/index.html`。
  "QR Code" 是 DENSO WAVE INCORPORATED 的注册商标。

## xterm.js（终端渲染）

- 项目：`@xterm/xterm` 5.5.0、`@xterm/addon-fit` 0.10.0、`@xterm/addon-canvas` 0.7.0
- 版权：The xterm.js authors；早期代码 Copyright (c) 2012-2013, Christopher Jeffrey
- 许可证：MIT License（全文见 `ui/vendor/LICENSE.xterm`、`ui/vendor/LICENSE.addon-fit`、
  `ui/vendor/LICENSE.addon-canvas`）
- 来源：https://github.com/xtermjs/xterm.js
- 说明：控制台「终端」页用它渲染伪终端画面（canvas 渲染器 + 自适应尺寸）。源码位于
  `ui/vendor/xterm.js`、`ui/vendor/xterm.css`、`ui/vendor/addon-fit.js`、
  `ui/vendor/addon-canvas.js`，构建时原样内联进 `ui/index.html`，离线可用；
  除删除指向未随包分发的 `.map` 的 `sourceMappingURL` 注释行外未作改动。

## OpenSSL

- 项目：OpenSSL 3.5.9（macOS App 内置 Python 的 TLS 提供方；卖家签名工具也调用本机 OpenSSL）
- 许可证：Apache License 2.0
- 来源：https://github.com/openssl/openssl
- 说明：App 通过内置 CPython 使用 OpenSSL；Apache-2.0 全文放在
  `assets/third_party/openssl/LICENSE.txt`，App 内位于
  `Contents/Resources/third_party/openssl/LICENSE.txt`。独立 CLI/zipapp 不绑定该副本。

## Python 与 standalone runtime

- 项目：CPython 3.11.18（Astral `python-build-standalone` release `20261123`）
- 版权：Python Software Foundation 与各贡献者
- 许可证：Python Software Foundation License；runtime 自带 `LICENSE.txt`
- 来源：https://github.com/astral-sh/python-build-standalone
- 说明：源码/CLI 使用系统 Python 3.9+；macOS App 内置该固定 runtime，App 内位于
  `Contents/Resources/python/`。下载时校验官方归档的精确大小与 SHA-256，随包保留
  runtime 自带的 CPython、pip、setuptools 及其依赖许可证；不包含私钥或构建机凭据。
  standalone runtime 可能内含 OpenSSL、Tcl/Tk 等系统库，其许可证随对应 runtime 文件保留。

---

本仓库自身采用 MIT License，全文见 `LICENSE`。
