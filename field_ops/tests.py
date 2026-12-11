"""
Pruebas automatizadas para el módulo 'field_ops' de PRO-12.
Verifica selección automática del voluntario más antiguo entre los aceptados,
rotación al siguiente si el líder cambia de estado y control de acceso al pase de asistencia.
"""

from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import Rol
from field_ops.models import RegistroAsistencia
from field_ops.selectors import (
    obtener_lider_asistencia_operativo,
    usuario_puede_pasar_asistencia,
)
from missions.models import AsignacionOperativo, Operativo
from volunteers.models import DocumentoVoluntario, Voluntario

User = get_user_model()


class AsistenciaAntiguedadTests(TestCase):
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
            username="coord_asist",
            password="PasswordSeguro123!",
            rut="11.111.111-1",
            rol=self.rol_admin,
        )
        self.operativo = Operativo.objects.create(
            titulo="Operativo Asistencia Central",
            tipo=Operativo.TipoOperativo.EMERGENCIA,
            comuna="Santiago",
            direccion_o_sector="Plaza de Armas",
            radio_maximo_km=15,
            fecha_inicio=timezone.now() + timedelta(hours=1),
            cupo_voluntarios=5,
            creado_por=self.admin_user,
        )

    def _crear_voluntario_confirmado(
        self,
        rut: str,
        nombres: str,
        apellidos: str,
        fecha_ingreso: date,
        username: str,
        estado_asignacion: str = AsignacionOperativo.EstadoAsignacion.CONFIRMADO,
    ) -> tuple[Voluntario, User, AsignacionOperativo]:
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
            titulo="Credencial Habilitante",
            archivo=pdf,
            fecha_vencimiento=timezone.localdate() + timedelta(days=30),
            estado=DocumentoVoluntario.EstadoRevision.APROBADO,
        )
        asig = AsignacionOperativo.objects.create(
            operativo=self.operativo,
            voluntario=vol,
            rol_en_operativo="Apoyo Operativo",
            estado=estado_asignacion,
            asignado_por=self.admin_user,
        )
        return vol, usuario, asig

    def test_selecciona_voluntario_mas_antiguo_entre_aceptados_y_restringe_acceso(self):
        vol_nuevo, user_nuevo, _ = self._crear_voluntario_confirmado(
            rut="18.512.232-8",
            nombres="Sofía",
            apellidos="Lagos",
            fecha_ingreso=date(2025, 6, 1),
            username="vol_sofia_2025",
        )
        vol_mas_antiguo, user_antiguo, _ = self._crear_voluntario_confirmado(
            rut="19.541.738-5",
            nombres="Martín",
            apellidos="Paz",
            fecha_ingreso=date(2023, 3, 15),
            username="vol_martin_2023",
        )
        # Convocado pero no aceptado aún: no debe ser elegido como líder
        self._crear_voluntario_confirmado(
            rut="19.444.555-5",
            nombres="Elena",
            apellidos="Ríos",
            fecha_ingreso=date(2021, 1, 10),
            username="vol_elena_2021",
            estado_asignacion=AsignacionOperativo.EstadoAsignacion.CONVOCADO,
        )

        lider = obtener_lider_asistencia_operativo(self.operativo)
        self.assertIsNotNone(lider)
        self.assertEqual(lider.voluntario.pk, vol_mas_antiguo.pk)

        url = reverse("field_ops:asistencia", args=[self.operativo.pk])

        self.client.force_login(user_nuevo)
        resp_nuevo = self.client.get(url)
        self.assertEqual(resp_nuevo.status_code, 403)

        self.client.force_login(user_antiguo)
        resp_antiguo = self.client.get(url)
        self.assertEqual(resp_antiguo.status_code, 200)

        asig_nuevo = AsignacionOperativo.objects.get(operativo=self.operativo, voluntario=vol_nuevo)
        resp_post = self.client.post(
            url,
            {
                f"estado_{lider.pk}": RegistroAsistencia.EstadoAsistencia.PRESENTE,
                f"observacion_{lider.pk}": "Presente en base",
                f"estado_{asig_nuevo.pk}": RegistroAsistencia.EstadoAsistencia.AUSENTE,
                f"observacion_{asig_nuevo.pk}": "No llegó",
            },
        )
        self.assertEqual(resp_post.status_code, 302)
        self.assertEqual(RegistroAsistencia.objects.filter(operativo=self.operativo).count(), 2)

    def test_si_mas_antiguo_causa_baja_pasa_al_siguiente_mas_antiguo_aceptado(self):
        _, _, asig_antiguo = self._crear_voluntario_confirmado(
            rut="19.541.738-5",
            nombres="Martín",
            apellidos="Paz",
            fecha_ingreso=date(2023, 3, 15),
            username="vol_martin_baja",
        )
        vol_segundo, user_segundo, _ = self._crear_voluntario_confirmado(
            rut="18.512.232-8",
            nombres="Sofía",
            apellidos="Lagos",
            fecha_ingreso=date(2024, 8, 20),
            username="vol_sofia_siguiente",
        )

        asig_antiguo.estado = AsignacionOperativo.EstadoAsignacion.BAJA
        asig_antiguo.save()

        lider_nuevo = obtener_lider_asistencia_operativo(self.operativo)
        self.assertIsNotNone(lider_nuevo)
        self.assertEqual(lider_nuevo.voluntario.pk, vol_segundo.pk)

        habilitado, _, _ = usuario_puede_pasar_asistencia(user_segundo, self.operativo)
        self.assertTrue(habilitado)