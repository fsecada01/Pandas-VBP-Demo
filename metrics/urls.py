from django.urls import path

from . import views

urlpatterns = [
    path("", views.overview, name="overview"),
    path("coverage/", views.coverage, name="coverage"),
    path("spending/", views.spending, name="spending"),
    path("premiums/", views.premiums, name="premiums"),
    path("methods/", views.methods, name="methods"),
    path("state/<str:abbr>/", views.state_detail, name="state"),
]
