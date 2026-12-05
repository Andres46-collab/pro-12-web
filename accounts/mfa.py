"""
Utilidades de autenticación multifactor (MFA TOTP) para PRO-12.
Almacena el secreto TOTP cifrado usando core.crypto y valida códigos de 6 dígitos.
"""

import pyotp
import base64
from io import BytesIO

import qrcode

from core.crypto import cifrar_texto, descifrar_texto

EMISOR_MFA = "PRO-12"


def generar_secreto_totp() -> str:
    """Genera un secreto base32 aleatorio para TOTP."""
    return pyotp.random_base32()


def guardar_secreto_mfa_usuario(usuario, secreto_base32: str, habilitar: bool = True) -> None:
    """Cifra y guarda el secreto TOTP en el modelo Usuario."""
    secreto_cifrado = cifrar_texto(secreto_base32)
    if not secreto_cifrado:
        raise ValueError("No fue posible cifrar el secreto MFA.")
    usuario.mfa_secreto_cifrado = secreto_cifrado
    usuario.mfa_habilitado = habilitar
    usuario.save(update_fields=["mfa_secreto_cifrado", "mfa_habilitado", "fecha_actualizacion_perfil"])


def obtener_secreto_mfa_usuario(usuario) -> str:
    """Descifra y devuelve el secreto TOTP en texto plano para validar códigos."""
    if not usuario.mfa_secreto_cifrado:
        return ""
    return descifrar_texto(usuario.mfa_secreto_cifrado) or ""


def construir_uri_totp(usuario, secreto_base32: str) -> str:
    """Construye la URI otpauth:// para escanear en apps autenticadoras."""
    identificador = usuario.email or usuario.username or usuario.rut
    totp = pyotp.TOTP(secreto_base32)
    return totp.provisioning_uri(name=identificador, issuer_name=EMISOR_MFA)


def verificar_codigo_totp(usuario, codigo: str) -> bool:
    """
    Verifica un código TOTP de 6 dígitos contra el secreto del usuario.
    Permite una ventana de +-1 intervalo (30s) por leve desfase de reloj.
    """
    secreto = obtener_secreto_mfa_usuario(usuario)
    if not secreto or not codigo:
        return False

    codigo_limpio = str(codigo).strip().replace(" ", "")
    if not codigo_limpio.isdigit() or len(codigo_limpio) != 6:
        return False

    totp = pyotp.TOTP(secreto)
    return bool(totp.verify(codigo_limpio, valid_window=1))

def generar_qr_base64(otpauth_uri: str) -> str:
    """
    Genera un código QR PNG en memoria a partir de la URI otpauth://
    y lo devuelve como Data URI Base64 listo para usar en <img src="...">.
    """
    if not otpauth_uri:
        return ""
    qr = qrcode.QRCode(
        version=1,
        error_correction=qrcode.constants.ERROR_CORRECT_M,
        box_size=6,
        border=2,
    )
    qr.add_data(otpauth_uri)
    qr.make(fit=True)

    imagen = qr.make_image(fill_color="black", back_color="white")
    buffer = BytesIO()
    imagen.save(buffer, format="PNG")
    b64 = base64.b64encode(buffer.getvalue()).decode("ascii")
    return f"data:image/png;base64,{b64}"