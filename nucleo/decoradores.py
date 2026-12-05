cat << 'EOF' > nucleo/decoradores.py
from functools import wraps
from django.http import HttpResponseForbidden


def rol_requerido(*roles_permitidos):
    def decorador(funcion_vista):
        @wraps(funcion_vista)
        def _envuelta(request, *args, **kwargs):
            rol = request.session.get("pro12_rol", "VOLUNTARIO")
            if roles_permitidos and rol not in roles_permitidos:
                return HttpResponseForbidden(
                    "403 Forbidden: tu rol actual no tiene permiso para realizar esta acción."
                )
            return funcion_vista(request, *args, **kwargs)

        return _envuelta

    return decorador
EOF