from django.apps import AppConfig
from django.db.models.signals import m2m_changed, post_migrate


class AccountsConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "accounts"

    def ready(self):
        from .models import User
        from .roles import (
            clear_role_cache_on_groups_change,
            sync_functional_roles_after_migrate,
        )

        post_migrate.connect(
            sync_functional_roles_after_migrate,
            dispatch_uid="accounts.sync_functional_roles",
        )
        m2m_changed.connect(
            clear_role_cache_on_groups_change,
            sender=User.groups.through,
            dispatch_uid="accounts.clear_role_cache_on_groups_change",
        )
