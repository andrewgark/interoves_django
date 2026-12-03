#!/usr/bin/env python
import os
import sys

if __name__ == '__main__':
    # Tests default to their own settings (no real Telegram, no site-author
    # fallback for user id 1); --settings or the env variable still win.
    default_settings = (
        'interoves_django.test_settings' if sys.argv[1:2] == ['test']
        else 'interoves_django.settings'
    )
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', default_settings)
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "Couldn't import Django. Are you sure it's installed and "
            "available on your PYTHONPATH environment variable? Did you "
            "forget to activate a virtual environment?"
        ) from exc
    execute_from_command_line(sys.argv)
