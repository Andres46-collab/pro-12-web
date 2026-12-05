# núcleo/middleware.py — Middleware de sesión inicial por rol
# Asigna un rol y nombre por defecto en sesión si todavía no se ha iniciado sesión.
class MiddlewareSesionRol:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if "pro12_rol" not in request.session:
                                                 request.session["pro12_rol"] = "VOLUNTARIO"
        if "pro12_nombre_usuario" not in request.session:
            request.session["pro12_nombre_usuario"] = "Camila Rojas (Voluntaria)"
        return self.get_response(request)      