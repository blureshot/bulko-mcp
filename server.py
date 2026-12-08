"""Bulko remote MCP server (streamable HTTP) at https://bulko.io/mcp.

Thin, stateless wrapper over the public REST API (https://bulko.io/api/v1).
The client sends its own Bulko API key as `Authorization: Bearer bulko_live_...`;
the key is forwarded to the API per call and never stored here.

Since 07.12.2026 the endpoint also accepts OAuth 2.1 access tokens (`bmo_...`, issued by https://bulko.io/oauth/*)
for ChatGPT and claude.ai connectors. They are validated against the Django app and forwarded to the REST API with an
internal shared secret; no API key is ever exposed to the client.
"""
import hashlib
import json
import os
import time
from typing import Annotated, Any, Literal

import httpx
from pydantic import Field
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from mcp_types import Icon, ToolAnnotations

API = os.environ.get("BULKO_API_UPSTREAM", "http://127.0.0.1:8005/api/v1")
API_HOST = os.environ.get("BULKO_API_HOST", "bulko.io")
VERSION = "1.0.0"

INSTRUCTIONS = """Bulko is an email sending platform: managed campaigns, an SMTP relay and an email verifier.
All tools act on the account that owns the API key.
- Check get_account_balance before sending: every email uses one email credit, every verification one verify credit.
- launch_campaign sends real email immediately to every recipient. Before calling it, show the user the subject,
  the body and the recipient count and get explicit confirmation. Use only addresses the user is allowed to email
  (no purchased or guessed lists); Bulko applies its Acceptable Use Policy and content checks.
- The sender address is the account's verified sending domain; it is configured in the dashboard, not here.
- Suppressed addresses (unsubscribed, hard bounces, complaints) are skipped automatically.
Docs: https://bulko.io/en/mcp/"""

mcp = MCPServer(
    name="bulko",
    title="Bulko",
    description="Send email campaigns, verify addresses and read replies, bounces and suppressions in your Bulko account.",
    instructions=INSTRUCTIONS,
    website_url="https://bulko.io/en/mcp/",
    icons=[Icon(src="https://bulko.io/static/v2/logos/bulko.png", mime_type="image/png")],
    version=VERSION,
)

def _internal_secret() -> str:
    try:
        with open(os.environ.get("BULKO_MCP_SECRET_FILE", "/data/www/bulko-mcp/internal_secret")) as f:
            return f.read().strip()
    except OSError:
        return ""


READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


class BulkoError(ToolError):
    """Shown to the client as the tool error text."""


def _key(ctx: Context) -> str:
    h = ctx.headers or {}
    auth = h.get("authorization") or h.get("Authorization") or ""
    if not auth.lower().startswith("bearer ") or len(auth) < 15:
        alt = h.get("x-api-key") or h.get("X-Api-Key") or ""
        if alt:
            return "Bearer " + alt.strip()
        raise BulkoError(
            "Missing Bulko API key. Create one at https://bulko.io/en/accounts/api-keys/ and send it as the "
            "HTTP header 'Authorization: Bearer bulko_live_...' in your MCP client config. Setup: https://bulko.io/en/mcp/")
    return auth.strip()


async def _call(ctx: Context, method: str, path: str, *, params: dict | None = None, json: Any = None) -> Any:
    headers = {"Authorization": _key(ctx), "Host": API_HOST, "X-Forwarded-Proto": "https",
               "User-Agent": f"bulko-mcp/{VERSION}", "Accept": "application/json"}
    if headers["Authorization"][7:].startswith("bmo_"):
        headers["X-Bulko-MCP-Secret"] = _internal_secret()
    fwd = (ctx.headers or {}).get("x-real-ip") or (ctx.headers or {}).get("cf-connecting-ip")
    if fwd:
        headers["X-Forwarded-For"] = fwd
    params = {k: v for k, v in (params or {}).items() if v is not None}
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.request(method, API + path, params=params, json=json, headers=headers)
    try:
        data = r.json()
    except ValueError:
        if r.status_code < 400 and "csv" in r.headers.get("content-type", ""):
            return {"csv": r.text}
        raise BulkoError(f"Bulko API returned HTTP {r.status_code}")
    if r.status_code >= 400 or (isinstance(data, dict) and data.get("success") is False):
        err = (data or {}).get("error") if isinstance(data, dict) else None
        msg = err.get("message") if isinstance(err, dict) else (err or f"HTTP {r.status_code}")
        code = err.get("code") if isinstance(err, dict) else None
        raise BulkoError(f"{msg}" + (f" ({code})" if code else ""))
    return data


# ---------------- Account ----------------

@mcp.tool(title="Get account balance", annotations=READ)
async def get_account_balance(ctx: Context) -> dict:
    """Credits left on the account: email_credits (1 per email, campaigns and SMTP relay share them),
    verify_credits (1 per verified address), ai_credits, and total emails sent."""
    return await _call(ctx, "GET", "/account/balance")


@mcp.tool(title="List SMTP relay logins", annotations=READ)
async def list_smtp_accesses(ctx: Context) -> dict:
    """SMTP relay logins on the account (host smtp.bulko.io, ports 587/465) with usage counters.
    Passwords are never returned."""
    return await _call(ctx, "GET", "/smtp/accesses")


# ---------------- Campaigns ----------------

@mcp.tool(title="Launch an email campaign",
          annotations=ToolAnnotations(read_only_hint=False, destructive_hint=True, idempotent_hint=False,
                                      open_world_hint=True))
async def launch_campaign(
    ctx: Context,
    name: Annotated[str, Field(description="Internal campaign name, shown in the dashboard.")],
    subject: Annotated[str, Field(description="Email subject. Supports {{name}} and spintax like {Hi|Hello}.")],
    body: Annotated[str, Field(description="HTML body. Supports {{name}}. An unsubscribe link is added automatically.")],
    recipients: Annotated[list[str] | None, Field(description="Recipient email addresses (use this OR subscriber_list_id).")] = None,
    subscriber_list_id: Annotated[int | None, Field(description="ID of a list imported with import_subscribers.")] = None,
    reply_to: Annotated[str | None, Field(description="Reply-To address, e.g. your own mailbox.")] = None,
    language: Annotated[Literal["en", "ru"], Field(description="Language of the unsubscribe footer.")] = "en",
    enable_tracking: Annotated[bool, Field(description="Open and click tracking.")] = True,
) -> dict:
    """Create a campaign and start sending it right away. This sends real email and spends one email credit
    per recipient. Always confirm subject, body and recipient count with the user first.
    Suppressed addresses are removed automatically; if credits run out the rest is paused.
    Returns the campaign id; check progress with get_campaign_stats."""
    if not recipients and not subscriber_list_id:
        raise BulkoError("Pass either recipients or subscriber_list_id.")
    payload = {"name": name, "subject": subject, "body": body, "language": language,
               "enable_tracking": enable_tracking}
    if recipients:
        payload["recipients"] = recipients
    if subscriber_list_id:
        payload["subscriber_list_id"] = subscriber_list_id
    if reply_to:
        payload["reply_to"] = reply_to
    return await _call(ctx, "POST", "/campaigns/launch", json=payload)


@mcp.tool(title="Get campaign statistics", annotations=READ)
async def get_campaign_stats(
    ctx: Context,
    campaign_id: Annotated[int, Field(description="Campaign id returned by launch_campaign.")],
) -> dict:
    """Status and counters of a campaign: sent, delivered, bounced, opens, clicks, replies, unsubscribes."""
    return await _call(ctx, "GET", f"/campaigns/{int(campaign_id)}/stats")


# ---------------- Subscribers ----------------

@mcp.tool(title="Import subscribers",
          annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                      open_world_hint=False))
async def import_subscribers(
    ctx: Context,
    emails: Annotated[list[str | dict], Field(description='Up to 10,000 items: "a@b.com" or {"email": "a@b.com", "name": "Alex"}.')],
    list_name: Annotated[str | None, Field(description="Create a new list with this name (use this OR subscriber_list_id).")] = None,
    subscriber_list_id: Annotated[int | None, Field(description="Add to an existing list.")] = None,
) -> dict:
    """Add addresses to a recipient list. Invalid, duplicate and suppressed addresses are skipped and counted.
    Returns the list id to use with launch_campaign. Nothing is sent."""
    if not list_name and not subscriber_list_id:
        raise BulkoError("Pass either list_name or subscriber_list_id.")
    payload: dict[str, Any] = {"emails": emails}
    if list_name:
        payload["list_name"] = list_name
    if subscriber_list_id:
        payload["subscriber_list_id"] = subscriber_list_id
    return await _call(ctx, "POST", "/subscribers/import", json=payload)


# ---------------- Replies ----------------

@mcp.tool(title="List replies", annotations=READ)
async def list_replies(
    ctx: Context,
    status: Annotated[Literal["pending", "positive", "negative", "manual_review", "unmatched", "bounce"] | None,
                      Field(description="Filter by AI classification.")] = None,
    limit: Annotated[int, Field(ge=1, le=100, description="How many replies to return, 1 to 100.")] = 50,
    offset: Annotated[int, Field(ge=0, description="Number of items to skip, for paging.")] = 0,
) -> dict:
    """Replies to your campaigns collected from your connected mailbox (IMAP), with AI classification."""
    return await _call(ctx, "GET", "/replies", params={"status": status, "limit": limit, "offset": offset})


# ---------------- Suppressions ----------------

@mcp.tool(title="List suppressed addresses", annotations=READ)
async def list_suppressions(
    ctx: Context,
    since: Annotated[str | None, Field(description="ISO 8601 date-time; only entries created at or after it.")] = None,
    limit: Annotated[int, Field(ge=1, le=1000, description="How many entries to return, 1 to 1000.")] = 100,
    offset: Annotated[int, Field(ge=0, description="Number of items to skip, for paging.")] = 0,
) -> dict:
    """Addresses Bulko will not send to for you: unsubscribed, hard_bounce, complaint, blocked. Newest first."""
    return await _call(ctx, "GET", "/suppressions", params={"since": since, "limit": limit, "offset": offset})


@mcp.tool(title="Check one address for suppression", annotations=READ)
async def check_suppression(
    ctx: Context,
    email: Annotated[str, Field(description="Address to check.")],
) -> dict:
    """Whether an address is suppressed for your account, and why."""
    return await _call(ctx, "GET", "/suppressions/check", params={"email": email})


# ---------------- Email Verifier ----------------

@mcp.tool(title="Verify one email address",
          annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                      open_world_hint=True))
async def verify_email(
    ctx: Context,
    email: Annotated[str, Field(description="Address to verify.")],
) -> dict:
    """Real-time check: valid, invalid, accept_all or unknown, plus flags (disposable, role, free, typo, no_mx...).
    Uses 1 verify credit; unknown results are refunded."""
    return await _call(ctx, "POST", "/verify", json={"email": email})


@mcp.tool(title="Start a bulk verification job",
          annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                      open_world_hint=True))
async def create_verify_job(
    ctx: Context,
    emails: Annotated[list[str], Field(description="Up to 100,000 addresses. Duplicates are removed for free.")],
    name: Annotated[str | None, Field(description="Job name shown in the dashboard.")] = None,
) -> dict:
    """Queue a list for verification. Credits for unique addresses are reserved up front and unknown results
    are refunded. Poll get_verify_job, then read get_verify_job_results."""
    payload: dict[str, Any] = {"emails": emails}
    if name:
        payload["name"] = name
    return await _call(ctx, "POST", "/verify/jobs", json=payload)


@mcp.tool(title="List verification jobs", annotations=READ)
async def list_verify_jobs(ctx: Context) -> dict:
    """Up to 100 most recent verification jobs with status and counts."""
    return await _call(ctx, "GET", "/verify/jobs")


@mcp.tool(title="Get verification job", annotations=READ)
async def get_verify_job(
    ctx: Context,
    job_id: Annotated[str, Field(description="Job id like vj_18d77ef3ce87e8bd.")],
) -> dict:
    """Status (pending, running, completed, failed, cancelled) and counts of a verification job."""
    return await _call(ctx, "GET", f"/verify/jobs/{job_id.strip()}")


@mcp.tool(title="Get verification results", annotations=READ)
async def get_verify_job_results(
    ctx: Context,
    job_id: Annotated[str, Field(description="Job id.")],
    status: Annotated[Literal["valid", "invalid", "accept_all", "unknown"] | None, Field(description="Only this result.")] = None,
    page: Annotated[int, Field(ge=1, description="Page number, starting at 1.")] = 1,
    per_page: Annotated[int, Field(ge=1, le=1000, description="Rows per page, 1 to 1000.")] = 500,
) -> dict:
    """Per-address results of a finished job, page by page."""
    return await _call(ctx, "GET", f"/verify/jobs/{job_id.strip()}/results",
                       params={"status": status, "page": page, "per_page": per_page})


# ---------------- OAuth gate (pure ASGI) ----------------

RESOURCE_METADATA = "https://bulko.io/.well-known/oauth-protected-resource/mcp"
_introspect_cache: dict[str, tuple[bool, float]] = {}


async def _token_active(token: str) -> bool | None:
    """True/False from the Django app; None if it cannot be reached."""
    h = hashlib.sha256(token.encode()).hexdigest()
    hit = _introspect_cache.get(h)
    now = time.monotonic()
    if hit and hit[1] > now:
        return hit[0]
    try:
        async with httpx.AsyncClient(timeout=5) as c:
            r = await c.post(API.rsplit("/api/v1", 1)[0] + "/oauth/introspect", data={"token": token},
                             headers={"Host": API_HOST, "X-Forwarded-Proto": "https",
                                      "X-Bulko-MCP-Secret": _internal_secret()})
        active = bool(r.status_code == 200 and r.json().get("active"))
    except Exception:
        return None
    if len(_introspect_cache) > 2000:
        _introspect_cache.clear()
    _introspect_cache[h] = (active, now + (15 if active else 5))
    return active


class OAuthGate:
    """401 + WWW-Authenticate (RFC 9728) when there is no credential or an OAuth token is invalid.
    Bulko API keys (bulko_live_...) pass through untouched and are checked by the REST API as before."""

    def __init__(self, app):
        self.app = app

    async def _reply(self, send, status, challenge=None, body=None):
        raw = json.dumps(body or {"error": "unauthorized"}).encode()
        headers = [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode()),
                   (b"cache-control", b"no-store")]
        if challenge:
            headers.append((b"www-authenticate", challenge.encode()))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": raw})

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["method"] == "OPTIONS":
            return await self.app(scope, receive, send)
        hdrs = {k.decode().lower(): v.decode("latin-1") for k, v in scope["headers"]}
        auth = hdrs.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else ""
        if not token:
            token = hdrs.get("x-api-key", "").strip()
        base = f'Bearer resource_metadata="{RESOURCE_METADATA}", scope="mcp"'
        if not token:
            return await self._reply(send, 401, base, {"error": "unauthorized",
                                     "error_description": "Authorization required: sign in with OAuth or send a Bulko API key."})
        if token.startswith("bmo_"):
            active = await _token_active(token)
            if active is None:
                return await self._reply(send, 503, None, {"error": "temporarily_unavailable"})
            if not active:
                return await self._reply(send, 401, base + ', error="invalid_token", error_description="The access token is invalid, expired or revoked"',
                                         {"error": "invalid_token"})
        return await self.app(scope, receive, send)


if __name__ == "__main__":
    import uvicorn

    app = mcp.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        json_response=True,
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["bulko.io", "www.bulko.io", "127.0.0.1:8341", "localhost:8341"],
            allowed_origins=["https://bulko.io", "https://claude.ai", "https://chatgpt.com"],
        ),
    )
    app.add_middleware(OAuthGate)
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("PORT", "8341")), log_level="info",
                proxy_headers=False)
