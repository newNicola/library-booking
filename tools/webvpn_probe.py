#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
WebVPN 模式验证原型（只读）—— 河北农业大学图书馆座位预约工具

目的：验证不连校园网时，能否用 requests 经学校 WebVPN
（https://webvpn3.hebau.edu.cn/）调通 ehall 座位预约的只读接口。
全程不预约、不取消、不签到、不写任何预约数据。

用法（在自己电脑上跑）：
    python tools/webvpn_probe.py                  # 完整验证：登录 -> 取代理 token -> 调只读接口
    python tools/webvpn_probe.py --probe-portal   # 只看登录页：不输密码，只打印登录表单结构

账号密码只在运行时由 getpass 读入内存，绝不写入文件、不打印。

已验证的事实（2026-11-30，云端浏览器实测）：
- WebVPN 登录页就是统一身份认证，账号密码与 CAS 同一套；
- 登录后 ehall 座位应用的地址形如：
  https://webvpn3.hebau.edu.cn/https/<一串十六进制 token>/qljfwapp/sys/lwAppointmentPublicPlace/index.do#/myAppointment
- 该 token 在门户、座位应用、页面资源里共用同一前缀；token 是否跨会话稳定未知，
  所以本脚本每次都从登录后的跳转地址里现取，绝不写死；
- 页面（楼层、分区、座位表）经 WebVPN 加载正常；API 的 XHR 地址未直接观测到，
  本脚本就是要验证 requests 走同一前缀调 API 是否通。

退出码：0 全部通过；1 有接口未通过；2 登录中止（短信验证码 / 验证码 / 未找到登录表单）。
"""

import argparse
import getpass
import json
import re
import sys
from datetime import date
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple

import requests

WEBVPN_ROOT = "https://webvpn3.hebau.edu.cn"
PROXIED_APP_PATH = "/qljfwapp/sys/lwAppointmentPublicPlace"
# WebVPN 把目标站改写成 /https/<一串十六进制>/... 的形式（实测 68 位，长度随目标地址而变，不写死）
TOKEN_RE = re.compile(r"/https/([0-9a-f]{32,})/")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
    "X-Requested-With": "XMLHttpRequest",
}


def short_token(token: str) -> str:
    return f"{token[:8]}…(len={len(token)})"


def html_title(body: str) -> str:
    """从错误 HTML 里提标题/正文前 200 字，方便定位 403/500 是谁拦的。"""
    m = re.search(r"<title[^>]*>(.*?)</title>", body or "", re.IGNORECASE | re.DOTALL)
    if m:
        return re.sub(r"\s+", " ", m.group(1)).strip()[:200]
    text = re.sub(r"<[^>]+>", " ", body or "")
    return re.sub(r"\s+", " ", text).strip()[:200]


class FormParser(HTMLParser):
    """只解析 <form> 的 action/method 与其中的 <input>（含 hidden）。"""

    def __init__(self) -> None:
        super().__init__()
        self.forms: List[Dict] = []
        self._current: Optional[Dict] = None

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        attrs_d = dict(attrs)
        if tag == "form":
            self._current = {
                "action": attrs_d.get("action", ""),
                "method": (attrs_d.get("method") or "get").lower(),
                "inputs": {},
            }
            self.forms.append(self._current)
        elif tag == "input" and self._current is not None:
            name = attrs_d.get("name")
            if name:
                self._current["inputs"][name] = {
                    "type": attrs_d.get("type", "text"),
                    "value": attrs_d.get("value", ""),
                }


def find_token(*texts: str) -> Optional[str]:
    for text in texts:
        if not text:
            continue
        m = TOKEN_RE.search(text)
        if m:
            return m.group(1)
    return None


def probe_portal(session: requests.Session) -> Dict:
    """只看登录页：打印跳转链、最终地址与登录表单结构，不输密码。"""
    print(f"[1/5] GET {WEBVPN_ROOT}/")
    resp = session.get(WEBVPN_ROOT + "/", timeout=20)
    print(f"      状态码: {resp.status_code}  最终地址: {resp.url}")
    for i, r in enumerate(resp.history):
        print(f"      跳转 {i}: {r.status_code} {r.url}")
    html = resp.text
    print(f"      页面长度: {len(html)} 字符")
    for keyword in ("短信", "验证码", "captcha", "Captcha", "扫码"):
        if keyword.lower() in html.lower():
            print(f"      提示: 页面含有“{keyword}”")
    parser = FormParser()
    parser.feed(html)
    print(f"      表单数: {len(parser.forms)}")
    for i, form in enumerate(parser.forms):
        names = {k: v["type"] for k, v in form["inputs"].items()}
        print(f"      表单 {i}: {form['method'].upper()} {form['action']!r} 字段: {names}")
    token = find_token(resp.url, *[r.url for r in resp.history], html)
    print(f"      地址中的代理 token: {short_token(token) if token else '未发现（登录后才有）'}")
    return {"resp": resp, "forms": parser.forms}


def pick_login_form(forms: List[Dict]) -> Optional[Dict]:
    """找带密码字段的表单；没有则返回 None。"""
    for form in forms:
        types = [v["type"] for v in form["inputs"].values()]
        if "password" in types:
            return form
    return None


def login(session: requests.Session, username: str, password: str) -> str:
    """用统一身份认证账号密码登录 WebVPN，返回登录后跳转地址里的代理 token。"""
    print(f"[2/5] GET {WEBVPN_ROOT}/ 取登录页")
    resp = session.get(WEBVPN_ROOT + "/", timeout=20)
    parser = FormParser()
    parser.feed(resp.text)
    form = pick_login_form(parser.forms)
    if form is None:
        token = find_token(resp.url)
        if token:
            print("      已是登录状态（地址里已有 token），跳过登录")
            return token
        print("      未找到密码登录表单，页面可能只剩扫码登录或已改版")
        print("      表单列表：")
        for i, f in enumerate(parser.forms):
            print(f"        表单 {i}: {f['method'].upper()} {f['action']!r}")
        sys.exit(2)

    action = form["action"] or resp.url
    login_url = requests.compat.urljoin(resp.url, action)
    payload = {}
    for name, spec in form["inputs"].items():
        if spec["type"] == "password":
            payload[name] = password
        elif name.lower() in ("username", "user", "account", "uname", "j_username"):
            payload[name] = username
        else:
            payload[name] = spec["value"]
    # 常见字段名兜底：表单里没出现标准用户名键时补上
    if not any(k.lower() in ("username", "user", "account", "uname", "j_username")
               for k in payload):
        payload["username"] = username
    print(f"[3/5] POST {login_url} （字段: {sorted(payload)}，密码不打印）")
    r2 = session.post(login_url, data=payload, timeout=20)
    print(f"      状态码: {r2.status_code}  最终地址: {r2.url}")
    text = r2.text
    if "短信" in text and "验证码" in text:
        print("      需要短信验证码：原型到此为止，请在浏览器里先完成一次验证再跑")
        sys.exit(2)
    if "captcha" in text.lower():
        print("      页面出现图形验证码：原型到此为止，requests 方式需要人工处理验证码")
        sys.exit(2)
    token = find_token(r2.url, *[h.url for h in r2.history], text)
    if not token:
        print("      登录后未发现代理 token，可能登录失败或流程已变")
        print(f"      返回页面前 300 字：{text[:300]!r}")
        sys.exit(2)
    print(f"      拿到代理 token: {short_token(token)}")
    return token


def proxied_base(token: str) -> str:
    return f"{WEBVPN_ROOT}/https/{token}{PROXIED_APP_PATH}"


def check_api(session: requests.Session, base: str, token: str) -> bool:
    """经 WebVPN 代理调 5 个只读接口，返回是否全部通过。"""
    today = date.today().isoformat()
    headers = dict(HEADERS)
    headers["Origin"] = WEBVPN_ROOT
    headers["Referer"] = f"{base}/index.do#/myAppointment"
    headers["Content-Type"] = "application/x-www-form-urlencoded; charset=UTF-8"

    def call(name: str, method: str, path: str, data=None) -> Tuple[bool, str]:
        url = base + path
        try:
            resp = session.request(method, url, data=data, headers=headers, timeout=20)
        except requests.RequestException as exc:
            print(f"  [FAIL] {name}: 请求异常 {exc}")
            return False, ""
        body = resp.content.decode("utf-8-sig", errors="replace")
        if resp.status_code != 200:
            print(f"  [FAIL] {name}: HTTP {resp.status_code} {html_title(body)!r}")
            return False, ""
        if body.lstrip().lower().startswith(("<!doctype html", "<html")) or "authserver/login" in resp.url:
            print(f"  [FAIL] {name}: 返回了登录页，会话未生效")
            return False, ""
        try:
            data_json = json.loads(body)
        except json.JSONDecodeError:
            print(f"  [FAIL] {name}: 返回非 JSON {body[:150]!r}")
            return False, ""
        code = str(data_json.get("code"))
        ok = code == "0"
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}: code={code} {str(data_json)[:200]}")
        return ok, body

    print("[4/5] 经代理调只读接口（不预约、不取消）")
    results = []

    ok, body = call("楼层 getFloorData", "POST", "/modules/myAppointment/getFloorData.do")
    results.append(ok)
    place_wid = ""
    floor_num = ""
    if ok:
        try:
            rows = json.loads(body)["datas"]["getFloorData"]["rows"]
            if rows:
                place_wid = rows[0].get("PLACE_WID", "")
                floor_num = rows[0].get("FLOOR_NUM", "")
                print(f"        取到 PLACE_WID={place_wid!r} FLOOR_NUM={floor_num!r}（共 {len(rows)} 层）")
        except (KeyError, TypeError, json.JSONDecodeError):
            print("        楼层数据解析失败，后续接口跳过 PLACE_WID 依赖项")

    if place_wid:
        payload = {
            "PLACE_WID": place_wid, "PLACE_WID1": place_wid,
            "BEGINNING_DATE": f"{today} 08:00", "BEGINNING_DATE1": f"{today} 08:00",
            "ENDING_DATE": f"{today} 09:59", "ENDING_DATE1": f"{today} 09:59",
        }
        ok, _ = call("分区 getLimitFloorData", "POST",
                     "/modules/myAppointment/getLimitFloorData.do", data=payload)
        results.append(ok)

        payload = {"formData": json.dumps({
            "BEGINNING_DATE": f"{today} 08:00", "ENDING_DATE": f"{today} 09:59",
            "PLACE_WID": place_wid, "FLOOR_NUM": floor_num,
        })}
        ok, _ = call("座位 getApplySeatDetailNew", "POST",
                     "/api/getApplySeatDetailNew.do", data=payload)
        results.append(ok)

    ok, _ = call("我的预约 getMyAppointmentRecord", "POST",
                 "/modules/myAppointment/getMyAppointmentRecord.do",
                 data={"querySetting": json.dumps([{
                     "name": "APPLY_DATE", "caption": "预约日期", "linkOpt": "AND",
                     "builderList": "cbl_String", "builder": "equal", "value": today,
                 }]), "pageSize": "10", "pageNumber": "1"})
    results.append(ok)

    ok, _ = call("违章 getViolated", "GET", "/api/getViolated.do")
    results.append(ok)

    print("[5/5] 汇总")
    passed = sum(1 for r in results if r)
    print(f"      通过 {passed}/{len(results)} 个接口")
    return all(results)


def main() -> int:
    ap = argparse.ArgumentParser(description="WebVPN 模式只读验证原型")
    ap.add_argument("--probe-portal", action="store_true",
                    help="只看登录页结构，不登录、不调接口")
    args = ap.parse_args()

    session = requests.Session()
    session.headers.update({"User-Agent": HEADERS["User-Agent"]})

    try:
        if args.probe_portal:
            probe_portal(session)
            return 0

        username = input("学号: ").strip()
        password = getpass.getpass("密码（输入不回显、不保存、不打印）: ")
        if not username or not password:
            print("账号或密码为空，退出")
            return 2
        token = login(session, username, password)
        base = proxied_base(token)
        print(f"      代理后 BASE_URL: {WEBVPN_ROOT}/https/{short_token(token)}{PROXIED_APP_PATH}")
        ok = check_api(session, base, token)
    except requests.RequestException as exc:
        print(f"网络错误：连不上 WebVPN 门户 ({exc})")
        print("请检查本机网络；若在有出口代理的环境里跑，确认代理放行 webvpn3.hebau.edu.cn")
        return 1
    print("结论：WebVPN + requests 方式 " + ("全部调通 ✅" if ok else "有接口未通 ❌"))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
