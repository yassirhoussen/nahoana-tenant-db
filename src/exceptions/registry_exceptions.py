"""Exceptions for the route manifest and blueprint registration."""


class RouteManifestError(Exception):
    """route_manifest.json is malformed, or does not match the blueprints in src/handlers."""
