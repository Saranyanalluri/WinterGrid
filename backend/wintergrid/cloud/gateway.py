"""Translate API Gateway HTTP API v2 requests into ASGI messages."""

import asyncio
import base64
import json
import os
import re
from contextvars import ContextVar
from time import time
from uuid import UUID

from pydantic import ValidationError

from wintergrid.api.http import Principal

_verified = ContextVar("gateway_principal", default=None)
COGNITO_ISSUER = re.compile(
    r"https://cognito-idp\.[a-z0-9-]+\.amazonaws\.com(?:\.cn)?/[a-z0-9-]+_[A-Za-z0-9]+"
)


def _groups(raw):
    # HTTP API integrations may surface scalar strings for multivalue claims.
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            match = re.fullmatch(r"(?:\[([a-z0-9_-]+)\]|([a-z0-9_-]+))", raw)
            raw = [match[1] or match[2]] if match else []
    return (
        tuple(raw) if isinstance(raw, list) and all(isinstance(group, str) for group in raw) else ()
    )


def _numeric_date(claims, key):
    value = str(claims.get(key))
    if not re.fullmatch(r"[0-9]{1,12}", value):
        raise ValueError("invalid NumericDate")
    return int(value)


def principal_from_gateway(event, *, now=None):
    """Apply Cognito authorization after the gateway verifies the signed JWT."""
    issuer = os.getenv("WINTERGRID_JWT_ISSUER", "")
    audience = os.getenv("WINTERGRID_JWT_AUDIENCE", "")
    scope = os.getenv("WINTERGRID_JWT_SCOPE", "")
    if not (COGNITO_ISSUER.fullmatch(issuer) and audience and scope):
        return None
    jwt = event.get("requestContext", {}).get("authorizer", {}).get("jwt", {})
    claims = jwt.get("claims", {})
    if not isinstance(claims, dict):
        return None
    now = int(time()) if now is None else now
    try:
        if (
            claims.get("iss") != issuer
            or claims.get("aud", claims.get("client_id")) != audience
            or claims.get("token_use") != "access"
            or scope not in str(claims.get("scope", "")).split()
            or _numeric_date(claims, "exp") <= now
            or _numeric_date(claims, "iat") > now
            or ("nbf" in claims and _numeric_date(claims, "nbf") > now)
        ):
            return None
        subject = str(UUID(str(claims.get("sub"))))
        bindings = []
        for group in _groups(claims.get("cognito:groups")):
            if group == "wintergrid-coordinator":
                bindings.append(Principal(role="coordinator", subject=subject))
            elif group.startswith(("wintergrid-shelter-", "wintergrid-volunteer-")):
                _, role, entity = group.split("-", 2)
                bindings.append(Principal(role=role, subject=entity))
        return bindings[0] if len(bindings) == 1 else None
    except (ValidationError, ValueError):
        return None


def resolve_verified_principal(_token):
    return _verified.get()


async def _invoke(app, event):
    http = event["requestContext"]["http"]
    path = event["rawPath"]
    headers = {
        name.lower().encode("ascii"): value.encode("latin-1")
        for name, value in (event.get("headers") or {}).items()
    }
    if event.get("cookies"):
        headers[b"cookie"] = "; ".join(event["cookies"]).encode("latin-1")
    payload = event.get("body") or ""
    body = (
        base64.b64decode(payload, validate=True)
        if event.get("isBase64Encoded")
        else payload.encode()
    )
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.4"},
        "http_version": "1.1",
        "method": http["method"],
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "headers": list(headers.items()),
        "query_string": event.get("rawQueryString", "").encode(),
        "scheme": "https",
        "client": (http.get("sourceIp", ""), 0),
        "server": (event["requestContext"].get("domainName", "localhost"), 443),
    }
    response = {}
    chunks = []
    sent_body = False

    async def receive():
        nonlocal sent_body
        if sent_body:
            await asyncio.Future()
        sent_body = True
        return {"type": "http.request", "body": body, "more_body": False}

    async def send(message):
        if message["type"] == "http.response.start":
            response["statusCode"] = message["status"]
            response["headers"] = {}
            for name, value in message["headers"]:
                key = name.decode("ascii")
                decoded = value.decode("latin-1")
                if key == "set-cookie":
                    response.setdefault("cookies", []).append(decoded)
                else:
                    response["headers"][key] = decoded
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    marker = _verified.set(principal_from_gateway(event))
    try:
        try:
            await app(scope, receive, send)
        except Exception:
            if "statusCode" not in response:
                raise
            # Starlette sends the sanitized response before re-raising.
        output = b"".join(chunks)
        try:
            response["body"] = output.decode()
            response["isBase64Encoded"] = False
        except UnicodeDecodeError:
            response["body"] = base64.b64encode(output).decode()
            response["isBase64Encoded"] = True
        return response
    finally:
        _verified.reset(marker)


def http_handler(app, event):
    if event.get("version") != "2.0":
        raise ValueError("API Gateway HTTP API payload format 2.0 required")
    return asyncio.run(_invoke(app, event))
