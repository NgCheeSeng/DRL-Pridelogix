"""Compatibility entry point for existing ASGI deployments."""

from website_deployment.web import create_app, local_day

__all__ = ["create_app", "local_day"]
