"""
Formularios de autenticación y verificación MFA para 'accounts'.
"""

from django import forms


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
        codigo = (self.cleaned_data.get("codigo") or "").strip()
        if not codigo.isdigit() or len(codigo) != 6:
            raise forms.ValidationError("Ingresa un código numérico de 6 dígitos.")
        return codigo