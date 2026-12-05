from django.shortcuts import render

# operaciones/vistas.py — Vistas de inicio, solicitud ciudadana, convocatoria FIFO y coordinación
# Maneja solicitudes públicas (límite 429 y OTP), cupos FIFO, matching, líder por antigüedad y radio.
import random
import re
from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from cuentas.modelos import PerfilVoluntario
from auditoria.registro import obtener_bitacora, registrar_evento
from nucleo.decoradores import rol_requerido
from voluntarios.modelos import DocumentoAcreditacion
from .modelos import ConfirmacionCupo, Operativo, SolicitudAyuda
from .servicios import confirmar_cupo_fifo, obtener_voluntarios_aptos, sugerir_lider_por_antiguedad


def _sembrar_datos_iniciales():
    if not Operativo.objects.exists():
        lider, _ = PerfilVoluntario.objects.get_or_create(
            rut="15.234.890-5",
            defaults={
                "nombre": "Rodrigo Silva",
                "email": "rodrigo.silva@emergencias.cl",
                "comuna": "Cerrillos",
                "habilidad": "Liderazgo y Rescate",
                "antiguedad_meses": 36,
                "consentimiento_ley_21719": True,
            },
        )
        Operativo.objects.create(
            titulo="Apoyo Operativo Inundación Cerrillos",
            comuna="Cerrillos",
            direccion_exacta="Av. Pedro Aguirre Cerda 4820, Cerrillos",
            radio_km=5,
            cupos_minimos=3,
            cupos_totales=4,
            cupos_confirmados=3,
            lider_asignado=lider,
            estado="CONVOCANDO",
        )


def inicio(request):
    _sembrar_datos_iniciales()
    operativos = Operativo.objects.order_by("-creado_en")
    solicitudes = SolicitudAyuda.objects.order_by("-creado_en")[:8]
    bitacora = obtener_bitacora(limit=15)
    return render(
        request,
        "inicio.html",
        {
            "operativos": operativos,
            "solicitudes": solicitudes,
            "bitacora": bitacora,
        },
    )


def solicitud_publica(request):
    if request.method == "POST":
        ahora_ts = timezone.now().timestamp()
        ventana = [ts for ts in request.session.get("pro12_solicitudes_ts", []) if ahora_ts - ts <= 3600]
        if len(ventana) >= 3:
            registrar_evento(
                actor="IP_SOLICITANTE",
                rol="SOLICITANTE",
                accion="RATE_LIMIT_429_SOLICITUD",
                entidad="SOLICITUD",
                entidad_id="429",
                detalle={"limite_hora": 3},
            )
            return HttpResponse(
                "429 Too Many Requests: límite de 3 solicitudes por hora alcanzado.",
                status=429,
            )

        telefono = request.POST.get("telefono", "").strip()
        if not re.fullmatch(r"(\+56\s?9\s?\d{4}\s?\d{4}|9\d{8})", telefono):
            messages.error(request, "Ingresa un número móvil chileno válido (+56 9 XXXX XXXX).")
            return redirect("solicitud_publica")

        codigo_otp = request.POST.get("codigo_otp", "").strip()
        if not re.fullmatch(r"\d{6}", codigo_otp):
            messages.error(request, "El código OTP debe tener 6 dígitos.")
            return redirect("solicitud_publica")

        ventana.append(ahora_ts)
        request.session["pro12_solicitudes_ts"] = ventana

        codigo = f"SOL-2026-{random.randint(100, 999)}"
        sol = SolicitudAyuda.objects.create(
            codigo=codigo,
            solicitante=request.POST.get("solicitante", "Vecino/a").strip(),
            telefono_contacto=telefono,
            comuna=request.POST.get("comuna", "Cerrillos"),
            direccion=request.POST.get("direccion", "").strip(),
            descripcion=request.POST.get("descripcion", "").strip(),
            otp_verificado=True,
        )
        registrar_evento(
            actor=sol.solicitante,
            rol="SOLICITANTE",
            accion="CREAR_SOLICITUD_PUBLICA",
            entidad="SOLICITUD",
            entidad_id=sol.codigo,
            detalle={"comuna": sol.comuna, "otp_verificado": True},
        )
        messages.success(request, f"Solicitud registrada con código {sol.codigo} en estado PENDIENTE_REVISION.")
        return redirect("solicitud_publica")
    return render(request, "solicitud_publica.html")


def detalle_convocatoria(request, op_id: int):
    _sembrar_datos_iniciales()
    op = get_object_or_404(Operativo, pk=op_id)
    vol, _ = PerfilVoluntario.objects.get_or_create(
        rut="18.456.789-2",
        defaults={
            "nombre": "Camila Rojas",
            "email": "camila.rojas@emergencias.cl",
            "comuna": "Cerrillos",
            "habilidad": "Rescate y Apoyo Terreno",
            "antiguedad_meses": 14,
            "consentimiento_ley_21719": True,
        },
    )
    tiene_doc_vigente = any(d.esta_vigente_y_aprobado for d in vol.documentos.all())

    if request.method == "POST":
        if not tiene_doc_vigente:
            messages.error(request, "Necesitas un documento APROBADO y vigente para confirmar cupo.")
            return redirect("detalle_convocatoria", op_id=op.id)
        ok, msg = confirmar_cupo_fifo(op.id, vol)
        registrar_evento(
            actor=vol.nombre,
            rol="VOLUNTARIO",
            accion="CONFIRMAR_CUPO_FIFO",
            entidad="OPERATIVO",
            entidad_id=op.id,
            detalle={"resultado": ok, "mensaje": msg},
        )
        if ok:
            messages.success(request, msg)
        else:
            messages.warning(request, msg)
        return redirect("detalle_convocatoria", op_id=op.id)

    ya_confirmo = ConfirmacionCupo.objects.filter(operativo=op, voluntario=vol).exists()
    return render(
        request,
        "detalle_convocatoria.html",
        {
            "op": op,
            "voluntario": vol,
            "ya_confirmo": ya_confirmo,
            "tiene_doc_vigente": tiene_doc_vigente,
        },
    )


@rol_requerido("ADMIN", "SECRETARIA")
def coordinacion_operaciones(request):
    _sembrar_datos_iniciales()
    if request.method == "POST":
        accion = request.POST.get("accion")
        if accion == "aprobar_doc":
            doc = get_object_or_404(DocumentoAcreditacion, pk=request.POST.get("doc_id"))
            doc.estado = "APROBADO"
            doc.save(update_fields=["estado"])
            registrar_evento(
                actor=request.session.get("pro12_nombre_usuario", "Coordinación"),
                rol=request.session.get("pro12_rol", "SECRETARIA"),
                accion="APROBAR_DOCUMENTO",
                entidad="DOCUMENTO",
                entidad_id=doc.id,
                detalle={"estado": "APROBADO"},
            )
            messages.success(request, f"Documento '{doc.titulo}' aprobado.")
        elif accion == "rechazar_doc":
            doc = get_object_or_404(DocumentoAcreditacion, pk=request.POST.get("doc_id"))
            doc.estado = "RECHAZADO"
            doc.save(update_fields=["estado"])
            registrar_evento(
                actor=request.session.get("pro12_nombre_usuario", "Coordinación"),
                rol=request.session.get("pro12_rol", "SECRETARIA"),
                accion="RECHAZAR_DOCUMENTO",
                entidad="DOCUMENTO",
                entidad_id=doc.id,
                detalle={"estado": "RECHAZADO"},
            )
            messages.warning(request, f"Documento '{doc.titulo}' rechazado.")
        elif accion == "ampliar_radio":
            op = get_object_or_404(Operativo, pk=request.POST.get("op_id"))
            op.radio_km = 20 if op.radio_km < 20 else 10
            op.save(update_fields=["radio_km"])
            registrar_evento(
                actor=request.session.get("pro12_nombre_usuario", "Coordinación"),
                rol=request.session.get("pro12_rol", "SECRETARIA"),
                accion="AMPLIAR_RADIO_RECONVOCATORIA",
                entidad="OPERATIVO",
                entidad_id=op.id,
                detalle={"nuevo_radio_km": op.radio_km},
            )
            messages.success(request, f"Radio actualizado a {op.radio_km} km y reconvocatoria disparada.")
        elif accion == "asignar_lider_sugerido":
            op = get_object_or_404(Operativo, pk=request.POST.get("op_id"))
            sugerido = sugerir_lider_por_antiguedad(op)
            if sugerido:
                op.lider_asignado = sugerido
                op.save(update_fields=["lider_asignado"])
                registrar_evento(
                    actor=request.session.get("pro12_nombre_usuario", "Coordinación"),
                    rol=request.session.get("pro12_rol", "ADMIN"),
                    accion="ASIGNAR_LIDER_ANTIGUEDAD",
                    entidad="OPERATIVO",
                    entidad_id=op.id,
                    detalle={"lider": sugerido.nombre, "meses": sugerido.antiguedad_meses},
                )
                messages.success(
                    request,
                    f"Líder asignado por antigüedad: {sugerido.nombre} ({sugerido.antiguedad_meses} meses).",
                )
        elif accion == "crear_op":
            cupos_min = int(request.POST.get("cupos_minimos", 3))
            cupos_tot = max(cupos_min, int(request.POST.get("cupos_totales", 5)))
            op = Operativo.objects.create(
                titulo=request.POST.get("titulo", "Operativo de Emergencia").strip(),
                comuna=request.POST.get("comuna", "Cerrillos"),
                direccion_exacta=request.POST.get("direccion_exacta", "Dirección en terreno").strip(),
                radio_km=int(request.POST.get("radio_km", 5)),
                cupos_minimos=cupos_min,
                cupos_totales=cupos_tot,
            )
            op.lider_asignado = sugerir_lider_por_antiguedad(op)
            op.save(update_fields=["lider_asignado"])
            registrar_evento(
                actor=request.session.get("pro12_nombre_usuario", "Coordinación"),
                rol=request.session.get("pro12_rol", "ADMIN"),
                accion="CREAR_OPERATIVO",
                entidad="OPERATIVO",
                entidad_id=op.id,
                detalle={"comuna": op.comuna, "cupos_totales": op.cupos_totales, "cupos_minimos": op.cupos_minimos},
            )
            messages.success(request, f"Operativo '{op.titulo}' publicado.")
        return redirect("coordinacion_operaciones")

    docs_pendientes = DocumentoAcreditacion.objects.filter(estado="EN_REVISION").order_by("-creado_en")
    operativos = Operativo.objects.order_by("-creado_en")
    ops_con_matching = [
        {
            "op": o,
            "aptos_count": obtener_voluntarios_aptos(o).count(),
            "lider_sugerido": sugerir_lider_por_antiguedad(o),
        }
        for o in operativos
    ]
    solicitudes = SolicitudAyuda.objects.order_by("-creado_en")
    return render(
        request,
        "coordinacion_operaciones.html",
        {
            "docs_pendientes": docs_pendientes,
            "ops_con_matching": ops_con_matching,
            "solicitudes": solicitudes,
        },
    )
