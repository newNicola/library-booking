"""服务端学号密码登录：走统一身份认证（CAS）拿 ehall 会话。

两种网络模式（server/config.py 的 SERVER_NETWORK_MODE 切换，默认 direct）：
- direct（默认）：像校内一样直连 CAS（https://cas.hebau.edu.cn）登录，
  再直连 ehall（https://ehall.hebau.edu.cn）建立座位会话。2026-11-30
  实测：服务器 IP 被学校 WebVPN 网关 403 拦截，直连 CAS 返回 200。
- webvpn：经 WebVPN（https://webvpn3.hebau.edu.cn）代理访问 CAS 与 ehall，
  Cookie 落在 webvpn3 域名下；服务器 IP 被拦时不可用，作回退保留。

流程（2026-11-30 对线上登录页实测，见 docs/web-migration-plan.md 阶段 2；
直连模式的登录页表单与 WebVPN 代理页完全一致，同日实测核对过）：
1. GET 登录页（direct：CAS 直连地址 + service 参数；webvpn：
   https://webvpn3.hebau.edu.cn/ -> 跳到 /https/<token>/authserver/login）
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
6. 成功后建立座位会话：direct 模式直接打开 ehall 座位应用页，收
   ehall.hebau.edu.cn 域名 Cookie；webvpn 模式先打开门户页取座位应用的
   代理 token，再打开代理后的座位应用页，收 webvpn3 域名 Cookie。
7. 扫码登录（2026-11-30 接入，绕过密码与图形验证码）：登录页另有
   cllt=qrLogin 的表单（#qrLoginForm），字段为 lt/uuid/cllt/dllt/
   execution/_eventId/rmShown；流程复刻 qrcode.js：
   GET {cas}/qrCode/getToken?ts=<ms>&uuid=<当前uuid，首次为空> 取 token，
   GET {cas}/qrCode/getCode?uuid=<token> 取二维码图，
   每秒轮询 GET {cas}/qrCode/getStatus.htl?ts=<ms>&uuid=<token>：
   1=已扫码并确认（随即提交表单）、2=已扫码待手机确认、3=已失效；
   提交地址是 {cas}/login?display=qrLogin&service=<service>。
   学号在登录成功后从座位应用页尽力提取（提不到时前端请用户补填一次）。
8. 扫码后的多因子认证（MFA，2026-11-30 接入）：服务器是云 IP，CAS
   常把登录判为“非可信客户端”，扫码提交后跳到 reAuthCheck/
   reAuthLoginView.do 要求二次验证（默认方式是今日校园验证码）。
   二步验证只在明确落到该页时才触发（条件触发，直接到 ehall 的登录
   不走短信）。短信这路复刻 reAuth.js：先 POST
   /reAuthCheck/changeReAuthType.do 切到短信（type=3），再 POST
   /dynamicCode/getDynamicCodeByReauth.do 发短信
   （userName=学号，authCodeTypeName=reAuthDynamicCodeType，无需图形
   验证码），最后 POST /reAuthCheck/reAuthSubmit.do 提交短信码
   （service/reAuthType/isMultifactor/dynamicCode/skipTmpReAuth=false，
   仅本次登录），成功后 GET /authserver/login?service=... 跟随跳转
   到 ehall，再复用 _classify_login_response + _finalize_session。
   注意这与 dynamicLogin 的短信登录（getDynamicCode.htl）不是同一流程，
   不要混用。reAuth 页结构见 /tmp/reauth_*.html（诊断时落盘）。

上游错误与凭证错误是两回事：网络异常、上游 403、页面改版、建会话失败
都属于上游错误（UpstreamError），函数返回 {"status": "error",
"upstream_error": True, ...}，调用方不把这类失败计入登录限流；
只有 CAS 明确说账号密码/验证码不对时，才是真实的凭证失败。

密码只在内存里走：登录尝试对象持有 requests.Session 与表单状态，密码在
加密提交后立即从内存清除；任何日志、异常信息里都不出现密码与 Cookie。
登录尝试只在内存里存 5 分钟，过期即丢弃，不落盘。
扫码登录不涉及密码：扫码尝试只持有会话与二维码 token，同样 5 分钟过期。
"""

import base64
import hashlib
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
# 直连模式：CAS 与 ehall 的直连地址（与桌面版校园网模式同源）。
CAS_ROOT = "https://cas.hebau.edu.cn"
# 直连登录页 service 参数与桌面版 lib/gui.py 的 _LOGIN_URL 一致（校内已验证）。
DIRECT_LOGIN_URL = (
    "https://cas.hebau.edu.cn/authserver/login"
    "?service=https%3A%2F%2Fehall.hebau.edu.cn%2Flogin"
    "%3FportalService%3Dhttps%253A%252F%252Fehall.hebau.edu.cn%252Findex.html%2523%252F"
)
EHALL_ROOT = "https://ehall.hebau.edu.cn"
EHALL_APP_PATH = "/qljfwapp/sys/lwAppointmentPublicPlace"
EHALL_APP_URL = f"{EHALL_ROOT}{EHALL_APP_PATH}/index.do"
EHALL_APP_BASE = f"{EHALL_ROOT}{EHALL_APP_PATH}"
NETWORK_MODES = ("direct", "webvpn")


def resolve_mode(explicit: Optional[str] = None) -> str:
    """确定本次登录用的网络模式：显式传入优先，否则读服务端配置，默认 direct。"""
    if explicit in NETWORK_MODES:
        return explicit
    try:
        from . import config as _config

        mode = str(getattr(_config, "SERVER_NETWORK_MODE", "direct") or "direct").strip().lower()
    except Exception:
        mode = "direct"
    return mode if mode in NETWORK_MODES else "direct"


class UpstreamError(Exception):
    """上游（CAS/WebVPN/ehall）网络或页面异常，非凭证错误。

    调用方收到这类错误时应向用户说明上游原因，且不计入登录限流。
    """


def _friendly_message(exc: Exception, what: str = "连接学校统一身份认证") -> str:
    """把 requests 异常翻译成用户能看懂的一句话，不带原始异常文本。"""
    if isinstance(exc, requests.HTTPError):
        status = exc.response.status_code if exc.response is not None else None
        if status == 403:
            return "学校网关拒绝了服务器的访问（403），请稍后重试"
        if status:
            return f"学校统一身份认证返回异常（HTTP {status}），请稍后重试"
        return f"{what}失败，请稍后重试"
    if isinstance(exc, requests.Timeout):
        return f"{what}超时，请稍后重试"
    if isinstance(exc, requests.ConnectionError):
        return f"{what}失败，请检查网络后重试"
    return f"{what}失败，请稍后重试"
# 与 lib/api_client.py 的 WEBVPN_TOKEN_RE 同源：token 是目标地址的十六进制编码
TOKEN_RE = re.compile(r"/https/([0-9a-f]{32,})/")
PROXIED_APP_PATH = "/qljfwapp/sys/lwAppointmentPublicPlace"
DEFAULT_SALT = "rjBFAaHsNkKAhpoi"  # 短信验证码接口加密学号用的固定盐（登录页 JS）
ATTEMPT_TTL = timedelta(minutes=5)
# 扫码尝试的 TTL（10 分钟）：扫码 + 等短信码比密码登录耗时更久；扫码尝试
# 不持有密码，且 CAS 侧的二维码 token 自有过期时间，放宽 TTL 不扩大风险。
QR_ATTEMPT_TTL = timedelta(minutes=10)
# reAuth 多因子认证：短信验证码在 reAuth.js 里的类型号与短信接口的类别名。
REAUTH_TYPE_SMS = "3"
REAUTH_SMS_CODE_TYPE = "reAuthDynamicCodeType"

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

    def __init__(self, user_id: str, mode: str = "direct") -> None:
        self.attempt_id = secrets.token_urlsafe(24)
        self.user_id = user_id
        self.mode = resolve_mode(mode)
        self.session = requests.Session()
        self.session.headers.update(HEADERS)
        self.login_url = ""
        self.cas_base = ""
        self.form: Dict = {}
        self.password = ""  # 明文在 attempt 存活期间持有，结束时清空（见 _drop_attempt / get_attempt）
        self.created_at = datetime.now()
        self.ttl = ATTEMPT_TTL
        self.stage = "captcha"  # captcha -> sms -> done
        # 扫码登录用：qrLogin 表单、当前二维码 token、登录成功后暂存的会话
        #（学号提不到时，等前端补填学号后再完成登录）。
        self.qr_form: Dict = {}
        self.qr_uuid = ""
        self.qr_session: Optional[Dict] = None
        # 扫码后的多因子认证（reAuth）：页里解析到的参数、可选方式、当前方式。
        self.reauth_params: Dict = {}
        self.reauth_types: List[Dict] = []
        self.reauth_type = ""

    @property
    def direct(self) -> bool:
        return self.mode == "direct"

    def expired(self) -> bool:
        return datetime.now() - self.created_at > self.ttl

    def captcha_image(self) -> str:
        """取一张新的图形验证码，返回 data URL（JPEG base64）。"""
        url = f"{self.cas_base}/getCaptcha.htl?{int(time.time() * 1000)}"
        try:
            resp = self.session.get(url, timeout=15)
            resp.raise_for_status()
        except requests.RequestException as exc:
            raise UpstreamError(_friendly_message(exc, "获取图形验证码")) from exc
        return "data:image/jpeg;base64," + base64.b64encode(resp.content).decode()


_ATTEMPTS: Dict[str, LoginAttempt] = {}


def get_attempt(attempt_id: str) -> Optional[LoginAttempt]:
    attempt = _ATTEMPTS.get(attempt_id or "")
    if attempt is None or attempt.expired():
        old = _ATTEMPTS.pop(attempt_id or "", None)
        if old is not None:
            old.password = ""
        return None
    return attempt


def _drop_attempt(attempt_id: str) -> None:
    attempt = _ATTEMPTS.pop(attempt_id, None)
    if attempt is not None:
        attempt.password = ""


def _load_login_page(attempt: LoginAttempt) -> None:
    """拉登录页并解析密码表单。direct 模式直连 CAS，webvpn 模式走 WebVPN 根。

    上游网络错误与页面结构变化都抛 UpstreamError（非凭证错误）。
    """
    url = DIRECT_LOGIN_URL if attempt.direct else WEBVPN_ROOT + "/"
    try:
        resp = attempt.session.get(url, timeout=20)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise UpstreamError(_friendly_message(exc)) from exc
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
            raise UpstreamError("当前会话已登录，无需重复登录。")
        raise UpstreamError("未找到密码登录表单，统一身份认证页面可能已改版。")
    attempt.form = form
    # 扫码登录表单一并留下（cllt=qrLogin）；没有也不影响密码登录。
    for candidate in parser.forms:
        if candidate["inputs"].get("cllt", {}).get("value") == "qrLogin":
            attempt.qr_form = candidate
            break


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
    # 注意：不要在这里清空明文密码。验证码错/密码错都会回 need_captcha，
    # 用户要在同一次 attempt 里换一张验证码重试；一旦清空，重试提交的是
    # 空密码的加密值，会永远登录失败（2026-11-30 用户实测的无限循环）。
    # 密码只在 attempt 结束时清空：_drop_attempt（成功/上游错误）与
    # get_attempt 丢弃过期 attempt 时；attempt 最多存活 5 分钟。
    encrypted = encrypt_password(attempt.password, salt)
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
    """判断一次登录 POST 的结果：成功 / 要短信 / 验证码错 / 账号密码错。

    成功判定：webvpn 模式看地址里是否出现代理 token 且已离开登录页；
    direct 模式看最终地址是否已是 ehall（CAS 登录成功后带 ticket 跳回
    ehall 校验，requests 跟随跳转，终点即 ehall 门户/首页）。
    """
    if attempt.direct:
        # 必须是真的到了 ehall（host 判断），不能只在 URL 里出现 ehall 字样：
        # 扫码提交后 CAS 可能跳到 reAuthCheck/reAuthLoginView.do，其 query
        # 里带 ehall 地址，旧的子串判断会误判为登录成功（2026-11-30 实测）。
        try:
            from urllib.parse import urlparse

            host = urlparse(resp.url or "").netloc
        except Exception:
            host = ""
        if host == "ehall.hebau.edu.cn" and "authserver/login" not in resp.url:
            return {"status": "ok"}
    else:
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
                "message": "验证码错误或已过期，请重新输入；如果反复失败，也请检查密码是否输对。"}
    return {"status": "error", "message": "登录未成功，请检查学号、密码与验证码后重试。"}


def refresh_captcha(attempt_id: str) -> Dict:
    """给一次在途登录换一张新的图形验证码（验证码是一次性的）。"""
    attempt = get_attempt(attempt_id)
    if attempt is None:
        return {"status": "error", "message": "登录已过期，请重新开始登录。",
                "upstream_error": True}
    try:
        return {"status": "ok", "captcha_image": attempt.captcha_image()}
    except UpstreamError as exc:
        return {"status": "error", "message": str(exc), "upstream_error": True}
    except Exception:
        return {"status": "error", "message": "获取验证码失败，请稍后重试。",
                "upstream_error": True}


def start_login(user_id: str, password: str, mode: Optional[str] = None) -> Dict:
    """开始一次密码登录：拉登录页，判断是否需要验证码。

    返回 need_captcha（带验证码图）或直接进入提交（极少数免验证码时）。
    密码只在尝试对象里短暂持有。上游错误返回 error + upstream_error，
    不抛异常、不计入限流。
    """
    attempt = LoginAttempt(user_id, resolve_mode(mode))
    attempt.password = password
    _ATTEMPTS[attempt.attempt_id] = attempt
    try:
        _load_login_page(attempt)
    except UpstreamError as exc:
        _drop_attempt(attempt.attempt_id)
        return {"status": "error", "message": str(exc), "upstream_error": True}
    try:
        if _needs_captcha(attempt):
            return {
                "status": "need_captcha",
                "attempt_id": attempt.attempt_id,
                "captcha_image": attempt.captcha_image(),
            }
    except UpstreamError as exc:
        _drop_attempt(attempt.attempt_id)
        return {"status": "error", "message": str(exc), "upstream_error": True}
    return submit_password(attempt.attempt_id, "")


def submit_password(attempt_id: str, captcha: str) -> Dict:
    """提交学号 + 密码（+ 图形验证码），返回 ok / need_sms / need_captcha / error。

    上游网络错误返回 error + upstream_error（不计入限流）；只有 CAS 明确
    说账号密码/验证码不对时，才是计入限流的凭证失败。
    """
    attempt = get_attempt(attempt_id)
    if attempt is None:
        return {"status": "error", "message": "登录已过期，请重新开始登录。",
                "upstream_error": True}
    payload = _password_payload(attempt, captcha)
    login_url = requests.compat.urljoin(attempt.login_url, attempt.form["action"] or attempt.login_url)
    try:
        resp = attempt.session.post(login_url, data=payload, timeout=20)
        resp.raise_for_status()
    except requests.RequestException as exc:
        return {"status": "error", "message": _friendly_message(exc),
                "upstream_error": True}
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
                attempt.session, result.pop("token", None), attempt.user_id, attempt.mode)
        except UpstreamError as exc:
            _drop_attempt(attempt.attempt_id)
            return {"status": "error", "message": str(exc), "upstream_error": True}
        except Exception:
            _drop_attempt(attempt.attempt_id)
            return {"status": "error", "message": "登录成功但建立座位会话失败，请稍后重试。",
                    "upstream_error": True}
        _drop_attempt(attempt.attempt_id)
    return result


def send_sms_code(attempt_id: str, captcha: str) -> Dict:
    """向学号绑定的手机发送短信验证码（需先过一次图形验证码）。"""
    attempt = get_attempt(attempt_id)
    if attempt is None:
        return {"status": "error", "message": "登录已过期，请重新开始登录。",
                "upstream_error": True}
    mobile = encrypt_password(attempt.user_id, DEFAULT_SALT)
    try:
        resp = attempt.session.post(
            f"{attempt.cas_base}/dynamicCode/getDynamicCode.htl",
            data={"mobile": mobile, "captcha": captcha or ""}, timeout=20,
        )
        resp.raise_for_status()
    except requests.RequestException as exc:
        return {"status": "error", "message": _friendly_message(exc, "发送短信验证码"),
                "upstream_error": True}
    try:
        data = resp.json()
    except ValueError:
        return {"status": "error", "message": "发送短信验证码失败：服务端返回异常。",
                "upstream_error": True}
    if data.get("success") or data.get("code") in ("0", 0) or data.get("status") == "ok":
        return {"status": "ok", "message": "短信验证码已发送，请查收。"}
    message = data.get("msg") or data.get("message") or "发送短信验证码失败，请重试。"
    return {"status": "error", "message": str(message)}


def submit_sms_code(attempt_id: str, code: str) -> Dict:
    """提交短信验证码完成登录。"""
    attempt = get_attempt(attempt_id)
    if attempt is None:
        return {"status": "error", "message": "登录已过期，请重新开始登录。",
                "upstream_error": True}
    try:
        resp = attempt.session.get(
            DIRECT_LOGIN_URL if attempt.direct else WEBVPN_ROOT + "/", timeout=20)
        resp.raise_for_status()
    except requests.RequestException as exc:
        return {"status": "error", "message": _friendly_message(exc),
                "upstream_error": True}
    parser = _FormParser()
    parser.feed(resp.text)
    form = None
    for candidate in parser.forms:
        if candidate["inputs"].get("cllt", {}).get("value") == "dynamicLogin":
            form = candidate
            break
    if form is None:
        return {"status": "error", "message": "未找到短信验证码登录表单，页面可能已改版。",
                "upstream_error": True}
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
        return {"status": "error", "message": _friendly_message(exc),
                "upstream_error": True}
    result = _classify_login_response(attempt, resp)
    if result["status"] in ("need_captcha", "need_sms"):
        try:
            result["captcha_image"] = attempt.captcha_image()
        except Exception:
            pass
    if result["status"] == "ok":
        try:
            result["session"] = _finalize_session(
                attempt.session, result.pop("token", None), attempt.user_id, attempt.mode)
        except UpstreamError as exc:
            _drop_attempt(attempt.attempt_id)
            return {"status": "error", "message": str(exc), "upstream_error": True}
        except Exception:
            _drop_attempt(attempt.attempt_id)
            return {"status": "error", "message": "登录成功但建立座位会话失败，请稍后重试。",
                    "upstream_error": True}
        _drop_attempt(attempt.attempt_id)
    return result


# ---------------------------------------------------------------------------
# 扫码登录（QR）：复刻登录页 qrcode.js 的协议，不走密码与图形验证码。
# 尝试对象复用 LoginAttempt（session + 表单 + cas_base + login_url）；
# 学号在登录成功后才从座位应用页提取，提不到时暂存会话等前端补填。
# ---------------------------------------------------------------------------

def _diag_url(url: str) -> str:
    # TEMP-DIAG 2026-11-30：定位扫码确认后 403 的位置，诊断完删除。
    # 只记 host + path，不记 query（里面可能有 ticket）。
    try:
        from urllib.parse import urlparse

        p = urlparse(url or "")
        return f"{p.scheme}://{p.netloc}{p.path}"
    except Exception:
        return "?"


def _diag_reauth_page(html: str) -> str:
    # TEMP-DIAG 2026-11-30：扫码提交后 CAS 跳到 reAuthCheck 页面时，
    # 记下页里的表单 action、链接与 meta refresh，看浏览器下一步该去哪。
    # 只记结构，不记任何凭证与 Cookie。诊断完删除。
    text = re.sub(r"<script[\s\S]*?</script>", " ", html or "")
    text = re.sub(r"<style[\s\S]*?</style>", " ", text)
    forms = re.findall(r"<form[^>]*action=[\"']([^\"']+)[\"']", text, re.I)
    links = re.findall(r"<a[^>]*href=[\"']([^\"']+)[\"']", text, re.I)
    refresh = re.findall(r"http-equiv=[\"']refresh[\"'][^>]*content=[\"']([^\"']+)[\"']", text, re.I)
    plain = re.sub(r"<[^>]+>", " ", text)
    plain = re.sub(r"\s+", " ", plain).strip()[:300]
    return f"forms={forms} links={links[:5]} refresh={refresh} text={plain!r}"


def _diag_save_reauth_page(attempt_id: str, html: str) -> str:
    # TEMP-DIAG 2026-11-30：把 reAuth 整页 HTML 原样存到服务器 /tmp，
    # 供静态研究找 MFA（短信）发送/验证端点——页里的 <script> 引用才是
    # 接口的真实出处。页里不含密码与 Cookie；诊断完删除本函数与文件。
    # 返回写出的文件路径（测试用）。
    path = f"/tmp/reauth_{(attempt_id or '')[:8]}.html"
    try:
        with open(path, "w", encoding="utf-8") as f:
            f.write(html or "")
        log.warning("qr reAuth page saved: %s (%d bytes)", path, len(html or ""))
    except Exception as exc:
        log.warning("qr reAuth page save failed: %s", exc)
    return path


def _qr_get_token(attempt: LoginAttempt, uuid: str = "") -> str:
    """取二维码 token（即下一个 uuid）。首次传空串，刷新传当前 uuid。"""
    url = f"{attempt.cas_base}/qrCode/getToken?ts={int(time.time() * 1000)}"
    try:
        resp = attempt.session.get(url, params={"uuid": uuid or ""}, timeout=15)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise UpstreamError(_friendly_message(exc, "获取扫码二维码")) from exc
    token = (resp.text or "").strip()
    if not token:
        raise UpstreamError("获取扫码二维码失败，请稍后重试。")
    attempt.qr_uuid = token
    return token


def _qr_get_code(attempt: LoginAttempt) -> str:
    """取当前 uuid 的二维码图片，返回 data URL。"""
    try:
        resp = attempt.session.get(
            f"{attempt.cas_base}/qrCode/getCode",
            params={"uuid": attempt.qr_uuid}, timeout=15)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise UpstreamError(_friendly_message(exc, "获取扫码二维码")) from exc
    content_type = (resp.headers.get("Content-Type") or "image/png").split(";")[0].strip()
    if not content_type.startswith("image/"):
        content_type = "image/png"
    return f"data:{content_type};base64," + base64.b64encode(resp.content).decode()


def start_qr_login(mode: Optional[str] = None) -> Dict:
    """开始一次扫码登录：拉登录页，取 token 与二维码图。

    返回 need_qr（带二维码图）或 error（上游错误，不计入密码登录限流）。
    """
    attempt = LoginAttempt("", resolve_mode(mode))
    attempt.ttl = QR_ATTEMPT_TTL  # 扫码 + 短信二步验证比密码登录耗时更久
    _ATTEMPTS[attempt.attempt_id] = attempt
    try:
        _load_login_page(attempt)
    except UpstreamError as exc:
        _drop_attempt(attempt.attempt_id)
        return {"status": "error", "message": str(exc), "upstream_error": True}
    if not attempt.qr_form:
        _drop_attempt(attempt.attempt_id)
        return {"status": "error", "message": "未找到扫码登录表单，统一身份认证页面可能已改版。",
                "upstream_error": True}
    try:
        _qr_get_token(attempt, "")
        qr_image = _qr_get_code(attempt)
    except UpstreamError as exc:
        _drop_attempt(attempt.attempt_id)
        return {"status": "error", "message": str(exc), "upstream_error": True}
    return {"status": "need_qr", "attempt_id": attempt.attempt_id,
            "qr_image": qr_image}


def refresh_qr(attempt_id: str) -> Dict:
    """给一次在途扫码换一张新的二维码（旧码失效时用）。"""
    attempt = get_attempt(attempt_id)
    if attempt is None:
        return {"status": "error", "message": "登录已过期，请重新开始登录。",
                "upstream_error": True}
    try:
        _qr_get_token(attempt, attempt.qr_uuid)
        qr_image = _qr_get_code(attempt)
    except UpstreamError as exc:
        return {"status": "error", "message": str(exc), "upstream_error": True}
    return {"status": "need_qr", "attempt_id": attempt.attempt_id,
            "qr_image": qr_image}


def _qr_submit_url(attempt: LoginAttempt) -> str:
    """拼 #qrLoginForm 的提交地址：{cas}/login?display=qrLogin&service=...。

    service 取登录页 URL 里的 service 参数（与 qrcode.js 的做法一致）。
    """
    service = ""
    try:
        from urllib.parse import parse_qs, quote, urlparse

        service = parse_qs(urlparse(attempt.login_url).query).get("service", [""])[0]
    except Exception:
        service = ""
    base = f"{attempt.cas_base}/login?display=qrLogin"
    if service:
        from urllib.parse import quote

        base += f"&service={quote(service, safe='')}"
    return base


def _qr_payload(attempt: LoginAttempt) -> Dict[str, str]:
    """拼扫码提交表单：按页里解析到的隐藏字段原样提交，只填入当前 uuid。"""
    payload: Dict[str, str] = {}
    for name, spec in attempt.qr_form.get("inputs", {}).items():
        payload[name] = spec["value"]
    payload["uuid"] = attempt.qr_uuid
    return payload


def _parse_reauth_params(html: str) -> Dict:
    """解析 reAuth 二次确认页里的 reAuthParams 与可选验证方式。

    页里有一段 `var reAuthParams = {...};`（service、默认 reAuthType、
    isMultifactor、reAuthUserId=学号）与一个切换方式的下拉框
    （changeReAuthTypes 链接的 id=类型号、title=方式名，如 3=短信验证码、
    5=今日校园验证码）。解析不到 reAuthParams 时返回 {}。
    """
    text = html or ""
    params: Dict = {}
    m = re.search(r"var\s+reAuthParams\s*=\s*(\{(?:[^{}]|\"(?:\\.|[^\"\\])*\")*\})",
                  text, re.S)
    if not m:
        return {}
    try:
        import json as _json

        params = _json.loads(m.group(1))
    except Exception:
        return {}
    if not isinstance(params, dict):
        return {}
    methods = []
    for type_id, name in re.findall(
            r"changeReAuthTypes\"[^>]*?id=\"(\d+)\"[^>]*?title=\"([^\"]+)\"",
            text, re.S):
        methods.append({"type": type_id, "name": name})
    params["methods"] = methods
    return params


def _reauth_change_type(attempt: LoginAttempt, reauth_type: str) -> Dict:
    """把 reAuth 当前验证方式切到指定类型（复刻 reAuth.js changeReAuthType）。

    POST {cas}/reAuthCheck/changeReAuthType.do，成功时 code==1 且回显
    data.reAuthType。网络错误抛 UpstreamError，业务失败返回 error。
    """
    params = attempt.reauth_params
    try:
        resp = attempt.session.post(
            f"{attempt.cas_base}/reAuthCheck/changeReAuthType.do",
            data={"isMultifactor": str(params.get("isMultifactor", "true")),
                  "reAuthType": reauth_type,
                  "service": params.get("service", "")},
            timeout=20)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise UpstreamError(_friendly_message(exc, "切换验证方式")) from exc
    try:
        data = resp.json()
    except ValueError:
        return {"status": "error", "message": "切换验证方式失败：服务端返回异常。",
                "upstream_error": True}
    # TEMP-DIAG 2026-11-30：切方式的真实返回形状。reAuth.js 里是 JS 的
    # data.code==1（宽松相等，"1" 也算成功），Python 的 ==1 会把字符串
    # "1" 判失败；且 data 不一定是 dict。先记下真实返回再容错。
    log.warning("mfa change type -> HTTP %s body=%.300s", resp.status_code, resp.text)
    code = data.get("code")
    if code == 1 or code == "1":
        new_type = reauth_type
        if isinstance(data.get("data"), dict):
            new_type = str(data["data"].get("reAuthType", reauth_type))
        attempt.reauth_type = new_type
        return {"status": "ok"}
    message = (data.get("message") or data.get("msg")
               or "切换验证方式失败，请重新扫码。")
    return {"status": "error", "message": str(message)}


def send_mfa_sms(attempt_id: str) -> Dict:
    """给一次落在 reAuth 页的扫码登录发短信验证码（复刻 reAuth.js）。

    先把验证方式切到短信（type=3），再 POST
    {cas}/dynamicCode/getDynamicCodeByReauth.do
    （userName=学号，authCodeTypeName=reAuthDynamicCodeType，无需图形验证码）。
    成功返回 ok + 提示文案（带掩码手机号）与 code_time（重发等待秒数）。
    """
    attempt = get_attempt(attempt_id)
    if attempt is None:
        return {"status": "error", "message": "登录已过期，请重新开始登录。",
                "upstream_error": True}
    if not attempt.reauth_params:
        return {"status": "error", "message": "尚未进入多因子认证，请重新扫码。",
                "upstream_error": True}
    if attempt.reauth_type != REAUTH_TYPE_SMS:
        changed = _reauth_change_type(attempt, REAUTH_TYPE_SMS)
        if changed["status"] != "ok":
            return changed
    try:
        resp = attempt.session.post(
            f"{attempt.cas_base}/dynamicCode/getDynamicCodeByReauth.do",
            data={"userName": str(attempt.reauth_params.get("reAuthUserId", "")),
                  "authCodeTypeName": REAUTH_SMS_CODE_TYPE},
            timeout=20)
        resp.raise_for_status()
    except requests.RequestException as exc:
        return {"status": "error", "message": _friendly_message(exc, "发送短信验证码"),
                "upstream_error": True}
    try:
        data = resp.json()
    except ValueError:
        return {"status": "error", "message": "发送短信验证码失败：服务端返回异常。",
                "upstream_error": True}
    # TEMP-DIAG 2026-11-30：记下发短信的真实返回，便于定位下一步失败
    log.warning("mfa send sms -> res=%s body=%.300s", data.get("res"), resp.text)
    res = data.get("res")
    message = str(data.get("returnMessage") or "")
    if res == "success":
        if data.get("mobile"):
            message = message + str(data["mobile"])
        return {"status": "ok",
                "message": message or "短信验证码已发送，请查收。",
                "code_time": int(data.get("codeTime") or 60)}
    if res == "code_time_fail":
        return {"status": "error",
                "message": message or "发送过于频繁，请稍后再试。",
                "code_time": int(data.get("codeTime") or 60)}
    return {"status": "error",
            "message": message or "发送短信验证码失败，请重试。"}


def _browser_fingerprint() -> str:
    """按 common-header.js 的 createMixHash 复刻浏览器指纹。

    真浏览器在每个 CAS 页加载时生成指纹（UA 解析 + navigator 信息 +
    canvas 指纹混成 MD5 大写），经 /bfp/info 登记并存入
    MULTIFACTOR_BROWSER_FINGERPRINT Cookie（30 天）；requests 客户端
    从不带它。canvas 部分无法在服务端复现浏览器渲染，取固定值——
    服务端只存比对字符串，无法独立校验 canvas 渲染结果；各分量取与
    本流程 iPhone Safari UA 一致的值，保证同一设备每次算出同一指纹。
    """
    canvas_hash = hashlib.md5(b"wisedu-canvas").hexdigest().upper()
    items = ["Mobile Safari", "WebKit", "iOS", "-", "mobile", "iPhone",
             "Apple", "iPhone", "zh-CN", "6", "5", "0", canvas_hash]
    return hashlib.md5("|".join(items).encode("utf-8")).hexdigest().upper()


def _register_browser_fingerprint(attempt: LoginAttempt) -> None:
    """把浏览器指纹登记到 CAS（复刻 common-header.js 的 setBFP）。

    GET {cas}/bfp/info?bfp=<指纹>，服务端登记并（按 JS 逻辑）下发
    MULTIFACTOR_BROWSER_FINGERPRINT Cookie；为稳妥再显式写一份。
    登记失败不抛错（指纹只是辅助信号，不应阻断登录）。
    """
    fingerprint = _browser_fingerprint()
    try:
        resp = attempt.session.get(
            f"{attempt.cas_base}/bfp/info",
            params={"bfp": fingerprint}, timeout=20)
        # TEMP-DIAG 2026-11-30：指纹登记是否成功
        log.warning("mfa bfp info -> HTTP %s body=%.200s",
                    resp.status_code, resp.text)
    except requests.RequestException:
        pass
    attempt.session.cookies.set(
        "MULTIFACTOR_BROWSER_FINGERPRINT", fingerprint,
        domain="cas.hebau.edu.cn", path="/")


def submit_mfa_sms(attempt_id: str, code: str) -> Dict:
    """提交 reAuth 短信验证码完成扫码登录（复刻 reAuth.js doLogin）。

    POST {cas}/reAuthCheck/reAuthSubmit.do（短信码放 dynamicCode，
    skipTmpReAuth=false 表示仅本次登录，不把服务器标为可信设备），
    成功后 GET {cas}/login?service=... 跟随跳转到 ehall，再复用
    _classify_login_response + _finalize_session 建座位会话。
    短信码错返回 error（带 CAS 的 msg）；上游异常返回 upstream_error。
    """
    attempt = get_attempt(attempt_id)
    if attempt is None:
        return {"status": "error", "message": "登录已过期，请重新开始登录。",
                "upstream_error": True}
    if not attempt.reauth_params:
        return {"status": "error", "message": "尚未进入多因子认证，请重新扫码。",
                "upstream_error": True}
    params = attempt.reauth_params
    payload = {
        "service": params.get("service", ""),
        "reAuthType": REAUTH_TYPE_SMS,
        "isMultifactor": str(params.get("isMultifactor", "true")),
        "password": "",
        "dynamicCode": (code or "").strip(),
        "uuid": "",
        "answer1": "",
        "answer2": "",
        "otpCode": "",
        "skipTmpReAuth": "false",
    }
    try:
        resp = attempt.session.post(
            f"{attempt.cas_base}/reAuthCheck/reAuthSubmit.do",
            data=payload, timeout=20)
        # TEMP-DIAG 2026-11-30：记下短信提交的真实返回，定位 403 在哪一步
        log.warning("mfa submit -> HTTP %s body=%.300s", resp.status_code, resp.text)
        resp.raise_for_status()
    except requests.RequestException as exc:
        return {"status": "error", "message": _friendly_message(exc),
                "upstream_error": True}
    try:
        data = resp.json()
    except ValueError:
        return {"status": "error", "message": "提交短信验证码失败：服务端返回异常。",
                "upstream_error": True}
    if data.get("code") in ("reAuth_failed", "reAuth_unauthorized"):
        return {"status": "error",
                "message": str(data.get("msg") or "短信验证码错误或已过期，请重新输入。")}
    # 验证通过：浏览器此时会回到 /authserver/login?service=...，CAS 带 ticket
    # 跳回 ehall；requests 跟随跳转，终点应为 ehall。
    try:
        # TEMP-DIAG 2026-11-30：验证已通过（reAuth_success），但回登录页被带到
        # webvpn3 得 403。记下跳转链每一步与会话 Cookie 名（不记值），看是
        # CAS 没给 ticket、还是 ehall 不认 ticket。
        _cookies = sorted({(c.name, c.domain) for c in attempt.session.cookies})
        log.warning("mfa cookies before login: %s", _cookies)
        # 2026-11-30 16:08 实测：UA/Referer 改了也没用，CAS 仍不给 ticket。
        # 剩下的最大差异是浏览器指纹：真浏览器每页加载时生成指纹并经
        # /bfp/info 登记、存入 MULTIFACTOR_BROWSER_FINGERPRINT Cookie，
        # requests 从不带它。先登记一份再回登录页，看是否改观。
        _register_browser_fingerprint(attempt)
        # 2026-11-30 16:04 实测：有 CASTGC，但 CAS 仍把 /login?service=...
        # 302 回登录页、不给 ticket，随后 ehall 跳 webvpn3 得 403。
        # 浏览器导航会带浏览器 UA 与 Referer（reAuth 页），requests
        # 默认没有；先按浏览器方式发这一次 GET，看是否改观。
        resp = attempt.session.get(
            f"{attempt.cas_base}/login",
            params={"service": params.get("service", "")}, timeout=20,
            headers={
                "User-Agent": ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) "
                               "AppleWebKit/605.1.15 (KHTML, like Gecko) "
                               "Version/18.0 Mobile/15E148 Safari/604.1"),
                "Referer": f"{attempt.cas_base}/reAuthCheck/reAuthLoginView.do",
                "Accept": ("text/html,application/xhtml+xml,application/xml;q=0.9,"
                           "*/*;q=0.8"),
            })
        # TEMP-DIAG 2026-11-30：记下验证通过后回登录页的落点。上次的
        # _diag_url 会把 query 整段截掉，ticket 在 query 里所以看不
        # 见；这次只把 ticket 的值打码，保留其余 query（能看到票发没
        # 发、发给了哪个 service），诊断完删除。
        for h in resp.history:
            _loc = re.sub(r"ticket=[^&]*", "ticket=***",
                          h.headers.get("Location", ""))
            log.warning("mfa login hop -> HTTP %s %s loc=%s",
                        h.status_code, _diag_url(h.url), _loc)
        log.warning("mfa back to login -> HTTP %s final=%s",
                    resp.status_code, _diag_url(resp.url))
        resp.raise_for_status()
    except requests.RequestException as exc:
        return {"status": "error", "message": _friendly_message(exc),
                "upstream_error": True}
    result = _classify_login_response(attempt, resp)
    if result["status"] != "ok":
        return {"status": "error",
                "message": "验证通过但未能进入图书馆系统，请重新扫码。",
                "upstream_error": True}
    user_id = str(params.get("reAuthUserId") or "")
    try:
        session_data = _finalize_session(
            attempt.session, result.pop("token", None), user_id, attempt.mode)
    except UpstreamError as exc:
        _drop_attempt(attempt.attempt_id)
        return {"status": "error", "message": str(exc), "upstream_error": True}
    except Exception:
        _drop_attempt(attempt.attempt_id)
        return {"status": "error", "message": "登录成功但建立座位会话失败，请稍后重试。",
                "upstream_error": True}
    user_id = session_data.get("extracted_user_id") or user_id
    if user_id:
        _drop_attempt(attempt.attempt_id)
        return {"status": "ok", "session": session_data, "user_id": user_id}
    attempt.qr_session = session_data
    return {"status": "need_user_id", "attempt_id": attempt.attempt_id}


def poll_qr_status(attempt_id: str) -> Dict:
    """轮询一次扫码状态：待扫码 / 已扫码待确认 / 已失效 / 已确认并登录。

    状态 1 时提交扫码表单并建立座位会话；成功返回 ok（带 session 与
    user_id），学号提不到时返回 need_user_id（会话暂存在 attempt 里）。
    提交后明确落到 reAuth 二次确认页时返回 need_mfa（只在这时才走
    短信二步验证；直接到 ehall 的登录不经过这里）。扫码失败不计入
    密码登录限流。
    """
    attempt = get_attempt(attempt_id)
    if attempt is None:
        return {"status": "error", "message": "登录已过期，请重新开始登录。",
                "upstream_error": True}
    url = f"{attempt.cas_base}/qrCode/getStatus.htl?ts={int(time.time() * 1000)}"
    try:
        resp = attempt.session.get(url, params={"uuid": attempt.qr_uuid}, timeout=8)
        resp.raise_for_status()
    except requests.RequestException as exc:
        # TEMP-DIAG 2026-11-30
        _s = exc.response.status_code if getattr(exc, "response", None) is not None else None
        log.warning("qr getStatus failed: HTTP %s", _s)
        return {"status": "error", "message": _friendly_message(exc, "查询扫码状态"),
                "upstream_error": True}
    status = (resp.text or "").strip()
    if status == "2":
        return {"status": "qr_scanned", "attempt_id": attempt.attempt_id}
    if status == "3":
        return {"status": "qr_expired", "attempt_id": attempt.attempt_id}
    if status != "1":
        return {"status": "qr_pending", "attempt_id": attempt.attempt_id}
    try:
        resp = attempt.session.post(
            _qr_submit_url(attempt), data=_qr_payload(attempt), timeout=20)
        # TEMP-DIAG 2026-11-30：定位扫码确认后 403 的位置，诊断完删除
        log.warning("qr submit -> HTTP %s final=%s hops=%s",
                    resp.status_code, _diag_url(resp.url),
                    [h.status_code for h in resp.history])
        resp.raise_for_status()
    except requests.RequestException as exc:
        # TEMP-DIAG 2026-11-30
        _s = exc.response.status_code if getattr(exc, "response", None) is not None else None
        log.warning("qr submit failed: HTTP %s", _s)
        return {"status": "error", "message": _friendly_message(exc),
                "upstream_error": True}
    if "reAuth" in (resp.url or ""):
        # TEMP-DIAG 2026-11-30：扫码提交后被 CAS 带到二次确认页，记下页结构
        log.warning("qr reAuth page: %s", _diag_reauth_page(resp.text))
        # TEMP-DIAG 2026-11-30：整页原样存 /tmp，供静态研究找 MFA 端点
        _diag_save_reauth_page(attempt.attempt_id, resp.text)
        # 二步验证条件触发：只有明确落到 reAuth 页才走短信；直接到 ehall
        # 的登录不经过这里（见 _classify_login_response 的 ok 判定）。
        params = _parse_reauth_params(resp.text)
        if params:
            attempt.reauth_params = params
            attempt.reauth_type = str(params.get("reAuthType", ""))
            attempt.reauth_types = params.get("methods", [])
            return {"status": "need_mfa", "attempt_id": attempt.attempt_id,
                    "methods": attempt.reauth_types,
                    "message": "本次登录需要完成多因子认证，请用短信验证码验证。"}
        # 页结构解析失败：按旧路处理（二维码失效，让用户刷新重扫）。
    result = _classify_login_response(attempt, resp)
    log.warning("qr classify -> %s", result.get("status"))  # TEMP-DIAG 2026-11-30
    if result["status"] == "need_captcha":
        # 扫码提交被打回登录页（uuid 过期等）：按二维码失效处理，让用户刷新重扫。
        return {"status": "qr_expired", "attempt_id": attempt.attempt_id,
                "message": "二维码已失效，请刷新后重新扫码。"}
    if result["status"] == "need_sms":
        # 新设备/新 IP 也可能在扫码后要求短信：给前端一张图形验证码，
        # 复用已有的短信步骤（与密码登录的 need_sms 同款处理）。
        try:
            result["captcha_image"] = attempt.captcha_image()
        except Exception:
            pass
    if result["status"] != "ok":
        return result
    try:
        session_data = _finalize_session(
            attempt.session, result.pop("token", None), "", attempt.mode)
    except UpstreamError as exc:
        _drop_attempt(attempt.attempt_id)
        return {"status": "error", "message": str(exc), "upstream_error": True}
    except Exception:
        _drop_attempt(attempt.attempt_id)
        return {"status": "error", "message": "登录成功但建立座位会话失败，请稍后重试。",
                "upstream_error": True}
    user_id = session_data.get("extracted_user_id") or ""
    if user_id:
        _drop_attempt(attempt.attempt_id)
        return {"status": "ok", "session": session_data, "user_id": user_id}
    attempt.qr_session = session_data
    return {"status": "need_user_id", "attempt_id": attempt.attempt_id}


def complete_qr_login(attempt_id: str, user_id: str) -> Dict:
    """学号提不到时的补填入口：用前端传来的学号完成扫码登录。"""
    attempt = get_attempt(attempt_id)
    if attempt is None:
        return {"status": "error", "message": "登录已过期，请重新开始登录。",
                "upstream_error": True}
    if not attempt.qr_session:
        return {"status": "error", "message": "登录会话不存在，请重新扫码。",
                "upstream_error": True}
    session_data = attempt.qr_session
    _drop_attempt(attempt_id)
    return {"status": "ok", "session": session_data, "user_id": user_id}


def _extract_user_id(html: str) -> str:
    """从登录后的页面尽力提学号（扫码登录用，登录前不知道学号）。

    座位应用页/门户页常显示“姓名 · 学号”或 userId 字段；提不到返回 ""。
    """
    text = html or ""
    for pattern in (
        r"学号\s*[：:]\s*(\d{10,15})",
        r"([\u4e00-\u9fa5]{2,6})\s*[·•・]\s*(\d{10,15})",
        r'"userId"\s*:\s*"(\d{10,15})"',
        r'"user_id"\s*:\s*"(\d{10,15})"',
        r'"USER_ID"\s*:\s*"(\d{10,15})"',
    ):
        m = re.search(pattern, text)
        if m:
            return m.group(m.lastindex or 1)
    return ""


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


def _finalize_session(session: requests.Session, portal_token: Optional[str],
                      user_id: str = "", mode: str = "webvpn") -> Dict:
    """登录成功后建立座位会话，收 ehall 会话 Cookie。

    direct 模式：直接打开 ehall 座位应用页（CAS 登录成功后 ticket 已在
    跳转链里校验过，会话 Cookie 落在 ehall.hebau.edu.cn 域名下）。
    webvpn 模式：先打开门户页取座位应用的代理 token，再打开代理后的
    座位应用页，Cookie 落在 webvpn3 域名下。

    返回可入库的会话数据：Cookie（JSON 列表）、座位应用代理 token
    （direct 模式为空）、模式。上游网络错误抛 UpstreamError。
    """
    if mode == "direct":
        try:
            resp = session.get(EHALL_APP_URL, timeout=20)
            # TEMP-DIAG 2026-11-30：定位扫码确认后 403 的位置，诊断完删除
            log.warning("finalize ehall -> HTTP %s final=%s",
                        resp.status_code, _diag_url(resp.url))
            resp.raise_for_status()
        except requests.RequestException as exc:
            # TEMP-DIAG 2026-11-30
            _s = exc.response.status_code if getattr(exc, "response", None) is not None else None
            log.warning("finalize ehall failed: HTTP %s", _s)
            raise UpstreamError(_friendly_message(exc, "连接图书馆座位系统")) from exc
        if "东校区数字化图书馆" not in resp.text and "数字化图书馆" not in resp.text:
            log.warning("seat app page did not contain library name; cookies may be incomplete")
        cookies = [
            {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
            for c in session.cookies
            if "ehall.hebau.edu.cn" in (c.domain or "")
        ]
        if not cookies:
            raise UpstreamError("登录成功，但未取到图书馆会话 Cookie。")
        return {
            "cookies": cookies,
            "webvpn_token": "",
            "network_mode": "direct",
            "base_url": EHALL_APP_BASE,
            "profile": _extract_profile(resp.text, user_id),
            "extracted_user_id": _extract_user_id(resp.text),
        }
    portal_url = f"{WEBVPN_ROOT}/https/{portal_token}/defaulta/index.html#/"
    try:
        resp = session.get(portal_url, timeout=20)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise UpstreamError(_friendly_message(exc, "连接学校门户")) from exc
    ehall_token = _find_token(resp.text)
    if not ehall_token:
        # 门户页可能不直接含链接时，再试一次座位应用入口页
        raise UpstreamError("登录成功，但未在门户页找到座位预约入口。")
    app_url = f"{WEBVPN_ROOT}/https/{ehall_token}{PROXIED_APP_PATH}/index.do"
    try:
        resp = session.get(app_url, timeout=20)
        resp.raise_for_status()
    except requests.RequestException as exc:
        raise UpstreamError(_friendly_message(exc, "连接图书馆座位系统")) from exc
    if "东校区数字化图书馆" not in resp.text and "数字化图书馆" not in resp.text:
        log.warning("seat app page did not contain library name; cookies may be incomplete")
    cookies = [
        {"name": c.name, "value": c.value, "domain": c.domain, "path": c.path}
        for c in session.cookies
        if "webvpn3.hebau.edu.cn" in (c.domain or "")
    ]
    if not cookies:
        raise UpstreamError("登录成功，但未取到 WebVPN 会话 Cookie。")
    return {
        "cookies": cookies,
        "webvpn_token": ehall_token,
        "network_mode": "webvpn",
        "base_url": f"{WEBVPN_ROOT}/https/{ehall_token}{PROXIED_APP_PATH}",
        "profile": _extract_profile(resp.text, user_id),
        "extracted_user_id": _extract_user_id(resp.text),
    }
