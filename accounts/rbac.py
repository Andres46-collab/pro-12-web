"""
Control de acceso basado en roles (RBAC) para el módulo 'accounts' de PRO-12.
"""

from functools import wraps

from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied


def usuario_tiene_rol(usuario, codigos_permitidos: list[str] | tuple[str, ...]) -> bool:
    """
    Verifica si el usuario está autenticado, activo y posee alguno de los roles indicados.
    Los superusuarios tienen acceso administrativo completo.
    """
    if not usuario or not getattr(usuario, "is_authenticated", False):
        return False
    if not getattr(usuario, "is_active", False):
        return False
    if getattr(usuario, "is_superuser", False):
        return True

    rol = getattr(usuario, "rol", None)
    if not rol or not getattr(rol, "activo", False):
        return False

    permitidos_normalizados = {c.strip().upper() for c in codigos_permitidos}
    return str(rol.codigo).strip().upper() in permitidos_normalizados


def roles_requeridos(*codigos_rol: str):
    """
    Decorador para vistas que exige sesión iniciada y uno de los códigos de rol indicados.
    Lanza PermissionDenied (403) si el rol no está autorizado.
    """
    def decorador(vista_func):
        @login_required
        @wraps(vista_func)
        def _wrapped_view(request, *args, **kwargs):
            if not usuario_tiene_rol(request.user, codigos_rol):
                raise PermissionDenied("No tienes permisos para acceder a este recurso.")
            return vista_func(request, *args, **kwargs)
        return _wrapped_view
    return decorador