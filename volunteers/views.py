"""
Vistas para el módulo 'volunteers' de PRO-12.
Aplican autenticación obligatoria, RBAC, inscripción pública con creación de cuenta y contraseña,
planilla horaria flexible, categorías de documento administrables, tipo libre en 'Otro Documento',
validación anti-bot, revisión documental, descarga protegida, portal del voluntario (4 pestañas),
baja/eliminación administrativa, restablecimiento de clave/MFA, cambio de clave en portal y auditoría.
"""

import json
import mimetypes
import secrets
from datetime import date
from pathlib import Path

from django.contrib import messages
from django.contrib.auth import get_user_model, logout, update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.crypto import get_random_string
from django.views.decorators.http import require_http_methods

from accounts.models import Rol
from accounts.rbac import roles_requeridos
from core.audit import AccionAuditoria, registrar_evento
from core.geo import CHOICES_COMUNAS
from core.validators import validar_rut_disponible_para_registro
from missions.models import AsignacionOperativo, Operativo
from volunteers.forms import DocumentoVoluntarioForm, VoluntarioForm
from volunteers.models import (
    DIAS_SEMANA_ORDEN,
    CategoriaDocumento,
    DocumentoVoluntario,
    Voluntario,
    formatear_disponibilidad_legible,
    validar_archivo_documento,
)

User = get_user_model()

ESTADOS_REVISION_PERMITIDOS = {
    DocumentoVoluntario.EstadoRevision.APROBADO,
    DocumentoVoluntario.EstadoRevision.RECHAZADO,
    DocumentoVoluntario.EstadoRevision.VENCIDO,
}

ESPECIALIDADES_APOYO = [
    ("Primeros auxilios", "Primeros auxilios y asistencia básica"),
    ("Logística y acopio", "Logística, bodega y despacho de insumos"),
    ("Comunicaciones y enlace", "Comunicaciones, coordinación y enlace"),
    ("Rescate y apoyo en terreno", "Rescate y apoyo en terreno"),
    ("Apoyo comunitario y social", "Apoyo comunitario y atención a familias"),
    ("Otra", "Otra especialidad / área de apoyo"),
]


def _obtener_opciones_tipo_documento() -> list[tuple[str, str]]:
    """Combina los tipos base de DocumentoVoluntario con las categorías activas creadas por administradores."""
    opciones = [
        (DocumentoVoluntario.TipoDocumento.CERTIFICADO_RESCATE, "Certificado de Rescate"),
        (DocumentoVoluntario.TipoDocumento.PRIMEROS_AUXILIOS, "Primeros Auxilios"),
        (DocumentoVoluntario.TipoDocumento.ANTECEDENTES, "Certificado de Antecedentes"),
        (DocumentoVoluntario.TipoDocumento.LICENCIA, "Licencia / Credencial Operativa"),
    ]
    for cat in CategoriaDocumento.objects.filter(activa=True):
        opciones.append((f"CAT:{cat.nombre}", cat.nombre))
    opciones.append((DocumentoVoluntario.TipoDocumento.OTRO, "Otro Documento"))
    return opciones


def _es_rol_gestor(user) -> bool:
    if not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False) or getattr(user, "is_staff", False):
        return True
    rol = getattr(user, "rol", None)
    codigo = (getattr(rol, "codigo", None) or (rol if isinstance(rol, str) else "")).upper()
    return codigo in {"ADMIN", "COORDINADOR", "SECRETARIA", "GESTOR"}


def _es_admin(user) -> bool:
    if not getattr(user, "is_authenticated", False):
        return False
    rol = getattr(user, "rol", None)
    codigo = (getattr(rol, "codigo", None) or (rol if isinstance(rol, str) else "")).upper()
    return codigo == "ADMIN" or bool(user.is_superuser)


def _puede_acceder_ficha(user, voluntario: Voluntario) -> bool:
    es_dueno = voluntario.usuario_id is not None and voluntario.usuario_id == user.pk
    return _es_rol_gestor(user) or es_dueno


def _parsear_planilla_disponibilidad(raw_json: str) -> tuple[dict, str | None]:
    texto = (raw_json or "").strip()
    if not texto:
        return {}, "Debes seleccionar al menos un día y horario disponible en la planilla."

    try:
        data = json.loads(texto)
    except (ValueError, TypeError):
        return {}, "No se pudo leer la planilla de disponibilidad horaria."

    if not isinstance(data, dict):
        return {}, "Formato de disponibilidad horaria inválido."

    planilla_limpia: dict[str, list[dict[str, str]]] = {}
    for dia in DIAS_SEMANA_ORDEN:
        bloques = data.get(dia)
        if not isinstance(bloques, list) or not bloques:
            continue

        bloques_validos = []
        for bloque in bloques:
            if not isinstance(bloque, dict):
                continue
            inicio = (bloque.get("inicio") or "").strip()
            fin = (bloque.get("fin") or "").strip()
            if not inicio or not fin:
                return {}, f"En {dia}, debes indicar tanto la hora de inicio como la hora de término."
            if fin <= inicio:
                return {}, f"En {dia}, la hora de término ({fin}) debe ser posterior a la hora de inicio ({inicio})."
            bloques_validos.append({"inicio": inicio, "fin": fin})

        if bloques_validos:
            planilla_limpia[dia] = bloques_validos

    if not planilla_limpia:
        return {}, "Debes activar al menos un día de la semana con su horario disponible."

    return planilla_limpia, None


def _planilla_inicial_para_template(valor_guardado: str) -> str:
    texto = (valor_guardado or "").strip()
    if not texto:
        return "{}"
    try:
        data = json.loads(texto)
        if isinstance(data, dict):
            return json.dumps(data, ensure_ascii=False)
    except (ValueError, TypeError):
        pass
    return "{}"


def _construir_filas_disponibilidad(valor_guardado: str) -> list[dict]:
    planilla = {}
    texto = (valor_guardado or "").strip()
    if texto:
        try:
            parsed = json.loads(texto)
            if isinstance(parsed, dict):
                planilla = parsed
        except (ValueError, TypeError):
            planilla = {}

    filas = []
    for dia in DIAS_SEMANA_ORDEN:
        bloques = planilla.get(dia)
        activo = isinstance(bloques, list) and len(bloques) > 0
        inicio = "09:00"
        fin = "18:00"
        if activo and isinstance(bloques[0], dict):
            inicio = (bloques[0].get("inicio") or inicio).strip()
            fin = (bloques[0].get("fin") or fin).strip()
        filas.append({
            "dia": dia,
            "activo": activo,
            "inicio": inicio,
            "fin": fin,
        })
    return filas


def _generar_username_desde_rut(rut_normalizado: str, email: str = "") -> str:
    base = (rut_normalizado or "").strip()
    if not base:
        base = (email.split("@")[0] if "@" in email else "voluntario").strip()
    if not User.objects.filter(username__iexact=base).exists():
        return base
    contador = 2
    while User.objects.filter(username__iexact=f"{base}_{contador}").exists():
        contador += 1
    return f"{base}_{contador}"


def _crear_usuario_voluntario(
    rut_normalizado: str,
    nombres: str,
    apellidos: str,
    email: str,
    password: str,
    telefono: str = "",
):
    rol_voluntario = Rol.objects.filter(codigo__iexact="VOLUNTARIO").first()
    if not rol_voluntario:
        rol_voluntario, _ = Rol.objects.get_or_create(
            codigo="VOLUNTARIO",
            defaults={
                "nombre": "Voluntario",
                "descripcion": "Rol para voluntarios inscritos en PRO-12.",
                "mfa_obligatorio": True,
                "activo": True,
            },
        )

    username = _generar_username_desde_rut(rut_normalizado, email=email)
    usuario = User(
        username=username,
        rut=rut_normalizado,
        email=(email or "").strip().lower(),
        first_name=(nombres or "").strip(),
        last_name=(apellidos or "").strip(),
        rol=rol_voluntario,
        is_active=True,
    )
    usuario.set_password(password)
    if telefono:
        usuario.telefono = telefono
    usuario.save()
    return usuario


@require_http_methods(["GET", "POST"])
def inscribirse_voluntario_view(request):
    """
    Formulario público para inscribirse como voluntario creando su cuenta y contraseña,
    con selección de especialidad, planilla semanal flexible de días y bloques horarios,
    tipo de documento, título, archivo, vencimiento y verificación anti-bot.
    """
    registrado = False
    usuario_creado_username = ""
    error = None
    form_data = {}
    planilla_json_inicial = "{}"
    opciones_tipo_doc = _obtener_opciones_tipo_documento()

    if request.method == "POST":
        especialidad_sel = (request.POST.get("especialidad") or "").strip()
        especialidad_otra = (request.POST.get("especialidad_otra") or "").strip()
        especialidad_final = especialidad_otra if especialidad_sel == "Otra" else especialidad_sel

        tipo_doc_sel = (request.POST.get("tipo_documento_seleccion") or DocumentoVoluntario.TipoDocumento.OTRO).strip()
        tipo_otro_texto = (request.POST.get("tipo_otro_especificado") or "").strip()
        titulo_doc_ingresado = (request.POST.get("titulo_documento") or "").strip()

        password = request.POST.get("password") or ""
        password_confirm = request.POST.get("password_confirm") or ""

        fecha_venc_raw = (request.POST.get("fecha_vencimiento") or "").strip()
        fecha_vencimiento = None
        if fecha_venc_raw:
            try:
                fecha_vencimiento = date.fromisoformat(fecha_venc_raw)
            except ValueError:
                error = "La fecha de vencimiento del documento no es válida."

        planilla_raw = request.POST.get("disponibilidad_planilla_json") or "{}"
        planilla_limpia, error_planilla = _parsear_planilla_disponibilidad(planilla_raw)
        planilla_json_inicial = json.dumps(planilla_limpia, ensure_ascii=False) if planilla_limpia else planilla_raw

        form_data = {
            "rut": (request.POST.get("rut") or "").strip(),
            "nombres": (request.POST.get("nombres") or "").strip(),
            "apellidos": (request.POST.get("apellidos") or "").strip(),
            "email": (request.POST.get("email") or "").strip(),
            "telefono": (request.POST.get("telefono") or "").strip(),
            "comuna": (request.POST.get("comuna") or "").strip(),
            "especialidad": especialidad_sel,
            "especialidad_otra": especialidad_otra,
            "contacto_emergencia": (request.POST.get("contacto_emergencia") or "").strip(),
            "tipo_documento_seleccion": tipo_doc_sel,
            "tipo_otro_especificado": tipo_otro_texto,
            "titulo_documento": titulo_doc_ingresado,
            "fecha_vencimiento": fecha_venc_raw,
        }

        honeypot = (request.POST.get("sitio_web_oculto") or "").strip()
        no_soy_robot = request.POST.get("no_soy_robot") == "on"
        archivo_doc = request.FILES.get("archivo_documento")

        if error:
            pass
        elif honeypot:
            error = "No se pudo validar el envío del formulario."
        elif not form_data["rut"] or not form_data["nombres"] or not form_data["apellidos"]:
            error = "Debes completar RUT, nombres y apellidos."
        elif not password or not password_confirm:
            error = "Debes crear y confirmar tu contraseña para iniciar sesión."
        elif password != password_confirm:
            error = "Las contraseñas ingresadas no coinciden."
        elif not especialidad_final:
            error = "Debes seleccionar o indicar tu especialidad o área de apoyo."
        elif error_planilla:
            error = error_planilla
        elif tipo_doc_sel == DocumentoVoluntario.TipoDocumento.OTRO and not tipo_otro_texto:
            error = "Al seleccionar 'Otro Documento', debes escribir qué tipo de documento es."
        elif not titulo_doc_ingresado:
            error = "Debes indicar el nombre o título del documento."
        elif not archivo_doc:
            error = "Debes adjuntar el documento (PDF, PNG o JPG, máx. 5 MB)."
        elif not no_soy_robot:
            error = "Debes marcar la casilla 'No soy un robot' para confirmar y enviar tu inscripción."
        else:
            try:
                rut_normalizado = validar_rut_disponible_para_registro(
                    form_data["rut"], User, Voluntario
                )
                validar_archivo_documento(archivo_doc)
                validate_password(password)
            except ValidationError as exc:
                error = " ".join(exc.messages)
            else:
                with transaction.atomic():
                    usuario_vol = _crear_usuario_voluntario(
                        rut_normalizado=rut_normalizado,
                        nombres=form_data["nombres"],
                        apellidos=form_data["apellidos"],
                        email=form_data["email"],
                        password=password,
                        telefono=form_data["telefono"],
                    )

                    disponibilidad_serializada = json.dumps(planilla_limpia, ensure_ascii=False)
                    voluntario = Voluntario(
                        usuario=usuario_vol,
                        rut=rut_normalizado,
                        nombres=form_data["nombres"],
                        apellidos=form_data["apellidos"],
                        email=form_data["email"],
                        comuna=form_data["comuna"],
                        especialidad=especialidad_final,
                        disponibilidad_horaria=disponibilidad_serializada,
                        estado=Voluntario.Estado.INACTIVO,
                        disponible_para_convocatoria=False,
                        telefono=form_data["telefono"],
                        contacto_emergencia=form_data["contacto_emergencia"],
                    )
                    voluntario.save()

                    if tipo_doc_sel.startswith("CAT:"):
                        cat_nombre = tipo_doc_sel.split(":", 1)[1].strip()
                        tipo_doc_modelo = DocumentoVoluntario.TipoDocumento.LICENCIA
                        titulo_final = f"[{cat_nombre}] {titulo_doc_ingresado}".strip()
                    elif tipo_doc_sel == DocumentoVoluntario.TipoDocumento.OTRO:
                        tipo_doc_modelo = DocumentoVoluntario.TipoDocumento.OTRO
                        titulo_final = f"[Tipo: {tipo_otro_texto}] {titulo_doc_ingresado}".strip()
                    else:
                        tipo_doc_modelo = (
                            tipo_doc_sel
                            if tipo_doc_sel in DocumentoVoluntario.TipoDocumento.values
                            else DocumentoVoluntario.TipoDocumento.OTRO
                        )
                        titulo_final = titulo_doc_ingresado

                    documento = DocumentoVoluntario(
                        voluntario=voluntario,
                        tipo_documento=tipo_doc_modelo,
                        titulo=titulo_final,
                        archivo=archivo_doc,
                        fecha_emision=timezone.localdate(),
                        fecha_vencimiento=fecha_vencimiento,
                        estado=DocumentoVoluntario.EstadoRevision.PENDIENTE,
                        observaciones="Adjuntado en inscripción pública; pendiente de validación por gestión.",
                    )
                    documento.save()

                registrar_evento(
                    request=request,
                    accion=AccionAuditoria.SUBIDA_DOCUMENTO,
                    modelo_afectado="Voluntario",
                    objeto_id=voluntario.pk,
                    detalle=(
                        f"Inscripción pública con cuenta '{usuario_vol.username}' pendiente de validación: "
                        f"{voluntario.rut} ({voluntario.nombre_completo}), especialidad '{especialidad_final}', "
                        f"disponibilidad '{formatear_disponibilidad_legible(disponibilidad_serializada)}', "
                        f"documento '{documento.titulo}'."
                    ),
                )
                registrado = True
                usuario_creado_username = usuario_vol.username
                form_data = {}
                planilla_json_inicial = "{}"

    return render(
        request,
        "volunteers/inscribirse_voluntario.html",
        {
            "comunas": CHOICES_COMUNAS,
            "especialidades": ESPECIALIDADES_APOYO,
            "dias_semana": DIAS_SEMANA_ORDEN,
            "opciones_tipo_doc": opciones_tipo_doc,
            "registrado": registrado,
            "usuario_creado_username": usuario_creado_username,
            "error": error,
            "form_data": form_data,
            "planilla_json_inicial": planilla_json_inicial,
        },
    )


@login_required
@require_http_methods(["POST"])
def actualizar_disponibilidad_view(request, pk: int):
    """Permite al voluntario autenticado o a un gestor actualizar su planilla semanal de horarios."""
    voluntario = get_object_or_404(Voluntario, pk=pk)
    if not _puede_acceder_ficha(request.user, voluntario):
        raise PermissionDenied("No tienes permisos para modificar la disponibilidad de esta ficha.")

    planilla_raw = request.POST.get("disponibilidad_planilla_json") or "{}"
    planilla_limpia, error_planilla = _parsear_planilla_disponibilidad(planilla_raw)
    if error_planilla:
        messages.error(request, error_planilla)
        return redirect("volunteers:detalle", pk=voluntario.pk)

    disponible_conv = request.POST.get("disponible_para_convocatoria") == "on"
    disponibilidad_serializada = json.dumps(planilla_limpia, ensure_ascii=False)

    voluntario.disponibilidad_horaria = disponibilidad_serializada
    voluntario.disponible_para_convocatoria = disponible_conv
    voluntario.save(
        update_fields=["disponibilidad_horaria", "disponible_para_convocatoria", "fecha_actualizacion"]
    )

    registrar_evento(
        request=request,
        accion=AccionAuditoria.ESTADO_ASIGNACION,
        modelo_afectado="Voluntario",
        objeto_id=voluntario.pk,
        detalle=(
            f"Disponibilidad actualizada para {voluntario.rut}: "
            f"'{formatear_disponibilidad_legible(disponibilidad_serializada)}' "
            f"(convocatoria={disponible_conv})."
        ),
    )
    messages.success(request, "Tu planilla de disponibilidad horaria fue actualizada correctamente.")
    return redirect("volunteers:detalle", pk=voluntario.pk)


@login_required
@roles_requeridos("ADMIN", "COORDINADOR", "SECRETARIA")
def lista_voluntarios_view(request):
    estado_filtro = (request.GET.get("estado") or "").strip().upper()
    q = (request.GET.get("q") or "").strip()

    queryset = Voluntario.objects.prefetch_related("documentos").all()

    if estado_filtro in Voluntario.Estado.values:
        queryset = queryset.filter(estado=estado_filtro)

    if q:
        queryset = (
            queryset.filter(rut__icontains=q)
            | queryset.filter(nombres__icontains=q)
            | queryset.filter(apellidos__icontains=q)
            | queryset.filter(especialidad__icontains=q)
            | queryset.filter(disponibilidad_horaria__icontains=q)
        )

    pendientes_validacion_qs = (
        Voluntario.objects.prefetch_related("documentos")
        .filter(
            estado=Voluntario.Estado.INACTIVO,
            documentos__estado=DocumentoVoluntario.EstadoRevision.PENDIENTE,
        )
        .distinct()
        .order_by("-fecha_actualizacion")
    )

    return render(
        request,
        "volunteers/lista_voluntarios.html",
        {
            "voluntarios": queryset.distinct(),
            "estado_filtro": estado_filtro,
            "q": q,
            "estados": Voluntario.Estado.choices,
            "pendientes_validacion": list(pendientes_validacion_qs[:10]),
            "total_pendientes_validacion": pendientes_validacion_qs.count(),
            "es_admin": _es_admin(request.user),
        },
    )


@login_required
def detalle_voluntario_view(request, pk: int):
    voluntario = get_object_or_404(
        Voluntario.objects.select_related("usuario").prefetch_related("documentos"),
        pk=pk,
    )

    if not _puede_acceder_ficha(request.user, voluntario):
        raise PermissionDenied("No tienes permisos para consultar esta ficha de voluntario.")

    clave_temporal = request.session.pop("clave_temporal_voluntario", None)

    return render(
        request,
        "volunteers/detalle_voluntario.html",
        {
            "voluntario": voluntario,
            "documentos": voluntario.documentos.all(),
            "es_gestor": _es_rol_gestor(request.user),
            "es_admin": _es_admin(request.user),
            "dias_semana": DIAS_SEMANA_ORDEN,
            "planilla_json_inicial": _planilla_inicial_para_template(voluntario.disponibilidad_horaria),
            "clave_temporal": clave_temporal,
        },
    )


@login_required
@roles_requeridos("ADMIN", "COORDINADOR", "SECRETARIA")
@require_http_methods(["POST"])
def restablecer_clave_voluntario_view(request, pk: int):
    """Genera una contraseña temporal para un voluntario, crea su cuenta si no existe y resetea MFA si se solicita."""
    if not _es_rol_gestor(request.user):
        raise PermissionDenied("No tienes permisos para restablecer contraseñas.")

    voluntario = get_object_or_404(Voluntario.objects.select_related("usuario"), pk=pk)
    nueva_clave = f"Pro12-{get_random_string(8)}"
    reset_mfa = request.POST.get("reset_mfa") == "1"

    with transaction.atomic():
        usuario = voluntario.usuario
        if not usuario:
            usuario = _crear_usuario_voluntario(
                rut_normalizado=voluntario.rut,
                nombres=voluntario.nombres,
                apellidos=voluntario.apellidos,
                email=voluntario.email,
                password=nueva_clave,
                telefono=voluntario.telefono,
            )
            voluntario.usuario = usuario
            voluntario.save(update_fields=["usuario", "fecha_actualizacion"])
        else:
            usuario.set_password(nueva_clave)
            usuario.is_active = True

        if reset_mfa:
            usuario.mfa_secreto_cifrado = ""
            usuario.mfa_habilitado = False

        usuario.save()

    request.session["clave_temporal_voluntario"] = nueva_clave

    registrar_evento(
        request=request,
        accion=AccionAuditoria.ESTADO_ASIGNACION,
        modelo_afectado="Usuario",
        objeto_id=usuario.pk,
        detalle=(
            f"Restablecimiento de contraseña para {voluntario.nombre_completo} "
            f"({voluntario.rut}, usuario '{usuario.username}') por {request.user}. "
            f"MFA reseteado={reset_mfa}."
        ),
    )

    messages.success(
        request,
        f"Se generó una contraseña temporal para {voluntario.nombre_completo} ({usuario.username}).",
    )
    return redirect("volunteers:detalle", pk=voluntario.pk)


@login_required
@roles_requeridos("ADMIN", "COORDINADOR", "SECRETARIA")
@require_http_methods(["GET", "POST"])
def crear_voluntario_view(request):
    form = VoluntarioForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        with transaction.atomic():
            voluntario = form.save(commit=False)
            if not voluntario.usuario_id:
                clave_temporal = secrets.token_urlsafe(12)
                voluntario.usuario = _crear_usuario_voluntario(
                    rut_normalizado=voluntario.rut,
                    nombres=voluntario.nombres,
                    apellidos=voluntario.apellidos,
                    email=voluntario.email,
                    password=clave_temporal,
                    telefono=voluntario.telefono,
                )
            voluntario.save()
            form.save_m2m()

        registrar_evento(
            request=request,
            accion=AccionAuditoria.ESTADO_ASIGNACION,
            modelo_afectado="Voluntario",
            objeto_id=voluntario.pk,
            detalle=(
                f"Voluntario creado desde gestión ({request.user}): "
                f"{voluntario.rut} ({voluntario.nombre_completo}), usuario '{voluntario.usuario.username}'."
            ),
        )
        messages.success(
            request,
            f"Voluntario {voluntario.nombre_completo} registrado correctamente (usuario: {voluntario.usuario.username}).",
        )
        return redirect("volunteers:detalle", pk=voluntario.pk)

    return render(
        request,
        "volunteers/form_voluntario.html",
        {
            "form": form,
            "titulo_pagina": "Registrar Voluntario",
            "texto_boton": "Guardar Voluntario",
        },
    )


@login_required
@roles_requeridos("ADMIN", "COORDINADOR", "SECRETARIA")
@require_http_methods(["GET", "POST"])
def editar_voluntario_view(request, pk: int):
    voluntario = get_object_or_404(Voluntario, pk=pk)
    form = VoluntarioForm(request.POST or None, instance=voluntario)

    if request.method == "POST" and form.is_valid():
        form.save()
        messages.success(request, f"Ficha de {voluntario.nombre_completo} actualizada.")
        return redirect("volunteers:detalle", pk=voluntario.pk)

    return render(
        request,
        "volunteers/form_voluntario.html",
        {
            "form": form,
            "voluntario": voluntario,
            "titulo_pagina": f"Editar Voluntario · {voluntario.nombre_completo}",
            "texto_boton": "Guardar Cambios",
        },
    )


@login_required
@require_http_methods(["GET", "POST"])
def subir_documento_view(request, pk: int):
    voluntario = get_object_or_404(Voluntario, pk=pk)
    if not _puede_acceder_ficha(request.user, voluntario):
        raise PermissionDenied("No tienes permisos para subir documentos a esta ficha.")

    form = DocumentoVoluntarioForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        documento = form.save(commit=False)
        documento.voluntario = voluntario
        documento.save()

        registrar_evento(
            request=request,
            accion=AccionAuditoria.SUBIDA_DOCUMENTO,
            modelo_afectado="DocumentoVoluntario",
            objeto_id=documento.pk,
            detalle=f"Subida de documento '{documento.titulo}' ({documento.tipo_documento}) para {voluntario.rut}.",
        )

        messages.success(request, f"Documento '{documento.titulo}' adjuntado correctamente.")
        return redirect("volunteers:detalle", pk=voluntario.pk)

    return render(
        request,
        "volunteers/form_documento.html",
        {
            "form": form,
            "voluntario": voluntario,
        },
    )


@login_required
@roles_requeridos("ADMIN", "COORDINADOR", "SECRETARIA")
@require_http_methods(["POST"])
def revisar_documento_view(request, doc_id: int):
    documento = get_object_or_404(DocumentoVoluntario.objects.select_related("voluntario"), pk=doc_id)
    nuevo_estado = (request.POST.get("estado") or "").strip().upper()
    observaciones = (request.POST.get("observaciones") or "").strip()

    if nuevo_estado not in ESTADOS_REVISION_PERMITIDOS:
        messages.error(request, "Estado de revisión no válido.")
        return redirect("volunteers:detalle", pk=documento.voluntario.pk)

    documento.estado = nuevo_estado
    documento.revisado_por = request.user
    documento.fecha_revision = timezone.now()
    if observaciones:
        documento.observaciones = observaciones
    documento.save(update_fields=["estado", "revisado_por", "fecha_revision", "observaciones"])

    voluntario = documento.voluntario
    if nuevo_estado == DocumentoVoluntario.EstadoRevision.APROBADO and voluntario.estado == Voluntario.Estado.INACTIVO:
        voluntario.estado = Voluntario.Estado.ACTIVO
        voluntario.disponible_para_convocatoria = True
        voluntario.save(update_fields=["estado", "disponible_para_convocatoria"])

    registrar_evento(
        request=request,
        accion=AccionAuditoria.REVISION_DOCUMENTO,
        modelo_afectado="DocumentoVoluntario",
        objeto_id=documento.pk,
        detalle=f"Documento '{documento.titulo}' ({voluntario.rut}) -> {nuevo_estado}. Obs: {observaciones or '-'}",
        metadatos={"nuevo_estado": nuevo_estado, "voluntario_rut": voluntario.rut},
    )

    messages.success(
        request,
        f"Documento '{documento.titulo}' marcado como {documento.get_estado_display()}.",
    )
    return redirect("volunteers:detalle", pk=voluntario.pk)


@login_required
def descargar_documento_view(request, doc_id: int):
    documento = get_object_or_404(DocumentoVoluntario.objects.select_related("voluntario"), pk=doc_id)
    if not _puede_acceder_ficha(request.user, documento.voluntario):
        raise PermissionDenied("No tienes permisos para acceder a este documento.")

    if not documento.archivo:
        raise Http404("El documento no tiene un archivo asociado.")

    try:
        archivo_abierto = documento.archivo.open("rb")
    except OSError as exc:
        raise Http404("No se encontró el archivo en el almacenamiento.") from exc

    registrar_evento(
        request=request,
        accion=AccionAuditoria.DESCARGA_DOCUMENTO,
        modelo_afectado="DocumentoVoluntario",
        objeto_id=documento.pk,
        detalle=f"Acceso a archivo '{documento.archivo.name}' del voluntario {documento.voluntario.rut}.",
    )

    nombre_archivo = Path(documento.archivo.name).name
    content_type, _ = mimetypes.guess_type(nombre_archivo)
    if not content_type:
        content_type = "application/octet-stream"

    response = FileResponse(archivo_abierto, content_type=content_type, as_attachment=False)
    response["Content-Disposition"] = f'inline; filename="{nombre_archivo}"'
    response["X-Content-Type-Options"] = "nosniff"
    return response


@login_required
@require_http_methods(["GET"])
def mi_portal_voluntario_view(request):
    """
    Portal personal del voluntario autenticado con 4 pestañas:
    - convocatorias: ver y aceptar/rechazar convocatorias propias
    - disponibilidad: editar disponibilidad general y planilla horaria semanal
    - documentos: subir, editar y eliminar documentos propios
    - metricas: operativos asistidos, rechazados/cancelados y pendientes
    """
    voluntario = (
        Voluntario.objects.select_related("usuario")
        .prefetch_related("documentos", "asignaciones_operativos__operativo")
        .filter(usuario=request.user)
        .first()
    )
    if not voluntario:
        if _es_rol_gestor(request.user):
            messages.error(
                request,
                "No se encontró registro de voluntario asociado a esta cuenta de gestión.",
            )
            return redirect("missions:lista")

        logout(request)
        messages.error(
            request,
            "No se encontró registro de voluntario asociado a tu cuenta.",
        )
        return redirect("accounts:login")

    tab = (request.GET.get("tab") or "convocatorias").strip().lower()
    if tab not in {"convocatorias", "disponibilidad", "documentos", "metricas"}:
        tab = "convocatorias"

    asignaciones = list(
        AsignacionOperativo.objects.filter(voluntario=voluntario)
        .select_related("operativo")
        .order_by("-operativo__fecha_inicio", "-fecha_asignacion")
    )

    convocatorias_pendientes = [
        a for a in asignaciones if a.estado == AsignacionOperativo.EstadoAsignacion.CONVOCADO
    ]
    convocatorias_confirmadas = [
        a for a in asignaciones if a.estado == AsignacionOperativo.EstadoAsignacion.CONFIRMADO
    ]
    operativos_asistidos = [
        a for a in asignaciones if a.estado == AsignacionOperativo.EstadoAsignacion.ASISTIO
    ]
    operativos_rechazados_o_baja = [
        a for a in asignaciones if a.estado == AsignacionOperativo.EstadoAsignacion.BAJA
    ]
    operativos_cancelados_fundacion = [
        a
        for a in asignaciones
        if a.operativo.estado == Operativo.EstadoOperativo.CANCELADO
        and a.estado != AsignacionOperativo.EstadoAsignacion.BAJA
    ]

    metricas = {
        "total_convocatorias": len(asignaciones),
        "pendientes": len(convocatorias_pendientes),
        "confirmados": len(convocatorias_confirmadas),
        "asistidos": len(operativos_asistidos),
        "rechazados_o_baja": len(operativos_rechazados_o_baja),
        "cancelados_operativo": len(operativos_cancelados_fundacion),
    }

    documentos = list(voluntario.documentos.order_by("-fecha_subida"))
    form_documento = DocumentoVoluntarioForm()

    return render(
        request,
        "volunteers/mi_portal.html",
        {
            "voluntario": voluntario,
            "es_gestor": _es_rol_gestor(request.user),
            "tab": tab,
            "asignaciones": asignaciones,
            "convocatorias_pendientes": convocatorias_pendientes,
            "convocatorias_confirmadas": convocatorias_confirmadas,
            "operativos_asistidos": operativos_asistidos,
            "operativos_rechazados_o_baja": operativos_rechazados_o_baja,
            "operativos_cancelados_fundacion": operativos_cancelados_fundacion,
            "metricas": metricas,
            "dias_semana": DIAS_SEMANA_ORDEN,
            "filas_disponibilidad": _construir_filas_disponibilidad(voluntario.disponibilidad_horaria),
            "planilla_json_inicial": _planilla_inicial_para_template(voluntario.disponibilidad_horaria),
            "documentos": documentos,
            "form_documento": form_documento,
        },
    )


@login_required
@require_http_methods(["POST"])
def cambiar_password_portal_view(request):
    """Permite al voluntario autenticado reemplazar su contraseña temporal por una permanente."""
    password_actual = request.POST.get("password_actual") or ""
    password_nueva = request.POST.get("password_nueva") or ""
    password_confirmar = request.POST.get("password_confirmar") or ""

    if not password_actual or not password_nueva or not password_confirmar:
        messages.error(request, "Debes completar la contraseña actual, la nueva contraseña y su confirmación.")
        return redirect(f"{reverse('volunteers:mi_portal')}?tab=disponibilidad")

    if not request.user.check_password(password_actual):
        messages.error(request, "La contraseña actual ingresada no es correcta.")
        return redirect(f"{reverse('volunteers:mi_portal')}?tab=disponibilidad")

    if password_nueva != password_confirmar:
        messages.error(request, "La nueva contraseña y su confirmación no coinciden.")
        return redirect(f"{reverse('volunteers:mi_portal')}?tab=disponibilidad")

    try:
        validate_password(password_nueva, user=request.user)
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect(f"{reverse('volunteers:mi_portal')}?tab=disponibilidad")

    request.user.set_password(password_nueva)
    request.user.save()
    update_session_auth_hash(request, request.user)

    registrar_evento(
        request=request,
        accion=AccionAuditoria.ESTADO_ASIGNACION,
        modelo_afectado="Usuario",
        objeto_id=request.user.pk,
        detalle=f"El usuario '{request.user.username}' cambió su contraseña desde el portal del voluntario.",
    )
    messages.success(request, "Tu contraseña permanente fue actualizada correctamente.")
    return redirect(f"{reverse('volunteers:mi_portal')}?tab=disponibilidad")


@login_required
@require_http_methods(["POST"])
def actualizar_disponibilidad_portal_view(request):
    """Permite al voluntario actualizar su disponibilidad general y bloques horarios semanales."""
    voluntario = get_object_or_404(Voluntario, usuario=request.user)
    disponible_general = request.POST.get("disponible_para_convocatoria") == "on"

    planilla_raw_dict = {}
    for dia in DIAS_SEMANA_ORDEN:
        if request.POST.get(f"dia_activo_{dia}") == "on":
            inicio = (request.POST.get(f"hora_inicio_{dia}") or "").strip()
            fin = (request.POST.get(f"hora_fin_{dia}") or "").strip()
            planilla_raw_dict[dia] = [{"inicio": inicio, "fin": fin}]

    planilla_limpia, error_planilla = _parsear_planilla_disponibilidad(
        json.dumps(planilla_raw_dict, ensure_ascii=False)
    )
    if error_planilla:
        messages.error(request, error_planilla)
        return redirect(f"{reverse('volunteers:mi_portal')}?tab=disponibilidad")

    disponibilidad_serializada = json.dumps(planilla_limpia, ensure_ascii=False)
    voluntario.disponible_para_convocatoria = disponible_general
    voluntario.disponibilidad_horaria = disponibilidad_serializada
    voluntario.save(
        update_fields=["disponibilidad_horaria", "disponible_para_convocatoria", "fecha_actualizacion"]
    )

    registrar_evento(
        request=request,
        accion=AccionAuditoria.ESTADO_ASIGNACION,
        modelo_afectado="Voluntario",
        objeto_id=voluntario.pk,
        detalle=(
            f"Voluntario {voluntario.rut} actualizó su disponibilidad en portal: "
            f"'{formatear_disponibilidad_legible(disponibilidad_serializada)}' "
            f"(disponible_para_convocatoria={disponible_general})."
        ),
    )
    messages.success(request, "Tu disponibilidad para convocatorias fue guardada correctamente.")
    return redirect(f"{reverse('volunteers:mi_portal')}?tab=disponibilidad")


@login_required
@require_http_methods(["POST"])
def subir_documento_portal_view(request):
    """Permite al voluntario subir un nuevo documento de acreditación en su portal."""
    voluntario = get_object_or_404(Voluntario, usuario=request.user)
    form = DocumentoVoluntarioForm(request.POST, request.FILES)
    if form.is_valid():
        doc = form.save(commit=False)
        doc.voluntario = voluntario
        doc.estado = DocumentoVoluntario.EstadoRevision.PENDIENTE
        doc.observaciones = ""
        doc.revisado_por = None
        doc.fecha_revision = None
        doc.save()

        registrar_evento(
            request=request,
            accion=AccionAuditoria.SUBIDA_DOCUMENTO,
            modelo_afectado="DocumentoVoluntario",
            objeto_id=doc.pk,
            detalle=f"Voluntario {voluntario.rut} subió documento '{doc.titulo}' desde su portal.",
        )
        messages.success(
            request,
            f"Documento '{doc.titulo}' subido. Quedará en estado Pendiente de revisión.",
        )
    else:
        for _, errores in form.errors.items():
            for err in errores:
                messages.error(request, err)

    return redirect(f"{reverse('volunteers:mi_portal')}?tab=documentos")


@login_required
@require_http_methods(["POST"])
def editar_documento_portal_view(request, doc_id: int):
    """Permite al voluntario editar título, fechas o reemplazar el archivo de un documento propio."""
    voluntario = get_object_or_404(Voluntario, usuario=request.user)
    doc = get_object_or_404(DocumentoVoluntario, pk=doc_id, voluntario=voluntario)

    titulo = (request.POST.get("titulo") or "").strip()
    fecha_emision_raw = (request.POST.get("fecha_emision") or "").strip() or None
    fecha_venc_raw = (request.POST.get("fecha_vencimiento") or "").strip() or None
    nuevo_archivo = request.FILES.get("archivo")

    if not titulo:
        messages.error(request, "El título del documento no puede quedar vacío.")
        return redirect(f"{reverse('volunteers:mi_portal')}?tab=documentos")

    if nuevo_archivo:
        try:
            validar_archivo_documento(nuevo_archivo)
        except ValidationError as exc:
            messages.error(request, " ".join(exc.messages))
            return redirect(f"{reverse('volunteers:mi_portal')}?tab=documentos")
        if doc.archivo:
            doc.archivo.delete(save=False)
        doc.archivo = nuevo_archivo

    doc.titulo = titulo[:150]
    doc.fecha_emision = fecha_emision_raw
    doc.fecha_vencimiento = fecha_venc_raw
    doc.estado = DocumentoVoluntario.EstadoRevision.PENDIENTE
    doc.observaciones = ""
    doc.revisado_por = None
    doc.fecha_revision = None

    try:
        doc.full_clean()
        doc.save()
    except ValidationError as exc:
        messages.error(request, " ".join(exc.messages))
        return redirect(f"{reverse('volunteers:mi_portal')}?tab=documentos")

    registrar_evento(
        request=request,
        accion=AccionAuditoria.SUBIDA_DOCUMENTO,
        modelo_afectado="DocumentoVoluntario",
        objeto_id=doc.pk,
        detalle=f"Voluntario {voluntario.rut} editó documento '{doc.titulo}' desde su portal.",
    )
    messages.success(request, f"Documento '{doc.titulo}' actualizado y enviado a revisión.")
    return redirect(f"{reverse('volunteers:mi_portal')}?tab=documentos")


@login_required
@require_http_methods(["POST"])
def eliminar_documento_portal_view(request, doc_id: int):
    """Permite al voluntario eliminar un documento propio de su portal."""
    voluntario = get_object_or_404(Voluntario, usuario=request.user)
    doc = get_object_or_404(DocumentoVoluntario, pk=doc_id, voluntario=voluntario)

    titulo = doc.titulo
    if doc.archivo:
        doc.archivo.delete(save=False)
    doc.delete()

    registrar_evento(
        request=request,
        accion=AccionAuditoria.SUBIDA_DOCUMENTO,
        modelo_afectado="DocumentoVoluntario",
        objeto_id=doc_id,
        detalle=f"Voluntario {voluntario.rut} eliminó documento '{titulo}' desde su portal.",
    )
    messages.success(request, f"Documento '{titulo}' eliminado de tu perfil.")
    return redirect(f"{reverse('volunteers:mi_portal')}?tab=documentos")


@login_required
@roles_requeridos("ADMIN")
@require_http_methods(["POST"])
@transaction.atomic
def eliminar_voluntario_admin_view(request, pk: int):
    """
    Elimina o da de baja a un voluntario desde el rol Administrador.
    Si tiene historial en operativos, conserva la trazabilidad marcándolo INACTIVO y no disponible;
    si no tiene historial, elimina el registro de Voluntario.
    """
    if not _es_admin(request.user):
        raise PermissionDenied("Solo el rol ADMIN puede eliminar o dar de baja voluntarios.")

    voluntario = get_object_or_404(Voluntario, pk=pk)
    nombre_completo = voluntario.nombre_completo
    rut_vol = voluntario.rut
    tiene_historial = AsignacionOperativo.objects.filter(voluntario=voluntario).exists()

    if tiene_historial:
        AsignacionOperativo.objects.filter(
            voluntario=voluntario,
            estado=AsignacionOperativo.EstadoAsignacion.CONVOCADO,
        ).update(
            estado=AsignacionOperativo.EstadoAsignacion.BAJA,
            fecha_respuesta=timezone.now(),
            observaciones="Baja administrativa de voluntario con historial operativo.",
        )
        DocumentoVoluntario.objects.filter(
            voluntario=voluntario,
            estado=DocumentoVoluntario.EstadoRevision.PENDIENTE,
        ).update(
            estado=DocumentoVoluntario.EstadoRevision.RECHAZADO,
            revisado_por=request.user,
            fecha_revision=timezone.now(),
            observaciones="Cerrado por baja administrativa del voluntario.",
        )
        voluntario.estado = Voluntario.Estado.INACTIVO
        voluntario.disponible_para_convocatoria = False
        voluntario.save(
            update_fields=["estado", "disponible_para_convocatoria", "fecha_actualizacion"]
        )

        registrar_evento(
            request=request,
            accion=AccionAuditoria.ESTADO_ASIGNACION,
            modelo_afectado="Voluntario",
            objeto_id=pk,
            detalle=(
                f"ADMIN {request.user} dio de baja a {nombre_completo} ({rut_vol}) "
                f"conservando historial de operativos."
            ),
        )
        messages.warning(
            request,
            f"Voluntario '{nombre_completo}' tiene historial de operativos: se marcó como INACTIVO "
            f"y no disponible para futuras convocatorias.",
        )
    else:
        voluntario.delete()
        registrar_evento(
            request=request,
            accion=AccionAuditoria.ESTADO_ASIGNACION,
            modelo_afectado="Voluntario",
            objeto_id=pk,
            detalle=f"ADMIN {request.user} eliminó definitivamente a {nombre_completo} ({rut_vol}) sin historial.",
        )
        messages.success(request, f"Voluntario '{nombre_completo}' eliminado correctamente.")

    return redirect("volunteers:lista")