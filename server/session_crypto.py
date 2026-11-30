"""用户 ehall 会话的加密存取（Fernet 对称加密）。

会话 Cookie 是最高敏数据：入库前必须加密，密钥只走环境变量
``SESSION_ENCRYPTION_KEY``（Fernet key，44 字符 base64），与代码、
日志、备份分离。密钥缺失时拒绝提供会话服务，不静默降级为明文。

生成密钥：``python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"``
"""

from cryptography.fernet import Fernet, InvalidToken

from . import config

_CIPHER = None


def _cipher() -> Fernet:
    global _CIPHER
    if _CIPHER is None:
        raw = (config.SESSION_ENCRYPTION_KEY or "").strip()
        if not raw:
            raise RuntimeError(
                "SESSION_ENCRYPTION_KEY 未配置，Web 端用户会话不可用。"
                "请生成一个 Fernet 密钥填入 server/.env（见本模块文档）。"
            )
        try:
            _CIPHER = Fernet(raw.encode())
        except Exception as exc:
            raise RuntimeError("SESSION_ENCRYPTION_KEY 不是合法的 Fernet 密钥。") from exc
    return _CIPHER


def encrypt_session(plaintext: str) -> str:
    """加密一段会话明文（JSON 字符串），返回可入库的 token。"""
    return _cipher().encrypt(plaintext.encode()).decode()


def decrypt_session(token: str) -> str:
    """解密入库的会话 token，密钥不对或内容被改过时抛 ValueError。"""
    try:
        return _cipher().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise ValueError("会话解密失败：密钥不匹配或数据已被篡改。") from exc


def reset_cipher_cache() -> None:
    """仅供测试：清空缓存的 cipher，让下一次调用重新读配置。"""
    global _CIPHER
    _CIPHER = None
