"""
Vistas para el módulo 'missions' de PRO-12.
Incluye filtro de candidatos por disponibilidad, documentos aprobados vigentes,
distancia real en kilómetros y envío de convocatoria por correo con auditoría en MongoDB Atlas.
"""

from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from accounts.rbac import roles_requeridos
from core.audit import AccionAuditoria, registrar_evento
from core.geo import calcular_distancia_km
from core.notifications import enviar_correo_convocatoria
from missions.forms import AsignacionOperativoForm, OperativoForm
from missions.models import AsignacionOperativo, Operativo
from volunteers.models import DocumentoVoluntario, Voluntario


def _es_rol_gestor(user) -> bool:
    rol = getattr(user, "rol", None)
    codigo = (getattr(rol, "codigo", None) or (rol if isinstance(rol, str) else "")).upper()
    return codigo in {"ADMIN", "COORDINADOR"} or bool(user.is_superuser)


def _obtener_candidatos_convocatoria(operativo: Operativo, radio_km: int) -> list[dict]:
    """
    Filtra voluntarios elegibles para convocatoria:
    1. Estado ACTIVO
    2. Disponible para convocatoria (disponible_para_convocatoria=True)
    3. Al menos un documento APROBADO y no vencido
    4. No asignado previamente al mismo operativo
    5. Distancia entre comuna del voluntario y comuna del operativo <= radio_km
    Ordena por menor distancia en km.
    """
    hoy = timezone.localdate()
    asignados_ids = set(
        operativo.asignaciones.values_list("voluntario_id", flat=True)
    )

    elegibles_qs = (
        Voluntario.objects.filter(
            estado=Voluntario.Estado.ACTIVO,
            disponible_para_convocatoria=True,
            documentos__estado=DocumentoVoluntario.EstadoRevision.APROBADO,
        )
        .exclude(documentos__fecha_vencimiento__lt=hoy)
        .exclude(pk__in=asignados_ids)
        .distinct()
    )

    candidatos = []
    for vol in elegibles_qs:
        distancia_km, fuente = calcular_distancia_km(vol.comuna, operativo.comuna)
        if distancia_km is None or distancia_km > radio_km:
            continue
        candidatos.append(
            {
                "voluntario": vol,
                "distancia_km": distancia_km,
                "fuente_distancia": fuente,
            }
        )

    candidatos.sort(key=lambda item: (item["distancia_km"], item["voluntario"].apellidos))
    return candidatos


@login_required
def lista_operativos_view(request):
    estado_filtro = (request.GET.get("estado") or "").strip().upper()
    q = (request.GET.get("q") or "").strip()

    queryset = Operativo.objects.prefetch_related("asignaciones__voluntario").all()

    if not _es_rol_gestor(request.user):
        queryset = queryset.exclude(estado=Operativo.EstadoOperativo.CANCELADO)

    if estado_filtro in Operativo.EstadoOperativo.values:
        queryset = queryset.filter(estado=estado_filtro)

    if q:
        queryset = (
            queryset.filter(titulo__icontains=q)
            | queryset.filter(comuna__icontains=q)
            | queryset.filter(direccion_o_sector__icontains=q)
        )

    return render(
        request,
        "missions/lista_operativos.html",
        {
            "operativos": queryset.distinct(),
            "estado_filtro": estado_filtro,
            "q": q,
            "estados": Operativo.EstadoOperativo.choices,
            "es_gestor": _es_rol_gestor(request.user),
        },
    )


@login_required
@roles_requeridos("ADMIN", "COORDINADOR")
@require_http_methods(["GET", "POST"])
def crear_operativo_view(request):
    form = OperativoForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        operativo = form.save(commit=False)
        operativo.creado_por = request.user
        operativo.save()

        registrar_evento(
            request=request,
            accion=AccionAuditoria.CREACION_OPERATIVO,
            modelo_afectado="Operativo",
            objeto_id=operativo.pk,
            detalle=(
                f"Operativo '{operativo.titulo}' en {operativo.comuna} "
                f"(radio {operativo.radio_maximo_km} km, cupo {operativo.cupo_voluntarios})."
            ),
        )

        messages.success(request, f"Operativo '{operativo.titulo}' creado correctamente.")
        return redirect("missions:detalle", pk=operativo.pk)

    return render(
        request,
        "missions/form_operativo.html",
        {
            "form": form,
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def detalle_operativo_view(request, pk: int):
    operativo = get_object_or_404(
        Operativo.objects.prefetch_related("asignaciones__voluntario"),
        pk=pk,
    )
    es_gestor = _es_rol_gestor(request.user)
    form_asignacion = None

    try:
        radio_filtro = max(1, int(request.GET.get("radio_km", operativo.radio_maximo_km)))
    except ValueError:
        radio_filtro = operativo.radio_maximo_km

    candidatos = _obtener_candidatos_convocatoria(operativo, radio_filtro) if es_gestor else []

    if es_gestor:
        form_asignacion = AsignacionOperativoForm(
            request.POST if request.method == "POST" else None,
            operativo=operativo,
        )
        if request.method == "POST" and form_asignacion.is_valid():
            asignacion = form_asignacion.save(commit=False)
            asignacion.operativo = operativo
            asignacion.asignado_por = request.user
            dist_km, _ = calcular_distancia_km(asignacion.voluntario.comuna, operativo.comuna)
            if dist_km is not None:
                asignacion.distancia_estimada_km = Decimal(str(dist_km))

            try:
                asignacion.save()
            except ValidationError as exc:
                for campo, errores in exc.message_dict.items():
                    for error in errores:
                        form_asignacion.add_error(
                            campo if campo in form_asignacion.fields else None,
                            error,
                        )
            else:
                url_detalle = request.build_absolute_uri(
                    reverse("missions:detalle", kwargs={"pk": operativo.pk})
                )
                enviado, canal = enviar_correo_convocatoria(
                    destinatario_email=asignacion.voluntario.email,
                    destinatario_nombre=asignacion.voluntario.nombre_completo,
                    operativo_titulo=operativo.titulo,
                    operativo_comuna=operativo.comuna,
                    operativo_sector=operativo.direccion_o_sector,
                    fecha_inicio_texto=str(operativo.fecha_inicio),
                    distancia_km=dist_km,
                    url_detalle=url_detalle,
                )
                if enviado:
                    asignacion.correo_convocatoria_enviado = True
                    asignacion.save(update_fields=["correo_convocatoria_enviado"])

                registrar_evento(
                    request=request,
                    accion=AccionAuditoria.ASIGNACION_OPERATIVO,
                    modelo_afectado="AsignacionOperativo",
                    objeto_id=asignacion.pk,
                    detalle=(
                        f"Voluntario {asignacion.voluntario.rut} convocado a '{operativo.titulo}' "
                        f"({dist_km} km, correo={canal})."
                    ),
                )
                messages.success(
                    request,
                    f"Voluntario {asignacion.voluntario.nombre_completo} convocado (correo: {canal}).",
                )
                return redirect("missions:detalle", pk=operativo.pk)
    elif request.method == "POST":
        raise PermissionDenied("Solo ADMIN o COORDINADOR pueden asignar voluntarios a operativos.")

    return render(
        request,
        "missions/detalle_operativo.html",
        {
            "operativo": operativo,
            "asignaciones": operativo.asignaciones.select_related("voluntario").all(),
            "form_asignacion": form_asignacion,
            "es_gestor": es_gestor,
            "estados_asignacion": AsignacionOperativo.EstadoAsignacion.choices,
            "candidatos": candidatos,
            "radio_filtro": radio_filtro,
        },
    )


@login_required
@roles_requeridos("ADMIN", "COORDINADOR")
@require_http_methods(["POST"])
def convocar_por_filtro_view(request, pk: int):
    """
    Convoca automáticamente por correo a los voluntarios elegibles dentro del radio (km),
    con disponibilidad y documentación aprobada vigente, hasta completar los cupos disponibles.
    """
    operativo = get_object_or_404(Operativo, pk=pk)
    if operativo.cupos_disponibles <= 0:
        messages.warning(request, "El operativo ya no tiene cupos disponibles.")
        return redirect("missions:detalle", pk=operativo.pk)

    try:
        radio_km = max(1, int(request.POST.get("radio_km", operativo.radio_maximo_km)))
    except ValueError:
        radio_km = operativo.radio_maximo_km

    rol_operativo = (request.POST.get("rol_en_operativo") or "Apoyo Operativo").strip()
    candidatos = _obtener_candidatos_convocatoria(operativo, radio_km)

    if not candidatos:
        messages.warning(
            request,
            f"No se encontraron voluntarios disponibles y con documentos aprobados dentro de {radio_km} km de {operativo.comuna}.",
        )
        return redirect(f"{reverse('missions:detalle', kwargs={'pk': operativo.pk})}?radio_km={radio_km}")

    url_detalle = request.build_absolute_uri(reverse("missions:detalle", kwargs={"pk": operativo.pk}))
    convocados_count = 0
    correos_enviados = 0

    for item in candidatos:
        if operativo.cupos_disponibles <= 0:
            break
        vol = item["voluntario"]
        dist_km = item["distancia_km"]

        asignacion = AsignacionOperativo(
            operativo=operativo,
            voluntario=vol,
            rol_en_operativo=rol_operativo,
            distancia_estimada_km=Decimal(str(dist_km)),
            estado=AsignacionOperativo.EstadoAsignacion.CONVOCADO,
            asignado_por=request.user,
            observaciones=f"Convocado por filtro geográfico ({dist_km} km).",
        )
        asignacion.save()
        convocados_count += 1

        enviado, canal = enviar_correo_convocatoria(
            destinatario_email=vol.email,
            destinatario_nombre=vol.nombre_completo,
            operativo_titulo=operativo.titulo,
            operativo_comuna=operativo.comuna,
            operativo_sector=operativo.direccion_o_sector,
            fecha_inicio_texto=str(operativo.fecha_inicio),
            distancia_km=dist_km,
            url_detalle=url_detalle,
        )
        if enviado:
            asignacion.correo_convocatoria_enviado = True
            asignacion.save(update_fields=["correo_convocatoria_enviado"])
            correos_enviados += 1

        registrar_evento(
            request=request,
            accion=AccionAuditoria.ASIGNACION_OPERATIVO,
            modelo_afectado="AsignacionOperativo",
            objeto_id=asignacion.pk,
            detalle=(
                f"Convocatoria masiva filtrada: {vol.rut} ({vol.comuna}, {dist_km} km) "
                f"-> '{operativo.titulo}' (correo={canal})."
            ),
            metadatos={"distancia_km": dist_km, "fuente": item["fuente_distancia"], "correo_enviado": enviado},
        )

    messages.success(
        request,
        f"Convocatoria completada: {convocados_count} voluntario(s) convocado(s) dentro de {radio_km} km "
        f"({correos_enviados} correo(s) enviado(s)).",
    )
    return redirect(f"{reverse('missions:detalle', kwargs={'pk': operativo.pk})}?radio_km={radio_km}")


@login_required
@roles_requeridos("ADMIN", "COORDINADOR")
@require_http_methods(["POST"])
def actualizar_asignacion_view(request, asignacion_id: int):
    asignacion = get_object_or_404(
        AsignacionOperativo.objects.select_related("operativo", "voluntario"),
        pk=asignacion_id,
    )
    nuevo_estado = (request.POST.get("estado") or "").strip().upper()
    if nuevo_estado not in AsignacionOperativo.EstadoAsignacion.values:
        messages.error(request, "Estado de asignación no válido.")
        return redirect("missions:detalle", pk=asignacion.operativo.pk)

    asignacion.estado = nuevo_estado
    try:
        asignacion.save()
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
    else:
        registrar_evento(
            request=request,
            accion=AccionAuditoria.ESTADO_ASIGNACION,
            modelo_afectado="AsignacionOperativo",
            objeto_id=asignacion.pk,
            detalle=f"Asignación de {asignacion.voluntario.rut} en '{asignacion.operativo.titulo}' -> {nuevo_estado}.",
        )
        messages.success(
            request,
            f"Asignación de {asignacion.voluntario.nombre_completo} actualizada a {asignacion.get_estado_display()}.",
        )
    return redirect("missions:detalle", pk=asignacion.operativo.pk)