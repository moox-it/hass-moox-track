"""MOOX API Client for MOOX Track.

Copyright 2025 MOOX SRLS
Licensed under the Apache License, Version 2.0 (the "License");
you may not use this file except in compliance with the License.
You may obtain a copy of the License at

    http://www.apache.org/licenses/LICENSE-2.0

Unless required by applicable law or agreed to in writing, software
distributed under the License is distributed on an "AS IS" BASIS,
WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
See the License for the specific language governing permissions and
limitations under the License.
"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict

import aiohttp
from aiohttp import ClientSession, ClientTimeout

LOGIN_RETRY_DELAY = 30.0


def _utc_param(value: datetime, *, milliseconds: bool = False) -> str:
    """Format UTC timestamps with one Z, accepting legacy naive UTC values."""
    if value.tzinfo is not None:
        value = value.astimezone(UTC).replace(tzinfo=None)
    return value.isoformat(timespec="milliseconds" if milliseconds else "auto") + "Z"


class MooxException(Exception):
    """Base exception for MOOX API errors."""


class MooxAuthenticationException(MooxException):
    """Invalid credentials - requires user intervention."""


class MooxSessionExpiredException(MooxException):
    """Session expired - will re-authenticate automatically."""


class MooxConnectionException(MooxException):
    """Transient connection error - will retry automatically."""


class DeviceModel(TypedDict, total=False):
    """Device object from the API."""

    id: int
    name: str
    model: str
    status: str
    attributes: dict[str, Any]


class PositionModel(TypedDict, total=False):
    """Position object from the API."""

    deviceId: int
    latitude: float
    longitude: float
    altitude: float
    accuracy: float
    fixTime: str
    deviceTime: str
    serverTime: str
    course: float
    speed: float
    attributes: dict[str, Any]


class GeofenceModel(TypedDict, total=False):
    """Geofence object from the API."""

    id: int
    name: str
    area: str
    attributes: dict[str, Any]


class EventModel(TypedDict, total=False):
    """Event object from the API."""

    id: int | str
    eventId: int | str | None
    positionId: int | str
    deviceId: int | str
    type: str
    eventTime: str
    serverTime: str
    fixTime: str
    attributes: dict[str, Any]


class ServerModel(TypedDict, total=False):
    """Server information from the API."""

    id: int
    registration: str
    version: str
    attributes: dict[str, Any]


class MooxClient:
    """MOOX API client for communication with MOOX Track server."""

    CONNECT_TIMEOUT = 10.0
    TOTAL_TIMEOUT = 30.0

    def __init__(
        self,
        client_session: ClientSession,
        host: str,
        port: int,
        username: str,
        password: str,
        ssl: bool = True,
        verify_ssl: bool = True,
    ) -> None:
        """Initialize the MOOX API client."""
        self._session = client_session
        self._host = host
        self._port = port
        self._username = username
        self._password = password
        self._ssl = ssl
        self._verify_ssl = verify_ssl
        self._base_url = f"{'https' if ssl else 'http'}://{host}:{port}/api"
        self._authenticated = False
        self._auth_lock = asyncio.Lock()
        self._ws_session: aiohttp.ClientWebSocketResponse | None = None
        self._ws_task: asyncio.Task[None] | None = None
        self._timeout = ClientTimeout(
            connect=self.CONNECT_TIMEOUT,
            total=self.TOTAL_TIMEOUT,
        )
        self._generation = 0
        self._ever_authenticated = False
        self._retry_after = 0.0
        self._login_failure: type[MooxException] = MooxConnectionException

    @property
    def base_url(self) -> str:
        """Return the base URL for the MOOX API."""
        return self._base_url

    @property
    def uses_application_history(self) -> bool:
        """Return whether the server uses the MOOX app's GPS-time reports."""
        return self._host.casefold().rstrip(".") == "app.moox.it"

    @property
    def ever_authenticated(self) -> bool:
        """Return whether this client has successfully signed in."""
        return self._ever_authenticated

    @staticmethod
    async def _is_session_error(response: aiohttp.ClientResponse) -> bool:
        """Recognize MOOX's explicit error without logging response bodies."""
        if response.status != 400:
            return False
        try:
            data = json.loads(await response.text())
        except ValueError:
            return False
        return isinstance(data, dict) and data.get("error") == "ERROR_004"

    async def _login(self) -> None:
        """One login attempt. Only the login endpoint can reject credentials."""
        try:
            async with self._session.post(
                f"{self._base_url}/session",
                allow_redirects=False,
                json={
                    "email": self._username,
                    "password": self._password,
                    "remember_me": "true",
                },
                ssl=self._verify_ssl if self._ssl else False,
                timeout=self._timeout,
            ) as response:
                if response.status == 200:
                    return
                if response.status == 401 or await self._is_session_error(response):
                    raise MooxAuthenticationException("Credentials rejected")
                raise MooxConnectionException(
                    f"Login unavailable (HTTP {response.status})"
                )
        except (TimeoutError, aiohttp.ClientError) as err:
            raise MooxConnectionException("Cannot reach login service") from err

    async def _authenticate(self) -> int:
        """Share success and failure across concurrent requests, without nested retries."""
        async with self._auth_lock:
            if self._authenticated:
                return self._generation
            loop = asyncio.get_running_loop()
            if loop.time() < self._retry_after:
                raise self._login_failure("Waiting for the next login attempt")
            self._session.cookie_jar.clear()
            try:
                await self._login()
            except MooxException as err:
                self._retry_after = loop.time() + LOGIN_RETRY_DELAY
                self._login_failure = type(err)
                raise
            self._generation += 1
            self._authenticated = True
            self._ever_authenticated = True
            return self._generation

    async def _request(
        self,
        method: str,
        endpoint: str,
        params: dict[str, Any] | None = None,
    ) -> Any:
        """Allow one gateway retry and one session renewal, in either order."""
        gateway_retried = False
        auth_retried = False
        while True:
            generation = await self._authenticate()
            try:
                async with self._session.request(
                    method,
                    f"{self._base_url}/{endpoint}",
                    allow_redirects=False,
                    params=params,
                    ssl=self._verify_ssl if self._ssl else False,
                    timeout=self._timeout,
                ) as response:
                    if 200 <= response.status < 300:
                        try:
                            result = await response.json()
                        except (ValueError, aiohttp.ContentTypeError) as err:
                            raise MooxException("Invalid JSON response") from err
                        if endpoint == "server":
                            if not isinstance(result, dict):
                                raise MooxException("Invalid server information")
                            return result
                        if not isinstance(result, list):
                            raise MooxException(f"Invalid {endpoint} response")
                        # A single bad row should not discard a valid fleet report.
                        rows = [row for row in result if isinstance(row, dict)]
                        if result and not rows:
                            raise MooxException(f"Invalid {endpoint} response")
                        return rows
                    if (
                        not gateway_retried
                        and method == "GET"
                        and response.status in (502, 503, 504)
                        and not response.headers.get("Retry-After")
                    ):
                        # A gateway outage by itself does not invalidate the session.
                        gateway_retried = True
                        response.release()
                        await asyncio.sleep(1)
                        continue
                    if response.status != 401 and not await self._is_session_error(
                        response
                    ):
                        raise MooxConnectionException(
                            f"{endpoint} unavailable (HTTP {response.status})"
                        )
                    # An older in-flight response must not invalidate a newer session.
                    if generation == self._generation and self._authenticated:
                        self._authenticated = False
                        if auth_retried:
                            self._retry_after = (
                                asyncio.get_running_loop().time() + LOGIN_RETRY_DELAY
                            )
                            self._login_failure = MooxSessionExpiredException
                    if auth_retried:
                        raise MooxSessionExpiredException(
                            "Session expired after renewal"
                        )
                    auth_retried = True
            except (TimeoutError, aiohttp.ClientError) as err:
                raise MooxConnectionException(f"Cannot reach {endpoint}") from err

    async def get_devices(self) -> list[DeviceModel]:
        """Get all devices from the MOOX server."""
        return await self._request("GET", "devices")

    async def get_positions(self) -> list[PositionModel]:
        """Get all positions from the MOOX server."""
        return await self._request("GET", "positions")

    async def get_geofences(self) -> list[GeofenceModel]:
        """Get all geofences from the MOOX server."""
        return await self._request("GET", "geofences")

    async def get_server(self) -> ServerModel:
        """Get server information."""
        return await self._request("GET", "server")

    async def get_reports_events(
        self,
        devices: list[int],
        start_time: datetime | None,
        end_time: datetime,
        event_types: list[str],
        *,
        lookback: timedelta = timedelta(),
    ) -> list[EventModel]:
        """Read a completed interval plus a bounded margin for late event IDs."""
        if not devices:
            return []

        # The web app exposes a different report API from older custom servers.
        application = self.uses_application_history
        params: dict[str, Any] = {
            "deviceId": devices,
            "to": _utc_param(end_time, milliseconds=application),
        }
        if start_time:
            params["from"] = _utc_param(start_time - lookback, milliseconds=application)

        selected = list(dict.fromkeys(t for t in event_types if t))
        if application:
            # One scalar filter only. The coordinator matches exact selected types.
            params["type"] = selected[0] if len(selected) == 1 else "allEvents"
            params["show_received_config"] = (
                "true"
                if "commandResult" in selected or "allEvents" in selected
                else "false"
            )
            params["geojson"] = "false"
            params["limit"] = 0
            return await self._request("GET", "report_events", params=params)

        if selected:
            params["type"] = ",".join(selected)
        return await self._request("GET", "reports/events", params=params)

    async def close_websocket(self) -> None:
        """Close the WebSocket connection if open."""
        if self._ws_session and not self._ws_session.closed:
            await self._ws_session.close()
        self._ws_session = None

        current_task = asyncio.current_task()
        if (
            self._ws_task
            and not self._ws_task.done()
            and self._ws_task is not current_task
        ):
            self._ws_task.cancel()
            try:
                await self._ws_task
            except asyncio.CancelledError:
                pass
        self._ws_task = None
