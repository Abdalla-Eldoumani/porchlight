"""Coordinator login through Auth0. The dashboard gets an access token from
Auth0 and sends it as a Bearer token; we check its signature, audience and
issuer here, and that its owner is on the list. With no Auth0 domain set, only
the computer running the server gets in, unless PORCHLIGHT_OPEN=1 opens the demo."""
import httpx
from fastapi import Header, HTTPException, Request

from . import settings

_keys = {}   # domain -> {kid: public key}, fetched once and again only for a new kid


def on_this_computer(request):
    return bool(request.client) and request.client.host in ("127.0.0.1", "::1")


def trusted(request):
    return on_this_computer(request) or settings.get("PORCHLIGHT_OPEN") == "1"


async def _signing_key(domain, token):
    import jwt
    # httpx carries its own CA bundle; PyJWKClient's urllib fetch fails certificate checks on some Windows installs.
    kid = jwt.get_unverified_header(token)["kid"]
    if kid not in _keys.get(domain, {}):
        async with httpx.AsyncClient() as client:
            res = await client.get(f"https://{domain}/.well-known/jwks.json", timeout=10)
        _keys[domain] = {k["kid"]: jwt.PyJWK(k).key for k in res.raise_for_status().json()["keys"]}
    return _keys[domain][kid]


def public_config():
    domain = settings.get("AUTH0_DOMAIN")
    if not domain:
        return None
    return {"domain": domain, "clientId": settings.get("AUTH0_CLIENT_ID"),
            "audience": settings.get("AUTH0_AUDIENCE")}


async def coordinator(request: Request, authorization: str = Header(default="")):
    domain = settings.get("AUTH0_DOMAIN")
    if not domain:
        if trusted(request):
            return "dev-mode"
        raise HTTPException(401, "Sign-in isn't set up, so this only opens on the computer running Porchlight. "
                                 "Set up Auth0 on the Keys page there, or start it with PORCHLIGHT_OPEN=1 to show a demo")
    if not authorization.startswith("Bearer "):
        raise HTTPException(401, "Sign in as a coordinator")
    token = authorization[7:]
    import jwt      # only sign-in needs it
    try:
        key = await _signing_key(domain, token)
        # leeway: a laptop clock a few seconds behind Auth0 otherwise rejects a token issued just now.
        claims = jwt.decode(token, key, algorithms=["RS256"], audience=settings.get("AUTH0_AUDIENCE"), leeway=60,
                            issuer=f"https://{domain}/")
    except Exception as e:
        # Say why, so a misconfigured audience or tenant shows up on screen instead of a blank page.
        print(f"[auth] token rejected: {type(e).__name__}: {e}", flush=True)
        raise HTTPException(401, f"Sign-in expired or invalid ({type(e).__name__}: {e})")
    who = claims.get("sub", "unknown")
    # Anyone can make an account on an Auth0 tenant, so signing in isn't enough.
    if who not in [c.strip() for c in settings.get("PORCHLIGHT_COORDINATORS", "").split(",")]:
        raise HTTPException(403, f"{who} isn't on the caregiver list. Add it under Auth0 on the Keys page")
    return who
