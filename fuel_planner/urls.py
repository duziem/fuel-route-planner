from django.urls import include, path

urlpatterns = [
    path("", include("planner.api.urls")),
]

handler404 = "planner.api.exceptions.not_found"
handler500 = "planner.api.exceptions.server_error"
