"""
Vistas transversales del módulo 'core' de PRO-12.
Expone la consulta de la bitácora append-only en MongoDB Atlas restringida a ADMIN.
"""

from django.contrib.auth.decorators import login_required
from django.shortcuts import render

from accounts.rbac import roles_requeridos
from core.audit import AccionAuditoria, listar_eventos_auditoria, obtener_coleccion_auditoria


@login_required
@roles_requeridos("ADMIN")
def auditoria_lista_view(request):
    """Lista los eventos críticos registrados en MongoDB Atlas ('audit_logs')."""
    accion_filtro = (request.GET.get("accion") or "").strip().upper()
    limite_raw = (request.GET.get("limite") or "50").strip()

    acciones_validas = {
        getattr(AccionAuditoria, attr)
        for attr in dir(AccionAuditoria)
        if not attr.startswith("_")
    }
    if accion_filtro not in acciones_validas:
        accion_filtro = ""

    try:
        limite = max(1, min(int(limite_raw), 200))
    except ValueError:
        limite = 50

    atlas_conectado = obtener_coleccion_auditoria() is not None
    eventos = listar_eventos_auditoria(
        limite=limite,
        accion=accion_filtro or None,
    )

    return render(
        request,
        "core/auditoria_lista.html",
        {
            "eventos": eventos,
            "accion_filtro": accion_filtro,
            "limite": limite,
            "acciones": sorted(acciones_validas),
            "atlas_conectado": atlas_conectado,
        },
    )