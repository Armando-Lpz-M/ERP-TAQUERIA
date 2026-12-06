"""
Configuración de gunicorn para producción (solo Linux/macOS; en Windows usa runserver).

    gunicorn -c gunicorn.conf.py config_erp.wsgi

Variables de entorno: PORT (8000), WEB_CONCURRENCY (workers), GUNICORN_TIMEOUT (60).
"""
import multiprocessing
import os

bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"

# 2 por núcleo + 1 es la recomendación de gunicorn; con tope para no agotar las conexiones de Supabase
workers = int(os.environ.get('WEB_CONCURRENCY', min(multiprocessing.cpu_count() * 2 + 1, 4)))

# Los reportes en PDF/Excel de rangos largos pueden tardar varios segundos
timeout = int(os.environ.get('GUNICORN_TIMEOUT', '60'))
graceful_timeout = 30
keepalive = 5

# Recicla workers de vez en cuando para que una fuga de memoria no tumbe el servidor
max_requests = 1000
max_requests_jitter = 100

# Logs a la salida estándar, que es donde los leen las plataformas
accesslog = '-'
errorlog = '-'
loglevel = os.environ.get('GUNICORN_LOGLEVEL', 'info')

# Confía en X-Forwarded-* solo del proxy local por defecto; en plataformas como Render pon "*"
forwarded_allow_ips = os.environ.get('FORWARDED_ALLOW_IPS', '127.0.0.1')
