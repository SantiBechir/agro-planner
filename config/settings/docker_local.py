"""HTTP local para Docker; usar únicamente con docker-compose.local.yml."""

from .production import *

# El Compose local mantiene el puerto publicado exclusivamente en loopback.
# Se conservan DEBUG=False, la clave fuerte y las protecciones de la aplicación.
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "[::1]"]
CSRF_TRUSTED_ORIGINS = []
SECURE_SSL_REDIRECT = False
# HTTP en loopback es intencional en este modo; mantener fatales las demás advertencias.
SILENCED_SYSTEM_CHECKS = [*SILENCED_SYSTEM_CHECKS, "security.W008"]
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_HSTS_SECONDS = 0
SECURE_PROXY_SSL_HEADER = None
TRUST_PROXY_CLIENT_IP = False

# Por defecto, en local el enlace se escribe en los logs. Al definir EMAIL_BACKEND
# en .env se puede usar un proveedor SMTP real sin cambiar código.
from decouple import config

EMAIL_BACKEND = config(
    "EMAIL_BACKEND",
    default="django.core.mail.backends.console.EmailBackend",
)