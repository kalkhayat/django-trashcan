from django.contrib import admin

from tests.testapp.models import Author, Payload, Post

admin.site.register([Author, Payload, Post])
