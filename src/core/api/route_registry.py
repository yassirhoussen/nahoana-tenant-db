"""
Route manifest and automatic blueprint registration.

`src/config/route_manifest.json` is the one place that says which blueprints
exist, where they are mounted, which API versions are served and how each
version is doing (current / deprecated / sunset). `RouteRegistry.register()`
reads it, finds every Blueprint in `src.handlers` by itself, and registers each
one under `/api/<version>/<prefix>` for every version, plus the unversioned
`/api/<prefix>` while the legacy alias is enabled.

    RouteRegistry.register(app)                  # at startup
    RouteRegistry.manifest().versions["v1"]      # anywhere else
    RouteRegistry.normalize("/api/v2/orders")    # -> "/api/orders"

The manifest is read once per Lambda container and then served from a
`TTLCache` that keeps it until the container is recycled; changing it takes a
deploy. It is immutable (frozen dataclasses, read-only mappings), so the cache
hands out the same object without copying.

A blueprint in `src.handlers` that the manifest doesn't list (or list under
`unmounted`), or a manifest entry with no blueprint, stops the app at startup:
a route can't be mounted by accident or silently go missing.
"""
import importlib
import json
import os
import pkgutil
import re
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType

from typing import TYPE_CHECKING

from quart import Blueprint

from src.exceptions import RouteManifestError
from src.services.cache import CONTAINER, PLATFORM_OWNER, TTLCache
from src.core.api.nh_blueprint import normalize as _normalize

if TYPE_CHECKING:
    from src.core.api.nh_blueprint import RouteSpec


@dataclass(frozen=True)
class ApiVersion:
    name: str                          # "v1"
    status: str                        # current | deprecated | sunset
    deprecated_on: str | None = None   # ISO date; sent as the Deprecation header
    sunset: str | None = None          # ISO date; after it the version answers 410
    successor: str | None = None       # version to move to, e.g. "v2"


@dataclass(frozen=True)
class RouteManifest:
    versions: "MappingProxyType[str, ApiVersion]"
    legacy_enabled: bool
    legacy_serves: str | None          # the version the unversioned /api/... URLs stand for
    blueprints: "MappingProxyType[str, str]"   # Blueprint.name -> prefix under /api, e.g. "/orders"
    unmounted: frozenset               # blueprints that exist in code on purpose but are not served
    routes: "MappingProxyType[str, dict]" = field(default_factory=lambda: MappingProxyType({}))   # per-route lifecycle (later)
    cacheable: frozenset = frozenset()   # "GET /api/categories/list" ...: reads that may be served from the tenant's cache
    deletes: "MappingProxyType[str, str]" = field(default_factory=lambda: MappingProxyType({}))   # "DELETE /api/x/delete/<id>" -> "soft" | "hard"


class RouteRegistry:
    MANIFEST_PATH = Path(__file__).resolve().parents[2] / "config" / "route_manifest.json"
    HANDLERS_PACKAGE = "src.handlers"

    SCHEMA_VERSION = 1
    VERSION_NAME = re.compile(r"^v[1-9]\d*$")
    PREFIX = re.compile(r"^/[a-z0-9\-/]+$")
    STATUS_CURRENT, STATUS_DEPRECATED, STATUS_SUNSET = "current", "deprecated", "sunset"
    VERSION_STATUSES = (STATUS_CURRENT, STATUS_DEPRECATED, STATUS_SUNSET)

    # The manifest lives here for the life of the container. Not tenant data: the platform owner.
    CACHE_OWNER = PLATFORM_OWNER
    CACHE_NAMESPACE = "route_manifest"
    cache = TTLCache(default_ttl=CONTAINER, max_entries=8, max_per_owner=8, copy_values=False)

    DELETE_KEY = re.compile(r"^DELETE /api/[A-Za-z0-9_\-/<>:]+$")
    DELETE_MODES = ("soft", "hard")
    CACHEABLE_KEY = re.compile(r"^GET /api/[A-Za-z0-9_\-/<>:]+$")     # only reads can be cacheable

    VERSIONED_URL = re.compile(r"^/api/(v\d+)(?:/|$)")

    # Declared routes, published by NhBlueprint.register(): (version, METHOD, version-less rule) -> RouteSpec.
    # Filled while the app is built, read on every request, so it lives for the container.
    specs: dict = {}
    _by_route: dict = {}        # (METHOD, version-less rule) -> {version: RouteSpec}, so one route's versions are one lookup
    _ecom_cache = None          # frozenset of declared storefront routes, rebuilt after any publish

    # ----- the manifest ----------------------------------------------------------------------

    @classmethod
    def manifest(cls, path: Path = None) -> RouteManifest:
        """The manifest, parsed once per Lambda container and then served from memory."""
        path = Path(path or cls.manifest_path())
        return cls.cache.get_or_load(cls.CACHE_OWNER, cls.CACHE_NAMESPACE, str(path), lambda: cls.load(path))

    @classmethod
    def manifest_path(cls) -> Path:
        """The manifest file: ROUTE_MANIFEST_PATH when set (tests, or a deploy that ships another), else the built-in one."""
        return Path(os.environ.get("ROUTE_MANIFEST_PATH") or cls.MANIFEST_PATH)

    @classmethod
    def clear_cache(cls) -> None:
        cls.cache.clear(cls.CACHE_OWNER)

    @classmethod
    def load(cls, path: Path = None) -> RouteManifest:
        """Read and validate a manifest file, bypassing the cache."""
        try:
            raw = json.loads(Path(path or cls.manifest_path()).read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise RouteManifestError(f"route_manifest.json cannot be read: {e}") from e
        return cls.parse(raw)

    @classmethod
    def parse(cls, raw: dict) -> RouteManifest:
        require = cls._require
        require(isinstance(raw, dict), "must be a JSON object")
        require(raw.get("schema") == cls.SCHEMA_VERSION, f"schema must be {cls.SCHEMA_VERSION}")

        versions = {}
        for name, body in (raw.get("versions") or {}).items():
            require(cls.VERSION_NAME.match(name), f"version name {name!r} must look like v1, v2")
            require(isinstance(body, dict) and body.get("status") in cls.VERSION_STATUSES,
                    f"version {name} needs a status of {', '.join(cls.VERSION_STATUSES)}")
            versions[name] = ApiVersion(name, body["status"], body.get("deprecated_on"),
                                        body.get("sunset"), body.get("successor"))
        require(versions, "at least one version is required")
        for v in versions.values():
            require(v.successor is None or v.successor in versions,
                    f"version {v.name} names an unknown successor {v.successor!r}")
            require(v.status != cls.STATUS_SUNSET or v.sunset, f"version {v.name} is sunset without a sunset date")

        legacy = raw.get("legacy_alias") or {}
        legacy_enabled = bool(legacy.get("enabled", False))
        legacy_serves = legacy.get("serves")
        if legacy_enabled:
            require(legacy_serves in versions, f"legacy_alias.serves must be one of {sorted(versions)}")

        blueprints = raw.get("blueprints") or {}
        require(blueprints, "blueprints must not be empty")
        seen = {}
        for name, prefix in blueprints.items():
            require(isinstance(prefix, str) and cls.PREFIX.match(prefix) and not prefix.endswith("/"),
                    f"blueprint {name}: prefix {prefix!r} must look like /orders or /platform/audit")
            require(prefix not in seen, f"prefix {prefix} is used by both {seen.get(prefix)} and {name}")
            seen[prefix] = name

        unmounted = frozenset(raw.get("unmounted") or [])
        both = unmounted & set(blueprints)
        require(not both, f"listed as both mounted and unmounted: {sorted(both)}")
        cacheable = raw.get("cacheable") or []
        require(isinstance(cacheable, list) and all(isinstance(k, str) and cls.CACHEABLE_KEY.match(k) for k in cacheable),
                "cacheable must be a list of read routes like 'GET /api/categories/list'")
        deletes = raw.get("deletes") or {}
        require(isinstance(deletes, dict) and all(isinstance(k, str) and cls.DELETE_KEY.match(k) and v in cls.DELETE_MODES
                                                  for k, v in deletes.items()),
                f"deletes must map 'DELETE /api/...' routes to {' or '.join(cls.DELETE_MODES)}")
        return RouteManifest(MappingProxyType(versions), legacy_enabled, legacy_serves,
                             MappingProxyType(dict(blueprints)), unmounted,
                             MappingProxyType(dict(raw.get("routes") or {})), frozenset(cacheable),
                             MappingProxyType(dict(deletes)))

    # ----- URLs ------------------------------------------------------------------------------

    @staticmethod
    def normalize(rule: str) -> str:
        """/api/v2/orders/list -> /api/orders/list: the form the role, storefront and console tables use."""
        return _normalize(rule)

    @classmethod
    def version_of(cls, path: str) -> str | None:
        """The version in a URL or prefix ("v2" for /api/v2/orders), or None for an unversioned one."""
        match = cls.VERSIONED_URL.match(path)
        return match.group(1) if match else None

    @classmethod
    def default_version(cls, manifest: RouteManifest = None) -> str:
        """The version the unversioned /api/... URLs stand for."""
        manifest = manifest or cls.manifest()
        if manifest.legacy_serves:
            return manifest.legacy_serves
        return next((v.name for v in manifest.versions.values() if v.status == cls.STATUS_CURRENT), next(iter(manifest.versions)))

    @staticmethod
    def version_number(version: str) -> int:
        return int(version[1:])

    @classmethod
    def check_versions(cls, since: str, until: str = None, manifest: RouteManifest = None) -> None:
        """A route may only name versions the manifest lists, and must end after it begins."""
        manifest = manifest or cls.manifest()
        cls._require(since in manifest.versions, f"a route is declared since {since!r}, which the manifest does not list")
        if until is not None:
            cls._require(until in manifest.versions, f"a route is declared until {until!r}, which the manifest does not list")
            cls._require(cls.version_number(until) > cls.version_number(since), f"a route is declared until {until} but since {since}")

    @classmethod
    def serves(cls, spec: "RouteSpec", version: str) -> bool:
        number = cls.version_number(version)
        return cls.version_number(spec.since) <= number and (spec.until is None or number < cls.version_number(spec.until))

    # ----- declared routes -------------------------------------------------------------------

    @classmethod
    def publish(cls, version: str, method: str, rule: str, spec: "RouteSpec") -> None:
        """Record a declared route for a version (the rule is normalized here)."""
        key = (method.upper(), cls.normalize(rule))
        cls.specs[(version, *key)] = spec
        cls._by_route.setdefault(key, {})[version] = spec
        cls._ecom_cache = None

    @classmethod
    def spec_for(cls, method: str, rule: str, version: str = None) -> "RouteSpec | None":
        """
        The declared contract of a route, or None when the route declares nothing (an old-style
        route). `rule` may be versioned or not; the version comes from the rule when not given,
        else it is the default version.
        """
        if not rule:                       # a request that matched no route has no rule
            return None
        version = version or cls.version_of(rule) or cls.default_version()
        return cls.specs.get((version, method.upper(), cls.normalize(rule)))

    @classmethod
    def clear_specs(cls) -> None:
        cls.specs.clear()
        cls._by_route.clear()
        cls._ecom_cache = None

    @classmethod
    def availability(cls, method: str, rule: str, version: str) -> tuple:
        """
        Whether a declared route exists in `version`: ("live", spec) when it is published for it;
        ("retired", spec) when an earlier version declared it and its `until` has been reached;
        ("not_yet", spec) when it only begins in a later version; ("undeclared", None) when no
        NhBlueprint declares it (every old-style route).
        """
        versions = cls._by_route.get((method.upper(), cls.normalize(rule)))
        if not versions:
            return "undeclared", None
        if version in versions:
            return "live", versions[version]
        wanted = cls.version_number(version)
        for declared in sorted(versions, key=cls.version_number, reverse=True):
            spec = versions[declared]
            if cls.version_number(declared) < wanted and spec.until and cls.version_number(spec.until) <= wanted:
                return "retired", spec
        for declared in sorted(versions, key=cls.version_number):
            spec = versions[declared]
            if cls.version_number(spec.since) > wanted:
                return "not_yet", spec
        return "undeclared", None

    @classmethod
    def ecom_routes(cls) -> frozenset:
        """(METHOD, rule) of every route declared callable by the storefront key (ecom=True), cached."""
        if cls._ecom_cache is None:
            from src.config.config import ecom_route_never_allowed   # imported here: config imports nothing of ours
            declared = {key for key, versions in cls._by_route.items() if any(s.ecom for s in versions.values())}
            cls._ecom_cache = frozenset(r for r in declared if not ecom_route_never_allowed(*r))
        return cls._ecom_cache

    @classmethod
    def _check_deletes(cls, manifest: RouteManifest, name: str, prefix: str, blueprint) -> None:
        """
        A BaseHandler's delete routes (`delete_modes()`: soft = a status change, hard = the record is
        removed) must be exactly the ones the manifest lists under its prefix, with the same mode: what the
        manifest tells consumers about a DELETE is what the code does.
        """
        if not hasattr(blueprint, "delete_modes"):
            return                                         # an old-style blueprint declares nothing
        base = f"/api{prefix}/"
        in_code = {f"DELETE /api{prefix}{rule}": mode for rule, mode in blueprint.delete_modes().items()}
        listed = {k: v for k, v in manifest.deletes.items() if k.startswith(f"DELETE {base}")}
        cls._require(in_code == listed,
                     f"{name}: manifest `deletes` must list exactly its delete routes with their mode; "
                     f"code has {in_code}, manifest has {listed}")

    @classmethod
    def is_cacheable(cls, method: str, rule: str, manifest: RouteManifest = None) -> bool:
        """Whether the manifest marks this read route cacheable. `rule` may be versioned or not."""
        if not rule or method.upper() != "GET":
            return False
        manifest = manifest or cls.manifest()
        if f"GET {cls.normalize(rule)}" in manifest.cacheable:
            return True
        spec = cls.spec_for("GET", rule)
        return bool(spec and spec.alias_of and f"GET {spec.alias_of}" in manifest.cacheable)    # an alias follows its canonical route

    # ----- blueprints ------------------------------------------------------------------------

    @classmethod
    def discover(cls, package: str = None) -> dict[str, Blueprint]:
        """Import every module of the handlers package (and its subfolders) and return its Blueprints by name."""
        package = package or cls.HANDLERS_PACKAGE
        pkg = importlib.import_module(package)
        found: dict[str, Blueprint] = {}
        # walk_packages, not iter_modules: handlers live in subfolders (crud/, flow/, tenant/, platform/)
        for info in pkgutil.walk_packages(pkg.__path__, prefix=f"{package}."):
            if info.ispkg:
                continue
            module = importlib.import_module(info.name)
            for value in vars(module).values():
                if isinstance(value, Blueprint):
                    existing = found.get(value.name)
                    cls._require(existing is None or existing is value, f"two different blueprints are named {value.name!r}")
                    found[value.name] = value
        return found

    @classmethod
    def register(cls, app, manifest: RouteManifest = None, blueprints: dict[str, Blueprint] = None) -> list[str]:
        """
        Register every blueprint under every version in the manifest (and the legacy alias).
        Returns the URL prefixes mounted, for logging and tests.
        """
        manifest = manifest or cls.manifest()
        blueprints = cls.discover() if blueprints is None else blueprints

        known = set(manifest.blueprints) | manifest.unmounted
        unlisted = sorted(set(blueprints) - known)
        absent = sorted(known - set(blueprints))
        cls._require(not unlisted, f"blueprints in {cls.HANDLERS_PACKAGE} with no manifest entry "
                                   f"(add them to blueprints, or to unmounted): {unlisted}")
        cls._require(not absent, f"manifest entries with no blueprint in {cls.HANDLERS_PACKAGE}: {absent}")

        for name, prefix in manifest.blueprints.items():
            cls._check_deletes(manifest, name, prefix, blueprints[name])

        mounted = []
        for name, prefix in manifest.blueprints.items():
            blueprint = blueprints[name]
            for version in manifest.versions:
                url_prefix = f"/api/{version}{prefix}"
                app.register_blueprint(blueprint, url_prefix=url_prefix, name=f"{name}_{version}")
                mounted.append(url_prefix)
            if manifest.legacy_enabled:
                url_prefix = f"/api{prefix}"
                app.register_blueprint(blueprint, url_prefix=url_prefix, name=f"{name}_legacy")
                mounted.append(url_prefix)
        return mounted

    @classmethod
    def mount(cls, app, manifest: RouteManifest = None, blueprints: dict[str, Blueprint] = None) -> list[str]:
        """register(), then publish what each NhBlueprint declares under the version it is served at."""
        manifest = manifest or cls.manifest()
        blueprints = cls.discover() if blueprints is None else blueprints
        mounted = cls.register(app, manifest, blueprints)
        cls.publish_specs(manifest, blueprints)
        return mounted

    @classmethod
    def publish_specs(cls, manifest: RouteManifest = None, blueprints: dict[str, Blueprint] = None) -> None:
        """Let every NhBlueprint publish its declared routes for each version it is mounted under."""
        manifest = manifest or cls.manifest()
        blueprints = cls.discover() if blueprints is None else blueprints
        for name, prefix in manifest.blueprints.items():
            publish = getattr(blueprints[name], "publish_specs", None)
            if publish is None:        # a plain Blueprint declares nothing
                continue
            for version in manifest.versions:
                publish(version, f"/api/{version}{prefix}", manifest)
            if manifest.legacy_enabled:
                publish(cls.default_version(manifest), f"/api{prefix}", manifest)

    # ----- internals -------------------------------------------------------------------------

    @staticmethod
    def _require(condition, message: str) -> None:
        if not condition:
            raise RouteManifestError(f"route_manifest.json: {message}")
