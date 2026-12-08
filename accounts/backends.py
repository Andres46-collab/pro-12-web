"""
Backend de autenticación para PRO-12:
- Permite que perfiles de gestión (Administrador, Secretaria, Coordinador, staff/superuser)
  inicien sesión por nombre / username / nombre completo sin depender de RUT.
- Mantiene la autenticación estándar por username/RUT para los demás usuarios.
"""

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.db.models import Q

User = get_user_model()


def _es_perfil_gestion_backend(user) -> bool:
    if getattr(user, "is_superuser", False) or getattr(user, "is_staff", False):
        return True
    rol = getattr(user, "rol", None)
    codigo = (
        getattr(rol, "codigo", None) or (rol if isinstance(rol, str) else "")
    ).strip().upper()
    return codigo in {"ADMIN", "COORDINADOR", "SECRETARIA"}


class GestionNombreBackend(ModelBackend):
    """Autentica cuentas de administración/secretaría por nombre genérico o username."""

    def authenticate(self, request, username=None, password=None, **kwargs):
        identificador = (username or kwargs.get("username") or "").strip()
        if not identificador or not password:
            return None

        # Si el identificador parece un RUT (contiene dígitos y opcionalmente puntos/guion/k),
        # delega al backend estándar para que se autentique por username/RUT.
        sin_formato = identificador.replace(".", "").replace("-", "").strip()
        if sin_formato and sin_formato.replace("k", "").replace("K", "").isdigit():
            return None

        candidatos = User.objects.filter(
            Q(username__iexact=identificador)
            | Q(first_name__iexact=identificador)
        ).order_by("id")

        for usuario in candidatos:
            if not _es_perfil_gestion_backend(usuario):
                continue
            if usuario.check_password(password) and self.user_can_authenticate(usuario):
                return usuario

        return None