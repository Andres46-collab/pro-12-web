"""
Validadores base para PRO-12:
- Validación y formateo de RUT chileno (módulo 11).
- Validación de tamaño y firma binaria (magic numbers) para certificados
  en formato PDF, JPG/JPEG y PNG (máximo 5 MB).
"""

import re
from django.core.exceptions import ValidationError

MAX_CERTIFICADO_BYTES = 5 * 1024 * 1024  # 5 MB

# Firmas iniciales en bytes (magic numbers) de formatos permitidos
FIRMAS_ARCHIVOS = {
    "pdf": [b"%PDF-"],
    "jpg": [b"\xff\xd8\xff"],
    "png": [b"\x89PNG\r\n\x1a\n"],
}


def limpiar_rut(rut: str) -> str:
    """Quita puntos, espacios y guion, y normaliza la 'k' a mayúscula."""
    if not rut:
        return ""
    return re.sub(r"[^0-9kK]", "", str(rut)).upper()


def calcular_dv_rut(cuerpo_numerico: str) -> str:
    """Calcula el dígito verificador de un RUT chileno usando algoritmo módulo 11."""
    multiplicador = 2
    suma = 0
    for digito in reversed(cuerpo_numerico):
        suma += int(digito) * multiplicador
        multiplicador = 2 if multiplicador == 7 else multiplicador + 1

    resto = 11 - (suma % 11)
    if resto == 11:
        return "0"
    if resto == 10:
        return "K"
    return str(resto)


def validar_rut_chileno(rut: str) -> str:
    """
    Valida un RUT chileno y devuelve el formato limpio '12345678-9'.
    Lanza ValidationError si el RUT no es válido.
    """
    limpio = limpiar_rut(rut)
    if len(limpio) < 2:
        raise ValidationError("Ingresa un RUT chileno válido.")

    cuerpo, dv_ingresado = limpio[:-1], limpio[-1]
    if not cuerpo.isdigit() or not (6 <= len(cuerpo) <= 8):
        raise ValidationError("El cuerpo del RUT debe tener entre 6 y 8 dígitos numéricos.")

    dv_calculado = calcular_dv_rut(cuerpo)
    if dv_ingresado != dv_calculado:
        raise ValidationError("El dígito verificador del RUT no es válido.")

    return f"{cuerpo}-{dv_calculado}"


def detectar_tipo_archivo_por_firma(contenido_bytes: bytes) -> str | None:
    """
    Identifica si los bytes iniciales corresponden a 'pdf', 'jpg' o 'png'.
    Devuelve None si no coincide con ninguna firma permitida.
    """
    if not contenido_bytes:
        return None

    for tipo, firmas in FIRMAS_ARCHIVOS.items():
        for firma in firmas:
            if contenido_bytes.startswith(firma):
                return tipo
    return None


def validar_archivo_certificado(archivo) -> str:
    """
    Valida que un archivo subido (UploadedFile o similar):
    1) No supere los 5 MB.
    2) Tenga firma binaria real de PDF, JPG o PNG.
    Devuelve el tipo detectado ('pdf', 'jpg' o 'png') o lanza ValidationError.
    """
    if archivo is None:
        raise ValidationError("Debes adjuntar un archivo de certificado.")

    tamano = getattr(archivo, "size", None)
    if tamano is None or tamano <= 0:
        raise ValidationError("El archivo está vacío o no es válido.")

    if tamano > MAX_CERTIFICADO_BYTES:
        raise ValidationError("El archivo supera el tamaño máximo permitido de 5 MB.")

    posicion_inicial = archivo.tell() if hasattr(archivo, "tell") else 0
    if hasattr(archivo, "seek"):
        archivo.seek(0)
    cabecera = archivo.read(16)
    if hasattr(archivo, "seek"):
        archivo.seek(posicion_inicial)

    if isinstance(cabecera, str):
        cabecera = cabecera.encode("latin-1", errors="ignore")

    tipo_detectado = detectar_tipo_archivo_por_firma(cabecera)
    if tipo_detectado is None:
        raise ValidationError(
            "Formato no permitido o archivo corrupto. Solo se aceptan archivos PDF, JPG o PNG."
        )

    return tipo_detectado