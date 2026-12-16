"""
API version lifecycle: deprecation and sunset headers, `410 Gone` for retired versions and routes, and
`GET /api/versions`. Everything is driven by src/config/route_manifest.json and the routes NhBlueprints
declare (`since` / `until`); no handler code is involved.

    ApiLifecycle.install(app)          # once, after RouteRegistry.mount(app)

What a request to a blueprint route gets, by the state of the version it was made in (a URL with no
version, the legacy alias, counts as the manifest's default version):

| state                                              | response                                                             |
|----------------------------------------------------|----------------------------------------------------------------------|
| current                                            | unchanged                                                            |
| deprecated (version, or this route, in the manifest)| served, plus `Deprecation`, `Sunset` and `Link: rel="successor-version"` |
| sunset date reached, or status "sunset"            | 410 `API_VERSION_SUNSET`, naming the replacement                      |
| route declared `until` a version now reached       | 410 `API_ROUTE_RETIRED`, naming the replacement                       |
| route declared `since` a later version             | 404                                                                  |

Headers follow RFC 9745 (`Deprecation: @<unix time>`, or `true` with no date) and RFC 8594 (`Sunset:
<HTTP date>`). Deprecated calls are logged (`[api_deprecated]`, with the tenant) so you can see who still
uses what. Routes that no NhBlueprint declares (old-style blueprints) follow their version's state.

Manifest `routes` entries add per-route dates and replacements on top of the version's:

    "routes": {"GET /api/orders/list": {"v1": {"deprecated_on": "2027-06-01", "sunset": "2027-09-01",
                                              "replaced_by": "/api/v2/orders/search"}}}

`GET /api/versions` publishes the manifest's state for consumers; it needs a valid key like any route.
"""
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from email.utils import format_datetime

from quart import g, request

from src.exceptions import Gone, NotFound, RouteManifestError
from src.models.constants import ErrorCode
from src.core.api.response import ok
from src.core.api.route_registry import RouteManifest, RouteRegistry
from src.utils.tenant_context import get_current_tenant_or_none

logger = logging.getLogger(__name__)

ROUTE_KEY = re.compile(r"^(GET|POST|PUT|PATCH|DELETE) /api/\S+$")
ROUTE_FIELDS = ("deprecated_on", "sunset", "replaced_by")
VERSIONS_PATH = "/api/versions"


@dataclass(frozen=True)
class Lifecycle:
    """How one request's version (and route) is doing."""
    version: str
    status: str                       # the manifest's: current | deprecated | sunset
    deprecated_on: date | None = None
    sunset: date | None = None
    replaced_by: str | None = None    # a path the caller should use instead

    @property
    def deprecated(self) -> bool:
        return self.status != RouteRegistry.STATUS_CURRENT or self.deprecated_on is not None or self.sunset is not None

    def sunset_reached(self, today: date) -> bool:
        return self.status == RouteRegistry.STATUS_SUNSET or (self.sunset is not None and today >= self.sunset)


class ApiLifecycle:
    # ----- reading the manifest --------------------------------------------------------------

    @staticmethod
    def utc_today() -> date:
        return datetime.now(timezone.utc).date()

    @staticmethod
    def _date(value, where: str) -> date | None:
        if value in (None, ""):
            return None
        try:
            return date.fromisoformat(value)
        except (TypeError, ValueError):
            raise RouteManifestError(f"route_manifest.json: {where} must be an ISO date like 2027-12-01, got {value!r}") from None

    @classmethod
    def validate(cls, manifest: RouteManifest) -> None:
        """Dates, and the shape of the per-route entries, checked once at startup."""
        for v in manifest.versions.values():
            deprecated_on = cls._date(v.deprecated_on, f"version {v.name} deprecated_on")
            sunset = cls._date(v.sunset, f"version {v.name} sunset")
            if deprecated_on and sunset and sunset < deprecated_on:
                raise RouteManifestError(f"route_manifest.json: version {v.name} sunsets before it is deprecated")
        for key, per_version in manifest.routes.items():
            if not ROUTE_KEY.match(key):
                raise RouteManifestError(f"route_manifest.json: route {key!r} must look like 'GET /api/orders/list'")
            if not isinstance(per_version, dict) or not per_version:
                raise RouteManifestError(f"route_manifest.json: route {key!r} needs a per-version object")
            for version, entry in per_version.items():
                if version not in manifest.versions:
                    raise RouteManifestError(f"route_manifest.json: route {key!r} names version {version!r}, which is not listed")
                unknown = sorted(set(entry) - set(ROUTE_FIELDS)) if isinstance(entry, dict) else ["(not an object)"]
                if unknown:
                    raise RouteManifestError(f"route_manifest.json: route {key!r} {version}: unknown keys {unknown}")
                deprecated_on = cls._date(entry.get("deprecated_on"), f"route {key!r} {version} deprecated_on")
                sunset = cls._date(entry.get("sunset"), f"route {key!r} {version} sunset")
                if deprecated_on and sunset and sunset < deprecated_on:
                    raise RouteManifestError(f"route_manifest.json: route {key!r} {version} sunsets before it is deprecated")
                replaced_by = entry.get("replaced_by")
                if replaced_by is not None and not (isinstance(replaced_by, str) and replaced_by.startswith("/api/")):
                    raise RouteManifestError(f"route_manifest.json: route {key!r} {version}: replaced_by must be a path starting /api/")

    @staticmethod
    def _route_entry(manifest: RouteManifest, method: str, rule: str, version: str, older: bool = False) -> dict:
        entries = manifest.routes.get(f"{method.upper()} {rule}") or {}
        if version in entries:
            return entries[version]
        if older:     # a route retired in this version: the entry made when it was deprecated, in an earlier one
            earlier = [v for v in entries if RouteRegistry.version_number(v) < RouteRegistry.version_number(version)]
            if earlier:
                return entries[max(earlier, key=RouteRegistry.version_number)]
        return {}

    @staticmethod
    def _successor_path(path: str, version: str, successor: str | None) -> str | None:
        if not successor:
            return None
        if RouteRegistry.version_of(path):
            return path.replace(f"/api/{version}/", f"/api/{successor}/", 1)
        return f"/api/{successor}{path[len('/api'):]}"        # the unversioned alias

    @classmethod
    def describe(cls, manifest: RouteManifest, version: str, method: str, rule: str, path: str, older: bool = False) -> Lifecycle:
        declared = manifest.versions[version]
        entry = cls._route_entry(manifest, method, rule, version, older)
        status = declared.status
        if entry and status == RouteRegistry.STATUS_CURRENT:
            status = RouteRegistry.STATUS_DEPRECATED
        return Lifecycle(
            version=version,
            status=status,
            deprecated_on=cls._date(entry.get("deprecated_on") or declared.deprecated_on, "deprecated_on"),
            sunset=cls._date(entry.get("sunset") or declared.sunset, "sunset"),
            replaced_by=entry.get("replaced_by") or cls._successor_path(path, version, declared.successor),
        )

    # ----- headers ---------------------------------------------------------------------------

    @staticmethod
    def _at_midnight_utc(day: date) -> datetime:
        return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)

    @classmethod
    def headers(cls, lifecycle: Lifecycle) -> dict:
        found = {}
        if lifecycle.deprecated:
            found["Deprecation"] = f"@{int(cls._at_midnight_utc(lifecycle.deprecated_on).timestamp())}" if lifecycle.deprecated_on else "true"
        if lifecycle.sunset:
            found["Sunset"] = format_datetime(cls._at_midnight_utc(lifecycle.sunset), usegmt=True)
        if lifecycle.deprecated and lifecycle.replaced_by:
            found["Link"] = f'<{lifecycle.replaced_by}>; rel="successor-version"'
        return found

    # ----- GET /api/versions -----------------------------------------------------------------

    @classmethod
    def versions_payload(cls, manifest: RouteManifest, today: date) -> dict:
        versions = []
        for v in manifest.versions.values():
            sunset = cls._date(v.sunset, "sunset")
            effective = RouteRegistry.STATUS_SUNSET if (v.status == RouteRegistry.STATUS_SUNSET or (sunset and today >= sunset)) else v.status
            versions.append({"version": v.name, "status": v.status, "effective_status": effective,
                             "deprecated_on": v.deprecated_on, "sunset": v.sunset, "successor": v.successor})
        return {
            "default_version": RouteRegistry.default_version(manifest),
            "versions": versions,
            "legacy_alias": {"enabled": manifest.legacy_enabled, "serves": manifest.legacy_serves},
            "routes": [{"route": key, "versions": per_version} for key, per_version in manifest.routes.items()],
            "cacheable": sorted(manifest.cacheable),      # reads that may be served from the tenant's cache
            "deletes": dict(manifest.deletes),            # which DELETE routes are soft (status change) or hard (removal)
        }

    # ----- the hooks -------------------------------------------------------------------------

    @classmethod
    def install(cls, app, manifest: RouteManifest = None, today=None) -> None:
        """Validate the manifest's lifecycle data, then add the hooks and GET /api/versions to `app`."""
        manifest = manifest or RouteRegistry.manifest()
        cls.validate(manifest)
        clock = today or cls.utc_today

        @app.before_request
        async def enforce_api_lifecycle():
            g.api_lifecycle = None
            if request.blueprint is None or request.url_rule is None:
                return                                     # not a versioned blueprint route (health, /api/versions, ...)
            version = RouteRegistry.version_of(request.path) or RouteRegistry.default_version(manifest)
            if version not in manifest.versions:
                return
            rule = RouteRegistry.normalize(request.url_rule.rule)
            state, _ = RouteRegistry.availability(request.method, rule, version)
            if state == "not_yet":
                raise NotFound(f"This route is not available in API {version}")
            lifecycle = cls.describe(manifest, version, request.method, rule, request.path, older=state == "retired")
            g.api_lifecycle = lifecycle
            if state == "retired":
                raise Gone(f"This route no longer exists in API {version}", error_code=ErrorCode.API_ROUTE_RETIRED,
                           data={"version": version, "replaced_by": lifecycle.replaced_by})
            if lifecycle.sunset_reached(clock()):
                raise Gone(f"API {version} has been retired", error_code=ErrorCode.API_VERSION_SUNSET,
                           data={"version": version, "sunset": lifecycle.sunset.isoformat() if lifecycle.sunset else None,
                                 "replaced_by": lifecycle.replaced_by})
            if lifecycle.deprecated:
                tenant = get_current_tenant_or_none()
                logger.info("[api_deprecated] version=%s route=%s %s tenant=%s", version, request.method, rule,
                            tenant.tenant_id if tenant else None)

        @app.after_request
        async def add_lifecycle_headers(response):
            lifecycle = g.get("api_lifecycle")
            if lifecycle is not None:
                for name, value in cls.headers(lifecycle).items():
                    response.headers[name] = value
            return response

        async def api_versions():
            return await ok(cls.versions_payload(manifest, clock()), "API versions")

        app.add_url_rule(VERSIONS_PATH, endpoint="api_versions", view_func=api_versions, methods=["GET"])
