"""
Formularios web para el módulo 'missions' de PRO-12.
"""

from django import forms
from django.utils import timezone

from core.geo import CHOICES_COMUNAS
from missions.models import AsignacionOperativo, Operativo
from volunteers.models import DocumentoVoluntario, Voluntario


class OperativoForm(forms.ModelForm):
    comuna = forms.ChoiceField(choices=CHOICES_COMUNAS, label="Comuna del operativo")

    class Meta:
        model = Operativo
        fields = [
            "titulo",
            "tipo",
            "comuna",
            "direccion_o_sector",
            "radio_maximo_km",
            "fecha_inicio",
            "fecha_termino",
            "cupo_voluntarios",
            "estado",
            "descripcion",
        ]
        widgets = {
            "fecha_inicio": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "fecha_termino": forms.DateTimeInput(attrs={"type": "datetime-local"}),
            "descripcion": forms.Textarea(attrs={"rows": 3}),
        }


class AsignacionOperativoForm(forms.ModelForm):
    class Meta:
        model = AsignacionOperativo
        fields = [
            "voluntario",
            "rol_en_operativo",
            "estado",
            "observaciones",
        ]

    def __init__(self, *args, operativo: Operativo | None = None, **kwargs):
        super().__init__(*args, **kwargs)
        self.operativo = operativo
        hoy = timezone.localdate()
        self.fields["voluntario"].queryset = (
            Voluntario.objects.filter(
                estado=Voluntario.Estado.ACTIVO,
                disponible_para_convocatoria=True,
                documentos__estado=DocumentoVoluntario.EstadoRevision.APROBADO,
            )
            .exclude(documentos__fecha_vencimiento__lt=hoy)
            .distinct()
            .order_by("apellidos", "nombres")
        )
        self.fields["voluntario"].help_text = (
            "Solo voluntarios activos, disponibles y con documentos aprobados vigentes."
        )

    def clean(self):
        cleaned_data = super().clean()
        voluntario = cleaned_data.get("voluntario")
        estado = cleaned_data.get("estado") or AsignacionOperativo.EstadoAsignacion.CONVOCADO

        if self.operativo and voluntario:
            ya_asignado = AsignacionOperativo.objects.filter(
                operativo=self.operativo,
                voluntario=voluntario,
            ).exists()
            if ya_asignado:
                raise forms.ValidationError(
                    "Este voluntario ya se encuentra asignado a este operativo."
                )

            if estado != AsignacionOperativo.EstadoAsignacion.BAJA:
                if not voluntario.esta_habilitado_convocatoria:
                    raise forms.ValidationError(
                        "El voluntario no cumple las condiciones de convocatoria."
                    )
                if self.operativo.cupos_disponibles <= 0:
                    raise forms.ValidationError(
                        "No quedan cupos disponibles en este operativo."
                    )

        return cleaned_data