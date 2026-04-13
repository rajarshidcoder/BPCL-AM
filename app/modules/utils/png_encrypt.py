
import base64
import hashlib
from Crypto.Cipher import AES
from Crypto.Random import get_random_bytes
from Crypto.Util.Padding import pad, unpad


def _evp_bytes_to_key(password: str, salt: bytes, key_len=32, iv_len=16):
    """OpenSSL EVP_BytesToKey implementation (MD5) for CryptoJS compatibility."""
    dtot = b""
    d = b""

    while len(dtot) < key_len + iv_len:
        d = hashlib.md5(d + password.encode() + salt).digest()
        dtot += d

    return dtot[:key_len], dtot[key_len:key_len + iv_len]


def encrypt_password(plain_password: str, secret_key: str = None) -> str:
    """
    Encrypt using CryptoJS-compatible AES-256-CBC.

    Args:
        plain_password: Text to encrypt
        secret_key: Encryption key (if None, uses settings.PNG_ENCRYPTION_KEY)

    Returns: base64(Salted__ + salt + ciphertext)
    """
    if secret_key is None:
        from app.core.config import settings
        secret_key = settings.PNG_ENCRYPTION_KEY

    salt = get_random_bytes(8)

    key, iv = _evp_bytes_to_key(secret_key, salt)

    cipher = AES.new(key, AES.MODE_CBC, iv)
    ciphertext = cipher.encrypt(pad(plain_password.encode("utf-8"), AES.block_size))

    encrypted_bytes = b"Salted__" + salt + ciphertext

    return base64.b64encode(encrypted_bytes).decode("utf-8")


def decrypt_password(encrypted_password: str, secret_key: str = None) -> str:
    """Decrypt CryptoJS-encrypted data."""
    if secret_key is None:
        from app.core.config import settings
        secret_key = settings.PNG_ENCRYPTION_KEY

    encrypted_bytes = base64.b64decode(encrypted_password)

    if encrypted_bytes[:8] != b"Salted__":
        raise ValueError("Invalid encrypted format")

    salt = encrypted_bytes[8:16]
    ciphertext = encrypted_bytes[16:]

    key, iv = _evp_bytes_to_key(secret_key, salt)

    cipher = AES.new(key, AES.MODE_CBC, iv)
    plaintext = unpad(cipher.decrypt(ciphertext), AES.block_size)

    return plaintext.decode("utf-8")
