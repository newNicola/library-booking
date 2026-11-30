"""服务端学号密码登录：经 WebVPN 走统一身份认证（CAS）拿 ehall 会话。

流程（2026-11-30 对线上登录页实测，见 docs/web-migration-plan.md 阶段 2）：
1. GET https://webvpn3.hebau.edu.cn/ -> 跳到 /https/<token>/authserver/login
2. 登录页有 4 个表单；密码登录用 cllt=userNameLogin 的表单：
   username + passwordText + captcha + 隐藏字段（execution/lt/_eventId/...）
3. 密码不直接提交：页面 JS 把 passwordText 用 AES 加密后放进隐藏字段 password
   （saltPassword），密钥是页面里的 pwdEncryptSalt（每页不同）；算法是
   encrypt.js 的 encryptAES，Python 复刻见 encrypt_password：
   AES-128-CBC-PKCS7，key = salt UTF-8，iv = 随机 16 字符，
   明文 = 64 随机字符 + 密码，输出 base64。
4. 验证码：captchaSwitch=1，基本每次都要；图片 GET {cas}/getCaptcha.htl?<ts>；
   是否需要可先查 {cas}/checkNeedCaptcha.htl?username=X -> {"isNeed": bool}。
5. 短信：新设备/新 IP 时 CAS 可能在密码通过后要求短信验证码；发送接口
   POST {cas}/dynamicCode/getDynamicCode.htl，mobile = encryptPassword(学号,
   DEFAULT_SALT="rjBFAaHsNkKAhpoi")，captcha = 图形验证码；提交时 dynamicCode
   字段带上收到的短信码。
6. 成功后地址里出现代理 token；再打开座位应用页建立子系统会话，收 webvpn3
   域名 Cookie，即为 ehall 会话。

密码只在内存里走：登录尝试对象持有 requests.Session 与表单状态，密码在
加密提交后立即从内存清除；任何日志、异常信息里都不出现密码与 Cookie。
登录尝试只在内存里存 5 分钟，过期即丢弃，不落盘。
"""

import base64
import logging
import re
import secrets
import time
from datetime import datetime, timedelta
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple

import requests
from cryptography.hazmat.primitives import padding as sym_padding
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

log = logging.getLogger(__name__)

WEBVPN_ROOT = "https://webvpn3.hebau.edu.cn"
# 与 lib/api_client.py 的 WEBVPN_TOKEN_RE 同源：token 是目标地址的十六进制编码
TOKEN_RE = re.compile(r"/https/([0-9a-f]{32,})/")
PROXIED_APP_PATH = "/qljfwapp/sys/lwAppointmentPublicPlace"
DEFAULT_SALT = "rjBFAaHsNkKAhpoi"  # 短信验证码接口加密学号用的固定盐（登录页 JS）
ATTEMPT_TTL = timedelta(minutes=5)

_AES_ALPHABET = "ABCDEFGHJKMNPQRSTWXYZabcdefhijkmnprstwxyz2345678"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36"
    ),
}


def _random_string(n: int) -> str:
    return "".join(secrets.choice(_AES_ALPHABET) for _ in range(n))


def encrypt_password(plain: str, salt: str) -> str:
    """复刻登录页 encrypt.js 的 encryptAES。

    AES-128-CBC-PKCS7，key = salt UTF-8（16 字节），iv = 随机 16 字符，
    明文 = 64 随机字符 + 原文，输出 base64。服务端用页面下发的盐解密后
    去掉前 64 字符即得原文；每次加密结果都不同是正常的。
    """
    if not salt:
        return plain
    key = salt.strip().encode()
    iv = _random_string(16).encode()
    data = (_random_string(64) + plain).encode()
    padder = sym_padding.PKCS7(128).padder()
    padded = padder.update(data) + padder.finalize()
    cipher = Cipher(algorithms.AES(key), modes.CBC(iv))
    encryptor = cipher.encryptor()
    return base64.b64encode(encryptor.update(padded) + encryptor.finalize()).decode()


class _FormParser(HTMLParser):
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


def _find_token(*texts: str) -> Optional[str]:
    for text in texts:
        if not text:
            continue
        m = TOKEN_RE.search(text)
        if m:
            return m.group(1)
    return None


def _extract_error_message(html: str) -> str:
    """从登录返回页里提一句人能看懂的错误原因，提不到就返回通用文案。"""
    text = re.sub(r"<script[\s\S]*?</script>", " ", html or "")
    text = re.sub(r"<style[\s\S]*?</style>", " ", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text)
    for keyword in ("用户名或密码", "密码错误", "验证码错误", "验证码不正确",
                    "账号被锁定", "锁定", "过期", "用户名不存在", "登录失败"):
        i = text.find(keyword)
        if i >= 0:
            return text[max(0, i - 20):i + 60].strip()
    return ""


class LoginAttempt:
    """一次在途的密码登录：持有 requests 会话与表单状态，只活 5 分钟。"""

    def __init__(self, user_id: str) -> None:
        self.attempt_id = secrets.token_urlsafe(24)
        self.user_id = user_id
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.login_url = ""
        self.cas_base = ""
        self.form: Dict = {}
        self.password = ""  # 明文只在加密提交前短暂持有，随后立即清空
        self.created_at = datetime.now()
        self.stage = "captcha"  # captcha -> sms -> done

    def expired(self) -> bool:
        return datetime.now() - self.created_at > ATTEMPT_TTL

    def captcha_image(self) -> str:
        """取一张新的图形验证码，返回 data URL（JPEG base64）。"""
        url = f"{self.cas_base}/getCaptcha.htl?{int(time.time() * 1000)}"
        resp = self.session.get(url, timeout=15)
        resp.raise_for_status()
        return "data:image/jpeg;base64," + base64.b64encode(resp.content).decode()


_ATTEMPTS: Dict[str, LoginAttempt] = {}


def get_attempt(attempt_id: str) -> Optional[LoginAttempt]:
    attempt = _ATTEMPTS.get(attempt_id or "")
    if attempt is None or attempt.expired():
        _ATTEMPTS.pop(attempt_id or "", None)
        return None
    return attempt


def _drop_attempt(attempt_id: str) -> None:
    attempt = _ATTEMPTS.pop(attempt_id, None)
    if attempt is not None:
        attempt.password = ""


def _load_login_page(attempt: LoginAttempt) -> None:
    resp = attempt.session.get(WEBVPN_ROOT + "/", timeout=20)
    resp.raise_for_status()
    attempt.login_url = resp.url
    attempt.cas_base = resp.url.split("/login")[0]
    parser = _FormParser()
    parser.feed(resp.text)
    form = None
    for candidate in parser.forms:
        inputs = candidate["inputs"]
        if inputs.get("cllt", {}).get("value") == "userNameLogin":
            form = candidate
            break
    if form is None:
        for candidate in parser.forms:
            if any(v["type"] == "password" for v in candidate["inputs"].values()):
                form = candidate
                break
    if form is None:
        token = _find_token(resp.url, resp.text)
        if token:
            raise RuntimeError("当前会话已登录，无需重复登录。")
        raise RuntimeError("未找到密码登录表单，统一身份认证页面可能已改版。")
    attempt.form = form


def _needs_captcha(attempt: LoginAttempt) -> bool:
    try:
        resp = attempt.session.get(
            f"{attempt.cas_base}/checkNeedCaptcha.htl",
            params={"username": attempt.user_id}, timeout=15,
        )
        return bool(resp.json().get("isNeed", True))
    except Exception:
        return True


def _password_payload(attempt: LoginAttempt, captcha: str) -> Dict[str, str]:
    """拼密码登录表单：密码加密后放进隐藏字段 password，原文立即清除。"""
    salt = ""
    for name, spec in attempt.form["inputs"].items():
        if name == "pwdEncryptSalt":
            salt = spec["value"]
    encrypted = encrypt_password(attempt.password, salt)
    attempt.password = ""
    payload: Dict[str, str] = {}
    for name, spec in attempt.form["inputs"].items():
        if name == "password":
            payload[name] = encrypted
        elif spec["type"] == "password":
            continue  # passwordText 提交时被 JS 禁用，不进表单
        elif name.lower() in ("username", "user", "account", "uname", "j_username"):
            payload[name] = attempt.user_id
        elif name == "captcha":
            payload[name] = captcha or ""
        elif name == "rememberMe":
            payload[name] = "true"
        else:
            payload[name] = spec["value"]
    if "username" not in payload:
        payload["username"] = attempt.user_id
    return payload


def _classify_login_response(attempt: LoginAttempt, resp: requests.Response) -> Dict:
    """判断一次登录 POST 的结果：成功 / 要短信 / 验证码错 / 账号密码错。"""
    token = _find_token(resp.url, *[h.url for h in resp.history], resp.text)
    if token and "authserver/login" not in resp.url:
        return {"status": "ok", "token": token}
    text = resp.text or ""
    if "短信验证码已发送" in text or "dynamicLogin" in text and "selected_underline" in text:
        return {"status": "need_sms", "attempt_id": attempt.attempt_id}
    message = _extract_error_message(text)
    if message:
        return {"status": "error", "message": message}
    if "captcha" in text.lower() or "验证码" in text:
        return {"status": "need_captcha", "attempt_id": attempt.attempt_id,
                "message": "图形验证码错误或已过期，请重新输入。"}
    return {"status": "error", "message": "登录未成功，请检查学号、密码与验证码后重试。"}


def refresh_captcha(attempt_id: str) -> Dict:
    """给一次在途登录换一张新的图形验证码（验证码是一次性的）。"""
    attempt = get_attempt(attempt_id)
    if attempt is None:
        return {"status": "error", "message": "登录已过期，请重新开始登录。"}
    try:
        return {"status": "ok", "captcha_image": attempt.captcha_image()}
    except Exception as exc:
        return {"status": "error", "message": f"获取验证码失败：{exc}"}


def start_login(user_id: str, password: str) -> Dict:
    """开始一次密码登录：拉登录页，判断是否需要验证码。

    返回 need_captcha（带验证码图）或直接进入提交（极少数免验证码时）。
    密码只在尝试对象里短暂持有。
    """
    attempt = LoginAttempt(user_id)
    attempt.password = password
    _ATTEMPTS[attempt.attempt_id] = attempt
    try:
        _load_login_page(attempt)
    except Exception:
        _drop_attempt(attempt.attempt_id)
        raise
    if _needs_captcha(attempt):
        return {
            "status": "need_captcha",
            "attempt_id": attempt.attempt_id,
            "captcha_image": attempt.captcha_image(),
        }
    return submit_password(attempt.attempt_id, "")


def submit_password(attempt_id: str, captcha: str) -> Dict:
    """提交学号 + 密码（+ 图形验证码），返回 ok / need_sms / need_captcha / error。"""
    attempt = get_attempt(attempt_id)
    if attempt is None:
        return {"status": "error", "message": "登录已过期，请重新开始登录。"}
    payload = _password_payload(attempt, captcha)
    login_url = requests.compat.urljoin(attempt.login_url, attempt.form["action"] or attempt.login_url)
    try:
        resp = attempt.session.post(login_url, data=payload, timeout=20)
        resp.raise_for_status()
    except requests.RequestException as exc:
        return {"status": "error", "message": f"连接统一身份认证失败：{exc}"}
    result = _classify_login_response(attempt, resp)
    if result["status"] in ("need_captcha", "need_sms"):
        # 图形验证码是一次性的：进入下一步前给前端一张新的（短信发送也要用它）
        try:
            result["captcha_image"] = attempt.captcha_image()
        except Exception:
            pass
    if result["status"] == "ok":
        try:
            result["session"] = _finalize_session(
                attempt.session, result.pop("token"), attempt.user_id)
        except Exception as exc:
            _drop_attempt(attempt.attempt_id)
            return {"status": "error", "message": f"登录成功但建立座位会话失败：{exc}"}
        _drop_attempt(attempt.attempt_id)
    return result


def send_sms_code(attempt_id: str, captcha: str) -> Dict:
    """向学号绑定的手机发送短信验证码（需先过一次图形验证码）。"""
    attempt = get_attempt(attempt_id)
    if attempt is None:
        return {"status": "error", "message": "登录已过期，请重新开始登录。"}
    mobile = encrypt_password(attempt.user_id, DEFAULT_SALT)
    try:
        resp = attempt.session.post(
            f"{attempt.cas_base}/dynamicCode/getDynamicCode.htl",
            data={"mobile": mobile, "captcha": captcha or ""}, timeout=20,
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        return {"status": "error", "message": f"发送短信验证码失败：{exc}"}
    try:
        data = resp.json()
    except ValueError:
        return {"status": "error", "message": "发送短信验证码失败：服务端返回异常。"}
    if data.get("success") or data.get("code") in ("0", 0) or data.get("status") == "ok":
        return {"status": "ok", "message": "短信验证码已发送，请查收。"}
    message = data.get("msg") or data.get("message") or "发送短信验证码失败，请重试。"
    return {"status": "error", "message": str(message)}


def submit_sms_code(attempt_id: str, code: str) -> Dict:
    """提交短信验证码完成登录。"""
    attempt = get_attempt(attempt_id)
    if attempt is None:
        return {"status": "error", "message": "登录已过期，请重新开始登录。"}
    try:
        resp = attempt.session.get(WEBVPN_ROOT + "/", timeout=20)
        resp.raise_for_status()
    except requests.RequestException as exc:
        return {"status": "error", "message": f"连接统一身份认证失败：{exc}"}
    parser = _FormParser()
    parser.feed(resp.text)
    form = None
    for candidate in parser.forms:
        if candidate["inputs"].get("cllt", {}).get("value") == "dynamicLogin":
            form = candidate
            break
    if form is None:
        return {"status": "error", "message": "未找到短信验证码登录表单，页面可能已改版。"}
    payload: Dict[str, str] = {}
    for name, spec in form["inputs"].items():
        if name == "dynamicCode":
            payload[name] = code or ""
        elif name.lower() in ("username", "user", "account", "uname", "j_username"):
            payload[name] = attempt.user_id
        elif name == "captcha":
            payload[name] = ""
        else:
            payload[name] = spec["value"]
    login_url = requests.compat.urljoin(resp.url, form["action"] or resp.url)
    try:
        resp = attempt.session.post(login_url, data=payload, timeout=20)
        resp.raise_for_status()
    except requests.RequestException as exc:
        return {"status": "error", "message": f"连接统一身份认证失败：{exc}"}
    result = _classify_login_response(attempt, resp)
    if result["status"] in ("need_captcha", "need_sms"):
        try:
            result["captcha_image"] = attempt.captcha_image()
        except Exception:
            pass
    if result["status"] == "ok":
        try:
            result["session"] = _finalize_session(
                attempt.session, result.pop("token"), attempt.user_id)
        except Exception as exc:
            _drop_attempt(attempt.attempt_id)
            return {"status": "error", "message": f"登录成功但建立座位会话失败：{exc}"}
        _drop_attempt(attempt.attempt_id)
    return result


def _extract_profile(portal_html: str, user_id: str) -> Dict:
    """从门户页尽力提姓名（个人中心常显示“姓名 · 学号”）；提不到留空，
    预约时前端再请用户补填一次并写回会话。"""
    name = ""
    for pattern in (
        r'"userName"\s*:\s*"([^"]+)"',
        r'"realName"\s*:\s*"([^"]+)"',
        r'"name"\s*:\s*"([^"]+)"',
    ):
        m = re.search(pattern, portal_html or "")
        if m:
            name = m.group(1).strip()
            break
    if not name and user_id:
        m = re.search(
            r"([\u4e00-\u9fa5]{2,6})\s*[·•]\s*" + re.escape(user_id),
            portal_html or "",
        )
        if m:
            name = m.group(1)
    return {"USER_ID": user_id, "USER_NAME": name, "DEPT_NAME": ""}


def _finalize_session(session: requests.Session, portal_token: str, user_id: str = "") -> Dict:
    """登录成功后：打开座位应用页建立子系统会话，收 webvpn3 Cookie。

    返回可入库的会话数据：Cookie（JSON 列表）、座位应用代理 token、模式。
    """
    portal_url = f"{WEBVPN_ROOT}/https/{portal_token}/defaulta/index.html#/"
    resp = session.get(portal_url, timeout=20)
    resp.raise_for_status()
    ehall_token = _find_token(resp.text)
    if not ehall_token:
        # 门户页可能不直接含链接时，再试一次座位应用入口页
        raise RuntimeError("登录成功，但未在门户页找到座位预约入口。")
    app_url = f"{WEBVPN_ROOT}/https/{ehall_token}{PROXIED_APP_PATH}/index.do"
    resp = session.get(app_url, timeout=20)
    resp.raise_for_status()
    if "东校区数字化图书馆" not in resp.text and "数字化图书馆" not in resp.text:
        log.warning("seat app page did not contain library name; cookies may be incomplete")
    cookies = [
        {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
        for c in session.cookies
        if "webvpn3.hebau.edu.cn" in (c.domain or "")
    ]
    if not cookies:
        raise RuntimeError("登录成功，但未取到 WebVPN 会话 Cookie。")
    return {
        "cookies": cookies,
        "webvpn_token": ehall_token,
        "network_mode": "webvpn",
        "base_url": f"{WEBVPN_ROOT}/https/{ehall_token}{PROXIED_APP_PATH}",
        "profile": _extract_profile(resp.text, user_id),
    }
