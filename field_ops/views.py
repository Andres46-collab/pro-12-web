from django.shortcuts import render, redirect, get_object_or_404
from operaciones.models import AsignacionCupo
from .models import RegistroAsistencia

def control_terreno(request):
    if request.method == 'POST':
        asignacion = get_object_or_404(AsignacionCupo, id=request.POST.get('asignacion_id'))
        registro, _ = RegistroAsistencia.objects.get_or_create(asignacion=asignacion)
        registro.presente = True
        registro.observaciones = request.POST.get('observaciones', '')
        registro.save()
        return redirect('control_terreno')

    asignaciones = AsignacionCupo.objects.filter(estado='ASIGNADO').select_related('emergencia', 'voluntario')
    return render(request, 'field_ops/terreno.html', {'asignaciones': asignaciones})