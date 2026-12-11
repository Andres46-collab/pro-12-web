"""
Selectores y reglas de selección automática para operaciones en terreno ('field_ops'):
- Quórum completado -> transición automática del operativo a EN_CURSO y habilitación de asistencia.
- Selección del voluntario más antiguo (fecha_ingreso más antigua) entre los aceptados/confirmados.
"""

from django.db.models import QuerySet

from core.audit import AccionAuditoria, registrar_evento
from missions.models import AsignacionOperativo, Operativo
from volunteers.models import Voluntario

ESTADOS_ACEPTADOS_OPERATIVO = [
    AsignacionOperativo.EstadoAsignacion.CONFIRMADO,
    AsignacionOperativo.EstadoAsignacion.ASISTIO,
]


def quorum_operativo_completado(operativo: Operativo) -> bool:
    """Indica si el operativo alcanzó su cupo objetivo con voluntarios confirmados/asistidos."""
    cupos_aceptados = operativo.asignaciones.filter(
        estado__in=ESTADOS_ACEPTADOS_OPERATIVO,
        voluntario__estado=Voluntario.Estado.ACTIVO,
    ).count()
    return cupos_aceptados >= max(1, int(operativo.cupo_voluntarios or 1))


def sincronizar_estado_por_quorum(operativo: Operativo, request=None) -> bool:
    """
    Si el quórum está completado y el operativo está en PLANIFICADO, pasa automáticamente
    a EN_CURSO para habilitar el pase de asistencia. Retorna True si cambió de estado.
    """
    if operativo.estado == Operativo.EstadoOperativo.PLANIFICADO and quorum_operativo_completado(operativo):
        operativo.estado = Operativo.EstadoOperativo.EN_CURSO
        operativo.save(update_fields=["estado", "fecha_actualizacion"])
        if request is not None:
            registrar_evento(
                request=request,
                accion=AccionAuditoria.ESTADO_ASIGNACION,
                modelo_afectado="Operativo",
                objeto_id=operativo.pk,
                detalle=(
                    f"Quórum completado ({operativo.cupos_ocupados}/{operativo.cupo_voluntarios}): "
                    f"operativo '{operativo.titulo}' pasó a EN_CURSO y se habilitó la asistencia."
                ),
                metadatos={"nuevo_estado": Operativo.EstadoOperativo.EN_CURSO},
            )
        return True
    return False


def asistencia_habilitada_para_operativo(operativo: Operativo) -> bool:
    """
    La asistencia se habilita cuando el operativo está EN_CURSO (por quórum completado o activación)
    o ya tiene registros de asistencia/finalización para consulta de reporte.
    """
    if operativo.estado in {
        Operativo.EstadoOperativo.EN_CURSO,
        Operativo.EstadoOperativo.FINALIZADO,
    }:
        return True
    return quorum_operativo_completado(operativo)


def obtener_asignaciones_aceptadas_por_antiguedad(operativo: Operativo) -> QuerySet[AsignacionOperativo]:
    """
    Retorna las asignaciones aceptadas/confirmadas de un operativo ordenadas por antigüedad
    en la fundación (fecha_ingreso ascendente = más antiguo primero), con desempate estable.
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
    """
    return obtener_asignaciones_aceptadas_por_antiguedad(operativo).first()


def usuario_puede_pasar_asistencia(user, operativo: Operativo) -> tuple[bool, AsignacionOperativo | None, str]:
    """
    Verifica si el usuario autenticado puede pasar asistencia en el operativo:
    - El operativo debe estar habilitado (quórum completado / EN_CURSO).
    - Debe ser el voluntario más antiguo aceptado/confirmado de ese operativo.
    """
    if user is None or not getattr(user, "is_authenticated", False):
        return False, None, "Debes iniciar sesión para pasar asistencia."

    if not asistencia_habilitada_para_operativo(operativo):
        return (
            False,
            None,
            "La asistencia se habilita cuando se completa el quórum de convocados y el operativo pasa a EN_CURSO.",
        )

    lider = obtener_lider_asistencia_operativo(operativo)
    if lider is None:
        return (
            False,
            None,
            "No hay voluntarios aceptados/confirmados activos en este operativo para tomar asistencia.",
        )

    if lider.voluntario.usuario_id is None or lider.voluntario.usuario_id != user.pk:
        return (
            False,
            lider,
            f"Solo el voluntario más antiguo aceptado en este operativo ({lider.voluntario.nombre_completo}) "
            "está habilitado para pasar asistencia.",
        )

    return True, lider, ""