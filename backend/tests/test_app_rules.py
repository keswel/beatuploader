"""Rules about the API as built, checked by inspecting the app.

The test process runs the hosted app. The desktop one (LOCAL_MODE) is
assembled at import, so `local_app` builds it in a subprocess, runs the same
checks there and reports back. A failure says what to do instead.
"""

import importlib
import json
import os
import subprocess
import sys
import types
import typing
from pathlib import Path

import pytest
from fastapi import Response
from pydantic import BaseModel
from sqlalchemy import inspect as sa_inspect

from app.deps import get_current_user
from app.main import app
from app.models.platform import PlatformConnection
from app.schemas.platform import PlatformOut
from app.schemas.upload import UploadCreate

BACKEND = Path(__file__).resolve().parent.parent


def flat_routes(routes):
    """Every endpoint with its full path. FastAPI keeps included routers as
    nested `_IncludedRouter`s whose `effective_route_contexts()` carry the
    combined path and dependencies; older versions copy APIRoutes up."""
    for r in routes:
        if hasattr(r, "effective_route_contexts"):
            yield from r.effective_route_contexts()
        elif hasattr(r, "dependant"):
            yield r


def _name(route) -> str:
    return f"{route.endpoint.__module__}.{route.endpoint.__qualname__}"


def _leaves(annotation, metadata=()):
    """(type, constraints) for each type a hint can hold. Inside `X | None`,
    pydantic keeps an Annotated member's Field(...) as a FieldInfo on that
    member. A list's constraints bound the list, not its items."""
    origin = typing.get_origin(annotation)
    if origin is None:
        return [(annotation, tuple(metadata))]
    if origin is typing.Annotated:
        inner, *extra = typing.get_args(annotation)
        for e in extra:
            metadata = (*metadata, e, *getattr(e, "metadata", ()))
        return _leaves(inner, metadata)
    if origin not in (typing.Union, types.UnionType):
        metadata = ()
    return [leaf for arg in typing.get_args(annotation) for leaf in _leaves(arg, metadata)]


def _leaf_types(annotation):
    return [t for t, _ in _leaves(annotation)]


def _is_model(t) -> bool:
    return isinstance(t, type) and issubclass(t, BaseModel)


def _unbounded_strings(model: type[BaseModel], where: str, seen: set) -> list[str]:
    if model in seen:
        return []
    seen.add(model)
    missing = []
    for name, field in model.model_fields.items():
        for t, constraints in _leaves(field.annotation, field.metadata):
            if _is_model(t):
                missing += _unbounded_strings(t, f"{t.__module__}.{t.__name__}", seen)
            elif t is str and not any(
                getattr(m, "max_length", None) is not None for m in constraints
            ):
                missing.append(f"{where}.{name}")
    return missing


def _query_params(route):
    stack = [route.dependant]
    while stack:
        d = stack.pop()
        yield from d.query_params
        stack.extend(d.dependencies)


def unbounded_request_strings(routes) -> list[str]:
    seen: set = set()
    missing = []
    for r in routes:
        for q in _query_params(r):
            info = q.field_info
            if any(
                t is str and not any(getattr(m, "max_length", None) is not None for m in c)
                for t, c in _leaves(info.annotation, info.metadata)
            ):
                missing.append(f"{sorted(r.methods)[0]} {r.path}?{q.alias}")
        if r.body_field is None:
            continue
        for t in _leaf_types(r.body_field.field_info.annotation):
            if not _is_model(t):
                continue
            # A multipart form's body model is generated; name it by its route.
            where = (
                f"{sorted(r.methods)[0]} {r.path}"
                if t.__module__.startswith("fastapi.")
                else f"{t.__module__}.{t.__name__}"
            )
            missing += _unbounded_strings(t, where, seen)
    return sorted(set(missing))


def undeclared_returns(routes) -> list[str]:
    """Routes that declare nothing about what they send: no response model (or
    return annotation), not a 204, not a Response. FastAPI refuses an ORM class
    as a response model; an undeclared route's ORM object would be serialized
    column by column. A loose declaration (`-> dict`) still passes."""
    undeclared = []
    for r in routes:
        hint = typing.get_type_hints(r.endpoint).get("return")
        returns_response = isinstance(hint, type) and issubclass(hint, Response)
        if r.response_model is None and r.status_code != 204 and not returns_response:
            undeclared.append(f"{sorted(r.methods)[0]} {r.path}")
    return undeclared


_LOCAL_REPORT = r"""
import asyncio, json
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from app.main import LocalSessionMiddleware, app, settings
from tests.test_app_rules import flat_routes, undeclared_returns, unbounded_request_strings

# The session check runs on its own, in front of a stand-in for the app, so no
# route handler ever runs here (some open a browser or call the hosted site).
gate = LocalSessionMiddleware(app)

async def reached(request):
    return PlainTextResponse("reached the app")

async def status_without_session(method, path):
    scope = {"type": "http", "method": method, "path": path, "query_string": b"",
             "headers": [(b"host", f"127.0.0.1:{settings.local_port}".encode())]}
    return (await gate.dispatch(Request(scope), reached)).status_code

routes = list(flat_routes(app.routes))
report = []
for r in routes:
    path = r.path
    for part in path.split("/"):
        if part.startswith("{"):
            path = path.replace(part, "youtube" if part == "{provider}" else "1")
    for method in sorted(r.methods):
        status = asyncio.run(status_without_session(method, path)) if path.startswith("/api/") else None
        report.append({"path": r.path, "method": method, "no_session_status": status,
                       "endpoint": f"{r.endpoint.__module__}.{r.endpoint.__qualname__}"})
print(json.dumps({
    "routes": report,
    "session_gate_installed": any(m.cls is LocalSessionMiddleware for m in app.user_middleware),
    "callbacks": sorted(LocalSessionMiddleware._CALLBACKS),
    "unbounded_strings": unbounded_request_strings(routes),
    "undeclared_returns": undeclared_returns(routes),
}))
"""


def _local_report(tmp_path_factory, **extra_env):
    env = {
        **os.environ,
        "LOCAL_MODE": "true",
        "LOCAL_PORT": "45999",
        "LOCAL_SESSION_TOKEN": "rules-test-session",
        "DATA_DIR": str(tmp_path_factory.mktemp("local-data")),
        "DEBUG": "true",
        # Never touch the developer's real key in the OS vault: with the vault
        # failing, local mode keeps a key file in the throwaway data dir.
        "PYTHON_KEYRING_BACKEND": "keyring.backends.fail.Keyring",
        **extra_env,
    }
    out = subprocess.run(
        [sys.executable, "-c", _LOCAL_REPORT],
        cwd=BACKEND, env=env, capture_output=True, text=True, timeout=120,
    )
    assert out.returncode == 0, out.stderr
    report = json.loads(out.stdout.strip().splitlines()[-1])
    # If a FastAPI upgrade changes how routes are stored, fail here rather than
    # let every check below pass over an empty list.
    assert len(report["routes"]) > 30, f"found only {len(report['routes'])} desktop routes"
    return report


@pytest.fixture(scope="module")
def local_app(tmp_path_factory):
    return _local_report(tmp_path_factory)


@pytest.fixture(scope="module")
def sandbox_app(tmp_path_factory):
    """The desktop app launched with `--sandbox`, which mounts routes of its own."""
    return _local_report(tmp_path_factory, SANDBOX="1")


def _hosted_routes():
    routes = list(flat_routes(app.routes))
    assert len(routes) > 30, f"found only {len(routes)} hosted routes: has FastAPI changed?"
    return routes


def _calls(route):
    stack = [route.dependant]
    while stack:
        d = stack.pop()
        yield d.call
        stack.extend(d.dependencies)


# --- routers -----------------------------------------------------------------


def test_every_router_in_app_api_is_mounted(local_app, sandbox_app):
    mounted = (
        {_name(r) for r in _hosted_routes()}
        | {r["endpoint"] for r in local_app["routes"]}
        | {r["endpoint"] for r in sandbox_app["routes"]}
    )
    unmounted = []
    for path in sorted((BACKEND / "app" / "api").glob("*.py")):
        router = getattr(importlib.import_module(f"app.api.{path.stem}"), "router", None)
        for r in flat_routes(getattr(router, "routes", [])):
            if _name(r) not in mounted:
                unmounted.append(f"{path.stem}: {sorted(r.methods)} {r.path}")
    assert not unmounted, (
        "These routes exist but no build serves them. Include the router in "
        "app/api/router.py, under local mode, hosted mode or both:\n" + "\n".join(unmounted)
    )


def test_desktop_mounts_only_the_profile_part_of_the_account_api(local_app):
    auth = sorted(
        (r["method"], r["path"]) for r in local_app["routes"] if r["path"].startswith("/api/auth")
    )
    assert auth == [("GET", "/api/auth/me"), ("PATCH", "/api/auth/me")], (
        "The desktop app has no accounts: of the account API only GET/PATCH "
        f"/api/auth/me may be mounted in local mode (app/api/router.py). Found: {auth}"
    )


def test_desktop_api_refuses_requests_without_the_session_secret(local_app):
    assert local_app["session_gate_installed"], (
        "LocalSessionMiddleware must wrap the desktop app (app/main.py), or any "
        "website in the producer's browser could call its API."
    )
    for cb in local_app["callbacks"]:
        assert cb.startswith("/api/platforms/") and cb.endswith("/callback"), (
            f"{cb} skips the session check. Only OAuth callbacks may: their signed "
            "state is the credential (LocalSessionMiddleware._CALLBACKS)."
        )
    open_routes = [
        f"{r['method']} {r['path']} -> {r['no_session_status']}"
        for r in local_app["routes"]
        if r["path"].startswith("/api/")
        and r["path"] != "/api/platforms/{provider}/callback"
        and r["no_session_status"] != 401
    ]
    assert not open_routes, (
        "On desktop every /api route must answer 401 without X-Beatuploader-Session, "
        "or any website in the producer's browser could call it. Keep "
        "LocalSessionMiddleware in front of them:\n" + "\n".join(open_routes)
    )


# Reviewed exceptions: no sign-in and no rate limit, on purpose. Each is a
# security decision, so adding one needs the owner's review.
_UNLIMITED_PUBLIC_ROUTES = {
    # The desktop shell polls /health until the sidecar is up, and Render's
    # health check hits it: a 429 would read as a dead backend.
    ("GET", "/health"): "liveness probe, does nothing",
    ("GET", "/health/ready"): "readiness check, one SELECT 1",
}


def test_unauthenticated_routes_are_rate_limited():
    public = {
        (m, r.path): r
        for r in _hosted_routes()
        for m in r.methods
        if get_current_user not in _calls(r)
    }
    unlimited = sorted(
        f"{m} {p}"
        for (m, p), r in public.items()
        if (m, p) not in _UNLIMITED_PUBLIC_ROUTES
        and not any(getattr(c, "__module__", "") == "app.services.rate_limit" for c in _calls(r))
    )
    assert not unlimited, (
        "These routes take no sign-in and have no rate limit. Add "
        "dependencies=[Depends(limit_dependency(...))] (services/rate_limit.py):\n"
        + "\n".join(unlimited)
    )
    stale = sorted(f"{m} {p}" for m, p in _UNLIMITED_PUBLIC_ROUTES if (m, p) not in public)
    assert not stale, f"Remove these from _UNLIMITED_PUBLIC_ROUTES, they're gone: {stale}"


def test_one_shared_oauth_callback_for_every_platform(local_app):
    paths = {r.path for r in _hosted_routes()} | {r["path"] for r in local_app["routes"]}
    callbacks = sorted(p for p in paths if p.startswith("/api/platforms/") and "callback" in p)
    assert callbacks == ["/api/platforms/{provider}/callback"], (
        "Platforms share /api/platforms/{provider}/callback, which checks the signed "
        "state and saves the connection. Don't add a per-platform callback: point "
        f"the redirect URI at the shared one. Found: {callbacks}"
    )


# --- schemas -----------------------------------------------------------------

def test_every_string_a_request_sends_has_a_max_length(local_app):
    found = set(unbounded_request_strings(_hosted_routes())) | set(local_app["unbounded_strings"])
    # The upload form's metadata string is parsed into UploadCreate.
    found |= set(_unbounded_strings(UploadCreate, "app.schemas.upload.UploadCreate", set()))
    missing = sorted(found)
    assert not missing, (
        "Every user-controlled string gets a max_length (Field(max_length=...)) so a "
        "request can't store or process an unbounded string:\n" + "\n".join(missing)
    )


def test_every_route_declares_what_it_returns(local_app):
    undeclared = undeclared_returns(_hosted_routes()) + local_app["undeclared_returns"]
    assert not undeclared, (
        "Declare what each route sends: response_model= (or a return annotation) "
        "with a Pydantic schema from app/schemas/, status_code=204, or a Response "
        "return annotation. Never return an ORM model: it would send every column, "
        "encrypted tokens included:\n" + "\n".join(undeclared)
    )


def test_platform_connections_never_hold_a_password():
    columns = [c.key for c in sa_inspect(PlatformConnection).columns]
    assert not [c for c in columns if "password" in c.lower()], (
        "Never store a platform password: keep the session or tokens, "
        f"Fernet-encrypted. PlatformConnection columns: {columns}"
    )
    exposed = [f for f in PlatformOut.model_fields if f.endswith("_encrypted")]
    assert not exposed, f"PlatformOut must not expose encrypted fields: {exposed}"
