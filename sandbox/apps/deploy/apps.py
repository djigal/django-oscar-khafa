from django.apps import AppConfig


class DeployConfig(AppConfig):
    """Commands run by the production container (docker/prod/entrypoint.sh)."""

    name = "apps.deploy"
    label = "deploy"
    verbose_name = "Deployment"
