"""
Selectores y reglas de selección automática para operaciones en terreno ('field_ops').
Determina al voluntario más antiguo (menor fecha_ingreso) dentro de quienes aceptaron/confirmaron
la convocatoria de un operativo específico.
"""

from django.db.models import QuerySet

from missions.models import AsignacionOperativo, Operativo
from volunteers.models import Voluntario

ESTADOS_ACEPTADOS_OPERATIVO = [
    AsignacionOperativo.EstadoAsignacion.CONFIRMADO,
    AsignacionOperativo.EstadoAsignacion.ASISTIO,
]


def obtener_asignaciones_aceptadas_por_antiguedad(operativo: Operativo) -> QuerySet[AsignacionOperativo]:
    """
    Retorna las asignaciones aceptadas/confirmadas de un operativo ordenadas por antigüedad
    en la fundación (fecha_ingreso ascendente = más antiguo primero), con desempate estable
    por fecha_asignacion y pk.
    """
    return (
        AsignacionOperativo.objects.select_related("voluntario", "voluntario__usuario", "operativo")
        .filter(
            operativo=operativo,
            estado__in=ESTADOS_ACEPTADOS_OPERATIVO,
            voluntario__estado=Voluntario.Estado.ACTIVO,
        )
        .order_by(
            "voluntario__fecha_ingreso",
            "fecha_asignacion",
            "voluntario__pk",
            "pk",
        )
    )


def obtener_lider_asistencia_operativo(operativo: Operativo) -> AsignacionOperativo | None:
    """
    Selecciona automáticamente al voluntario con mayor antigüedad dentro de los
    aceptados/confirmados del operativo para pasar asistencia.
    Si el voluntario más antiguo no está aceptado o es dado de baja, el siguiente más
    antiguo aceptado toma el rol automáticamente.
    """
    return obtener_asignaciones_aceptadas_por_antiguedad(operativo).first()


def usuario_puede_pasar_asistencia(user, operativo: Operativo) -> tuple[bool, AsignacionOperativo | None, str]:
    """
    Verifica si el usuario autenticado está habilitado para pasar asistencia en el operativo:
    - Debe ser el voluntario más antiguo dentro de los aceptados/confirmados de ese operativo.
    Retorna (habilitado, asignacion_lider, motivo_denegacion).
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False, None, "Debes iniciar sesión para pasar asistencia."

    lider = obtener_lider_asistencia_operativo(operativo)
    if lider is None:
        return (
            False,
            None,
            "No hay voluntarios aceptados/confirmados activos en este operativo para asignar toma de asistencia.",
        )

    if lider.voluntario.usuario_id is None or lider.voluntario.usuario_id != user.pk:
        return (
            False,
            lider,
            f"Solo el voluntario más antiguo aceptado en este operativo ({lider.voluntario.nombre_completo}) "
            "está habilitado para pasar asistencia.",
        )

    return True, lider, ""