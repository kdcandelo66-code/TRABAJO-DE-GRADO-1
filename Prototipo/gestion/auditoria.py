from .models import Auditoria


def registrar(request, accion, entidad, registro, anterior=None, nuevo=None):
    Auditoria.objects.create(
        usuario=request.user if request.user.is_authenticated else None,
        accion=accion, entidad=entidad, id_registro=registro,
        valor_anterior=anterior, valor_nuevo=nuevo, ip=request.META.get("REMOTE_ADDR"),
    )
