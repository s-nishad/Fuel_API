from django.db import models

from apps.core.utils import uuid_factory


class BaseModel(models.Model):
    """Shared primary key and timestamps for project models."""

    id = models.CharField(max_length=255, default=uuid_factory, editable=False, primary_key=True)
    created = models.DateTimeField(auto_now_add=True)
    updated = models.DateTimeField(auto_now=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        abstract = True

    def __str__(self):
        return str(self.id)
