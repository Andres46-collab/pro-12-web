from django.shortcuts import render

# operaciones_terreno/vistas.py — Asistencia en terreno y cierre de operativo
# Permite solo a LIDER/ADMIN (403 si no) registrar asistencia y pasar el operativo a FINALIZADO.
from django.contrib import messages
from django.http import HttpResponseForbidden
from django.shortcuts import get_object_or_404, redirect, render
from cuentas.modelos import PerfilVoluntario
from auditoria.registro import registrar_evento
from operaciones.modelos import Operativo
from .modelos import RegistroAsistencia


def asistencia_terreno(request, op_id: int):
    rol = request.session.get("pro12_rol", "VOLUNTARIO")
    if rol not in ("LIDER", "ADMIN"):
        return HttpResponseForbidden(
            "403 Forbidden: solo el Líder de Terreno asignado o Administrador puede registrar asistencia."
        )

    op = get_object_or_404(Operativo, pk=op_id)
    voluntarios = PerfilVoluntario.objects.all()

    if request.method == "POST":
        for vol in voluntarios:
            estado = request.POST.get(f"asist_{vol.id}", "PRESENTE")
            RegistroAsistencia.objects.update_or_create(
                operativo=op,
                voluntario=vol,
                defaults={"estado": estado},
            )
        op.estado = "FINALIZADO"
        op.save(update_fields=["estado"])
        registrar_evento(
            actor=request.session.get("pro12_nombre_usuario", "Líder"),
            rol=rol,
            accion="CERRAR_OPERATIVO_ASISTENCIA",
            entidad="OPERATIVO",
            entidad_id=op.id,
            detalle={"estado": "FINALIZADO", "cumple_cupo_minimo": op.cumple_cupo_minimo},
        )
        messages.success(request, f"Asistencia registrada y operativo '{op.titulo}' marcado como FINALIZADO.")
        return redirect("asistencia_terreno", op_id=op.id)

    registros_map = {
        r.voluntario_id: r.estado
        for r in RegistroAsistencia.objects.filter(operativo=op)
    }
    filas = [
        {"vol": v, "estado": registros_map.get(v.id, "PRESENTE")}
        for v in voluntarios
    ]
    return render(request, "asistencia_terreno.html", {"op": op, "filas": filas})
