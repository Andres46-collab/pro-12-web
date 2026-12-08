"""
Formularios para el módulo 'volunteers' de PRO-12.
"""

from django import forms
from django.core.exceptions import ValidationError

from volunteers.models import (
    CategoriaDocumento,
    DocumentoVoluntario,
    Voluntario,
    normalizar_rut,
    validar_archivo_documento,
    validar_rut_chileno,
)


class VoluntarioForm(forms.ModelForm):
    telefono = forms.CharField(
        required=False,
        label="Teléfono de contacto",
        widget=forms.TextInput(attrs={"placeholder": "+56 9 1234 5678"}),
    )
    contacto_emergencia = forms.CharField(
        required=False,
        label="Contacto de emergencia",
        widget=forms.TextInput(attrs={"placeholder": "Nombre y teléfono de emergencia"}),
    )

    class Meta:
        model = Voluntario
        fields = [
            "usuario",
            "rut",
            "nombres",
            "apellidos",
            "email",
            "comuna",
            "especialidad",
            "estado",
            "disponible_para_convocatoria",
            "telefono",
            "contacto_emergencia",
            "fecha_ingreso",
        ]
        widgets = {
            "fecha_ingreso": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance and self.instance.pk:
            self.fields["telefono"].initial = self.instance.telefono
            self.fields["contacto_emergencia"].initial = self.instance.contacto_emergencia

    def clean_rut(self):
        rut_raw = self.cleaned_data.get("rut", "")
        rut_norm = normalizar_rut(rut_raw)
        validar_rut_chileno(rut_norm)
        return rut_norm

    def save(self, commit=True):
        instancia = super().save(commit=False)
        instancia.telefono = self.cleaned_data.get("telefono", "")
        instancia.contacto_emergencia = self.cleaned_data.get("contacto_emergencia", "")
        if commit:
            instancia.save()
            self.save_m2m()
        return instancia


class DocumentoVoluntarioForm(forms.ModelForm):
    tipo_documento_seleccion = forms.ChoiceField(
        label="Tipo de documento",
        required=True,
    )
    tipo_otro_especificado = forms.CharField(
        label="Especifica qué tipo de documento es",
        required=False,
        widget=forms.TextInput(attrs={"placeholder": "Ej. Credencial de radioaficionado / Permiso especial"}),
    )

    class Meta:
        model = DocumentoVoluntario
        fields = [
            "titulo",
            "archivo",
            "fecha_emision",
            "fecha_vencimiento",
        ]
        labels = {
            "titulo": "Nombre o título del documento",
            "archivo": "Subir documento (PDF, PNG o JPG · máx. 5 MB)",
            "fecha_emision": "Fecha de emisión",
            "fecha_vencimiento": "Fecha de vencimiento del documento",
        }
        widgets = {
            "titulo": forms.TextInput(attrs={"placeholder": "Ej. Licencia Clase B Vigente"}),
            "fecha_emision": forms.DateInput(attrs={"type": "date"}),
            "fecha_vencimiento": forms.DateInput(attrs={"type": "date"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        opciones = [
            (DocumentoVoluntario.TipoDocumento.CERTIFICADO_RESCATE, "Certificado de Rescate"),
            (DocumentoVoluntario.TipoDocumento.PRIMEROS_AUXILIOS, "Primeros Auxilios"),
            (DocumentoVoluntario.TipoDocumento.ANTECEDENTES, "Certificado de Antecedentes"),
            (DocumentoVoluntario.TipoDocumento.LICENCIA, "Licencia / Credencial Operativa"),
        ]
        for cat in CategoriaDocumento.objects.filter(activa=True):
            opciones.append((f"CAT:{cat.nombre}", cat.nombre))
        opciones.append((DocumentoVoluntario.TipoDocumento.OTRO, "Otro Documento"))
        self.fields["tipo_documento_seleccion"].choices = opciones

    def clean_archivo(self):
        archivo = self.cleaned_data.get("archivo")
        validar_archivo_documento(archivo)
        return archivo

    def clean(self):
        cleaned = super().clean()
        seleccion = cleaned.get("tipo_documento_seleccion") or DocumentoVoluntario.TipoDocumento.OTRO
        tipo_otro = (cleaned.get("tipo_otro_especificado") or "").strip()

        if seleccion == DocumentoVoluntario.TipoDocumento.OTRO and not tipo_otro:
            self.add_error(
                "tipo_otro_especificado",
                "Al elegir 'Otro Documento', debes escribir qué tipo de documento es.",
            )
        return cleaned

    def save(self, commit=True):
        instancia = super().save(commit=False)
        seleccion = self.cleaned_data.get("tipo_documento_seleccion") or DocumentoVoluntario.TipoDocumento.OTRO
        tipo_otro = (self.cleaned_data.get("tipo_otro_especificado") or "").strip()

        if seleccion.startswith("CAT:"):
            categoria_nombre = seleccion.split(":", 1)[1].strip()
            instancia.tipo_documento = DocumentoVoluntario.TipoDocumento.LICENCIA
            prefijo = f"[{categoria_nombre}] "
            if not instancia.titulo.startswith(prefijo):
                instancia.titulo = f"{prefijo}{instancia.titulo}".strip()
        elif seleccion == DocumentoVoluntario.TipoDocumento.OTRO:
            instancia.tipo_documento = DocumentoVoluntario.TipoDocumento.OTRO
            prefijo = f"[Tipo: {tipo_otro}] "
            if not instancia.titulo.startswith(prefijo):
                instancia.titulo = f"{prefijo}{instancia.titulo}".strip()
        else:
            instancia.tipo_documento = seleccion

        if commit:
            instancia.save()
        return instancia