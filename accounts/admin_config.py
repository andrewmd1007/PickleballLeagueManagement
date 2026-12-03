from django.contrib.admin.apps import AdminConfig


class FacilityAdminConfig(AdminConfig):
    default_site = "accounts.admin_site.SuperuserOnlyAdminSite"
