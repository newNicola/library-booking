#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WebVPN 模式验证原型 v2（浏览器登录 + requests 测接口，只读）

为什么有 v2：v1（tools/webvpn_probe.py）用 requests 直接 POST 账号密码登录时，
全新会话没有“信任此设备” Cookie，CAS 会要短信验证码（表单还要图形验证码），
脚本只能停下。这是设计好的退出点，不是 bug。
但工具真正的登录本来就走浏览器（Playwright + 手动登录，验证码/短信码都在浏览器里完成），
所以 v2 改成：浏览器里手动登录一次，脚本拿登录后的 Cookie 与代理 token，
再用 requests 调 5 个只读接口——验证的正是“requests 经 WebVPN 调接口是否通”这一件事。

用法（在自己电脑上跑，需装 playwright，见 requirements.txt）：
    python tools/webvpn_probe_browser.py

流程：弹 Edge 浏览器 -> 你在浏览器里登录 WebVPN（账号密码+验证码+短信码都行，
有“信任此设备”就勾上）-> 看到融合门户后回终端按回车 -> 脚本自动测接口并打印结论。
全程不预约、不取消、不签到。密码只在浏览器里输，脚本不碰密码。
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import requests  # noqa: E402

from webvpn_probe import WEBVPN_ROOT, check_api, proxied_base, short_token  # noqa: E402

TOKEN_RE = re.compile(r"/https/([0-9a-f]{32,})/")


def extract_token_from_url(url: str):
    m = TOKEN_RE.search(url or "")
    return m.group(1) if m else None


def build_session_with_cookies(pw_cookies):
    """把 Playwright 的 Cookie 装进 requests.Session（只留 webvpn3 域下的）。"""
    session = requests.Session()
    session.headers.update({
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
        ),
    })
    kept = 0
    for c in pw_cookies or []:
        domain = (c.get("domain") or "")
        if "webvpn3.hebau.edu.cn" in domain or domain == "hebau.edu.cn":
            session.cookies.set(
                c["name"], c["value"],
                domain="webvpn3.hebau.edu.cn", path="/",
            )
            kept += 1
    return session, kept


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("未装 Playwright，请先执行：")
        print("  pip install playwright && playwright install chromium")
        return 2

    print("[1/4] 启动浏览器，打开 WebVPN 门户 …")
    with sync_playwright() as pw:
        browser = None
        try:
            browser = pw.chromium.launch(channel="msedge", headless=False, timeout=15000)
        except Exception as err:
            print(f"Edge 启动失败（{err}），改用 Chromium …")
            try:
                browser = pw.chromium.launch(headless=False, timeout=15000)
            except Exception:
                print("浏览器启动失败，请手动打开 Edge 访问登录页面")
                return 2
        context = browser.new_context()
        page = context.new_page()
        try:
            page.goto(WEBVPN_ROOT + "/", timeout=20000)
        except Exception as err:
            print(f"打开 WebVPN 门户超时（{err}），请检查网络")
            return 1

        print("[2/4] 请在浏览器里完成登录（账号密码、图形验证码、短信码都在浏览器里做），")
        print("      有“信任此设备 / 一周免登录”就勾上；看到融合门户后，回到这里按回车。")
        input("      登录完成后按回车继续 …")

        url = page.url
        print(f"      当前地址：{url}")
        token = extract_token_from_url(url)
        if not token:
            # 门户是 SPA，地址栏可能还没带 token：从页面内容里找座位应用链接
            html = page.content()
            m = re.search(r"/https/([0-9a-f]{32,})/qljfwapp/sys/lwAppointmentPublicPlace", html)
            token = m.group(1) if m else None
        if not token:
            print("      没拿到代理 token：可能还没登录成功，或门户还没加载完。")
            print("      请确认浏览器里已登录并看到门户，再跑一次。")
            return 2
        print(f"[3/4] 拿到代理 token：{short_token(token)}")

        # 关键一步：先打开座位应用页，让 ehall 建立子系统会话 Cookie。
        # 桌面版登录后也是先跳预约页再取 Cookie（gui.py 的注释写明了“to get
        # subsystem cookies”）；只拿门户 Cookie 时，/modules/ 下的接口会 403，
        # 而 /api/getViolated.do 这类接口不依赖子系统会话，所以能通。
        seat_url = (f"{WEBVPN_ROOT}/https/{token}"
                    "/qljfwapp/sys/lwAppointmentPublicPlace/index.do#/myAppointment")
        print("      打开座位应用页建立子系统会话 …")
        try:
            page.goto(seat_url, timeout=20000)
            page.wait_for_timeout(4000)
            try:
                page.wait_for_selector("text=东校区数字化图书馆", timeout=10000)
                print("      座位应用页已加载（看到“东校区数字化图书馆”）。")
            except Exception:
                print("      座位应用页未确认加载完成，继续用已有 Cookie 测试。")
        except Exception as err:
            print(f"      打开座位应用页失败（{err}），继续用已有 Cookie 测试。")
        print(f"      座位应用页地址：{page.url}")

        pw_cookies = context.cookies()
        session, kept = build_session_with_cookies(pw_cookies)
        print(f"      从浏览器取到 {len(pw_cookies)} 个 Cookie，装进 requests {kept} 个。")
        base = proxied_base(token)
        print(f"      代理后 BASE_URL：{WEBVPN_ROOT}/https/{short_token(token)}"
              f"/qljfwapp/sys/lwAppointmentPublicPlace")
    # with 代码块结束即关闭浏览器；接口验证用 requests 继续
    print("[4/4] 经代理调只读接口（不预约、不取消）")
    ok = check_api(session, base, token)
    print("结论：WebVPN + requests 方式 " + ("全部调通 ✅" if ok else "有接口未通 ❌"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
