from django.shortcuts import render, redirect, get_object_or_404
from .models import Emergencia, AsignacionCupo
from voluntarios.models import Voluntario

def panel_operaciones(request):
    if request.method == 'POST':
        accion = request.POST.get('accion')
        if accion == 'crear_emergencia':
            Emergencia.objects.create(
                titulo=request.POST.get('titulo'),
                ubicacion=request.POST.get('ubicacion'),
                descripcion=request.POST.get('descripcion'),
                cupos_totales=int(request.POST.get('cupos_totales', 5)),
            )
        elif accion == 'postular':
            emergencia = get_object_or_404(Emergencia, id=request.POST.get('emergencia_id'))
            voluntario = get_object_or_404(Voluntario, id=request.POST.get('voluntario_id'))
            if not AsignacionCupo.objects.filter(emergencia=emergencia, voluntario=voluntario).exists():
                estado_fifo = 'ASIGNADO' if emergencia.cupos_disponibles() > 0 else 'ESPERA'
                AsignacionCupo.objects.create(
                    emergencia=emergencia,
                    voluntario=voluntario,
                    estado=estado_fifo
                )
        return redirect('panel_operaciones')

    emergencias = Emergencia.objects.filter(activa=True).order_by('-fecha_creacion')
    voluntarios = Voluntario.objects.filter(estado_documentos='APROBADO')
    return render(request, 'operaciones/panel.html', {
        'emergencias': emergencias,
        'voluntarios': voluntarios,
    })