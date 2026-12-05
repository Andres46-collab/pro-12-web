"""
Comando de gestión para procesar vencimientos y alertas de documentos de voluntarios.
Uso: python manage.py verificar_vencimientos [--dias-aviso 15]
"""

from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from volunteers.models import DocumentoVoluntario


class Command(BaseCommand):
    help = "Marca automáticamente como VENCIDO los documentos aprobados caducados y avisa próximos a vencer."

    def add_arguments(self, parser):
        parser.add_argument(
            "--dias-aviso",
            type=int,
            default=15,
            help="Cantidad de días previos al vencimiento para generar alerta preventiva (por defecto: 15).",
        )

    def handle(self, *args, **options):
        hoy = timezone.localdate()
        dias_aviso = max(1, options["dias_aviso"])
        limite_alerta = hoy + timedelta(days=dias_aviso)

        vencidos_qs = DocumentoVoluntario.objects.select_related("voluntario").filter(
            estado=DocumentoVoluntario.EstadoRevision.APROBADO,
            fecha_vencimiento__isnull=False,
            fecha_vencimiento__lt=hoy,
        )

        total_vencidos = 0
        for doc in vencidos_qs:
            doc.estado = DocumentoVoluntario.EstadoRevision.VENCIDO
            doc.observaciones = (
                f"{doc.observaciones} | Marcado automáticamente como vencido el {hoy}.".strip(" |")
            )
            doc.save(update_fields=["estado", "observaciones"])
            total_vencidos += 1
            self.stdout.write(
                self.style.WARNING(
                    f"[VENCIDO] {doc.titulo} ({doc.voluntario.rut}) - venció el {doc.fecha_vencimiento}"
                )
            )

        por_vencer_qs = DocumentoVoluntario.objects.select_related("voluntario").filter(
            estado=DocumentoVoluntario.EstadoRevision.APROBADO,
            fecha_vencimiento__isnull=False,
            fecha_vencimiento__gte=hoy,
            fecha_vencimiento__lte=limite_alerta,
        )

        total_por_vencer = 0
        for doc in por_vencer_qs:
            dias_restantes = (doc.fecha_vencimiento - hoy).days
            total_por_vencer += 1
            self.stdout.write(
                self.style.NOTICE(
                    f"[AVISO {dias_restantes}d] {doc.titulo} ({doc.voluntario.rut}) - vence el {doc.fecha_vencimiento}"
                )
            )

        self.stdout.write(
            self.style.SUCCESS(
                f"Proceso finalizado: {total_vencidos} marcado(s) como VENCIDO, {total_por_vencer} próximo(s) a vencer."
            )
        )