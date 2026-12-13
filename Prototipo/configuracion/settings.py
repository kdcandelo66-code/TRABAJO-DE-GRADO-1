import os
from pathlib import Path
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent
SECRET_KEY = os.environ.get("CLAVE_DJANGO", "solo-pruebas-locales-no-usar-en-produccion")
DEBUG = os.environ.get("DESARROLLO") == "1"
if not DEBUG and SECRET_KEY == "solo-pruebas-locales-no-usar-en-produccion":
    raise ImproperlyConfigured("Defina CLAVE_DJANGO antes de iniciar fuera del entorno de desarrollo.")
ALLOWED_HOSTS = os.environ.get("SERVIDORES_PERMITIDOS", "localhost,127.0.0.1").split(",")
INSTALLED_APPS = [
    "django.contrib.auth", "django.contrib.contenttypes", "django.contrib.sessions",
    "django.contrib.messages", "django.contrib.staticfiles", "gestion",
]
MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware", "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware", "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware", "gestion.seguridad.InactividadMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]
ROOT_URLCONF = "configuracion.urls"
TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [BASE_DIR / "plantillas"], "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request", "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]
WSGI_APPLICATION = "configuracion.wsgi.application"
if os.environ.get("PRUEBAS_SQLITE") == "1":
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "pruebas.sqlite3"}}
else:
    DATABASES = {"default": {
        "ENGINE": "django.db.backends.postgresql",
        "NAME": os.environ.get("BD_NOMBRE", "producapp"),
        "USER": os.environ.get("BD_USUARIO", "producapp"),
        "PASSWORD": os.environ.get("BD_CLAVE", ""),
        "HOST": os.environ.get("BD_SERVIDOR", "localhost"),
        "PORT": os.environ.get("BD_PUERTO", "5432"),
    }}
AUTH_USER_MODEL = "gestion.Usuario"
AUTH_PASSWORD_VALIDATORS = [{"NAME": "gestion.seguridad.ValidadorContrasena"}]
PASSWORD_HASHERS = ["django.contrib.auth.hashers.PBKDF2PasswordHasher"]
LANGUAGE_CODE = "es-co"
TIME_ZONE = "America/Bogota"
USE_I18N = True
USE_TZ = True
STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STATICFILES_DIRS = [BASE_DIR / "estaticos", BASE_DIR / "node_modules"]
MEDIA_ROOT = BASE_DIR / "documentos_privados"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
LOGIN_URL = "ingresar"
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SECURE_SSL_REDIRECT = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
FILE_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024
DATA_UPLOAD_MAX_MEMORY_SIZE = 11 * 1024 * 1024
