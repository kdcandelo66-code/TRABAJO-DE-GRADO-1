from getpass import getpass

from django.contrib.auth.password_validation import validate_password
from django.core.management.base import BaseCommand, CommandError
from django.core.exceptions import ValidationError
from django.db import transaction

from gestion.models import Auditoria, Usuario


class Command(BaseCommand):
    help = "Crea el primer administrador; los usuarios posteriores se gestionan desde la aplicación."

    def handle(self, *args, **options):
        if Usuario.objects.exists():
            raise CommandError("Ya existen usuarios. Utilice la administración de la aplicación.")
        nombre_usuario = input("Usuario: ").strip()
        nombre_completo = input("Nombre completo: ").strip()
        if not nombre_usuario or not nombre_completo:
            raise CommandError("Usuario y nombre completo son obligatorios.")
        if len(nombre_usuario) > 50 or len(nombre_completo) > 120:
            raise CommandError("El usuario admite hasta 50 caracteres y el nombre completo hasta 120.")
        clave = getpass("Contraseña: ")
        if clave != getpass("Confirme la contraseña: "):
            raise CommandError("Las contraseñas no coinciden.")
        try:
            validate_password(clave)
        except ValidationError as error:
            raise CommandError("; ".join(error.messages)) from error
        with transaction.atomic():
            usuario = Usuario(username=nombre_usuario, nombre_completo=nombre_completo, rol=Usuario.ADMINISTRADOR)
            usuario.set_password(clave)
            try:
                usuario.full_clean(exclude=["password"])
            except ValidationError as error:
                raise CommandError("; ".join(error.messages)) from error
            usuario.save()
            Auditoria.objects.create(usuario=usuario, accion="CREAR_USUARIO", entidad="usuario", id_registro=usuario.pk, valor_nuevo={"usuario": usuario.username, "rol": usuario.rol, "activo": True})
        self.stdout.write(self.style.SUCCESS("Administrador creado."))
