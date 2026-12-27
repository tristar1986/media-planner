"""Internal HTTP client for badashtan-auth (replaces direct auth.db mounts)."""

from dataclasses import dataclass

import httpx
from fastapi import HTTPException

from app.config import auth_api_token, auth_api_url


@dataclass
class RemoteUser:
    id: int
    username: str
    display_name: str
    role: str
    person_id: int | None = None
    is_active: bool = True
    must_change_password: bool = False


@dataclass
class IntrospectResult:
    active: bool
    user: RemoteUser | None = None
    csrf_token: str = ""
    setup_reason: str | None = None
    in_sudo_mode: bool = False
    refresh_max_age: int | None = None


def _parse_user(data: dict) -> RemoteUser:
    return RemoteUser(
        id=data["id"],
        username=data["username"],
        display_name=data.get("display_name") or "",
        role=data.get("role") or "member",
        person_id=data.get("person_id"),
        is_active=bool(data.get("is_active", True)),
        must_change_password=bool(data.get("must_change_password", False)),
    )


class HttpAuthClient:
    def __init__(
        self,
        base_url: str,
        token: str,
        *,
        timeout: float = 3.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._client = httpx.Client(
            base_url=base_url,
            headers={"Authorization": f"Bearer {token}"},
            timeout=timeout,
            transport=transport,
        )

    def _unavailable(self) -> HTTPException:
        return HTTPException(status_code=503, detail="Authentication service temporarily unavailable.")

    def introspect(
        self,
        token_hash: str,
        *,
        ip_address: str | None = None,
        user_agent: str | None = None,
    ) -> IntrospectResult:
        try:
            resp = self._client.post(
                "/internal/sessions/introspect",
                json={
                    "token_hash": token_hash,
                    "ip_address": ip_address,
                    "user_agent": user_agent,
                },
            )
        except httpx.HTTPError as exc:
            raise self._unavailable() from exc
        if resp.status_code != 200:
            raise self._unavailable()
        data = resp.json()
        if not data.get("active") or not isinstance(data.get("user"), dict):
            return IntrospectResult(active=False)
        return IntrospectResult(
            active=True,
            user=_parse_user(data["user"]),
            csrf_token=str(data.get("csrf_token") or ""),
            setup_reason=data.get("setup_reason"),
            in_sudo_mode=bool(data.get("in_sudo_mode", False)),
            refresh_max_age=data.get("refresh_max_age"),
        )

    def revoke(self, token_hash: str) -> None:
        try:
            resp = self._client.post("/internal/sessions/revoke", json={"token_hash": token_hash})
        except httpx.HTTPError as exc:
            raise self._unavailable() from exc
        if resp.status_code != 200:
            raise self._unavailable()

    def list_users(self) -> list[RemoteUser]:
        try:
            resp = self._client.get("/internal/users")
        except httpx.HTTPError as exc:
            raise self._unavailable() from exc
        if resp.status_code != 200:
            raise self._unavailable()
        raw_users = resp.json().get("users") or []
        return [_parse_user(item) for item in raw_users]

    def close(self) -> None:
        self._client.close()


_cached_key: tuple[str, str] | None = None
_cached_client: HttpAuthClient | None = None


def get_auth_client() -> HttpAuthClient:
    global _cached_key, _cached_client
    base_url = auth_api_url()
    token = auth_api_token()
    if not base_url or not token:
        raise HTTPException(status_code=503, detail="Authentication service is not configured.")
    key = (base_url, token)
    if _cached_client is None or _cached_key != key:
        if _cached_client is not None:
            _cached_client.close()
        _cached_client = HttpAuthClient(base_url=base_url, token=token)
        _cached_key = key
    return _cached_client


def close_auth_client() -> None:
    global _cached_key, _cached_client
    if _cached_client is not None:
        _cached_client.close()
    _cached_client = None
    _cached_key = None
