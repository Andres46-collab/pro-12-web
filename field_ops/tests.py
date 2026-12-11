"""
Pruebas automatizadas para el módulo 'field_ops' de PRO-12.
Verifica:
1. Transición automática del operativo a EN_CURSO al completar quórum y habilitación de asistencia.
2. Selección automática del voluntario más antiguo (fecha_ingreso) entre los aceptados.
3. Redirección al reporte de asistencia al guardar.
4. Cierre administrativo con comentario.
"""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Rol
from field_ops.models import CierreAdministrativoOperativo, RegistroAsistencia
from field_ops.selectors import obtener_lider_asistencia_operativo
from missions.models import AsignacionOperativo, Operativo
from volunteers.models import DocumentoVoluntario, Voluntario

User = get_user_model()


class AsistenciaFlujoCompletoTests(TestCase):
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
            username="coord_flujo",
            password="PasswordSeguro123!",
            rut="11.111.111-1",
            rol=self.rol_admin,
        )
        self.operativo = Operativo.objects.create(
            titulo="Operativo Quórum y Asistencia",
            tipo=Operativo.TipoOperativo.EMERGENCIA,
            comuna="Santiago",
            direccion_o_sector="Alameda 100",
            radio_maximo_km=15,
            fecha_inicio=timezone.now() + timedelta(hours=1),
            cupo_voluntarios=2,
            estado=Operativo.EstadoOperativo.PLANIFICADO,
            creado_por=self.admin_user,
        )

    def _crear_voluntario_habilitado(
        self,
        rut: str,
        nombres: str,
        apellidos: str,
        fecha_ingreso: date,
        username: str,
    ) -> tuple[Voluntario, User]:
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
            email=f"{username}@example.cl",
            comuna="Santiago",
            estado=Voluntario.Estado.ACTIVO,
            disponible_para_convocatoria=True,
            fecha_ingreso=fecha_ingreso,
            usuario=usuario,
        )
        pdf = SimpleUploadedFile(
            f"{username}.pdf",
            b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\nendobj\n%%EOF",
            content_type="application/pdf",
        )
        DocumentoVoluntario.objects.create(
            voluntario=vol,
            titulo="Certificado Habilitante",
            archivo=pdf,
            fecha_vencimiento=timezone.localdate() + timedelta(days=30),
            estado=DocumentoVoluntario.EstadoRevision.APROBADO,
        )
        return vol, usuario

    def test_quorum_activa_operativo_y_asistencia_envia_a_reporte(self):
        vol_nuevo, user_nuevo = self._crear_voluntario_habilitado(
            rut="18.512.232-8",
            nombres="Sofía",
            apellidos="Lagos",
            fecha_ingreso=date(2025, 5, 10),
            username="vol_sofia_q",
        )
        vol_antiguo, user_antiguo = self._crear_voluntario_habilitado(
            rut="16.745.036-9",
            nombres="Martín",
            apellidos="Paz",
            fecha_ingreso=date(2022, 2, 1),
            username="vol_martin_q",
        )

        asig_1 = AsignacionOperativo.objects.create(
            operativo=self.operativo,
            voluntario=vol_nuevo,
            estado=AsignacionOperativo.EstadoAsignacion.CONVOCADO,
            asignado_por=self.admin_user,
        )
        asig_2 = AsignacionOperativo.objects.create(
            operativo=self.operativo,
            voluntario=vol_antiguo,
            estado=AsignacionOperativo.EstadoAsignacion.CONVOCADO,
            asignado_por=self.admin_user,
        )

        self.client.force_login(user_nuevo)
        self.client.post(reverse("missions:responder_convocatoria", args=[asig_1.pk]), {"respuesta": "ACEPTAR"})
        self.operativo.refresh_from_db()
        self.assertEqual(self.operativo.estado, Operativo.EstadoOperativo.PLANIFICADO)

        # Al completarse el 2° cupo (quórum=2), pasa automáticamente a EN_CURSO
        self.client.force_login(user_antiguo)
        self.client.post(reverse("missions:responder_convocatoria", args=[asig_2.pk]), {"respuesta": "ACEPTAR"})
        self.operativo.refresh_from_db()
        self.assertEqual(self.operativo.estado, Operativo.EstadoOperativo.EN_CURSO)

        lider = obtener_lider_asistencia_operativo(self.operativo)
        self.assertEqual(lider.voluntario.pk, vol_antiguo.pk)

        url_asist = reverse("field_ops:asistencia", args=[self.operativo.pk])
        resp_post = self.client.post(
            url_asist,
            {
                f"estado_{asig_2.pk}": RegistroAsistencia.EstadoAsistencia.PRESENTE,
                f"observacion_{asig_2.pk}": "Presente",
                f"estado_{asig_1.pk}": RegistroAsistencia.EstadoAsistencia.JUSTIFICADO,
                f"observacion_{asig_1.pk}": "Justificado",
            },
        )
        self.assertRedirects(
            resp_post,
            reverse("field_ops:reporte_asistencia", args=[self.operativo.pk]),
        )
        self.assertEqual(RegistroAsistencia.objects.filter(operativo=self.operativo).count(), 2)

    def test_cierre_administrativo_actualiza_operativo_y_guarda_comentario(self):
        self.client.force_login(self.admin_user)
        url_cierre = reverse("field_ops:cerrar_operativo", args=[self.operativo.pk])
        resp = self.client.post(
            url_cierre,
            {
                "estado_cierre": CierreAdministrativoOperativo.ResultadoCierre.FINALIZADO,
                "comentario_cierre": "Cierre administrativo correcto.",
            },
        )
        self.assertEqual(resp.status_code, 302)
        self.operativo.refresh_from_db()
        self.assertEqual(self.operativo.estado, Operativo.EstadoOperativo.FINALIZADO)
        self.assertTrue(CierreAdministrativoOperativo.objects.filter(operativo=self.operativo).exists())