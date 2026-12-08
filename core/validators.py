"""
Validadores y utilidades de RUT chileno para PRO-12 (algoritmo módulo 11).
"""

import re
from django.core.exceptions import ValidationError


def normalizar_rut(rut: str | None) -> str:
    """
    Limpia el RUT dejando solo dígitos y 'K'/'k' en mayúscula,
    y lo formatea como 'CUERPO-DV' (ej. '18846939-6').
    """
    limpio = re.sub(r"[^0-9kK]", "", (rut or "").strip()).upper()
    if len(limpio) < 2:
        return limpio
    return f"{limpio[:-1]}-{limpio[-1]}"


def calcular_dv_rut(cuerpo: str | int) -> str:
    """
    Calcula el dígito verificador ('0'-'9' o 'K') de un cuerpo de RUT chileno
    usando el algoritmo módulo 11.
    """
    cuerpo_limpio = re.sub(r"\D", "", str(cuerpo or "").strip())
    if not cuerpo_limpio:
        raise ValidationError("rut invalido")

    factores = (2, 3, 4, 5, 6, 7)
    suma = 0
    for idx, digito in enumerate(reversed(cuerpo_limpio)):
        suma += int(digito) * factores[idx % len(factores)]

    resto = suma % 11
    dv_num = 11 - resto

    if dv_num == 11:
        return "0"
    if dv_num == 10:
        return "K"
    return str(dv_num)


def validar_rut_chileno(rut: str | None) -> str:
    """
    Valida formato, largo y dígito verificador de un RUT chileno.
    Si es inválido, lanza ValidationError('rut invalido').
    Si es válido, retorna el RUT normalizado ('CUERPO-DV').
    """
    limpio = re.sub(r"[^0-9kK]", "", (rut or "").strip()).upper()
    if len(limpio) < 2:
        raise ValidationError("rut invalido")

    cuerpo, dv_ingresado = limpio[:-1], limpio[-1]
    if not cuerpo.isdigit():
        raise ValidationError("rut invalido")

    valor_cuerpo = int(cuerpo)
    if valor_cuerpo < 1_000_000 or valor_cuerpo > 99_999_999:
        raise ValidationError("rut invalido")

    dv_calculado = calcular_dv_rut(cuerpo)
    if dv_ingresado != dv_calculado:
        raise ValidationError("rut invalido")

    return f"{valor_cuerpo}-{dv_calculado}"


def validar_rut_disponible_para_registro(rut: str | None, user_model, voluntario_model) -> str:
    """
    Valida que el RUT sea válido por módulo 11 ('rut invalido') y que aún no
    esté registrado en Usuario ni en Voluntario ('rut ya registrado').
    Retorna el RUT normalizado listo para guardar.
    """
    rut_normalizado = validar_rut_chileno(rut)
    cuerpo_sin_guion = rut_normalizado.replace("-", "")

    existe_usuario = (
        user_model.objects.filter(rut__iexact=rut_normalizado).exists()
        or user_model.objects.filter(rut__iexact=cuerpo_sin_guion).exists()
    )
    existe_voluntario = (
        voluntario_model.objects.filter(rut__iexact=rut_normalizado).exists()
        or voluntario_model.objects.filter(rut__iexact=cuerpo_sin_guion).exists()
    )

    if existe_usuario or existe_voluntario:
        raise ValidationError("rut ya registrado")

    return rut_normalizado