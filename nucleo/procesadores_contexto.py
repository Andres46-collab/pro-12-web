# núcleo/procesadores_contexto.py — Contexto global de rol y usuario activo
# Entrega `rol_activo` y `nombre_usuario_activo` a todas las plantillas HTML.
def rol_activo(request):
    return {
        "rol_activo": request.session.get("pro12_rol", "VOLUNTARIO"),
        "nombre_usuario_activo": request.session.get("pro12_nombre_usuario", "Camila Rojas (Voluntaria)"),
    }