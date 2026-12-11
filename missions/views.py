"""
Vistas para el módulo 'missions' de PRO-12.
Incluye solicitud pública anti-bot, análisis y resolución de solicitudes para gestores,
convocatoria automática al levantar operativo según distancia, anillos geográficos,
disponibilidad horaria, disponibilidad general, estado activo y documentos vigentes,
aceptación/rechazo con cupos FIFO, bloqueo SELECT FOR UPDATE, ventana de 2 horas,
escalamiento automático al siguiente candidato, sección de operativos cancelados,
edición/reactivación de operativos y líder de asistencia por mayor antigüedad.
"""

import json
import time
from datetime import datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from accounts.rbac import roles_requeridos
from core.audit import AccionAuditoria, registrar_evento
from core.geo import CHOICES_COMUNAS, calcular_distancia_km
from core.notifications import enviar_correo_convocatoria
from field_ops.selectors import obtener_lider_asistencia_operativo
from missions.forms import AsignacionOperativoForm, OperativoForm
from missions.models import AsignacionOperativo, Operativo, SolicitudAyuda
from volunteers.models import DocumentoVoluntario, Voluntario

RESPUESTA_RECHAZO_POR_DEFECTO = (
    "Estimado/a solicitante: tras revisar tu solicitud en PRO-12, te informamos que "
    "actualmente no podemos efectuar la ayuda requerida debido a que se encuentra fuera "
    "de nuestro alcance o capacidad operativa disponible en este momento."
)

NOMBRES_DIAS_ES = {
    0: "Lunes",
    1: "Martes",
    2: "Miércoles",
    3: "Jueves",
    4: "Viernes",
    5: "Sábado",
    6: "Domingo",
}

VENTANA_CONVOCATORIA_HORAS = 2


def _es_rol_gestor(user) -> bool:
    rol = getattr(user, "rol", None)
    codigo = (getattr(rol, "codigo", None) or (rol if isinstance(rol, str) else "")).upper()
    return codigo in {"ADMIN", "COORDINADOR"} or bool(user.is_superuser)


def _normalizar_comuna(valor: str | None) -> str:
    return " ".join((valor or "").strip().lower().split())


def _determinar_anillo_distancia(
    comuna_vol: str,
    comuna_op: str,
    distancia_km: float,
    radio_max_km: int,
) -> int | None:
    """
    Determina el anillo geográfico del candidato:
    - Anillo 1: misma comuna (0 km)
    - Anillo 2: distancia <= 10 km
    - Anillo 3: distancia <= 20 km (o hasta radio_max_km si es mayor)
    """
    limite_superior = max(20, int(radio_max_km or 20))
    if distancia_km > limite_superior:
        return None

    if _normalizar_comuna(comuna_vol) == _normalizar_comuna(comuna_op) or distancia_km <= 0.0:
        return 1
    if distancia_km <= 10.0:
        return 2
    return 3


def _voluntario_tiene_disponibilidad_para_operativo(voluntario: Voluntario, operativo: Operativo) -> bool:
    """
    Verifica si el voluntario declaró disponibilidad acorde al día y hora de inicio del operativo.
    Si la disponibilidad está vacía, no bloquea; si contiene planilla JSON, exige que el día
    esté activo y que la hora del operativo caiga dentro de al menos un bloque horario.
    """
    raw = (voluntario.disponibilidad_horaria or "").strip()
    if not raw:
        return True

    try:
        data = json.loads(raw)
    except (ValueError, TypeError):
        return True

    if not isinstance(data, dict) or not data:
        return True

    fecha_local = timezone.localtime(operativo.fecha_inicio)
    dia_nombre = NOMBRES_DIAS_ES.get(fecha_local.weekday())
    bloques = data.get(dia_nombre) or []
    if not bloques:
        return False

    hora_op = fecha_local.strftime("%H:%M")
    for bloque in bloques:
        if not isinstance(bloque, dict):
            continue
        inicio = (bloque.get("inicio") or "").strip()
        fin = (bloque.get("fin") or "").strip()
        if inicio and fin and inicio <= hora_op <= fin:
            return True
        if inicio and not fin and hora_op >= inicio:
            return True
        if fin and not inicio and hora_op <= fin:
            return True

    return False


def _obtener_candidatos_convocatoria(operativo: Operativo, radio_km: int) -> list[dict]:
    """
    Filtra voluntarios elegibles sin exponer documentos ni datos sensibles de terceros
    y los ordena por anillo geográfico (1 -> 2 -> 3), distancia y apellido:
    1. Estado ACTIVO
    2. Disponible para convocatoria (disponible_para_convocatoria=True)
    3. Al menos un documento APROBADO y no vencido
    4. No asignado previamente al mismo operativo
    5. Distancia entre comuna del voluntario y comuna del operativo <= radio_km
    6. Disponibilidad horaria acorde al día y hora del operativo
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
        if not _voluntario_tiene_disponibilidad_para_operativo(vol, operativo):
            continue
        distancia_raw, fuente = calcular_distancia_km(vol.comuna, operativo.comuna)
        if distancia_raw is None:
            continue

        distancia_float = float(distancia_raw)
        if distancia_float > float(radio_km):
            continue

        anillo = _determinar_anillo_distancia(
            comuna_vol=vol.comuna,
            comuna_op=operativo.comuna,
            distancia_km=distancia_float,
            radio_max_km=radio_km,
        )
        if anillo is None:
            continue

        candidatos.append(
            {
                "voluntario": vol,
                "distancia_km": round(distancia_float, 2),
                "fuente_distancia": fuente,
                "anillo": anillo,
            }
        )

    candidatos.sort(
        key=lambda item: (
            item["anillo"],
            item["distancia_km"],
            item["voluntario"].apellidos or "",
        )
    )
    return candidatos


def _enviar_convocatorias_a_candidatos(
    request, operativo: Operativo, candidatos: list[dict], rol_operativo: str
) -> tuple[int, int]:
    """Registra convocatorias iniciales y envía correo al portal del voluntario."""
    url_portal = f"{request.build_absolute_uri(reverse('volunteers:mi_portal'))}?tab=convocatorias"
    convocados_count = 0
    correos_enviados = 0

    for item in candidatos:
        vol = item["voluntario"]
        dist_km = item["distancia_km"]
        anillo = item.get("anillo", 1)

        asignacion = AsignacionOperativo(
            operativo=operativo,
            voluntario=vol,
            rol_en_operativo=rol_operativo,
            distancia_estimada_km=Decimal(str(dist_km)),
            estado=AsignacionOperativo.EstadoAsignacion.CONVOCADO,
            asignado_por=request.user,
            observaciones=(
                f"Convocado automáticamente (Anillo {anillo}, {dist_km} km, "
                f"disponibilidad y documentos vigentes)."
            ),
        )
        asignacion.save()
        convocados_count += 1

        enviado, canal = enviar_correo_convocatoria(
            destinatario_email=vol.email,
            destinatario_nombre=vol.nombre_completo,
            operativo_titulo=operativo.titulo,
            operativo_comuna=operativo.comuna,
            operativo_sector=operativo.direccion_o_sector,
            fecha_inicio_texto=str(timezone.localtime(operativo.fecha_inicio)),
            distancia_km=dist_km,
            url_detalle=url_portal,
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
                f"Convocatoria enviada: {vol.rut} ({vol.comuna}, Anillo {anillo}, {dist_km} km) "
                f"-> '{operativo.titulo}' (correo={canal})."
            ),
            metadatos={
                "anillo": anillo,
                "distancia_km": dist_km,
                "fuente": item["fuente_distancia"],
                "correo_enviado": enviado,
            },
        )

    return convocados_count, correos_enviados


def _convocar_siguiente_disponible(request, operativo: Operativo) -> Voluntario | None:
    """
    Cuando un voluntario rechaza o cancela una convocatoria (o vence su ventana de 2h),
    busca al siguiente candidato apto más cercano (ordenado por anillo geográfico y distancia)
    y le envía convocatoria.
    """
    if operativo.estado == Operativo.EstadoOperativo.CANCELADO:
        return None

    activos_o_pendientes = operativo.asignaciones.filter(
        estado__in=[
            AsignacionOperativo.EstadoAsignacion.CONVOCADO,
            AsignacionOperativo.EstadoAsignacion.CONFIRMADO,
            AsignacionOperativo.EstadoAsignacion.ASISTIO,
        ]
    ).count()

    if activos_o_pendientes >= operativo.cupo_voluntarios:
        return None

    candidatos = _obtener_candidatos_convocatoria(operativo, operativo.radio_maximo_km)
    if not candidatos:
        return None

    siguiente = candidatos[0]
    vol = siguiente["voluntario"]
    dist_km = siguiente["distancia_km"]
    anillo = siguiente.get("anillo", 1)

    asignacion = AsignacionOperativo.objects.create(
        operativo=operativo,
        voluntario=vol,
        rol_en_operativo="Apoyo Operativo",
        distancia_estimada_km=Decimal(str(dist_km)),
        estado=AsignacionOperativo.EstadoAsignacion.CONVOCADO,
        asignado_por=request.user,
        observaciones=f"Convocado automáticamente por reemplazo FIFO (Anillo {anillo}, {dist_km} km).",
    )

    url_portal = f"{request.build_absolute_uri(reverse('volunteers:mi_portal'))}?tab=convocatorias"
    enviado, canal = enviar_correo_convocatoria(
        destinatario_email=vol.email,
        destinatario_nombre=vol.nombre_completo,
        operativo_titulo=operativo.titulo,
        operativo_comuna=operativo.comuna,
        operativo_sector=operativo.direccion_o_sector,
        fecha_inicio_texto=str(timezone.localtime(operativo.fecha_inicio)),
        distancia_km=dist_km,
        url_detalle=url_portal,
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
            f"Escalamiento automático tras rechazo/baja: convocado {vol.comuna} "
            f"(Anillo {anillo}, {dist_km} km) -> '{operativo.titulo}' (correo={canal})."
        ),
        metadatos={"anillo": anillo, "distancia_km": dist_km, "correo_enviado": enviado},
    )
    return vol


def _obtener_limite_ventana_convocatoria(asignacion: AsignacionOperativo) -> datetime:
    """Retorna el instante límite (2 horas desde fecha_asignacion) para responder."""
    base_dt = asignacion.fecha_asignacion or timezone.now()
    return base_dt + timedelta(hours=VENTANA_CONVOCATORIA_HORAS)


def _expirar_convocatorias_vencidas(request, operativo_lock: Operativo) -> int:
    """
    Revisa convocatorias en estado CONVOCADO cuya ventana de 2 horas haya expirado,
    las pasa a BAJA y dispara el escalamiento al siguiente voluntario disponible.
    Debe ejecutarse dentro de transaction.atomic() con operativo_lock ya bloqueado.
    """
    ahora = timezone.now()
    limite_asignacion = ahora - timedelta(hours=VENTANA_CONVOCATORIA_HORAS)

    vencidas = list(
        operativo_lock.asignaciones.select_for_update()
        .select_related("voluntario")
        .filter(
            estado=AsignacionOperativo.EstadoAsignacion.CONVOCADO,
            fecha_asignacion__lte=limite_asignacion,
        )
        .order_by("fecha_asignacion", "pk")
    )

    expiradas_count = 0
    for asig_vencida in vencidas:
        asig_vencida.estado = AsignacionOperativo.EstadoAsignacion.BAJA
        asig_vencida.fecha_respuesta = ahora
        if not asig_vencida.observaciones:
            asig_vencida.observaciones = (
                f"Baja automática por vencimiento de ventana de {VENTANA_CONVOCATORIA_HORAS}h."
            )
        asig_vencida.save()
        expiradas_count += 1

        registrar_evento(
            request=request,
            accion=AccionAuditoria.ESTADO_ASIGNACION,
            modelo_afectado="AsignacionOperativo",
            objeto_id=asig_vencida.pk,
            detalle=(
                f"Convocatoria vencida tras {VENTANA_CONVOCATORIA_HORAS}h para "
                f"{asig_vencida.voluntario.nombre_completo} en '{operativo_lock.titulo}'."
            ),
            metadatos={"motivo": "ventana_2h_expirada"},
        )
        _convocar_siguiente_disponible(request, operativo_lock)

    return expiradas_count


@require_http_methods(["GET", "POST"])
def solicitar_ayuda_view(request):
    """Formulario público con protección anti-bot para registrar solicitudes de ayuda."""
    enviada = False
    error = None
    form_data = {}
    ahora = time.time()

    if request.method == "POST":
        form_data = {
            "nombre_solicitante": (request.POST.get("nombre_solicitante") or "").strip(),
            "telefono": (request.POST.get("telefono") or "").strip(),
            "correo": (request.POST.get("correo") or "").strip(),
            "comuna": (request.POST.get("comuna") or "").strip(),
            "direccion_o_sector": (request.POST.get("direccion_o_sector") or "").strip(),
            "tipo_ayuda": (request.POST.get("tipo_ayuda") or "").strip(),
            "detalle": (request.POST.get("detalle") or "").strip(),
        }
        honeypot = (request.POST.get("sitio_web") or "").strip()
        no_soy_robot = request.POST.get("no_soy_robot") == "on"
        try:
            ts_inicio = float(request.POST.get("form_ts") or "0")
        except ValueError:
            ts_inicio = 0.0

        if honeypot:
            error = "No se pudo validar el envío del formulario."
        elif not no_soy_robot:
            error = "Debes marcar la casilla 'No soy un robot' para enviar tu solicitud."
        elif ts_inicio <= 0 or (ahora - ts_inicio) < 2.0:
            error = "El envío fue demasiado rápido. Espera unos segundos e inténtalo nuevamente."
        elif not all([
            form_data["nombre_solicitante"],
            form_data["telefono"],
            form_data["comuna"],
            form_data["direccion_o_sector"],
            form_data["tipo_ayuda"],
            form_data["detalle"],
        ]):
            error = "Por favor completa todos los campos obligatorios."
        else:
            solicitud = SolicitudAyuda.objects.create(
                nombre_solicitante=form_data["nombre_solicitante"],
                telefono=form_data["telefono"],
                correo=form_data["correo"],
                comuna=form_data["comuna"],
                direccion_o_sector=form_data["direccion_o_sector"],
                tipo_ayuda=form_data["tipo_ayuda"],
                detalle=form_data["detalle"],
                estado=SolicitudAyuda.EstadoSolicitud.NUEVA,
            )
            registrar_evento(
                request=request,
                accion=AccionAuditoria.CREACION_OPERATIVO,
                modelo_afectado="SolicitudAyuda",
                objeto_id=solicitud.pk,
                detalle=f"Nueva solicitud de ayuda pública de {solicitud.nombre_solicitante} en {solicitud.comuna}.",
            )
            enviada = True
            form_data = {}

    return render(
        request,
        "missions/solicitar_ayuda.html",
        {
            "comunas": CHOICES_COMUNAS,
            "enviada": enviada,
            "error": error,
            "form_data": form_data,
            "form_ts": f"{ahora:.2f}",
        },
    )


@login_required
@roles_requeridos("ADMIN", "COORDINADOR")
@require_http_methods(["GET", "POST"])
def detalle_solicitud_view(request, solicitud_id: int):
    """
    Abre una solicitud de ayuda para analizarla, levantar un operativo (enviando
    convocatoria automática a voluntarios aptos) o rechazarla enviando respuesta al correo.
    """
    solicitud = get_object_or_404(SolicitudAyuda, pk=solicitud_id)

    if solicitud.estado == SolicitudAyuda.EstadoSolicitud.NUEVA and request.method == "GET":
        solicitud.estado = SolicitudAyuda.EstadoSolicitud.EN_REVISION
        solicitud.save(update_fields=["estado"])

    if request.method == "POST":
        accion_decision = (request.POST.get("accion_decision") or "").strip().upper()

        if accion_decision == "ACEPTAR_OPERATIVO":
            titulo_op = (
                request.POST.get("titulo_operativo") or ""
            ).strip() or f"{solicitud.tipo_ayuda} · {solicitud.comuna}"
            tipo_op = (request.POST.get("tipo_operativo") or Operativo.TipoOperativo.APOYO_COMUNITARIO).strip()
            if tipo_op not in Operativo.TipoOperativo.values:
                tipo_op = Operativo.TipoOperativo.APOYO_COMUNITARIO

            try:
                cupo_op = max(1, int(request.POST.get("cupo_voluntarios") or 10))
            except ValueError:
                cupo_op = 10

            try:
                radio_op = max(1, int(request.POST.get("radio_maximo_km") or 15))
            except ValueError:
                radio_op = 15

            fecha_inicio_raw = (request.POST.get("fecha_inicio") or "").strip()
            fecha_inicio_op = timezone.now() + timedelta(hours=1)
            if fecha_inicio_raw:
                try:
                    dt_naive = datetime.fromisoformat(fecha_inicio_raw)
                    fecha_inicio_op = timezone.make_aware(dt_naive) if timezone.is_naive(dt_naive) else dt_naive
                except ValueError:
                    pass

            desc_op = (request.POST.get("descripcion_operativo") or "").strip() or (
                f"Solicitud de {solicitud.nombre_solicitante} (Tel: {solicitud.telefono}). "
                f"Tipo: {solicitud.tipo_ayuda}. Detalle: {solicitud.detalle}"
            )

            operativo = Operativo.objects.create(
                titulo=titulo_op[:160],
                tipo=tipo_op,
                comuna=solicitud.comuna,
                direccion_o_sector=solicitud.direccion_o_sector,
                radio_maximo_km=radio_op,
                fecha_inicio=fecha_inicio_op,
                cupo_voluntarios=cupo_op,
                estado=Operativo.EstadoOperativo.PLANIFICADO,
                descripcion=desc_op,
                creado_por=request.user,
            )

            candidatos = _obtener_candidatos_convocatoria(operativo, radio_op)
            convocados_count, correos_enviados = _enviar_convocatorias_a_candidatos(
                request=request,
                operativo=operativo,
                candidatos=candidatos,
                rol_operativo=solicitud.tipo_ayuda[:100] or "Apoyo Operativo",
            )

            solicitud.estado = SolicitudAyuda.EstadoSolicitud.ATENDIDA
            solicitud.resuelta_por = request.user
            solicitud.fecha_resolucion = timezone.now()
            solicitud.motivo_respuesta = (
                f"Aceptada y levantado operativo #{operativo.pk} ({operativo.titulo}). "
                f"Convocatorias enviadas: {convocados_count} ({correos_enviados} correo(s))."
            )
            solicitud.save(update_fields=["estado", "resuelta_por", "fecha_resolucion", "motivo_respuesta"])

            registrar_evento(
                request=request,
                accion=AccionAuditoria.CREACION_OPERATIVO,
                modelo_afectado="SolicitudAyuda",
                objeto_id=solicitud.pk,
                detalle=(
                    f"Solicitud #{solicitud.pk} aceptada y levantado operativo #{operativo.pk} "
                    f"('{operativo.titulo}'). Convocados: {convocados_count}, correos: {correos_enviados}."
                ),
            )
            messages.success(
                request,
                f"Operativo '{operativo.titulo}' levantado: {convocados_count} voluntario(s) convocado(s) "
                f"y {correos_enviados} correo(s) de convocatoria enviado(s).",
            )
            return redirect("missions:detalle", pk=operativo.pk)

        if accion_decision == "RECHAZAR_SOLICITUD":
            mensaje_rechazo = (request.POST.get("mensaje_rechazo") or "").strip()
            if not mensaje_rechazo:
                mensaje_rechazo = RESPUESTA_RECHAZO_POR_DEFECTO

            solicitud.estado = SolicitudAyuda.EstadoSolicitud.DESCARTADA
            solicitud.motivo_respuesta = mensaje_rechazo
            solicitud.resuelta_por = request.user
            solicitud.fecha_resolucion = timezone.now()

            correo_enviado = False
            if solicitud.correo:
                remitente = getattr(settings, "DEFAULT_FROM_EMAIL", None) or "no-reply@pro12.local"
                asunto = f"Respuesta a tu solicitud de ayuda en PRO-12 ({solicitud.comuna})"
                cuerpo = (
                    f"Hola {solicitud.nombre_solicitante},\n\n"
                    f"{mensaje_rechazo}\n\n"
                    f"Resumen de tu solicitud:\n"
                    f"- Tipo de ayuda: {solicitud.tipo_ayuda}\n"
                    f"- Comuna / Sector: {solicitud.comuna} · {solicitud.direccion_o_sector}\n\n"
                    f"Atentamente,\nEquipo de Coordinación PRO-12"
                )
                try:
                    enviados = send_mail(
                        subject=asunto,
                        message=cuerpo,
                        from_email=remitente,
                        recipient_list=[solicitud.correo],
                        fail_silently=False,
                    )
                    correo_enviado = enviados > 0
                except Exception:
                    correo_enviado = False

            solicitud.respuesta_enviada = correo_enviado
            solicitud.save(
                update_fields=[
                    "estado",
                    "motivo_respuesta",
                    "respuesta_enviada",
                    "resuelta_por",
                    "fecha_resolucion",
                ]
            )

            registrar_evento(
                request=request,
                accion=AccionAuditoria.ESTADO_ASIGNACION,
                modelo_afectado="SolicitudAyuda",
                objeto_id=solicitud.pk,
                detalle=(
                    f"Solicitud #{solicitud.pk} rechazada (enviada a cancelados). Correo ({solicitud.correo or 'sin correo'}) "
                    f"enviado={correo_enviado}. Motivo: {mensaje_rechazo}"
                ),
            )

            if solicitud.correo and correo_enviado:
                messages.success(
                    request,
                    f"Solicitud rechazada, respuesta enviada a {solicitud.correo} y registrada en Operativos Cancelados.",
                )
            elif solicitud.correo and not correo_enviado:
                messages.warning(
                    request,
                    "Solicitud rechazada y enviada a Operativos Cancelados, pero no se pudo confirmar el envío del correo.",
                )
            else:
                messages.info(
                    request,
                    "Solicitud rechazada y enviada a Operativos Cancelados (sin correo registrado).",
                )
            return redirect("missions:lista")

    fecha_sugerida = timezone.localtime(timezone.now() + timedelta(hours=2)).strftime("%Y-%m-%dT%H:%M")

    return render(
        request,
        "missions/detalle_solicitud.html",
        {
            "solicitud": solicitud,
            "tipos_operativo": Operativo.TipoOperativo.choices,
            "respuesta_por_defecto": solicitud.motivo_respuesta or RESPUESTA_RECHAZO_POR_DEFECTO,
            "fecha_sugerida": fecha_sugerida,
        },
    )


@login_required
def lista_operativos_view(request):
    estado_filtro = (request.GET.get("estado") or "").strip().upper()
    q = (request.GET.get("q") or "").strip()
    es_gestor = _es_rol_gestor(request.user)

    queryset = Operativo.objects.prefetch_related("asignaciones__voluntario").all()

    if not es_gestor:
        queryset = queryset.exclude(estado=Operativo.EstadoOperativo.CANCELADO)

    if estado_filtro in Operativo.EstadoOperativo.values:
        queryset = queryset.filter(estado=estado_filtro)
    elif es_gestor and not q:
        queryset = queryset.exclude(estado=Operativo.EstadoOperativo.CANCELADO)

    if q:
        queryset = (
            queryset.filter(titulo__icontains=q)
            | queryset.filter(comuna__icontains=q)
            | queryset.filter(direccion_o_sector__icontains=q)
        )

    nuevas_solicitudes = []
    total_nuevas_solicitudes = 0
    operativos_cancelados = []
    solicitudes_rechazadas = []

    if es_gestor:
        pendientes_qs = SolicitudAyuda.objects.filter(
            estado__in=[
                SolicitudAyuda.EstadoSolicitud.NUEVA,
                SolicitudAyuda.EstadoSolicitud.EN_REVISION,
            ]
        )
        total_nuevas_solicitudes = pendientes_qs.count()
        nuevas_solicitudes = list(pendientes_qs[:10])
        operativos_cancelados = list(
            Operativo.objects.prefetch_related("asignaciones__voluntario")
            .filter(estado=Operativo.EstadoOperativo.CANCELADO)
            .order_by("-fecha_actualizacion")
        )
        solicitudes_rechazadas = list(
            SolicitudAyuda.objects.filter(estado=SolicitudAyuda.EstadoSolicitud.DESCARTADA)
            .order_by("-fecha_resolucion", "-fecha_creacion")
        )

    return render(
        request,
        "missions/lista_operativos.html",
        {
            "operativos": queryset.distinct(),
            "estado_filtro": estado_filtro,
            "q": q,
            "estados": Operativo.EstadoOperativo.choices,
            "es_gestor": es_gestor,
            "nuevas_solicitudes": nuevas_solicitudes,
            "total_nuevas_solicitudes": total_nuevas_solicitudes,
            "operativos_cancelados": operativos_cancelados,
            "solicitudes_rechazadas": solicitudes_rechazadas,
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

        candidatos = _obtener_candidatos_convocatoria(operativo, operativo.radio_maximo_km)
        convocados_count, correos_enviados = _enviar_convocatorias_a_candidatos(
            request=request,
            operativo=operativo,
            candidatos=candidatos,
            rol_operativo="Apoyo Operativo",
        )

        registrar_evento(
            request=request,
            accion=AccionAuditoria.CREACION_OPERATIVO,
            modelo_afectado="Operativo",
            objeto_id=operativo.pk,
            detalle=(
                f"Operativo '{operativo.titulo}' en {operativo.comuna} "
                f"(radio {operativo.radio_maximo_km} km, cupo {operativo.cupo_voluntarios}). "
                f"Convocatorias: {convocados_count}, correos: {correos_enviados}."
            ),
        )

        messages.success(
            request,
            f"Operativo '{operativo.titulo}' creado ({convocados_count} voluntario(s) convocado(s), {correos_enviados} correo(s)).",
        )
        return redirect("missions:detalle", pk=operativo.pk)

    return render(
        request,
        "missions/form_operativo.html",
        {
            "form": form,
            "titulo_pagina": "Registrar Operativo / Emergencia",
            "texto_boton": "Guardar Operativo",
        },
    )


@login_required
@roles_requeridos("ADMIN", "COORDINADOR")
@require_http_methods(["GET", "POST"])
def editar_operativo_view(request, pk: int):
    """Permite editar un operativo y reactivarlo si fue cancelado por error."""
    operativo = get_object_or_404(Operativo, pk=pk)
    form = OperativoForm(request.POST or None, instance=operativo)

    if request.method == "POST" and form.is_valid():
        operativo_actualizado = form.save()
        registrar_evento(
            request=request,
            accion=AccionAuditoria.ESTADO_ASIGNACION,
            modelo_afectado="Operativo",
            objeto_id=operativo_actualizado.pk,
            detalle=(
                f"Operativo '{operativo_actualizado.titulo}' editado. "
                f"Estado actual: {operativo_actualizado.get_estado_display()}."
            ),
        )
        messages.success(
            request,
            f"Operativo '{operativo_actualizado.titulo}' actualizado (Estado: {operativo_actualizado.get_estado_display()}).",
        )
        return redirect("missions:detalle", pk=operativo_actualizado.pk)

    return render(
        request,
        "missions/form_operativo.html",
        {
            "form": form,
            "operativo": operativo,
            "titulo_pagina": f"Editar Operativo · {operativo.titulo}",
            "texto_boton": "Guardar Cambios y Estado",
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
                url_portal = f"{request.build_absolute_uri(reverse('volunteers:mi_portal'))}?tab=convocatorias"
                enviado, canal = enviar_correo_convocatoria(
                    destinatario_email=asignacion.voluntario.email,
                    destinatario_nombre=asignacion.voluntario.nombre_completo,
                    operativo_titulo=operativo.titulo,
                    operativo_comuna=operativo.comuna,
                    operativo_sector=operativo.direccion_o_sector,
                    fecha_inicio_texto=str(timezone.localtime(operativo.fecha_inicio)),
                    distancia_km=dist_km,
                    url_detalle=url_portal,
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

    asignacion_lider = obtener_lider_asistencia_operativo(operativo)
    es_lider_asistencia = bool(
        asignacion_lider
        and asignacion_lider.voluntario.usuario_id is not None
        and asignacion_lider.voluntario.usuario_id == request.user.pk
    )

    voluntario_actual = getattr(request.user, "perfil_voluntario", None) or getattr(request.user, "voluntario", None)
    return render(
        request,
        "missions/detalle_operativo.html",
        {
            "operativo": operativo,
            "asignaciones": operativo.asignaciones.select_related("voluntario").all(),
            "form_asignacion": form_asignacion,
            "es_gestor": es_gestor,
            "voluntario_actual_id": getattr(voluntario_actual, "pk", None),
            "estados_asignacion": AsignacionOperativo.EstadoAsignacion.choices,
            "candidatos": candidatos,
            "radio_filtro": radio_filtro,
            "asignacion_lider": asignacion_lider,
            "es_lider_asistencia": es_lider_asistencia,
        },
    )


@login_required
@require_http_methods(["POST"])
def responder_convocatoria_view(request, asignacion_id: int):
    """
    Permite al voluntario dueño de la convocatoria (o a un gestor) aceptar ('CONFIRMADO')
    o rechazar explícitamente ('BAJA') bajo lógica FIFO con bloqueo pesimista (SELECT FOR UPDATE),
    control de ventana de respuesta de 2 horas y escalamiento automático al siguiente candidato.
    """
    asignacion = get_object_or_404(
        AsignacionOperativo.objects.select_related("operativo", "voluntario"),
        pk=asignacion_id,
    )
    es_dueno = (
        asignacion.voluntario.usuario_id is not None
        and asignacion.voluntario.usuario_id == request.user.pk
    )
    if not (_es_rol_gestor(request.user) or es_dueno):
        raise PermissionDenied("No tienes permisos para responder esta convocatoria.")

    raw_resp = (
        request.POST.get("respuesta")
        or request.POST.get("accion")
        or request.POST.get("estado")
        or request.POST.get("decision")
        or ""
    ).strip().upper()

    if raw_resp in {"ACEPTAR", "CONFIRMADO", "CONFIRMAR"}:
        respuesta = "ACEPTAR"
    elif raw_resp in {"RECHAZAR", "CANCELAR", "BAJA", "RECHAZADO"}:
        respuesta = "RECHAZAR"
    else:
        respuesta = ""

    operativo = asignacion.operativo
    volver_al_portal = (
        request.POST.get("next_portal") == "1"
        or "mi-portal" in (request.META.get("HTTP_REFERER") or "")
    )

    with transaction.atomic():
        operativo_lock = Operativo.objects.select_for_update().get(pk=operativo.pk)
        asignacion_lock = (
            AsignacionOperativo.objects.select_for_update()
            .select_related("voluntario")
            .get(pk=asignacion.pk)
        )

        # Procesa cualquier convocatoria vencida (> 2 horas) antes de evaluar cupos/respuesta
        _expirar_convocatorias_vencidas(request, operativo_lock)
        asignacion_lock.refresh_from_db()

        if operativo_lock.estado == Operativo.EstadoOperativo.CANCELADO:
            messages.warning(request, "Este operativo se encuentra cancelado y no admite respuestas.")
        elif respuesta == "ACEPTAR":
            if asignacion_lock.estado == AsignacionOperativo.EstadoAsignacion.BAJA:
                messages.warning(
                    request,
                    f"Esta convocatoria ya cerró (ventana de {VENTANA_CONVOCATORIA_HORAS} horas expirada o dada de baja).",
                )
            elif asignacion_lock.estado == AsignacionOperativo.EstadoAsignacion.CONFIRMADO:
                messages.info(request, "Tu cupo ya se encuentra confirmado.")
            else:
                limite_ventana = _obtener_limite_ventana_convocatoria(asignacion_lock)
                if timezone.now() > limite_ventana:
                    asignacion_lock.estado = AsignacionOperativo.EstadoAsignacion.BAJA
                    asignacion_lock.fecha_respuesta = timezone.now()
                    asignacion_lock.observaciones = (
                        f"Baja automática por superar ventana de {VENTANA_CONVOCATORIA_HORAS}h."
                    )
                    asignacion_lock.save()
                    _convocar_siguiente_disponible(request, operativo_lock)
                    messages.warning(
                        request,
                        f"La ventana de {VENTANA_CONVOCATORIA_HORAS} horas para responder esta convocatoria expiró. "
                        "El cupo pasó al siguiente voluntario disponible.",
                    )
                else:
                    cupos_tomados = (
                        operativo_lock.asignaciones.filter(
                            estado__in=[
                                AsignacionOperativo.EstadoAsignacion.CONFIRMADO,
                                AsignacionOperativo.EstadoAsignacion.ASISTIO,
                            ]
                        )
                        .exclude(pk=asignacion_lock.pk)
                        .count()
                    )

                    if cupos_tomados >= operativo_lock.cupo_voluntarios:
                        messages.warning(
                            request,
                            "Los cupos de este operativo ya se completaron por orden de llegada (FIFO).",
                        )
                    else:
                        asignacion_lock.estado = AsignacionOperativo.EstadoAsignacion.CONFIRMADO
                        asignacion_lock.fecha_respuesta = timezone.now()
                        asignacion_lock.save()

                        registrar_evento(
                            request=request,
                            accion=AccionAuditoria.ESTADO_ASIGNACION,
                            modelo_afectado="AsignacionOperativo",
                            objeto_id=asignacion_lock.pk,
                            detalle=(
                                f"Convocatoria ACEPTADA (FIFO, dentro de {VENTANA_CONVOCATORIA_HORAS}h) "
                                f"por {asignacion_lock.voluntario.nombre_completo} en '{operativo_lock.titulo}'."
                            ),
                        )
                        messages.success(
                            request,
                            "Respuesta enviada al administrador: Convocatoria aceptada y cupo reservado por orden FIFO.",
                        )

        elif respuesta == "RECHAZAR":
            if asignacion_lock.estado == AsignacionOperativo.EstadoAsignacion.BAJA:
                messages.info(request, "Esta convocatoria ya había sido rechazada o dada de baja.")
            else:
                asignacion_lock.estado = AsignacionOperativo.EstadoAsignacion.BAJA
                asignacion_lock.fecha_respuesta = timezone.now()
                asignacion_lock.save()

                registrar_evento(
                    request=request,
                    accion=AccionAuditoria.ESTADO_ASIGNACION,
                    modelo_afectado="AsignacionOperativo",
                    objeto_id=asignacion_lock.pk,
                    detalle=(
                        f"Convocatoria RECHAZADA/CANCELADA por {asignacion_lock.voluntario.nombre_completo} "
                        f"en operativo '{operativo_lock.titulo}'."
                    ),
                )
                siguiente_vol = _convocar_siguiente_disponible(request, operativo_lock)
                if siguiente_vol:
                    messages.info(
                        request,
                        "Convocatoria rechazada. El sistema avanzó automáticamente al siguiente voluntario disponible.",
                    )
                else:
                    messages.info(
                        request,
                        "Respuesta enviada al administrador: Convocatoria rechazada.",
                    )
        else:
            messages.error(request, "Respuesta de convocatoria no válida.")

    if volver_al_portal:
        return redirect(f"{reverse('volunteers:mi_portal')}?tab=convocatorias")
    return redirect("missions:detalle", pk=operativo.pk)


@login_required
@roles_requeridos("ADMIN", "COORDINADOR")
@require_http_methods(["POST"])
def convocar_por_filtro_view(request, pk: int):
    operativo = get_object_or_404(Operativo, pk=pk)
    if operativo.estado == Operativo.EstadoOperativo.CANCELADO:
        messages.warning(request, "El operativo está cancelado. Edítalo para volver a activarlo antes de convocar.")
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
            f"No se encontraron voluntarios aptos (activos, disponibles, con documentos aprobados vigentes, "
            f"dentro de {radio_km} km y con disponibilidad horaria acorde) para {operativo.comuna}.",
        )
        return redirect(f"{reverse('missions:detalle', kwargs={'pk': operativo.pk})}?radio_km={radio_km}")

    convocados_count, correos_enviados = _enviar_convocatorias_a_candidatos(
        request=request,
        operativo=operativo,
        candidatos=candidatos,
        rol_operativo=rol_operativo,
    )

    messages.success(
        request,
        f"Convocatoria enviada: {convocados_count} voluntario(s) convocado(s) "
        f"({correos_enviados} correo(s) enviado(s)). Los cupos se reservan por orden FIFO al aceptar.",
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
    if nuevo_estado in {
        AsignacionOperativo.EstadoAsignacion.CONFIRMADO,
        AsignacionOperativo.EstadoAsignacion.BAJA,
    }:
        asignacion.fecha_respuesta = timezone.now()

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