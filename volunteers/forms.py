"""
Formularios web para el módulo 'volunteers' de PRO-12.
"""

from django import forms

from core.geo import CHOICES_COMUNAS
from volunteers.models import DocumentoVoluntario, Voluntario, normalizar_rut, validar_rut_chileno


class VoluntarioForm(forms.ModelForm):
    comuna = forms.ChoiceField(choices=CHOICES_COMUNAS, required=False, label="Comuna")
    telefono = forms.CharField(
        max_length=30,
        required=False,
        label="Teléfono",
        help_text="Se almacenará cifrado en la base de datos.",
    )
    contacto_emergencia = forms.CharField(
        max_length=150,
        required=False,
        label="Contacto de emergencia",
        help_text="Nombre y teléfono de emergencia (almacenado cifrado).",
    )

    class Meta:
        model = Voluntario
        fields = [
            "rut",
            "nombres",
            "apellidos",
            "email",
            "comuna",
            "especialidad",
            "estado",
            "disponible_para_convocatoria",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields["telefono"].initial = self.instance.telefono
            self.fields["contacto_emergencia"].initial = self.instance.contacto_emergencia

    def clean_rut(self):
        rut = normalizar_rut(self.cleaned_data.get("rut", ""))
        validar_rut_chileno(rut)
        qs = Voluntario.objects.filter(rut=rut)
        if self.instance and self.instance.pk:
            qs = qs.exclude(pk=self.instance.pk)
        if qs.exists():
            raise forms.ValidationError("Ya existe un voluntario registrado con ese RUT.")
        return rut

    def save(self, commit=True):
        voluntario = super().save(commit=False)
        voluntario.telefono = self.cleaned_data.get("telefono", "")
        voluntario.contacto_emergencia = self.cleaned_data.get("contacto_emergencia", "")
        if commit:
            voluntario.save()
        return voluntario


class DocumentoVoluntarioForm(forms.ModelForm):
    class Meta:
        model = DocumentoVoluntario
        fields = [
            "tipo_documento",
            "titulo",
            "archivo",
            "fecha_emision",
            "fecha_vencimiento",
            "observaciones",
        ]
        widgets = {
            "fecha_emision": forms.DateInput(attrs={"type": "date"}),
            "fecha_vencimiento": forms.DateInput(attrs={"type": "date"}),
            "observaciones": forms.Textarea(attrs={"rows": 3}),
        }