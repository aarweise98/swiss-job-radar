"""Sign-in with OpenID Connect (e.g. PocketID, Authentik, Keycloak).

Authorization-code flow with PKCE and state, done server-side: the code is exchanged at the provider's
token endpoint with the client secret, and the user's claims come from the provider's userinfo endpoint
over TLS. Users are matched by the provider's subject id; an existing account with the same e-mail is
linked on first sign-in when the provider vouches for the address (or the admin trusts the provider).
"""
import base64
import hashlib
import secrets
import time

import httpx

from . import config

_discovery: dict = {}


class OIDCError(Exception):
    pass


def enabled() -> bool:
    return bool(config.OIDC_ISSUER and config.OIDC_CLIENT_ID and config.OIDC_CLIENT_SECRET)


def discovery() -> dict:
    issuer = config.OIDC_ISSUER.rstrip("/")
    cached = _discovery.get(issuer)
    if cached and time.time() - cached[0] < 3600:
        return cached[1]
    try:
        r = httpx.get(f"{issuer}/.well-known/openid-configuration", timeout=10)
        r.raise_for_status()
        meta = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise OIDCError(f"Anmeldedienst nicht erreichbar ({issuer}): {e}") from e
    for k in ("authorization_endpoint", "token_endpoint"):
        if not meta.get(k):
            raise OIDCError(f"Die Konfiguration von {issuer} enthält kein {k}.")
    _discovery[issuer] = (time.time(), meta)
    return meta


def redirect_uri(request) -> str:
    base = config.BASE_URL or (f"https://{config.DOMAIN}" if getattr(config, "DOMAIN", "") else str(request.base_url))
    return base.rstrip("/") + "/auth/oidc/callback"


def start(request) -> str:
    """URL to send the browser to; remembers state, nonce and PKCE verifier in the session."""
    meta = discovery()
    state, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(24)
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    request.session["oidc"] = {"state": state, "nonce": nonce, "verifier": verifier, "t": int(time.time())}
    params = {"response_type": "code", "client_id": config.OIDC_CLIENT_ID, "redirect_uri": redirect_uri(request),
              "scope": "openid email profile groups", "state": state, "nonce": nonce,
              "code_challenge": challenge, "code_challenge_method": "S256"}
    return str(httpx.URL(meta["authorization_endpoint"], params=params))


def finish(request, code: str, state: str) -> dict:
    """Validate the callback, exchange the code and return the user's claims."""
    saved = request.session.pop("oidc", None) or {}
    if not saved or not secrets.compare_digest(saved.get("state", ""), state or ""):
        raise OIDCError("Die Anmeldung ist abgelaufen oder wurde in einem anderen Tab gestartet. Bitte nochmal versuchen.")
    if time.time() - saved.get("t", 0) > 600:
        raise OIDCError("Die Anmeldung hat zu lange gedauert. Bitte nochmal versuchen.")
    meta = discovery()
    try:
        form = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri(request),
                "code_verifier": saved["verifier"]}
        r = httpx.post(meta["token_endpoint"], timeout=15,
                       data={**form, "client_id": config.OIDC_CLIENT_ID, "client_secret": config.OIDC_CLIENT_SECRET})
        if r.status_code in (400, 401) and "invalid_client" in r.text:      # provider wants HTTP Basic instead
            r = httpx.post(meta["token_endpoint"], timeout=15, data=form,
                           auth=(config.OIDC_CLIENT_ID, config.OIDC_CLIENT_SECRET))
        if r.status_code >= 400:
            raise OIDCError(f"Der Anmeldedienst hat den Code abgelehnt ({r.status_code}): {r.text[:200]}")
        tok = r.json()
        access = tok.get("access_token")
        if not access or not meta.get("userinfo_endpoint"):
            raise OIDCError("Der Anmeldedienst hat kein Zugriffstoken oder keinen Userinfo-Endpunkt geliefert.")
        u = httpx.get(meta["userinfo_endpoint"], headers={"Authorization": f"Bearer {access}"}, timeout=15)
        u.raise_for_status()
        claims = u.json()
    except (httpx.HTTPError, ValueError) as e:
        raise OIDCError(f"Anmeldung fehlgeschlagen: {e}") from e
    if not claims.get("sub"):
        raise OIDCError("Der Anmeldedienst hat keine Benutzer-ID (sub) geliefert.")
    claims["_id_token"] = tok.get("id_token", "")
    return claims


def groups(claims: dict) -> set[str]:
    g = claims.get("groups") or []
    if isinstance(g, str):
        g = [g]
    return {str(x).strip().lower() for x in g}


def logout_url(id_token: str, request) -> str | None:
    try:
        end = discovery().get("end_session_endpoint")
    except OIDCError:
        return None
    if not end:
        return None
    base = redirect_uri(request).rsplit("/auth/", 1)[0]
    params = {"post_logout_redirect_uri": base + "/login", "client_id": config.OIDC_CLIENT_ID}
    if id_token:
        params["id_token_hint"] = id_token
    return str(httpx.URL(end, params=params))
