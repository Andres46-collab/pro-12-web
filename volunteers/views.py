"""
Vistas para el módulo 'volunteers' de PRO-12.
Aplican autenticación obligatoria, RBAC, revisión documental, descarga protegida y auditoría en MongoDB Atlas.
"""

import mimetypes
from pathlib import Path

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from accounts.rbac import roles_requeridos
from core.audit import AccionAuditoria, registrar_evento
from volunteers.forms import DocumentoVoluntarioForm, VoluntarioForm
from volunteers.models import DocumentoVoluntario, Voluntario

ESTADOS_REVISION_PERMITIDOS = {
    DocumentoVoluntario.EstadoRevision.APROBADO,
    DocumentoVoluntario.EstadoRevision.RECHAZADO,
    DocumentoVoluntario.EstadoRevision.VENCIDO,
}


def _es_rol_gestor(user) -> bool:
    rol = getattr(user, "rol", None)
    codigo = (getattr(rol, "codigo", None) or (rol if isinstance(rol, str) else "")).upper()
    return codigo in {"ADMIN", "COORDINADOR"} or bool(user.is_superuser)


def _puede_acceder_ficha(user, voluntario: Voluntario) -> bool:
    es_dueno = voluntario.usuario_id is not None and voluntario.usuario_id == user.pk
    return _es_rol_gestor(user) or es_dueno


@login_required
@roles_requeridos("ADMIN", "COORDINADOR")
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
        )

    return render(
        request,
        "volunteers/lista_voluntarios.html",
        {
            "voluntarios": queryset.distinct(),
            "estado_filtro": estado_filtro,
            "q": q,
            "estados": Voluntario.Estado.choices,
        },
    )


@login_required
def detalle_voluntario_view(request, pk: int):
    voluntario = get_object_or_404(Voluntario.objects.prefetch_related("documentos"), pk=pk)

    if not _puede_acceder_ficha(request.user, voluntario):
        raise PermissionDenied("No tienes permisos para consultar esta ficha de voluntario.")

    return render(
        request,
        "volunteers/detalle_voluntario.html",
        {
            "voluntario": voluntario,
            "documentos": voluntario.documentos.all(),
            "es_gestor": _es_rol_gestor(request.user),
        },
    )


@login_required
@roles_requeridos("ADMIN", "COORDINADOR")
@require_http_methods(["GET", "POST"])
def crear_voluntario_view(request):
    form = VoluntarioForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        voluntario = form.save()
        messages.success(request, f"Voluntario {voluntario.nombre_completo} registrado correctamente.")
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
@roles_requeridos("ADMIN", "COORDINADOR")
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
@roles_requeridos("ADMIN", "COORDINADOR")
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

    registrar_evento(
        request=request,
        accion=AccionAuditoria.REVISION_DOCUMENTO,
        modelo_afectado="DocumentoVoluntario",
        objeto_id=documento.pk,
        detalle=f"Documento '{documento.titulo}' ({documento.voluntario.rut}) -> {nuevo_estado}. Obs: {observaciones or '-'}",
        metadatos={"nuevo_estado": nuevo_estado, "voluntario_rut": documento.voluntario.rut},
    )

    messages.success(
        request,
        f"Documento '{documento.titulo}' marcado como {documento.get_estado_display()}.",
    )
    return redirect("volunteers:detalle", pk=documento.voluntario.pk)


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