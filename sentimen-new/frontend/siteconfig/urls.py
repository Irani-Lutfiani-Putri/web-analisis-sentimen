from django.contrib.auth import views as auth
from django.urls import path

from ui import views

urlpatterns = [
    path("", views.dashboard, name="dashboard"),
    path("login/", views.LoginView.as_view(), name="login"),
    path("register/", views.register, name="register"),
    path("logout/", auth.LogoutView.as_view(), name="logout"),
    path("datasets/", views.datasets, name="datasets"),
    path("datasets/<int:dataset_id>/", views.dataset, name="dataset"),
    path("datasets/<int:dataset_id>/annotations/", views.annotations, name="annotations"),
    path("datasets/<int:dataset_id>/actions/<slug:action>/", views.dataset_action, name="dataset_action"),
    path("jobs/<int:job_id>/", views.job, name="job"),
    path("runs/", views.runs, name="runs"),
    path("runs/<int:run_id>/", views.run, name="run"),
]
