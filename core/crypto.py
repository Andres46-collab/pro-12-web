"""
Utilidades de cifrado simétrico (Fernet / AES-128) para datos sensibles
en columnas de base de datos del proyecto PRO-12.
"""

from functools import lru_cache
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings


class CryptoConfigError(RuntimeError):
    """Se lanza cuando FERNET_SECRET_KEY no está configurada o es inválida."""


@lru_cache(maxsize=1)
def _obtener_fernet() -> Fernet:
    clave = (getattr(settings, "FERNET_SECRET_KEY", "") or "").strip()
    if not clave:
        raise CryptoConfigError(
            "Falta FERNET_SECRET_KEY en el entorno (.env). "
            "Genérala con Fernet.generate_key().decode() y agrégala a .env."
        )
    try:
        return Fernet(clave.encode("utf-8"))
    except Exception as exc:
        raise CryptoConfigError(
            "FERNET_SECRET_KEY tiene un formato inválido. Debe ser una clave Fernet válida."
        ) from exc


def cifrar_texto(texto_plano: str | None) -> str | None:
    """Cifra un texto plano y devuelve un string UTF-8 con el token Fernet."""
    if texto_plano is None:
        return None
    texto = str(texto_plano).strip()
    if not texto:
        return ""
    token = _obtener_fernet().encrypt(texto.encode("utf-8"))
    return token.decode("utf-8")


def descifrar_texto(token_cifrado: str | None) -> str | None:
    """Descifra un token Fernet y devuelve el texto original."""
    if token_cifrado is None:
        return None
    token = str(token_cifrado).strip()
    if not token:
        return ""
    try:
        texto = _obtener_fernet().decrypt(token.encode("utf-8"))
        return texto.decode("utf-8")
    except InvalidToken as exc:
        raise ValueError("No se pudo descifrar el valor: clave incorrecta o dato alterado.") from exc