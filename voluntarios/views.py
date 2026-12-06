import uuid

from django.contrib import messages
from django.db import IntegrityError
from django.shortcuts import get_object_or_404, redirect, render

from .models import Voluntario


def lista_voluntarios(request):
    if request.method == 'POST':
        print("=== POST DATA ===", dict(request.POST))
        accion = request.POST.get('accion')
        print("=== ACCION ===", repr(accion))

        if accion == 'crear':
            rut_ingresado = request.POST.get('rut', '').strip()
            rut = rut_ingresado or f'SIN-RUT-{uuid.uuid4().hex[:8]}'
            nombre_completo = request.POST.get('nombre_completo', '').strip()
            correo = request.POST.get('correo', '').strip()
            telefono = request.POST.get('telefono', '').strip() or 'Sin registro'
            especialidad = request.POST.get('especialidad', '').strip()

            print("=== CAMPOS ===", rut, nombre_completo, correo, telefono, especialidad)

            if nombre_completo and correo and especialidad:
                try:
                    nuevo = Voluntario.objects.create(
                        rut=rut,
                        nombre_completo=nombre_completo,
                        correo=correo,
                        telefono=telefono,
                        especialidad=especialidad,
                    )
                    print("=== CREADO ID ===", nuevo.id)
                    messages.success(request, 'Voluntario registrado correctamente.')
                except Exception as e:
                    print("=== ERROR CREATE ===", type(e), e)
                    messages.error(request, f'Error al guardar: {e}')
            else:
                print("=== FALTA ALGUN CAMPO OBLIGATORIO ===")
            return redirect('lista_voluntarios')

        elif accion == 'toggle_acreditacion':
            voluntario_id = request.POST.get('voluntario_id')
            vol = get_object_or_404(Voluntario, id=voluntario_id)
            vol.estado_documentos = (
                'PENDIENTE' if vol.estado_documentos == 'APROBADO' else 'APROBADO'
            )
            vol.save()
            messages.success(request, 'Estado de acreditación actualizado.')
            return redirect('lista_voluntarios')

    voluntarios = Voluntario.objects.order_by('-fecha_registro')
    return render(request, 'voluntarios/lista.html', {'voluntarios': voluntarios})
