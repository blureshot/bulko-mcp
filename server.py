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
VERSION = "1.1.0"

INSTRUCTIONS = """Bulko is an email sending platform: managed campaigns, an SMTP relay and an email verifier.
All tools act on the account that owns the API key.
- Check get_account_balance before sending: every email uses one email credit, every verification one verify credit.
- launch_campaign sends real email immediately to every recipient. Before calling it, show the user the subject,
  the body and the recipient count and get explicit confirmation. Use only addresses the user is allowed to email
  (no purchased or guessed lists); Bulko applies its Acceptable Use Policy and content checks.
- The sender address is the account's verified sending domain; it is configured in the dashboard, not here.
- Suppressed addresses (unsubscribed, hard bounces, complaints) are skipped automatically.
- No API key yet: call create_account with the owner's email and accept_terms=true, ask the owner for the 6-digit code
  from the email, then confirm_account returns an API key (new accounts get the same welcome credits as the website).
  Pass that key as the api_key argument of the other tools, or configure it as the Bearer header.
- Sending needs a verified sending domain (the owner adds DNS records in the dashboard); new senders start with
  conservative limits. For more credits: list_credit_packs, then buy_credits returns a payment link a person opens.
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


KeyArg = Annotated[str | None, Field(description="Bulko API key (bulko_live_...), for agents that signed up mid-session with confirm_account and cannot change HTTP headers. Optional when the MCP client already sends Authorization: Bearer <key> or signed in with OAuth.")]

READ = ToolAnnotations(read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)


class BulkoError(ToolError):
    """Shown to the client as the tool error text."""


def _key(ctx: Context, api_key: str | None = None) -> str:
    if api_key and api_key.strip().startswith("bulko_live_"):
        return "Bearer " + api_key.strip()
    h = ctx.headers or {}
    auth = h.get("authorization") or h.get("Authorization") or ""
    if not auth.lower().startswith("bearer ") or len(auth) < 15:
        alt = h.get("x-api-key") or h.get("X-Api-Key") or ""
        if alt:
            return "Bearer " + alt.strip()
        raise BulkoError(
            "Missing Bulko API key. No account yet? Call create_account, then confirm_account. Otherwise create a key at "
            "https://bulko.io/en/accounts/api-keys/ and send it as the "
            "HTTP header 'Authorization: Bearer bulko_live_...' in your MCP client config. Setup: https://bulko.io/en/mcp/")
    return auth.strip()


async def _call(ctx: Context, api_key: str | None, method: str, path: str, *, params: dict | None = None, json: Any = None) -> Any:
    headers = {"Authorization": _key(ctx, api_key), "Host": API_HOST, "X-Forwarded-Proto": "https",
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
async def get_account_balance(ctx: Context, api_key: KeyArg = None) -> dict:
    """Credits left on the account: email_credits (1 per email, campaigns and SMTP relay share them),
    verify_credits (1 per verified address), ai_credits, and total emails sent."""
    return await _call(ctx, api_key, "GET", "/account/balance")


@mcp.tool(title="List SMTP relay logins", annotations=READ)
async def list_smtp_accesses(ctx: Context, api_key: KeyArg = None) -> dict:
    """SMTP relay logins on the account (host smtp.bulko.io, ports 587/465) with usage counters.
    Passwords are never returned."""
    return await _call(ctx, api_key, "GET", "/smtp/accesses")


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
    api_key: KeyArg = None,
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
    return await _call(ctx, api_key, "POST", "/campaigns/launch", json=payload)


@mcp.tool(title="Get campaign statistics", annotations=READ)
async def get_campaign_stats(
    ctx: Context,
    campaign_id: Annotated[int, Field(description="Campaign id returned by launch_campaign.")],
    api_key: KeyArg = None,
) -> dict:
    """Status and counters of a campaign: sent, delivered, bounced, opens, clicks, replies, unsubscribes."""
    return await _call(ctx, api_key, "GET", f"/campaigns/{int(campaign_id)}/stats")


# ---------------- Subscribers ----------------

@mcp.tool(title="Import subscribers",
          annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                      open_world_hint=False))
async def import_subscribers(
    ctx: Context,
    emails: Annotated[list[str | dict], Field(description='Up to 10,000 items: "a@b.com" or {"email": "a@b.com", "name": "Alex"}.')],
    list_name: Annotated[str | None, Field(description="Create a new list with this name (use this OR subscriber_list_id).")] = None,
    subscriber_list_id: Annotated[int | None, Field(description="Add to an existing list.")] = None,
    api_key: KeyArg = None,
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
    return await _call(ctx, api_key, "POST", "/subscribers/import", json=payload)


# ---------------- Replies ----------------

@mcp.tool(title="List replies", annotations=READ)
async def list_replies(
    ctx: Context,
    status: Annotated[Literal["pending", "positive", "negative", "manual_review", "unmatched", "bounce"] | None,
                      Field(description="Filter by AI classification.")] = None,
    limit: Annotated[int, Field(ge=1, le=100, description="How many replies to return, 1 to 100.")] = 50,
    offset: Annotated[int, Field(ge=0, description="Number of items to skip, for paging.")] = 0,
    api_key: KeyArg = None,
) -> dict:
    """Replies to your campaigns collected from your connected mailbox (IMAP), with AI classification."""
    return await _call(ctx, api_key, "GET", "/replies", params={"status": status, "limit": limit, "offset": offset})


# ---------------- Suppressions ----------------

@mcp.tool(title="List suppressed addresses", annotations=READ)
async def list_suppressions(
    ctx: Context,
    since: Annotated[str | None, Field(description="ISO 8601 date-time; only entries created at or after it.")] = None,
    limit: Annotated[int, Field(ge=1, le=1000, description="How many entries to return, 1 to 1000.")] = 100,
    offset: Annotated[int, Field(ge=0, description="Number of items to skip, for paging.")] = 0,
    api_key: KeyArg = None,
) -> dict:
    """Addresses Bulko will not send to for you: unsubscribed, hard_bounce, complaint, blocked. Newest first."""
    return await _call(ctx, api_key, "GET", "/suppressions", params={"since": since, "limit": limit, "offset": offset})


@mcp.tool(title="Check one address for suppression", annotations=READ)
async def check_suppression(
    ctx: Context,
    email: Annotated[str, Field(description="Address to check.")],
    api_key: KeyArg = None,
) -> dict:
    """Whether an address is suppressed for your account, and why."""
    return await _call(ctx, api_key, "GET", "/suppressions/check", params={"email": email})


# ---------------- Email Verifier ----------------

@mcp.tool(title="Verify one email address",
          annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=True,
                                      open_world_hint=True))
async def verify_email(
    ctx: Context,
    email: Annotated[str, Field(description="Address to verify.")],
    api_key: KeyArg = None,
) -> dict:
    """Real-time check: valid, invalid, accept_all or unknown, plus flags (disposable, role, free, typo, no_mx...).
    Uses 1 verify credit; unknown results are refunded."""
    return await _call(ctx, api_key, "POST", "/verify", json={"email": email})


@mcp.tool(title="Start a bulk verification job",
          annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                      open_world_hint=True))
async def create_verify_job(
    ctx: Context,
    emails: Annotated[list[str], Field(description="Up to 100,000 addresses. Duplicates are removed for free.")],
    name: Annotated[str | None, Field(description="Job name shown in the dashboard.")] = None,
    api_key: KeyArg = None,
) -> dict:
    """Queue a list for verification. Credits for unique addresses are reserved up front and unknown results
    are refunded. Poll get_verify_job, then read get_verify_job_results."""
    payload: dict[str, Any] = {"emails": emails}
    if name:
        payload["name"] = name
    return await _call(ctx, api_key, "POST", "/verify/jobs", json=payload)


@mcp.tool(title="List verification jobs", annotations=READ)
async def list_verify_jobs(ctx: Context, api_key: KeyArg = None) -> dict:
    """Up to 100 most recent verification jobs with status and counts."""
    return await _call(ctx, api_key, "GET", "/verify/jobs")


@mcp.tool(title="Get verification job", annotations=READ)
async def get_verify_job(
    ctx: Context,
    job_id: Annotated[str, Field(description="Job id like vj_18d77ef3ce87e8bd.")],
    api_key: KeyArg = None,
) -> dict:
    """Status (pending, running, completed, failed, cancelled) and counts of a verification job."""
    return await _call(ctx, api_key, "GET", f"/verify/jobs/{job_id.strip()}")


@mcp.tool(title="Get verification results", annotations=READ)
async def get_verify_job_results(
    ctx: Context,
    job_id: Annotated[str, Field(description="Job id.")],
    status: Annotated[Literal["valid", "invalid", "accept_all", "unknown"] | None, Field(description="Only this result.")] = None,
    page: Annotated[int, Field(ge=1, description="Page number, starting at 1.")] = 1,
    per_page: Annotated[int, Field(ge=1, le=1000, description="Rows per page, 1 to 1000.")] = 500,
    api_key: KeyArg = None,
) -> dict:
    """Per-address results of a finished job, page by page."""
    return await _call(ctx, api_key, "GET", f"/verify/jobs/{job_id.strip()}/results",
                       params={"status": status, "page": page, "per_page": per_page})


# ---------------- Agent onboarding (no API key needed) ----------------

async def _public(ctx: Context, method: str, path: str, *, params: dict | None = None, json: Any = None,
                  api_key: str | None = None) -> Any:
    """Calls the public REST endpoints (signup, packs, checkout, domain check). The internal secret lets the REST API trust
    the forwarded client IP (rate limits) and record the signup source as "mcp"."""
    h = ctx.headers or {}
    headers = {"Host": API_HOST, "X-Forwarded-Proto": "https", "User-Agent": f"bulko-mcp/{VERSION}",
               "Accept": "application/json", "X-Bulko-MCP-Secret": _internal_secret(), "X-Bulko-Source": "mcp"}
    fwd = h.get("x-real-ip") or h.get("cf-connecting-ip")
    if fwd:
        headers["X-Forwarded-For"] = fwd
    if api_key:
        headers["Authorization"] = _key(ctx, api_key)
    params = {k: v for k, v in (params or {}).items() if v is not None}
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.request(method, API + path, params=params, json=json, headers=headers)
    try:
        data = r.json()
    except ValueError:
        raise BulkoError(f"Bulko API returned HTTP {r.status_code}")
    if r.status_code >= 400 or (isinstance(data, dict) and data.get("success") is False):
        err = (data or {}).get("error") if isinstance(data, dict) else None
        msg = err.get("message") if isinstance(err, dict) else (err or f"HTTP {r.status_code}")
        code = err.get("code") if isinstance(err, dict) else None
        raise BulkoError(f"{msg}" + (f" ({code})" if code else ""))
    return data


@mcp.tool(title="Create account, step 1 of 2 (no API key needed)",
          annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                      open_world_hint=True))
async def create_account(
    ctx: Context,
    email: Annotated[str, Field(description="Email address of the account owner. Must be a real mailbox the owner can read: the 6-digit code is sent there. Disposable addresses are refused.")],
    accept_terms: Annotated[bool, Field(description="Must be true. Confirms that the account owner accepts the Bulko Terms of Service (https://bulko.io/en/terms-of-service/) and Acceptable Use Policy (https://bulko.io/en/acceptable-use/). Ask the owner before setting it.")],
    name: Annotated[str | None, Field(description="Optional full name of the account owner.")] = None,
    company: Annotated[str | None, Field(description="Optional company name.")] = None,
) -> dict:
    """Emails a 6-digit code to the address. Works for a new account (same welcome credits as the website) and for an
    existing account that needs a new API key. Ask the mailbox owner for the code, then call confirm_account.
    The answer is the same for new and existing addresses. Limits: 3 codes per address and 5 per IP per hour."""
    return await _public(ctx, "POST", "/signup", json={"email": email, "accept_terms": accept_terms,
                                                       "name": name or "", "company": company or ""})


@mcp.tool(title="Confirm code and get an API key, step 2 of 2 (no API key needed)",
          annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                      open_world_hint=False))
async def confirm_account(
    ctx: Context,
    email: Annotated[str, Field(description="The same email address that was passed to create_account.")],
    code: Annotated[str, Field(description="The 6-digit code from the email (subject: Your Bulko code). Valid for 15 minutes, 5 attempts.")],
) -> dict:
    """Checks the code and returns an API key (bulko_live_..., shown once). Creates the account if it does not exist.
    Use the key as the api_key argument of the other tools. Before sending, the owner must verify a sending domain
    in the dashboard; new senders start with conservative limits."""
    return await _public(ctx, "POST", "/signup/confirm", json={"email": email, "code": code})


@mcp.tool(title="List credit packs and pay-as-you-go prices (no API key needed)", annotations=READ)
async def list_credit_packs(ctx: Context) -> dict:
    """Credit packs (slug, email and AI credits, price in USD) and the pay-as-you-go rate card. 1 email credit = 1 email.
    Credits do not expire. Use a slug or an amount with buy_credits."""
    return await _public(ctx, "GET", "/packs")


@mcp.tool(title="Get a payment link for credits",
          annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False,
                                      open_world_hint=True))
async def buy_credits(
    ctx: Context,
    pack: Annotated[str | None, Field(description="Pack slug from list_credit_packs, for example growth-pack. Use this OR amount.")] = None,
    amount: Annotated[int | None, Field(ge=1000, le=1000000, description="Pay as you go: number of email credits, 1,000 to 1,000,000. Use this OR pack.")] = None,
    api_key: KeyArg = None,
) -> dict:
    """Returns a Stripe payment link. Nothing is charged by this call: a person opens the link and pays by card
    (crypto appears on the same page where available). Credits are added automatically after payment."""
    if not pack and not amount:
        raise BulkoError("Pass either pack or amount.")
    payload = {"pack": pack} if pack else {"amount": amount}
    return await _call(ctx, api_key, "POST", "/checkout", json=payload)


@mcp.tool(title="Check a domain's email setup (no API key needed)", annotations=READ)
async def check_domain(
    ctx: Context,
    domain: Annotated[str, Field(description="Domain to check, for example example.com. A sender address or URL also works.")],
) -> dict:
    """MX, SPF, DKIM, DMARC, MTA-STS and blocklist report with a grade from A to F, from the cache or one live check
    (rate limited). The same report is at https://bulko.io/en/check/<domain>/. Nothing is sent to the domain's mailboxes."""
    return await _public(ctx, "GET", "/domain-check", params={"domain": domain})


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


NOAUTH_TOOLS = {"create_account", "confirm_account", "list_credit_packs", "check_domain"}
NOAUTH_METHODS = {"initialize", "ping", "tools/list", "resources/list", "prompts/list", "resources/templates/list"}
# OAuth connectors (claude.ai, ChatGPT) start sign-in from a 401 on the first request, so they never get anonymous access.
OAUTH_CLIENT_UA = ("claude-user", "anthropic", "claudebot")


def _anonymous_ok(payload) -> bool:
    msgs = payload if isinstance(payload, list) else [payload]
    if not msgs:
        return False
    for m in msgs:
        if not isinstance(m, dict):
            return False
        method = m.get("method", "")
        if method in NOAUTH_METHODS or method.startswith("notifications/"):
            continue
        if method == "tools/call":
            p = m.get("params") or {}
            args = p.get("arguments") or {}
            key = args.get("api_key") if isinstance(args, dict) else None
            if p.get("name") in NOAUTH_TOOLS or (isinstance(key, str) and key.startswith("bulko_live_")):
                continue
        return False
    return True


class OAuthGate:
    """401 + WWW-Authenticate (RFC 9728) when there is no credential or an OAuth token is invalid.
    Bulko API keys (bulko_live_...) pass through untouched and are checked by the REST API as before.
    Since 09.12.2026 requests without a credential are let through when they only discover the server (initialize,
    tools/list), call a tool that needs no account (create_account, confirm_account, list_credit_packs, check_domain),
    or carry an api_key argument; everything else still gets the 401 challenge, so OAuth sign-in keeps working."""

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
            ua = hdrs.get("user-agent", "").lower()
            oauth_client = any(x in ua for x in OAUTH_CLIENT_UA) or (ua.startswith("openai-mcp") and "codex" not in ua)
            if scope["method"] == "POST" and not oauth_client:
                body, more = b"", True
                while more:
                    msg = await receive()
                    if msg["type"] == "http.disconnect":
                        return
                    body += msg.get("body", b"")
                    more = msg.get("more_body", False)
                    if len(body) > 4_000_000:
                        return await self._reply(send, 413, None, {"error": "too_large"})
                try:
                    ok = _anonymous_ok(json.loads(body or b"null"))
                except ValueError:
                    ok = True  # let the MCP layer answer with a parse error
                if ok:
                    sent = False

                    async def replay():
                        nonlocal sent
                        if not sent:
                            sent = True
                            return {"type": "http.request", "body": body, "more_body": False}
                        return await receive()
                    return await self.app(scope, replay, send)
            return await self._reply(send, 401, base, {"error": "unauthorized",
                                     "error_description": "Authorization required: sign in with OAuth or send a Bulko API key. "
                                                          "No account yet? Call the create_account tool (no key needed)."})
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
