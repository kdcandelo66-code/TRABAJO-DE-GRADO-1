import re
import time
from functools import wraps

from django.contrib import messages
from django.contrib.auth import logout
from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import redirect


class ValidadorContrasena:
    def validate(self, password, user=None):
        if len(password) < 10 or not re.search(r"[A-Z]", password) or not re.search(r"[a-z]", password) or not re.search(r"\d", password):
            raise ValidationError("La contraseña debe tener al menos 10 caracteres, mayúscula, minúscula y dígito.")

    def get_help_text(self):
        return "Mínimo 10 caracteres, con mayúscula, minúscula y dígito."


class InactividadMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            ahora = time.time()
            anterior = request.session.get("ultima_actividad", ahora)
            if ahora - anterior >= 1800:
                logout(request)
                messages.warning(request, "La sesión terminó por inactividad.")
                return redirect("ingresar")
            request.session["ultima_actividad"] = ahora
        return self.get_response(request)


def roles(*permitidos):
    def decorar(vista):
        @wraps(vista)
        def verificar(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect("ingresar")
            if request.user.rol not in permitidos:
                from .auditoria import registrar
                registrar(request, "ACCESO_DENEGADO", "ruta", None, nuevo={"ruta": request.path})
                raise PermissionDenied
            return vista(request, *args, **kwargs)
        return verificar
    return decorar
