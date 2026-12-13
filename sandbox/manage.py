#!/usr/bin/env python
"""The sandbox: a Django project to try django-trashcan by hand. See sandbox/README.md."""

import os
import sys

if __name__ == "__main__":
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "project.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)
