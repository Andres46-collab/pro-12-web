"""
Pruebas automatizadas para el módulo 'volunteers' de PRO-12.
Verifica validación de RUT chileno, cifrado Fernet, magic bytes y permisos RBAC.
"""

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Rol
from volunteers.models import DocumentoVoluntario, Voluntario, validar_archivo_documento

User = get_user_model()


class VoluntarioSeguridadTests(TestCase):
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
            username="admin_test",
            password="PasswordSeguro123!",
            rut="11.111.111-1",
            rol=self.rol_admin,
        )
        self.vol_user = User.objects.create_user(
            username="vol_test",
            password="PasswordSeguro123!",
            rut="22.222.222-2",
            rol=self.rol_vol,
        )

    def test_cifrado_fernet_y_normalizacion_rut(self):
        vol = Voluntario(
            rut="185122328",
            nombres="Ana",
            apellidos="Silva",
            telefono="+56911112222",
            contacto_emergencia="Pedro Silva +56933334444",
        )
        vol.save()

        vol_bd = Voluntario.objects.get(pk=vol.pk)
        self.assertEqual(vol_bd.rut, "18.512.232-8")
        self.assertEqual(vol_bd.telefono, "+56911112222")
        self.assertEqual(vol_bd.contacto_emergencia, "Pedro Silva +56933334444")
        self.assertNotEqual(vol_bd.telefono_cifrado, "+56911112222")
        self.assertNotEqual(vol_bd.contacto_emergencia_cifrado, "Pedro Silva +56933334444")

    def test_rut_invalido_lanza_validation_error(self):
        vol = Voluntario(
            rut="18.512.232-0",
            nombres="Carlos",
            apellidos="Soto",
        )
        with self.assertRaises(ValidationError):
            vol.full_clean()

    def test_validacion_magic_bytes_pdf_y_rechazo_falso(self):
        pdf_valido = SimpleUploadedFile(
            "certificado.pdf",
            b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF",
            content_type="application/pdf",
        )
        validar_archivo_documento(pdf_valido)

        pdf_falso = SimpleUploadedFile(
            "malware.pdf",
            b"Este archivo no es un PDF real, solo texto plano.",
            content_type="application/pdf",
        )
        with self.assertRaises(ValidationError):
            validar_archivo_documento(pdf_falso)

    def test_rbac_lista_voluntarios_restringida_a_gestores(self):
        url_lista = reverse("volunteers:lista")

        self.client.force_login(self.vol_user)
        resp_vol = self.client.get(url_lista)
        self.assertEqual(resp_vol.status_code, 403)

        self.client.force_login(self.admin_user)
        resp_admin = self.client.get(url_lista)
        self.assertEqual(resp_admin.status_code, 200)

    def test_estado_efectivo_documento_vencido_por_fecha(self):
        vol = Voluntario.objects.create(
            rut="18.512.232-8",
            nombres="Lucía",
            apellidos="Reyes",
        )
        archivo_png = SimpleUploadedFile(
            "credencial.png",
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR",
            content_type="image/png",
        )
        doc = DocumentoVoluntario.objects.create(
            voluntario=vol,
            titulo="Credencial Rescate",
            archivo=archivo_png,
            fecha_vencimiento=timezone.localdate() - timedelta(days=2),
            estado=DocumentoVoluntario.EstadoRevision.APROBADO,
        )
        self.assertTrue(doc.esta_vencido)
        self.assertEqual(doc.estado_efectivo, DocumentoVoluntario.EstadoRevision.VENCIDO)