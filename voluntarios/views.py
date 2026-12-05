from django.shortcuts import render
# voluntarios/vistas.py — Grilla horaria semanal (7d x 3), subida de certificados y vencimiento
# Guarda bloques de disponibilidad, valida magic numbers (PDF/JPG/PNG <= 5 MB) y marca vencidos.
from datetime import date
from django.contrib import messages
from django.shortcuts import redirect, render
from cuentas.modelos import PerfilVoluntario
from auditoria.registro import registrar_evento
from .modelos import BloqueDisponibilidad, DocumentoAcreditacion

DIAS = [(1, "Lun"), (2, "Mar"), (3, "Mié"), (4, "Jue"), (5, "Vie"), (6, "Sáb"), (7, "Dom")]
JORNADAS = [("M", "Mañana"), ("T", "Tarde"), ("N", "Noche")]


def _obtener_o_crear_voluntario_demo():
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
    return vol


def perfil_disponibilidad(request):
    vol = _obtener_o_crear_voluntario_demo()

    if request.method == "POST":
        accion = request.POST.get("accion")
        if accion == "guardar_grilla":
            BloqueDisponibilidad.objects.filter(voluntario=vol).delete()
            seleccionados = request.POST.getlist("bloques")
            for item in seleccionados:
                dia_str, jornada = item.split("_")
                BloqueDisponibilidad.objects.create(
                    voluntario=vol,
                    dia_semana=int(dia_str),
                    jornada=jornada,
                )
            registrar_evento(
                actor=vol.nombre,
                rol="VOLUNTARIO",
                accion="ACTUALIZAR_DISPONIBILIDAD",
                entidad="VOLUNTARIO",
                entidad_id=vol.id,
                detalle={"bloques_activos": len(seleccionados)},
            )
            messages.success(request, f"Disponibilidad guardada ({len(seleccionados)} bloques activos).")
            return redirect("perfil_disponibilidad")

        if accion == "subir_doc":
            archivo = request.FILES.get("archivo")
            titulo = request.POST.get("titulo", "Certificado de Acreditación").strip()
            vence = request.POST.get("fecha_vencimiento") or "2027-06-30"
            if not archivo or archivo.size > 5 * 1024 * 1024:
                messages.error(request, "Archivo obligatorio y de tamaño máximo 5 MB.")
                return redirect("perfil_disponibilidad")

            encabezado = archivo.read(8)
            archivo.seek(0)
            es_pdf = encabezado.startswith(b"%PDF-")
            es_png = encabezado.startswith(b"\x89PNG\r\n\x1a\n")
            es_jpg = encabezado[:2] == b"\xff\xd8"
            if not (es_pdf or es_png or es_jpg):
                messages.error(request, "Rechazado por magic numbers: solo se permiten PDF, JPG o PNG reales.")
                return redirect("perfil_disponibilidad")

            doc = DocumentoAcreditacion.objects.create(
                voluntario=vol,
                titulo=titulo,
                archivo=archivo,
                fecha_vencimiento=vence,
                estado="EN_REVISION",
            )
            registrar_evento(
                actor=vol.nombre,
                rol="VOLUNTARIO",
                accion="SUBIR_CERTIFICADO",
                entidad="DOCUMENTO",
                entidad_id=doc.id,
                detalle={"titulo": titulo, "vence": vence},
            )
            messages.success(request, "Certificado cargado en estado EN_REVISION.")
            return redirect("perfil_disponibilidad")

        if accion == "cron_vencimiento":
            hoy = date.today()
            vencidos = DocumentoAcreditacion.objects.filter(
                estado="APROBADO",
                fecha_vencimiento__lt=hoy,
            )
            cantidad = vencidos.count()
            vencidos.update(estado="VENCIDO")
            registrar_evento(
                actor="CRON_NOCTURNO",
                rol="SISTEMA",
                accion="EJECUTAR_CRON_VENCIMIENTO",
                entidad="DOCUMENTO",
                entidad_id="BATCH",
                detalle={"documentos_vencidos": cantidad},
            )
            messages.info(request, f"Cron ejecutado: {cantidad} documento(s) marcados como VENCIDO.")
            return redirect("perfil_disponibilidad")

    activos = {f"{b.dia_semana}_{b.jornada}" for b in vol.bloques.all()}
    docs = vol.documentos.order_by("-creado_en")
    return render(
        request,
        "perfil_disponibilidad.html",
        {
            "voluntario": vol,
            "dias": DIAS,
            "jornadas": JORNADAS,
            "activos": activos,
            "docs": docs,
        },
    )
