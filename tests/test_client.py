"""Normal client responses, session renewal and retry scheduling, offline."""

import asyncio
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from custom_components.moox_track.moox_client import (
    MooxAuthenticationException,
    MooxClient,
    MooxConnectionException,
    MooxException,
    MooxSessionExpiredException,
)


def response(status=200, *, body=None, error=""):
    result = MagicMock()
    result.status = status
    result.text = AsyncMock(return_value=error)
    result.json = AsyncMock(return_value=body)
    ctx = MagicMock()
    ctx.__aenter__.return_value = result
    return ctx


def client():
    session = MagicMock()
    session.post.return_value = response()
    session.request.return_value = response(body=[])
    return MooxClient(session, "example.invalid", 443, "qa", "synthetic"), session


@pytest.mark.parametrize(
    "status,reason,kind",
    [
        (503, "", MooxConnectionException),
        (429, "", MooxConnectionException),
        (401, "", MooxAuthenticationException),
        (400, '{"error":"ERROR_004"}', MooxAuthenticationException),
        (400, "not-json", MooxConnectionException),
    ],
)
async def test_common_login_error_and_recovery(status, reason, kind):
    cloud, session = client()
    session.post.return_value = response(status, error=reason)
    results = await asyncio.gather(
        cloud.get_devices(),
        cloud.get_positions(),
        cloud.get_geofences(),
        return_exceptions=True,
    )
    assert session.post.call_count == 1 and session.request.call_count == 0
    assert all(isinstance(exc, kind) for exc in results)
    cloud._retry_after = asyncio.get_running_loop().time() - 1
    session.post.return_value = response()
    assert await cloud.get_devices() == []
    assert session.post.call_count == 2


async def test_concurrent_expiry_renews_once():
    cloud, session = client()
    assert await cloud.get_devices() == []
    entered = asyncio.Event()
    release = asyncio.Event()

    @asynccontextmanager
    async def late():
        entered.set()
        await release.wait()
        yield response(400, error='{"error":"ERROR_004"}').__aenter__.return_value

    session.request.side_effect = [
        late(),
        response(401),
        response(body=[]),
        response(body=[]),
    ]
    slow = asyncio.create_task(cloud.get_positions())
    await asyncio.wait_for(entered.wait(), timeout=3)
    assert await cloud.get_geofences() == []
    release.set()
    assert await slow == []
    assert session.post.call_count == 2


async def test_repeated_expiry_bounded():
    cloud, session = client()
    session.request.return_value = response(401)
    with pytest.raises(MooxSessionExpiredException):
        await cloud.get_devices()
    with pytest.raises(MooxSessionExpiredException):
        await cloud.get_positions()
    assert session.post.call_count == session.request.call_count == 2


@pytest.mark.parametrize("invalid", [None, {"error": 1}, ["unrecognized"]])
async def test_bad_shape_is_not_empty_success(invalid):
    cloud, session = client()
    session.request.return_value = response(body=invalid)
    with pytest.raises(MooxException):
        await cloud.get_positions()


async def test_events_utc_parameters_and_failure():
    cloud, session = client()
    now = datetime(2026, 1, 1, 10, tzinfo=UTC)
    args = ([101, 202], now, now, ["geofenceEnter", "deviceMoving"])
    await cloud.get_reports_events(*args)
    assert session.request.call_args.kwargs["params"] == {
        "deviceId": [101, 202],
        "from": "2026-01-01T10:00:00Z",
        "to": "2026-01-01T10:00:00Z",
        "type": "geofenceEnter,deviceMoving",
    }
    session.request.return_value = response(503)
    with pytest.raises(MooxConnectionException):
        await cloud.get_reports_events(*args)


async def test_gateway_hiccup_retries_once_without_new_login(monkeypatch):
    cloud, session = client()
    retry = response(503)
    retry.__aenter__.return_value.headers = {}
    session.request.side_effect = [retry, response(body=[{"id": 101}])]
    sleep = AsyncMock()
    monkeypatch.setattr("custom_components.moox_track.moox_client.asyncio.sleep", sleep)
    assert await cloud.get_devices() == [{"id": 101}]
    assert session.post.call_count == 1 and session.request.call_count == 2
    sleep.assert_awaited_once_with(1)


async def test_event_lookback_utc():
    from datetime import timedelta

    cloud, session = client()
    now = datetime(2026, 1, 1, 10, tzinfo=UTC)
    await cloud.get_reports_events(
        [101],
        now,
        now + timedelta(seconds=30),
        ["alarm"],
        lookback=timedelta(seconds=30),
    )
    params = session.request.call_args.kwargs["params"]
    assert (
        params["from"] == "2026-01-01T09:59:30Z"
        and params["to"] == "2026-01-01T10:00:30Z"
    )


async def test_mixed_response_keeps_valid_rows():
    cloud, session = client()
    point = {"deviceId": 101, "latitude": 12.34, "longitude": 23.45}
    session.request.return_value = response(body=[None, point, "bad"])
    assert await cloud.get_positions() == [point]
    session.request.return_value = response(body=[None, False])
    with pytest.raises(MooxException):
        await cloud.get_positions()


@pytest.mark.parametrize(
    "selected,query_type,commands",
    [
        (["geofenceEnter"], "geofenceEnter", "false"),
        (["geofenceEnter", "alarm"], "allEvents", "false"),
        (["commandResult"], "commandResult", "true"),
        (["alarm", "commandResult"], "allEvents", "true"),
    ],
)
async def test_application_history_request(selected, query_type, commands):
    """Use the same application route and scalar event filter as the MOOX app."""
    cloud, session = client()
    cloud = MooxClient(session, "app.moox.it", 443, "qa", "synthetic")
    now = datetime(2026, 1, 1, 10, 0, 0, 123456, tzinfo=UTC)
    await cloud.get_reports_events([101, 202], now, now, selected)
    method, url = session.request.call_args.args
    assert (method, url) == ("GET", "https://app.moox.it:443/api/report_events")
    assert session.request.call_args.kwargs["params"] == {
        "deviceId": [101, 202],
        "from": "2026-01-01T10:00:00.123Z",
        "to": "2026-01-01T10:00:00.123Z",
        "type": query_type,
        "show_received_config": commands,
        "limit": 0,
        "geojson": "false",
    }
    assert session.post.call_args.kwargs["allow_redirects"] is False
    assert session.request.call_args.kwargs["allow_redirects"] is False


@pytest.mark.parametrize("gateway,expired", [(502, 401), (503, 400), (504, 401)])
@pytest.mark.parametrize("gateway_first", [True, False])
async def test_gateway_and_expiry_have_independent_retries(
    monkeypatch, gateway, expired, gateway_first
):
    """A gateway outage can coincide with a session expiring in either order."""
    cloud, session = client()
    await cloud.get_devices()
    session.post.reset_mock()
    session.request.reset_mock()
    transient = response(gateway)
    transient.__aenter__.return_value.headers = {}
    expired_response = response(expired, error='{"error":"ERROR_004"}')
    responses = (
        [transient, expired_response]
        if gateway_first
        else [expired_response, transient]
    )
    session.request.side_effect = [*responses, response(body=[{"id": 101}])]
    sleep = AsyncMock()
    monkeypatch.setattr("custom_components.moox_track.moox_client.asyncio.sleep", sleep)
    assert await cloud.get_devices() == [{"id": 101}]
    sleep.assert_awaited_once_with(1)
    assert cloud._retry_after == 0
    assert session.post.call_count == 1 and session.request.call_count == 3


@pytest.mark.parametrize("last", [401, 503])
async def test_mixed_errors_never_retry_indefinitely(monkeypatch, last):
    cloud, session = client()
    responses = [response(503), response(401), response(last)]
    for item in responses:
        item.__aenter__.return_value.headers = {}
    session.request.side_effect = responses
    sleep = AsyncMock()
    monkeypatch.setattr("custom_components.moox_track.moox_client.asyncio.sleep", sleep)
    error = MooxSessionExpiredException if last == 401 else MooxConnectionException
    with pytest.raises(error):
        await cloud.get_devices()
    assert session.post.call_count == 2 and session.request.call_count == 3
    sleep.assert_awaited_once_with(1)
    assert bool(cloud._retry_after) == (last == 401)


async def test_gateway_respects_retry_after(monkeypatch):
    cloud, session = client()
    transient = response(503)
    transient.__aenter__.return_value.headers = {"Retry-After": "60"}
    session.request.return_value = transient
    sleep = AsyncMock()
    monkeypatch.setattr("custom_components.moox_track.moox_client.asyncio.sleep", sleep)
    with pytest.raises(MooxConnectionException):
        await cloud.get_devices()
    sleep.assert_not_awaited()
    assert session.post.call_count == session.request.call_count == 1
