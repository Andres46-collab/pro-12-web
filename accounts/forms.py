"""
Formularios de autenticación, verificación MFA por app, recuperación por correo,
gestión de perfil reutilizable y cambio de contraseña para 'accounts'.
"""

from django import forms
from django.contrib.auth import password_validation

from core.validators import validar_rut_chileno


class LoginForm(forms.Form):
    modo_acceso = forms.ChoiceField(
        choices=[("VOLUNTARIO", "Voluntario"), ("GESTION", "Gestión")],
        required=False,
        initial="VOLUNTARIO",
    )
    username = forms.CharField(
        label="RUT o Nombre",
        max_length=150,
        widget=forms.TextInput(
            attrs={
                "placeholder": "Ingresa tu RUT o nombre de perfil",
                "autocomplete": "username",
            }
        ),
    )
    password = forms.CharField(
        label="Contraseña",
        strip=False,
        widget=forms.PasswordInput(
            attrs={
                "placeholder": "Ingresa tu contraseña",
                "autocomplete": "current-password",
            }
        ),
    )


class CodigoMFAForm(forms.Form):
    codigo = forms.CharField(
        label="Código MFA (6 dígitos)",
        max_length=6,
        min_length=6,
        widget=forms.TextInput(
            attrs={
                "placeholder": "000000",
                "inputmode": "numeric",
                "autocomplete": "one-time-code",
            }
        ),
    )

    def clean_codigo(self):
        codigo = (self.cleaned_data.get("codigo") or "").strip().replace(" ", "")
        if not codigo.isdigit() or len(codigo) != 6:
            raise forms.ValidationError("Ingresa un código numérico de 6 dígitos de tu app autenticadora.")
        return codigo


class RecuperarMFAForm(forms.Form):
    codigo_correo = forms.CharField(
        label="Código enviado al correo (6 dígitos)",
        max_length=6,
        min_length=6,
        widget=forms.TextInput(
            attrs={
                "placeholder": "000000",
                "inputmode": "numeric",
                "autocomplete": "one-time-code",
            }
        ),
    )

    def clean_codigo_correo(self):
        codigo = (self.cleaned_data.get("codigo_correo") or "").strip().replace(" ", "")
        if not codigo.isdigit() or len(codigo) != 6:
            raise forms.ValidationError("Ingresa el código de 6 dígitos recibido en tu correo.")
        return codigo


class PerfilCuentaGestionForm(forms.Form):
    """
    Permite completar o actualizar los datos del titular actual de una cuenta
    reutilizable (administrador / secretaría) y, opcionalmente, cambiar la contraseña.
    """

    nombre_titular = forms.CharField(
        label="Nombre completo del titular actual",
        max_length=150,
        widget=forms.TextInput(
            attrs={"placeholder": "Ej. Pedro Soto González"}
        ),
    )
    rut = forms.CharField(
        label="RUT del titular actual",
        max_length=12,
        widget=forms.TextInput(
            attrs={"placeholder": "Ej. 18846939-6"}
        ),
    )
    email = forms.EmailField(
        label="Correo electrónico (para recuperación MFA y avisos)",
        max_length=254,
        widget=forms.EmailInput(
            attrs={"placeholder": "titular@fundacion.cl"}
        ),
    )
    telefono = forms.CharField(
        label="Teléfono de contacto",
        max_length=30,
        required=False,
        widget=forms.TextInput(
            attrs={"placeholder": "Ej. +56 9 8765 4321"}
        ),
    )
    cargo_o_area = forms.CharField(
        label="Cargo o información importante de gestión",
        max_length=120,
        required=False,
        widget=forms.TextInput(
            attrs={"placeholder": "Ej. Administración General / Turno Mañana"}
        ),
    )
    reiniciar_mfa_para_nuevo_titular = forms.BooleanField(
        label="Reiniciar vinculación MFA (usar si ingresa una nueva persona y necesita escanear un nuevo QR)",
        required=False,
        initial=False,
    )
    password_actual = forms.CharField(
        label="Contraseña actual",
        strip=False,
        required=False,
        widget=forms.PasswordInput(
            attrs={
                "placeholder": "Requerida solo si cambiarás la contraseña",
                "autocomplete": "current-password",
            }
        ),
    )
    nueva_password = forms.CharField(
        label="Nueva contraseña",
        strip=False,
        required=False,
        widget=forms.PasswordInput(
            attrs={
                "placeholder": "Déjalo vacío si no deseas cambiar la clave",
                "autocomplete": "new-password",
            }
        ),
    )
    confirmar_password = forms.CharField(
        label="Confirmar nueva contraseña",
        strip=False,
        required=False,
        widget=forms.PasswordInput(
            attrs={
                "placeholder": "Repite la nueva contraseña",
                "autocomplete": "new-password",
            }
        ),
    )

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario

    def clean_nombre_titular(self):
        valor = (self.cleaned_data.get("nombre_titular") or "").strip()
        if len(valor) < 3:
            raise forms.ValidationError("Ingresa el nombre del titular actual.")
        return valor

    def clean_rut(self):
        rut_raw = (self.cleaned_data.get("rut") or "").strip()
        rut_norm = validar_rut_chileno(rut_raw)
        if self.usuario is not None:
            from django.contrib.auth import get_user_model
            User = get_user_model()
            duplicado = User.objects.filter(rut__iexact=rut_norm).exclude(pk=self.usuario.pk).exists()
            if duplicado:
                raise forms.ValidationError("Ese RUT ya está registrado en otra cuenta.")
        return rut_norm

    def clean_email(self):
        email = (self.cleaned_data.get("email") or "").strip().lower()
        if not email:
            raise forms.ValidationError("Debes ingresar un correo electrónico válido.")
        return email

    def clean(self):
        cleaned = super().clean()
        actual = cleaned.get("password_actual") or ""
        nueva = cleaned.get("nueva_password") or ""
        confirmar = cleaned.get("confirmar_password") or ""

        if actual or nueva or confirmar:
            if not actual:
                self.add_error("password_actual", "Ingresa tu contraseña actual para cambiarla.")
            elif self.usuario is not None and not self.usuario.check_password(actual):
                self.add_error("password_actual", "La contraseña actual es incorrecta.")

            if not nueva:
                self.add_error("nueva_password", "Ingresa la nueva contraseña.")
            else:
                try:
                    password_validation.validate_password(nueva, user=self.usuario)
                except forms.ValidationError as exc:
                    self.add_error("nueva_password", exc)

            if nueva and nueva != confirmar:
                self.add_error("confirmar_password", "La nueva contraseña y su confirmación no coinciden.")

        return cleaned