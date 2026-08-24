import os

# IMPORTANT: one process keeps VAIGO_NODE_CAPACITY global for this Render service.
workers = 1
threads = int(os.environ.get("VAIGO_GUNICORN_THREADS", "8"))
timeout = int(os.environ.get("VAIGO_GUNICORN_TIMEOUT", "45"))
keepalive = 5
bind = f"0.0.0.0:{os.environ.get('PORT', '10000')}"
accesslog = "-"
errorlog = "-"
capture_output = True
