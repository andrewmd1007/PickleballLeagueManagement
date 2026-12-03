from django.contrib import admin
from django.contrib.auth import views as auth_views
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path(
        "accounts/login/",
        auth_views.LoginView.as_view(
            template_name="registration/login.html", next_page="staff-dashboard",
        ),
        name="login",
    ),
    path("accounts/logout/", auth_views.LogoutView.as_view(), name="logout"),
    path("player-auth/", include("allauth.urls")),
    path("", include("accounts.urls")),
    path("", include("competitions.urls")),
    path("", include("scheduling.urls")),
    path("", include("results.urls")),
    path("", include("playoffs.urls")),
    path("", include("core.urls")),
]
