# cuentas/formularios.py — Formulario de registro con validación de RUT chileno, celular y Ley 21.719
# Verifica dígito verificador del RUT, formato +56 9 y consentimiento obligatorio para datos personales.
import re
from django import forms
from .modelos import PerfilVoluntario


def validar_rut_chileno(rut_crudo: str) -> bool:
    limpio = re.sub(r"[^0-9kK]", "", rut_crudo or "").upper()
    if len(limpio) < 2:
        return False
    cuerpo, dv = limpio[:-1], limpio[-1]
    if not cuerpo.isdigit():
        return False
    suma = 0
    multiplicador = 2
    for digito in reversed(cuerpo):
        suma += int(digito) * multiplicador
        multiplicador = 2 if multiplicador == 7 else multiplicador + 1
    resto = 11 - (suma % 11)
    dv_esperado = "K" if resto == 10 else ("0" if resto == 11 else str(resto))
    return dv == dv_esperado


class FormularioRegistroVoluntario(forms.ModelForm):
    telefono = forms.CharField(
        label="Teléfono (+56 9 ...)",
        max_length=20,
        widget=forms.TextInput(attrs={"class": "form-control", "placeholder": "+56 9 8765 4321"}),
    )

    class Meta:
        model = PerfilVoluntario
        fields = ["nombre", "rut", "email", "comuna", "habilidad", "consentimiento_ley_21719"]
        widgets = {
            "nombre": forms.TextInput(attrs={"class": "form-control"}),
            "rut": forms.TextInput(attrs={"class": "form-control", "placeholder": "18.456.789-2"}),
            "email": forms.EmailInput(attrs={"class": "form-control"}),
            "comuna": forms.Select(attrs={"class": "form-select"}),
            "habilidad": forms.TextInput(attrs={"class": "form-control"}),
            "consentimiento_ley_21719": forms.CheckboxInput(attrs={"class": "form-check-input"}),
        }

    def clean_rut(self):
        rut = self.cleaned_data["rut"]
        if not validar_rut_chileno(rut):
            raise forms.ValidationError("RUT chileno inválido. Verifica el dígito verificador.")
        return rut

    def clean_telefono(self):
        tel = self.cleaned_data["telefono"].strip()
        normalizado = re.sub(r"[\s\-]", "", tel)
        if not re.fullmatch(r"(\+569\d{8}|9\d{8})", normalizado):
            raise forms.ValidationError("Ingresa un celular válido de Chile (+56 9 XXXX XXXX).")
        return tel

    def clean_consentimiento_ley_21719(self):
        aceptado = self.cleaned_data.get("consentimiento_ley_21719")
        if not aceptado:
            raise forms.ValidationError("Debes aceptar el tratamiento de datos según la Ley N° 21.719.")
        return aceptado