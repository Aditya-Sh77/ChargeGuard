from __future__ import annotations

import hmac
from collections.abc import Mapping

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier


class StaticBearerTokenVerifier(TokenVerifier):
    """Local-only verifier for MCP_DEV_TOKEN; production auth belongs to the deployer."""

    def __init__(self, expected_token: str | None) -> None:
        self._expected_token = expected_token or ""

    async def verify_token(self, token: str) -> AccessToken | None:
        if not self._expected_token or not hmac.compare_digest(token, self._expected_token):
            return None
        return AccessToken(
            token=token,
            client_id="dev-agent",
            subject="dev-agent",
            scopes=["read", "write"],
            claims={"agent_id": "dev-agent"},
        )


def current_agent_id() -> str | None:
    token = get_access_token()
    if token is None:
        return None
    claims: Mapping[str, object] = token.claims or {}
    identity = claims.get("agent_id") or token.subject or token.client_id
    return identity.strip() if isinstance(identity, str) and identity.strip() else None
