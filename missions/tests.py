"""
Pruebas automatizadas para el módulo 'missions' de PRO-12.
Verifica creación de operativos, cupos FIFO, condición de documentos vigentes para convocatoria,
rechazo explícito con escalamiento automático, ventana de respuesta de 2 horas y RBAC.
"""

from datetime import timedelta
from unittest.mock import patch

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
            email="diego.mora@example.cl",
            comuna="Estación Central",
            estado=Voluntario.Estado.ACTIVO,
            disponible_para_convocatoria=True,
            usuario=self.vol_user,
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
            email="valeria.paz@example.cl",
            comuna="Estación Central",
            estado=Voluntario.Estado.ACTIVO,
            disponible_para_convocatoria=True,
        )
        self.operativo = Operativo.objects.create(
            titulo="Apoyo Operativo Estación Central",
            tipo=Operativo.TipoOperativo.EMERGENCIA,
            comuna="Estación Central",
            direccion_o_sector="Alameda 3400",
            radio_maximo_km=15,
            fecha_inicio=timezone.now() + timedelta(hours=2),
            cupo_voluntarios=1,
            creado_por=self.admin_user,
        )

    def _crear_voluntario_habilitado(
        self,
        rut: str,
        nombres: str,
        apellidos: str,
        comuna: str = "Estación Central",
        username: str | None = None,
    ) -> Voluntario:
        usuario = None
        if username:
            usuario = User.objects.create_user(
                username=username,
                password="PasswordSeguro123!",
                rut=rut,
                rol=self.rol_vol,
            )
        vol = Voluntario.objects.create(
            rut=rut,
            nombres=nombres,
            apellidos=apellidos,
            email=f"{nombres.lower()}.{apellidos.lower()}@example.cl",
            comuna=comuna,
            estado=Voluntario.Estado.ACTIVO,
            disponible_para_convocatoria=True,
            usuario=usuario,
        )
        pdf = SimpleUploadedFile(
            f"{nombres.lower()}_cert.pdf",
            b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF",
            content_type="application/pdf",
        )
        DocumentoVoluntario.objects.create(
            voluntario=vol,
            titulo="Certificado Operativo",
            archivo=pdf,
            fecha_vencimiento=timezone.localdate() + timedelta(days=30),
            estado=DocumentoVoluntario.EstadoRevision.APROBADO,
        )
        return vol

    def test_no_permite_convocar_voluntario_sin_documentos_aprobados_vigentes(self):
        asignacion = AsignacionOperativo(
            operativo=self.operativo,
            voluntario=self.vol_sin_docs,
            rol_en_operativo="Logística",
            asignado_por=self.admin_user,
        )
        with self.assertRaises(ValidationError):
            asignacion.save()

    def test_respeta_cupo_maximo_del_operativo_al_confirmar_fifo(self):
        primera = AsignacionOperativo.objects.create(
            operativo=self.operativo,
            voluntario=self.vol_activo,
            rol_en_operativo="Comunicaciones",
            asignado_por=self.admin_user,
        )
        self.assertEqual(self.operativo.cupos_disponibles, 1)

        primera.estado = AsignacionOperativo.EstadoAsignacion.CONFIRMADO
        primera.save()
        self.assertEqual(self.operativo.cupos_disponibles, 0)

        otro_activo = self._crear_voluntario_habilitado(
            rut="16.789.123-4",
            nombres="Sofía",
            apellidos="Luna",
        )
        segunda_confirmada = AsignacionOperativo(
            operativo=self.operativo,
            voluntario=otro_activo,
            rol_en_operativo="Apoyo",
            estado=AsignacionOperativo.EstadoAsignacion.CONFIRMADO,
            asignado_por=self.admin_user,
        )
        with self.assertRaises(ValidationError):
            segunda_confirmada.save()

    def test_crear_operativo_restringido_a_gestores(self):
        url_crear = reverse("missions:crear")

        self.client.force_login(self.vol_user)
        resp_vol = self.client.get(url_crear)
        self.assertEqual(resp_vol.status_code, 403)

        self.client.force_login(self.admin_user)
        resp_admin = self.client.get(url_crear)
        self.assertEqual(resp_admin.status_code, 200)

    @patch("missions.views.enviar_correo_convocatoria", return_value=(True, "test"))
    def test_rechazo_explicito_libera_cupo_y_escala_al_siguiente_candidato(self, _mock_correo):
        candidato_siguiente = self._crear_voluntario_habilitado(
            rut="19.541.738-5",
            nombres="Camila",
            apellidos="Ríos",
            comuna="Estación Central",
            username="vol_camila_test",
        )
        asignacion_inicial = AsignacionOperativo.objects.create(
            operativo=self.operativo,
            voluntario=self.vol_activo,
            rol_en_operativo="Apoyo Operativo",
            asignado_por=self.admin_user,
        )

        self.client.force_login(self.vol_user)
        url_resp = reverse("missions:responder_convocatoria", args=[asignacion_inicial.pk])
        resp = self.client.post(url_resp, {"respuesta": "RECHAZAR"})
        self.assertEqual(resp.status_code, 302)

        asignacion_inicial.refresh_from_db()
        self.assertEqual(asignacion_inicial.estado, AsignacionOperativo.EstadoAsignacion.BAJA)
        self.assertIsNotNone(asignacion_inicial.fecha_respuesta)

        escalada = AsignacionOperativo.objects.filter(
            operativo=self.operativo,
            voluntario=candidato_siguiente,
        ).first()
        self.assertIsNotNone(escalada)
        self.assertEqual(escalada.estado, AsignacionOperativo.EstadoAsignacion.CONVOCADO)

    @patch("missions.views.enviar_correo_convocatoria", return_value=(True, "test"))
    def test_ventana_dos_horas_expira_convocatoria_y_escala_al_aceptar_tarde(self, _mock_correo):
        candidato_reemplazo = self._crear_voluntario_habilitado(
            rut="19.444.555-5",
            nombres="Tomás",
            apellidos="Vega",
            comuna="Estación Central",
            username="vol_tomas_test",
        )
        asignacion_vencida = AsignacionOperativo.objects.create(
            operativo=self.operativo,
            voluntario=self.vol_activo,
            rol_en_operativo="Apoyo Operativo",
            fecha_asignacion=timezone.now() - timedelta(hours=2, minutes=10),
            asignado_por=self.admin_user,
        )

        self.client.force_login(self.vol_user)
        url_resp = reverse("missions:responder_convocatoria", args=[asignacion_vencida.pk])
        resp = self.client.post(url_resp, {"respuesta": "ACEPTAR"})
        self.assertEqual(resp.status_code, 302)

        asignacion_vencida.refresh_from_db()
        self.assertEqual(asignacion_vencida.estado, AsignacionOperativo.EstadoAsignacion.BAJA)
        self.assertEqual(self.operativo.cupos_ocupados, 0)

        escalada = AsignacionOperativo.objects.filter(
            operativo=self.operativo,
            voluntario=candidato_reemplazo,
        ).first()
        self.assertIsNotNone(escalada)
        self.assertEqual(escalada.estado, AsignacionOperativo.EstadoAsignacion.CONVOCADO)