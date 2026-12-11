"""
Vistas para el módulo 'field_ops' de PRO-12:
Gestión de asistencia en terreno a cargo del voluntario más antiguo aceptado en el operativo.
"""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from core.audit import AccionAuditoria, registrar_evento
from field_ops.models import RegistroAsistencia
from field_ops.selectors import (
    obtener_asignaciones_aceptadas_por_antiguedad,
    obtener_lider_asistencia_operativo,
    usuario_puede_pasar_asistencia,
)
from missions.models import AsignacionOperativo, Operativo


@login_required
@require_http_methods(["GET", "POST"])
def pasar_asistencia_view(request, operativo_id: int):
    """
    Permite pasar asistencia (PRESENTE, AUSENTE, JUSTIFICADO) exclusivamente al
    voluntario con mayor antigüedad (fecha_ingreso más antigua) entre los aceptados/confirmados
    del operativo indicado.
    """
    operativo = get_object_or_404(Operativo, pk=operativo_id)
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
            # Revalida en transacción quién es el voluntario más antiguo aceptado vigente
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

                registro, _ = RegistroAsistencia.objects.update_or_create(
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
            f"Asistencia guardada correctamente para {actualizados} voluntario(s) aceptado(s).",
        )
        return redirect(reverse("field_ops:asistencia", kwargs={"operativo_id": operativo.pk}))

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