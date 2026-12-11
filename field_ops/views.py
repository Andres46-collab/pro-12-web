"""
Vistas para el módulo 'field_ops' de PRO-12:
- Pase de asistencia por el voluntario más antiguo aceptado al completarse el quórum (EN_CURSO).
- Redirección automática al reporte de asistencia al guardar.
- Reporte de asistencia consolidado por operativo.
- Cierre administrativo del operativo con comentario y auditoría.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from accounts.rbac import roles_requeridos
from core.audit import AccionAuditoria, registrar_evento
from field_ops.models import CierreAdministrativoOperativo, RegistroAsistencia
from field_ops.selectors import (
    asistencia_habilitada_para_operativo,
    obtener_asignaciones_aceptadas_por_antiguedad,
    obtener_lider_asistencia_operativo,
    sincronizar_estado_por_quorum,
    usuario_puede_pasar_asistencia,
)
from missions.models import AsignacionOperativo, Operativo


def _es_rol_gestor(user) -> bool:
    rol = getattr(user, "rol", None)
    codigo = (getattr(rol, "codigo", None) or (rol if isinstance(rol, str) else "")).upper()
    return codigo in {"ADMIN", "COORDINADOR"} or bool(user.is_superuser)


@login_required
@require_http_methods(["GET", "POST"])
def pasar_asistencia_view(request, operativo_id: int):
    """
    Permite pasar asistencia (PRESENTE, AUSENTE, JUSTIFICADO) al voluntario más antiguo
    aceptado del operativo una vez completado el quórum (operativo EN_CURSO).
    Al guardar, redirige al reporte de asistencia.
    """
    operativo = get_object_or_404(Operativo, pk=operativo_id)
    sincronizar_estado_por_quorum(operativo, request=request)

    habilitado, asignacion_lider, motivo = usuario_puede_pasar_asistencia(request.user, operativo)
    if not habilitado:
        messages.error(request, motivo)
        raise PermissionDenied(motivo)

    asignaciones_aceptadas = list(obtener_asignaciones_aceptadas_por_antiguedad(operativo))
    registros_previos = {
        reg.asignacion_id: reg
        for reg in RegistroAsistencia.objects.filter(operativo=operativo).select_related("voluntario")
    }

    if request.method == "POST":
        ahora = timezone.now()
        actualizados = 0

        with transaction.atomic():
            habilitado_tx, lider_tx, motivo_tx = usuario_puede_pasar_asistencia(request.user, operativo)
            if not habilitado_tx or lider_tx is None:
                messages.error(request, motivo_tx)
                raise PermissionDenied(motivo_tx)

            asignaciones_tx = list(
                AsignacionOperativo.objects.select_for_update()
                .select_related("voluntario")
                .filter(pk__in=[a.pk for a in asignaciones_aceptadas])
                .order_by(
                    "voluntario__fecha_ingreso",
                    "fecha_asignacion",
                    "voluntario__pk",
                    "pk",
                )
            )

            for asig in asignaciones_tx:
                estado_raw = (request.POST.get(f"estado_{asig.pk}") or "").strip().upper()
                observacion = (request.POST.get(f"observacion_{asig.pk}") or "").strip()[:255]

                if estado_raw not in RegistroAsistencia.EstadoAsistencia.values:
                    continue

                RegistroAsistencia.objects.update_or_create(
                    operativo=operativo,
                    asignacion=asig,
                    defaults={
                        "voluntario": asig.voluntario,
                        "estado": estado_raw,
                        "observacion": observacion,
                        "registrado_por": request.user,
                        "fecha_registro": ahora,
                    },
                )

                if estado_raw == RegistroAsistencia.EstadoAsistencia.PRESENTE:
                    if asig.estado != AsignacionOperativo.EstadoAsignacion.ASISTIO:
                        asig.estado = AsignacionOperativo.EstadoAsignacion.ASISTIO
                        asig.save(update_fields=["estado"])
                elif asig.estado == AsignacionOperativo.EstadoAsignacion.ASISTIO:
                    asig.estado = AsignacionOperativo.EstadoAsignacion.CONFIRMADO
                    asig.save(update_fields=["estado"])

                actualizados += 1

        registrar_evento(
            request=request,
            accion=AccionAuditoria.ASISTENCIA_REGISTRADA,
            modelo_afectado="Operativo",
            objeto_id=operativo.pk,
            detalle=(
                f"Asistencia registrada en '{operativo.titulo}' por voluntario más antiguo aceptado "
                f"{asignacion_lider.voluntario.nombre_completo} ({asignacion_lider.voluntario.rut}): "
                f"{actualizados} voluntario(s) actualizado(s)."
            ),
            metadatos={
                "lider_voluntario_id": asignacion_lider.voluntario.pk,
                "lider_fecha_ingreso": str(asignacion_lider.voluntario.fecha_ingreso),
                "total_actualizados": actualizados,
            },
        )

        messages.success(
            request,
            f"Asistencia guardada ({actualizados} registro(s)). Revisa el reporte de asistencia del operativo.",
        )
        return redirect(reverse("field_ops:reporte_asistencia", kwargs={"operativo_id": operativo.pk}))

    filas = []
    for idx, asig in enumerate(asignaciones_aceptadas, start=1):
        reg_actual = registros_previos.get(asig.pk)
        estado_actual = (
            reg_actual.estado
            if reg_actual is not None
            else (
                RegistroAsistencia.EstadoAsistencia.PRESENTE
                if asig.estado == AsignacionOperativo.EstadoAsignacion.ASISTIO
                else ""
            )
        )
        filas.append(
            {
                "orden_antiguedad": idx,
                "asignacion": asig,
                "voluntario": asig.voluntario,
                "registro": reg_actual,
                "estado_asistencia": estado_actual,
                "observacion": reg_actual.observacion if reg_actual else "",
                "es_lider_antiguedad": asignacion_lider is not None and asig.pk == asignacion_lider.pk,
            }
        )

    return render(
        request,
        "field_ops/pasar_asistencia.html",
        {
            "operativo": operativo,
            "asignacion_lider": asignacion_lider,
            "filas": filas,
            "estados_asistencia": RegistroAsistencia.EstadoAsistencia.choices,
        },
    )


@login_required
@require_http_methods(["GET"])
def reporte_asistencia_view(request, operativo_id: int):
    """Muestra el reporte consolidado de asistencia para un operativo."""
    operativo = get_object_or_404(Operativo, pk=operativo_id)
    sincronizar_estado_por_quorum(operativo, request=request)

    registros = list(
        RegistroAsistencia.objects.filter(operativo=operativo)
        .select_related("voluntario", "asignacion", "registrado_por")
        .order_by("voluntario__fecha_ingreso", "voluntario__apellidos", "voluntario__nombres")
    )

    presentes = sum(1 for r in registros if r.estado == RegistroAsistencia.EstadoAsistencia.PRESENTE)
    ausentes = sum(1 for r in registros if r.estado == RegistroAsistencia.EstadoAsistencia.AUSENTE)
    justificados = sum(1 for r in registros if r.estado == RegistroAsistencia.EstadoAsistencia.JUSTIFICADO)

    asignacion_lider = obtener_lider_asistencia_operativo(operativo)
    es_lider_asistencia = bool(
        asignacion_lider
        and asignacion_lider.voluntario.usuario_id is not None
        and asignacion_lider.voluntario.usuario_id == request.user.pk
    )
    cierre_admin = CierreAdministrativoOperativo.objects.filter(operativo=operativo).first()

    return render(
        request,
        "field_ops/reporte_asistencia.html",
        {
            "operativo": operativo,
            "registros": registros,
            "resumen": {
                "total_registrados": len(registros),
                "presentes": presentes,
                "ausentes": ausentes,
                "justificados": justificados,
            },
            "asignacion_lider": asignacion_lider,
            "es_lider_asistencia": es_lider_asistencia,
            "asistencia_habilitada": asistencia_habilitada_para_operativo(operativo),
            "es_gestor": _es_rol_gestor(request.user),
            "cierre_admin": cierre_admin,
        },
    )


@login_required
@roles_requeridos("ADMIN", "COORDINADOR")
@require_http_methods(["POST"])
def cerrar_operativo_administrativo_view(request, operativo_id: int):
    """Realiza el cierre administrativo del operativo con comentario y auditoría."""
    operativo = get_object_or_404(Operativo, pk=operativo_id)
    estado_cierre = (request.POST.get("estado_cierre") or CierreAdministrativoOperativo.ResultadoCierre.FINALIZADO).strip().upper()
    comentario_cierre = (request.POST.get("comentario_cierre") or "").strip()

    if estado_cierre not in CierreAdministrativoOperativo.ResultadoCierre.values:
        estado_cierre = CierreAdministrativoOperativo.ResultadoCierre.FINALIZADO

    if not comentario_cierre:
        messages.error(request, "Debes indicar un comentario para el cierre administrativo del operativo.")
        return redirect("missions:detalle", pk=operativo.pk)

    ahora = timezone.now()
    with transaction.atomic():
        operativo_lock = Operativo.objects.select_for_update().get(pk=operativo.pk)
        operativo_lock.estado = estado_cierre
        if estado_cierre == Operativo.EstadoOperativo.FINALIZADO and not operativo_lock.fecha_termino:
            operativo_lock.fecha_termino = ahora
        operativo_lock.save(update_fields=["estado", "fecha_termino", "fecha_actualizacion"])

        cierre, _ = CierreAdministrativoOperativo.objects.update_or_create(
            operativo=operativo_lock,
            defaults={
                "estado_cierre": estado_cierre,
                "comentario_cierre": comentario_cierre,
                "cerrado_por": request.user,
                "fecha_cierre": ahora,
            },
        )

    registrar_evento(
        request=request,
        accion=AccionAuditoria.ESTADO_ASIGNACION,
        modelo_afectado="Operativo",
        objeto_id=operativo_lock.pk,
        detalle=(
            f"Cierre administrativo de operativo '{operativo_lock.titulo}' -> {estado_cierre} "
            f"por {request.user}. Comentario: {comentario_cierre}"
        ),
        metadatos={"cierre_id": cierre.pk, "estado_cierre": estado_cierre},
    )

    messages.success(
        request,
        f"Operativo '{operativo_lock.titulo}' cerrado administrativamente como {operativo_lock.get_estado_display()}.",
    )
    return redirect("missions:detalle", pk=operativo_lock.pk)