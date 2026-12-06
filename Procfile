release: cd taqueria_erp && python manage.py migrate --noinput
web: cd taqueria_erp && gunicorn -c gunicorn.conf.py config_erp.wsgi
