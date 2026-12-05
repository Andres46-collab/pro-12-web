"""
Pruebas automatizadas para el módulo 'missions' de PRO-12.
Verifica creación de operativos, cupos, condición de documentos vigentes para convocatoria y RBAC.
"""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Rol
from missions.models import AsignacionOperativo, Operativo
from volunteers.models import DocumentoVoluntario, Voluntario

User = get_user_model()


class OperativosMissionsTests(TestCase):
    def setUp(self):
        self.rol_admin, _ = Rol.objects.get_or_create(
            codigo="ADMIN",
            defaults={"nombre": "Administrador", "mfa_obligatorio": True},
        )
        self.rol_vol, _ = Rol.objects.get_or_create(
            codigo="VOLUNTARIO",
            defaults={"nombre": "Voluntario", "mfa_obligatorio": False},
        )
        self.admin_user = User.objects.create_user(
            username="coord_test",
            password="PasswordSeguro123!",
            rut="11.111.111-1",
            rol=self.rol_admin,
        )
        self.vol_user = User.objects.create_user(
            username="vol_op_test",
            password="PasswordSeguro123!",
            rut="22.222.222-2",
            rol=self.rol_vol,
        )
        self.vol_activo = Voluntario.objects.create(
            rut="18.512.232-8",
            nombres="Diego",
            apellidos="Mora",
            estado=Voluntario.Estado.ACTIVO,
        )
        archivo_pdf = SimpleUploadedFile(
            "habilitacion.pdf",
            b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF",
            content_type="application/pdf",
        )
        DocumentoVoluntario.objects.create(
            voluntario=self.vol_activo,
            titulo="Certificado Habilitante",
            archivo=archivo_pdf,
            fecha_vencimiento=timezone.localdate() + timedelta(days=30),
            estado=DocumentoVoluntario.EstadoRevision.APROBADO,
        )

        self.vol_sin_docs = Voluntario.objects.create(
            rut="12.345.678-5",
            nombres="Valeria",
            apellidos="Paz",
            estado=Voluntario.Estado.ACTIVO,
        )
        self.operativo = Operativo.objects.create(
            titulo="Apoyo Operativo Estación Central",
            tipo=Operativo.TipoOperativo.EMERGENCIA,
            comuna="Estación Central",
            fecha_inicio=timezone.now() + timedelta(hours=2),
            cupo_voluntarios=1,
            creado_por=self.admin_user,
        )

    def test_no_permite_convocar_voluntario_sin_documentos_aprobados_vigentes(self):
        asignacion = AsignacionOperativo(
            operativo=self.operativo,
            voluntario=self.vol_sin_docs,
            rol_en_operativo="Logística",
            asignado_por=self.admin_user,
        )
        with self.assertRaises(ValidationError):
            asignacion.save()

    def test_respeta_cupo_maximo_del_operativo(self):
        AsignacionOperativo.objects.create(
            operativo=self.operativo,
            voluntario=self.vol_activo,
            rol_en_operativo="Comunicaciones",
            asignado_por=self.admin_user,
        )
        self.assertEqual(self.operativo.cupos_disponibles, 0)

        otro_activo = Voluntario.objects.create(
            rut="11.111.111-1",
            nombres="Sofía",
            apellidos="Luna",
            estado=Voluntario.Estado.ACTIVO,
        )
        otro_pdf = SimpleUploadedFile(
            "cert2.pdf",
            b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF",
            content_type="application/pdf",
        )
        DocumentoVoluntario.objects.create(
            voluntario=otro_activo,
            titulo="Certificado 2",
            archivo=otro_pdf,
            fecha_vencimiento=timezone.localdate() + timedelta(days=30),
            estado=DocumentoVoluntario.EstadoRevision.APROBADO,
        )

        segunda = AsignacionOperativo(
            operativo=self.operativo,
            voluntario=otro_activo,
            rol_en_operativo="Apoyo",
            asignado_por=self.admin_user,
        )
        with self.assertRaises(ValidationError):
            segunda.save()

    def test_crear_operativo_restringido_a_gestores(self):
        url_crear = reverse("missions:crear")

        self.client.force_login(self.vol_user)
        resp_vol = self.client.get(url_crear)
        self.assertEqual(resp_vol.status_code, 403)

        self.client.force_login(self.admin_user)
        resp_admin = self.client.get(url_crear)
        self.assertEqual(resp_admin.status_code, 200)