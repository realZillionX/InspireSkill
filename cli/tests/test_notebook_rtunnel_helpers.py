"""Tests for REST API terminal creation and notebook tunnel setup helpers."""

from __future__ import annotations

import base64
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from inspire.platform.web.browser_api import rtunnel as rtunnel_module
from inspire.platform.web.browser_api.rtunnel import (
    INSPIRE_BOOTSTRAP_RELPATH,
    INSPIRE_BOOTSTRAP_ROOT,
    INSPIRE_RTUNNEL_BIN_ENV,
    OPENSSH_INSTALL_FAILED_FILE,
    OPENSSH_INSTALL_FAILED_MARKER,
    SII_UBUNTU_APT_MIRROR,
    SETUP_DONE_MARKER,
    _build_batch_setup_script,
    _build_rtunnel_lookup_shell,
    _build_terminal_websocket_url,
    _check_openssh_install_failed_via_ws,
    _check_rtunnel_present_via_ws,
    _create_terminal_via_api,
    _delete_terminal_via_api,
    _extract_jupyter_token,
    _focus_terminal_input,
    _jupyter_server_base,
    _open_or_create_terminal,
    _probe_terminal_command_markers_via_ws,
    _send_rtunnel_setup_script,
    _send_setup_command_via_terminal_ws,
    _send_terminal_command_via_websocket,
    _verify_terminal_focus,
    _wait_for_setup_completion,
    _wait_for_terminal_surface,
    _wait_for_terminal_surface_progressive,
    build_rtunnel_setup_commands,
)


# ---------------------------------------------------------------------------
# _jupyter_server_base
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("lab_url", "expected"),
    [
        # Standard: lab URL with /lab suffix
        (
            "https://notebook-inspire.example.com/lab",
            "https://notebook-inspire.example.com/",
        ),
        (
            "https://notebook-inspire.example.com/lab/",
            "https://notebook-inspire.example.com/",
        ),
        # Proxy-style: /notebook/lab/<id>/lab (JupyterLab route is the final /lab)
        (
            "https://example.com/api/v2/notebook/lab/nb-123/lab",
            "https://example.com/api/v2/notebook/lab/nb-123/",
        ),
        # Direct navigation URL (no /lab suffix) — no stripping
        (
            "https://example.com/api/v2/notebook/lab/nb-123/",
            "https://example.com/api/v2/notebook/lab/nb-123/",
        ),
        # Query parameters and fragments are stripped
        (
            "https://example.com/lab?token=abc#foo",
            "https://example.com/",
        ),
    ],
)
def test_jupyter_server_base(lab_url: str, expected: str) -> None:
    assert _jupyter_server_base(lab_url) == expected


# ---------------------------------------------------------------------------
# _create_terminal_via_api
# ---------------------------------------------------------------------------


class _DummyResponse:
    def __init__(self, status: int, data: dict | None = None) -> None:
        self.status = status
        self._data = data

    def json(self) -> dict:
        return self._data or {}


class _DummyRequest:
    def __init__(self, response: _DummyResponse) -> None:
        self._response = response
        self.calls: list[tuple[str, int]] = []

    def post(self, url: str, headers: dict | None = None, timeout: int = 0) -> _DummyResponse:
        self.calls.append((url, timeout))
        return self._response


class _DummyContext:
    def __init__(self, request: _DummyRequest) -> None:
        self.request = request

    def cookies(self) -> list[dict]:
        return []


def test_create_terminal_via_api_success() -> None:
    resp = _DummyResponse(200, {"name": "3"})
    ctx = _DummyContext(_DummyRequest(resp))
    result = _create_terminal_via_api(ctx, "https://nb.example.com/lab")
    assert result == "3"
    assert len(ctx.request.calls) == 1
    assert ctx.request.calls[0][0] == "https://nb.example.com/api/terminals"


def test_create_terminal_via_api_201() -> None:
    resp = _DummyResponse(201, {"name": "1"})
    ctx = _DummyContext(_DummyRequest(resp))
    result = _create_terminal_via_api(ctx, "https://nb.example.com/lab/")
    assert result == "1"


def test_create_terminal_via_api_failure_status() -> None:
    resp = _DummyResponse(403, {})
    ctx = _DummyContext(_DummyRequest(resp))
    result = _create_terminal_via_api(ctx, "https://nb.example.com/lab")
    assert result is None


def test_create_terminal_via_api_exception() -> None:
    class _BrokenRequest:
        def post(self, url: str, headers: dict | None = None, timeout: int = 0) -> None:
            raise ConnectionError("network failure")

    ctx = _DummyContext(_BrokenRequest())  # type: ignore[arg-type]
    result = _create_terminal_via_api(ctx, "https://nb.example.com/lab")
    assert result is None


def test_create_terminal_via_api_playwright_exception() -> None:
    class _BrokenRequest:
        def post(self, url: str, headers: dict | None = None, timeout: int = 0) -> None:
            raise rtunnel_module.PlaywrightError("request failed")

    ctx = _DummyContext(_BrokenRequest())  # type: ignore[arg-type]
    result = _create_terminal_via_api(ctx, "https://nb.example.com/lab")
    assert result is None


def test_create_terminal_via_api_proxy_url() -> None:
    """API URL should be derived from the server base, not the lab path."""
    resp = _DummyResponse(200, {"name": "2"})
    ctx = _DummyContext(_DummyRequest(resp))
    result = _create_terminal_via_api(ctx, "https://example.com/api/v2/notebook/lab/nb-123/lab")
    assert result == "2"
    assert ctx.request.calls[0][0] == "https://example.com/api/v2/notebook/lab/nb-123/api/terminals"


# ---------------------------------------------------------------------------
# _delete_terminal_via_api
# ---------------------------------------------------------------------------


class _DummyDeleteRequest:
    def __init__(self, status: int) -> None:
        self.status = status
        self.calls: list[tuple[str, dict | None, int]] = []

    def delete(self, url: str, headers: dict | None = None, timeout: int = 0) -> _DummyResponse:
        self.calls.append((url, headers, timeout))
        return _DummyResponse(self.status, {})


class _DummyDeleteContext:
    def __init__(self, request: _DummyDeleteRequest, cookies: list[dict] | None = None) -> None:
        self.request = request
        self._cookies = cookies or []

    def cookies(self) -> list[dict]:
        return self._cookies


def test_delete_terminal_via_api_success_with_xsrf_header() -> None:
    request = _DummyDeleteRequest(status=204)
    ctx = _DummyDeleteContext(
        request,
        cookies=[{"name": "_xsrf", "value": "token-123"}],
    )

    assert (
        _delete_terminal_via_api(ctx, lab_url="https://nb.example.com/lab", term_name="7") is True
    )
    assert len(request.calls) == 1
    assert request.calls[0][0] == "https://nb.example.com/api/terminals/7"
    assert request.calls[0][1] == {"X-XSRFToken": "token-123"}


def test_delete_terminal_via_api_404_is_treated_as_success() -> None:
    request = _DummyDeleteRequest(status=404)
    ctx = _DummyDeleteContext(request)

    assert (
        _delete_terminal_via_api(ctx, lab_url="https://nb.example.com/lab", term_name="7") is True
    )


def test_delete_terminal_via_api_failure_status() -> None:
    request = _DummyDeleteRequest(status=500)
    ctx = _DummyDeleteContext(request)

    assert (
        _delete_terminal_via_api(ctx, lab_url="https://nb.example.com/lab", term_name="7") is False
    )


# ---------------------------------------------------------------------------
# websocket url/token helpers
# ---------------------------------------------------------------------------


def test_extract_jupyter_token_prefers_query_token() -> None:
    lab_url = "https://example.com/jupyter/nb/path-token/lab?token=query-token"
    assert _extract_jupyter_token(lab_url) == "query-token"


def test_extract_jupyter_token_from_path() -> None:
    lab_url = "https://example.com/jupyter/nb-123/path-token/lab"
    assert _extract_jupyter_token(lab_url) == "path-token"


def test_extract_jupyter_token_missing() -> None:
    lab_url = "https://example.com/api/v2/notebook/lab/nb-123/"
    assert _extract_jupyter_token(lab_url) is None


def test_build_terminal_websocket_url_https() -> None:
    lab_url = "https://example.com/jupyter/nb-123/path-token/lab?token=query-token"
    ws_url = _build_terminal_websocket_url(lab_url, "7")
    assert (
        ws_url
        == "wss://example.com/jupyter/nb-123/path-token/terminals/websocket/7?token=query-token"
    )


def test_build_terminal_websocket_url_http_without_token() -> None:
    lab_url = "http://example.com/api/v2/notebook/lab/nb-123/"
    ws_url = _build_terminal_websocket_url(lab_url, "term-a")
    assert ws_url == "ws://example.com/api/v2/notebook/lab/nb-123/terminals/websocket/term-a"


def test_send_terminal_command_via_websocket_success() -> None:
    captured: dict = {}

    class _EvalPage:
        def evaluate(self, script: str, payload: dict):  # noqa: ANN201
            captured["script"] = script
            captured["payload"] = payload
            return True

    page = _EvalPage()
    result = _send_terminal_command_via_websocket(
        page,
        ws_url="wss://example.test/terminals/websocket/1",
        command="echo hi",
        timeout_ms=1234,
    )

    assert result is True
    assert "WebSocket" in captured["script"]
    assert captured["payload"]["wsUrl"] == "wss://example.test/terminals/websocket/1"
    assert captured["payload"]["stdinData"] == "echo hi\r"
    assert captured["payload"]["timeoutMs"] == 1234
    # promptTimeoutMs = min(1234 - 500, 3000) = 734
    assert captured["payload"]["promptTimeoutMs"] == 734


def test_send_terminal_command_via_websocket_completion_marker() -> None:
    captured: dict = {}

    class _EvalPage:
        def evaluate(self, script: str, payload: dict):  # noqa: ANN201
            captured["script"] = script
            captured["payload"] = payload
            return True

    page = _EvalPage()
    result = _send_terminal_command_via_websocket(
        page,
        ws_url="wss://example.test/terminals/websocket/1",
        command="echo hi",
        timeout_ms=5000,
        completion_marker=SETUP_DONE_MARKER,
    )

    assert result is True
    assert captured["payload"]["marker"] == SETUP_DONE_MARKER
    assert captured["payload"]["timeoutMs"] == 5000


def test_send_terminal_command_via_websocket_exception() -> None:
    class _BrokenPage:
        def evaluate(self, script: str, payload: dict):  # noqa: ANN201
            raise RuntimeError("eval failed")

    page = _BrokenPage()
    result = _send_terminal_command_via_websocket(
        page,
        ws_url="wss://example.test/terminals/websocket/1",
        command="echo hi",
    )
    assert result is False


def test_send_terminal_command_via_websocket_playwright_exception() -> None:
    class _BrokenPage:
        def evaluate(self, script: str, payload: dict):  # noqa: ANN201
            raise rtunnel_module.PlaywrightError("eval failed")

    page = _BrokenPage()
    result = _send_terminal_command_via_websocket(
        page,
        ws_url="wss://example.test/terminals/websocket/1",
        command="echo hi",
    )
    assert result is False


def test_probe_terminal_command_markers_encodes_stdin_to_avoid_echo_false_positive(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    class _LabFrame:
        url = "https://nb.example.com/lab"

        def evaluate(self, script: str, payload: dict):  # noqa: ANN201
            captured["script"] = script
            captured["payload"] = payload
            return "__INSPIRE_OPENSSH_OK__"

    monkeypatch.setattr(rtunnel_module, "_create_terminal_via_api", lambda *_a, **_k: "1")
    monkeypatch.setattr(
        rtunnel_module,
        "_build_terminal_websocket_url",
        lambda _url, _term: "wss://nb.example.com/terminals/websocket/1",
    )
    deleted: list[tuple[str, str]] = []
    monkeypatch.setattr(
        rtunnel_module,
        "_delete_terminal_via_api",
        lambda _context, *, lab_url, term_name: deleted.append((lab_url, term_name)) or True,
    )

    command = (
        f'[ -f "{OPENSSH_INSTALL_FAILED_FILE}" ] '
        "&& echo __INSPIRE_OPENSSH_FAILED__ || echo __INSPIRE_OPENSSH_OK__"
    )
    result = _probe_terminal_command_markers_via_ws(
        context=object(),
        lab_frame=_LabFrame(),
        command=command,
        markers={"__INSPIRE_OPENSSH_FAILED__": True, "__INSPIRE_OPENSSH_OK__": False},
    )

    assert result is False
    payload = captured["payload"]
    assert payload["wsUrl"] == "wss://nb.example.com/terminals/websocket/1"
    stdin_data = str(payload["stdinData"])
    assert "__INSPIRE_OPENSSH_FAILED__" not in stdin_data
    assert "__INSPIRE_OPENSSH_OK__" not in stdin_data
    assert stdin_data.startswith("echo '")
    assert stdin_data.endswith("' | base64 -d | bash\r")
    encoded = stdin_data[len("echo '") : -len("' | base64 -d | bash\r")]
    assert base64.b64decode(encoded).decode() == f"{command}\n"
    assert deleted == [("https://nb.example.com/lab", "1")]


def test_send_setup_command_via_terminal_ws_cleans_up_terminal(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, str]] = []
    ws_call: dict[str, object] = {}

    class _Frame:
        url = "https://nb.example.com/lab"

    monkeypatch.setattr(rtunnel_module, "_create_terminal_via_api", lambda *_a, **_k: "term-1")
    monkeypatch.setattr(
        rtunnel_module,
        "_build_terminal_websocket_url",
        lambda _url, _term: "wss://nb.example.com/terminals/websocket/term-1",
    )

    def fake_send_terminal_command_via_websocket(*_args, **kwargs):  # type: ignore[no-untyped-def]
        ws_call.update(kwargs)
        events.append(("send", "ok"))
        return True

    monkeypatch.setattr(
        rtunnel_module,
        "_send_terminal_command_via_websocket",
        fake_send_terminal_command_via_websocket,
    )
    monkeypatch.setattr(
        rtunnel_module,
        "_delete_terminal_via_api",
        lambda _ctx, *, lab_url, term_name: (
            events.append(("delete", f"{lab_url}|{term_name}")) or True
        ),
    )

    assert (
        _send_setup_command_via_terminal_ws(context=object(), lab_frame=_Frame(), batch_cmd="echo")
        is True
    )
    assert ("send", "ok") in events
    assert ("delete", "https://nb.example.com/lab|term-1") in events
    assert ws_call["timeout_ms"] == 120000
    assert ws_call["completion_marker"] == SETUP_DONE_MARKER


def test_send_setup_command_via_terminal_ws_cleans_up_on_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[str] = []

    class _Frame:
        url = "https://nb.example.com/lab"

    monkeypatch.setattr(rtunnel_module, "_create_terminal_via_api", lambda *_a, **_k: "term-2")
    monkeypatch.setattr(
        rtunnel_module,
        "_build_terminal_websocket_url",
        lambda _url, _term: "wss://nb.example.com/terminals/websocket/term-2",
    )
    monkeypatch.setattr(
        rtunnel_module, "_send_terminal_command_via_websocket", lambda *_a, **_k: False
    )
    monkeypatch.setattr(
        rtunnel_module,
        "_delete_terminal_via_api",
        lambda *_a, **_k: events.append("deleted") or True,
    )

    assert (
        _send_setup_command_via_terminal_ws(
            context=object(),
            lab_frame=_Frame(),
            batch_cmd="echo",
        )
        is False
    )
    assert events == ["deleted"]


def test_send_setup_command_via_terminal_ws_returns_false_when_terminal_create_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rtunnel_module, "_create_terminal_via_api", lambda *_a, **_k: None)

    assert (
        _send_setup_command_via_terminal_ws(
            context=object(),
            lab_frame=type("_Frame", (), {"url": "https://nb.example.com/lab"})(),
            batch_cmd="echo",
        )
        is False
    )


def test_send_rtunnel_setup_script_defers_browser_terminal_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    events: list[str] = []

    class _Keyboard:
        def insert_text(self, text: str) -> None:
            events.append(f"insert:{text}")

        def press(self, key: str) -> None:
            events.append(f"press:{key}")

    class _Page:
        keyboard = _Keyboard()

        def wait_for_timeout(self, _timeout_ms: int) -> None:
            events.append("wait")

    class _Frame:
        url = "https://nb.example.com/lab"

    monkeypatch.setattr(
        rtunnel_module,
        "_send_setup_command_via_terminal_ws",
        lambda *_a, **_k: False,
    )
    monkeypatch.setattr(
        rtunnel_module,
        "_open_or_create_terminal",
        lambda _context, _page, lab_frame: (
            setattr(
                lab_frame,
                "url",
                "https://nb.example.com/lab/terminals/browser-term",
            )
            or (True, "browser-term")
        ),
    )
    monkeypatch.setattr(rtunnel_module, "_focus_terminal_input", lambda *_a, **_k: True)
    monkeypatch.setattr(
        rtunnel_module,
        "_delete_terminal_via_api",
        lambda _ctx, *, lab_url, term_name: events.append(f"delete:{lab_url}|{term_name}") or True,
    )

    result = _send_rtunnel_setup_script(
        context=object(),
        page=_Page(),
        lab_frame=_Frame(),
        batch_cmd="echo setup",
    )

    assert result.sent_via_ws is False
    assert "insert:echo setup" in events
    assert "press:Enter" in events
    assert not any(event.startswith("delete:") for event in events)
    assert result.cleanup is not None
    assert capsys.readouterr().err == ""

    result.cleanup()
    assert events[-1] == "delete:https://nb.example.com/lab|browser-term"


def test_open_or_create_terminal_keeps_api_terminal_name_when_dom_fallback_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        rtunnel_module,
        "_open_terminal_via_rest_api",
        lambda **_kwargs: (False, True, "api-term"),
    )
    monkeypatch.setattr(rtunnel_module, "_recover_api_terminal_surface", lambda **_kwargs: False)
    monkeypatch.setattr(rtunnel_module, "_wait_for_terminal_entry_point", lambda **_kwargs: None)
    monkeypatch.setattr(rtunnel_module, "_dismiss_terminal_dialog_once", lambda **_kwargs: False)
    monkeypatch.setattr(rtunnel_module, "_open_terminal_via_dom_fallback", lambda **_kwargs: False)

    result, term_name = _open_or_create_terminal(
        context=object(), page=object(), lab_frame=object()
    )

    assert result is False
    assert term_name == "api-term"


# ---------------------------------------------------------------------------
# terminal surface and focus helpers
# ---------------------------------------------------------------------------


class _LocatorStub:
    def __init__(
        self,
        *,
        count: int = 0,
        wait_ok: bool = False,
        visible: bool = False,
    ) -> None:
        self._count = count
        self._wait_ok = wait_ok
        self._visible = visible
        self.first = self
        self.wait_calls: list[tuple[str, int]] = []
        self.click_calls: list[int] = []

    def count(self) -> int:
        return self._count

    def is_visible(self, timeout: int = 0) -> bool:
        return self._visible

    def wait_for(self, *, state: str, timeout: int) -> None:
        self.wait_calls.append((state, timeout))
        if not self._wait_ok:
            raise TimeoutError("not ready")

    def click(self, timeout: int = 0, force: bool = False) -> None:
        self.click_calls.append(timeout)


class _FrameStub:
    def __init__(
        self,
        selectors: dict[str, _LocatorStub],
        evaluate_results: list[object] | None = None,
    ) -> None:
        self._selectors = selectors
        self._evaluate_results = list(evaluate_results) if evaluate_results else []
        self._evaluate_idx = 0

    def locator(self, selector: str) -> _LocatorStub:
        return self._selectors.setdefault(selector, _LocatorStub())

    def evaluate(self, expression: str) -> object:
        if self._evaluate_idx < len(self._evaluate_results):
            result = self._evaluate_results[self._evaluate_idx]
            self._evaluate_idx += 1
            return result
        return None


class _PageStub:
    def __init__(self) -> None:
        self.wait_calls: list[int] = []

    def wait_for_timeout(self, timeout_ms: int) -> None:
        self.wait_calls.append(timeout_ms)


def test_wait_for_terminal_surface_uses_xterm_wait() -> None:
    xterm = _LocatorStub(wait_ok=True)
    frame = _FrameStub({".xterm": xterm})

    assert _wait_for_terminal_surface(frame, timeout_ms=1234) is True
    assert xterm.wait_calls == [("attached", 1234)]


def test_wait_for_terminal_surface_falls_back_to_textarea_count() -> None:
    frame = _FrameStub(
        {
            ".xterm": _LocatorStub(wait_ok=False),
            "textarea.xterm-helper-textarea": _LocatorStub(count=1),
        }
    )

    assert _wait_for_terminal_surface(frame, timeout_ms=500) is True


def test_wait_for_terminal_surface_progressive_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_time = [0.0]
    attempts = {"count": 0}

    def fake_monotonic() -> float:
        return fake_time[0]

    def fake_wait_surface(_frame, *, timeout_ms: int) -> bool:  # type: ignore[no-untyped-def]
        assert timeout_ms > 0
        attempts["count"] += 1
        return attempts["count"] >= 3

    monkeypatch.setattr(rtunnel_module.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(rtunnel_module, "_wait_for_terminal_surface", fake_wait_surface)
    monkeypatch.setattr(rtunnel_module, "_click_terminal_tab", lambda *_args, **_kwargs: False)

    class _ProgressPage:
        def __init__(self, now_ref: list[float]) -> None:
            self.now_ref = now_ref
            self.wait_calls: list[int] = []

        def wait_for_timeout(self, timeout_ms: int) -> None:
            self.wait_calls.append(timeout_ms)
            self.now_ref[0] += timeout_ms / 1000.0

    page = _ProgressPage(fake_time)
    frame = _FrameStub({})

    assert (
        _wait_for_terminal_surface_progressive(
            frame,
            page,
            total_timeout_ms=1200,
            poll_ms=200,
            tab_poke_interval_ms=500,
        )
        is True
    )
    assert attempts["count"] >= 3
    assert page.wait_calls


def test_wait_for_terminal_surface_progressive_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_time = [0.0]

    def fake_monotonic() -> float:
        return fake_time[0]

    monkeypatch.setattr(rtunnel_module.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(
        rtunnel_module, "_wait_for_terminal_surface", lambda *_args, **_kwargs: False
    )
    monkeypatch.setattr(rtunnel_module, "_click_terminal_tab", lambda *_args, **_kwargs: False)

    class _ProgressPage:
        def __init__(self, now_ref: list[float]) -> None:
            self.now_ref = now_ref
            self.wait_calls: list[int] = []

        def wait_for_timeout(self, timeout_ms: int) -> None:
            self.wait_calls.append(timeout_ms)
            self.now_ref[0] += timeout_ms / 1000.0

    page = _ProgressPage(fake_time)
    frame = _FrameStub({})

    assert (
        _wait_for_terminal_surface_progressive(
            frame,
            page,
            total_timeout_ms=700,
            poll_ms=150,
            tab_poke_interval_ms=300,
        )
        is False
    )
    assert page.wait_calls
    assert fake_time[0] > 0.0


def test_verify_terminal_focus_true() -> None:
    frame = _FrameStub({}, evaluate_results=["textarea", "xterm-helper-textarea"])
    assert _verify_terminal_focus(frame) is True


def test_verify_terminal_focus_wrong_tag() -> None:
    frame = _FrameStub({}, evaluate_results=["div", "xterm-helper-textarea"])
    assert _verify_terminal_focus(frame) is False


def test_verify_terminal_focus_wrong_class() -> None:
    frame = _FrameStub({}, evaluate_results=["textarea", "some-other-class"])
    assert _verify_terminal_focus(frame) is False


def test_verify_terminal_focus_exception() -> None:
    class _BrokenFrame:
        def evaluate(self, _expr: str) -> object:
            raise RuntimeError("frame detached")

    assert _verify_terminal_focus(_BrokenFrame()) is False


def test_focus_terminal_input_succeeds_via_xterm_container() -> None:
    """Focus via .xterm container click when it's visible and focus verifies."""
    xterm = _LocatorStub(count=1, visible=True)
    textarea = _LocatorStub(wait_ok=True)
    # evaluate returns: tagName="textarea", className="xterm-helper-textarea"
    frame = _FrameStub(
        {".xterm": xterm, "textarea.xterm-helper-textarea": textarea},
        evaluate_results=["textarea", "xterm-helper-textarea"],
    )
    page = _PageStub()

    assert _focus_terminal_input(frame, page) is True
    assert len(xterm.click_calls) == 1
    assert 40 in page.wait_calls


def test_focus_terminal_input_succeeds_via_force_click_textarea() -> None:
    """When .xterm click doesn't verify focus, atomic JS focus path succeeds."""
    # .xterm verify fails (2 evaluates), then atomic JS returns True (1 evaluate).
    textarea = _LocatorStub(wait_ok=True)
    frame = _FrameStub(
        {".xterm": _LocatorStub(count=1), "textarea.xterm-helper-textarea": textarea},
        evaluate_results=["div", "", True],
    )
    page = _PageStub()

    assert _focus_terminal_input(frame, page) is True


def test_focus_terminal_input_returns_false_when_focus_never_verifies(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Returns False when both focus strategies fail on all passes."""
    monkeypatch.setattr(rtunnel_module, "_click_terminal_tab", lambda *_a, **_kw: False)

    # Per pass: .xterm verify consumes 2 evaluates, atomic JS consumes 1.
    # "div", "" → verify fails; False → atomic JS returns falsy.
    textarea = _LocatorStub(wait_ok=True)
    frame = _FrameStub(
        {".xterm": _LocatorStub(count=1), "textarea.xterm-helper-textarea": textarea},
        evaluate_results=["div", "", False] * 5,
    )
    page = _PageStub()

    assert _focus_terminal_input(frame, page) is False


def test_focus_terminal_input_succeeds_via_atomic_js_focus(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Atomic JS focus succeeds when .xterm click path fails."""
    monkeypatch.setattr(rtunnel_module, "_click_terminal_tab", lambda *_a, **_kw: False)

    # .xterm count=0 (Try 1 skipped), atomic JS returns True
    textarea = _LocatorStub(wait_ok=True)
    frame = _FrameStub(
        {".xterm": _LocatorStub(count=0), "textarea.xterm-helper-textarea": textarea},
        evaluate_results=[True],
    )
    page = _PageStub()

    assert _focus_terminal_input(frame, page) is True


def test_focus_terminal_input_returns_false_when_textarea_not_attached() -> None:
    """Returns False immediately when xterm textarea hasn't been created yet."""
    textarea = _LocatorStub(wait_ok=False)  # textarea not yet attached
    xterm = _LocatorStub(count=1, wait_ok=True)
    frame = _FrameStub(
        {".xterm": xterm, "textarea.xterm-helper-textarea": textarea},
        evaluate_results=["textarea", "xterm-helper-textarea"],
    )
    page = _PageStub()

    assert _focus_terminal_input(frame, page) is False
    # Should not have attempted any clicks (gate failed before retry loop)
    assert len(xterm.click_calls) == 0


def test_focus_terminal_input_returns_false_when_unavailable() -> None:
    frame = _FrameStub({})
    page = _PageStub()

    assert _focus_terminal_input(frame, page) is False


def test_open_or_create_terminal_returns_early_when_api_path_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, int] = {"recover": 0, "entry": 0, "fallback": 0}

    monkeypatch.setattr(
        rtunnel_module,
        "_open_terminal_via_rest_api",
        lambda **_kwargs: (True, True, "api-1"),
    )
    monkeypatch.setattr(
        rtunnel_module,
        "_recover_api_terminal_surface",
        lambda **_kwargs: calls.__setitem__("recover", calls["recover"] + 1) or False,
    )
    monkeypatch.setattr(
        rtunnel_module,
        "_wait_for_terminal_entry_point",
        lambda **_kwargs: calls.__setitem__("entry", calls["entry"] + 1),
    )
    monkeypatch.setattr(
        rtunnel_module,
        "_open_terminal_via_dom_fallback",
        lambda **_kwargs: calls.__setitem__("fallback", calls["fallback"] + 1) or True,
    )

    result, term_name = _open_or_create_terminal(
        context=object(), page=object(), lab_frame=object()
    )
    assert result is True
    assert term_name == "api-1"
    assert calls["recover"] == 0
    assert calls["entry"] == 0
    assert calls["fallback"] == 0


def test_open_or_create_terminal_uses_dom_fallback_after_api_recovery_miss(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, object]] = []

    monkeypatch.setattr(
        rtunnel_module,
        "_open_terminal_via_rest_api",
        lambda **_kwargs: (False, True, "api-2"),
    )
    monkeypatch.setattr(
        rtunnel_module,
        "_recover_api_terminal_surface",
        lambda **_kwargs: False,
    )

    def fake_wait_entry(*, lab_frame, api_term_created: bool) -> None:  # noqa: ANN001
        events.append(("entry", api_term_created))

    monkeypatch.setattr(rtunnel_module, "_wait_for_terminal_entry_point", fake_wait_entry)
    monkeypatch.setattr(
        rtunnel_module,
        "_dismiss_terminal_dialog_once",
        lambda **kwargs: events.append(("dismiss", kwargs["settle_ms"])) or False,
    )
    monkeypatch.setattr(
        rtunnel_module,
        "_open_terminal_via_dom_fallback",
        lambda **_kwargs: True,
    )
    monkeypatch.setattr(
        rtunnel_module,
        "_click_terminal_tab",
        lambda *_args, **kwargs: events.append(("tab_click", kwargs["settle_ms"])) or True,
    )

    result, term_name = _open_or_create_terminal(
        context=object(), page=object(), lab_frame=object()
    )
    assert result is True
    assert term_name == "api-2"
    assert ("entry", True) in events
    assert ("tab_click", 80) in events


def test_open_or_create_terminal_handles_api_full_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, object]] = []

    monkeypatch.setattr(
        rtunnel_module, "_open_terminal_via_rest_api", lambda **_kwargs: (False, False, None)
    )
    monkeypatch.setattr(
        rtunnel_module,
        "_wait_for_terminal_entry_point",
        lambda **kwargs: events.append(("entry", kwargs["api_term_created"])),
    )
    monkeypatch.setattr(rtunnel_module, "_dismiss_terminal_dialog_once", lambda **_kwargs: False)
    monkeypatch.setattr(
        rtunnel_module,
        "_open_terminal_via_dom_fallback",
        lambda **kwargs: events.append(("fallback", kwargs["api_term_created"])) or True,
    )

    result, term_name = _open_or_create_terminal(
        context=object(), page=object(), lab_frame=object()
    )
    assert result is True
    assert term_name is None
    assert ("entry", False) in events
    assert ("fallback", False) in events


def test_open_or_create_terminal_returns_false_when_dom_fallback_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"tab_click": 0}

    monkeypatch.setattr(
        rtunnel_module, "_open_terminal_via_rest_api", lambda **_kwargs: (False, False, None)
    )
    monkeypatch.setattr(rtunnel_module, "_wait_for_terminal_entry_point", lambda **_kwargs: None)
    monkeypatch.setattr(rtunnel_module, "_dismiss_terminal_dialog_once", lambda **_kwargs: False)
    monkeypatch.setattr(rtunnel_module, "_open_terminal_via_dom_fallback", lambda **_kwargs: False)
    monkeypatch.setattr(
        rtunnel_module,
        "_click_terminal_tab",
        lambda *_args, **_kwargs: calls.__setitem__("tab_click", calls["tab_click"] + 1) or True,
    )

    result, term_name = _open_or_create_terminal(
        context=object(), page=object(), lab_frame=object()
    )
    assert result is False
    assert term_name is None
    assert calls["tab_click"] == 0


def test_open_or_create_terminal_returns_true_when_api_recovery_succeeds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = {"entry": 0, "fallback": 0}

    monkeypatch.setattr(
        rtunnel_module, "_open_terminal_via_rest_api", lambda **_kwargs: (False, True, "api-5")
    )
    monkeypatch.setattr(rtunnel_module, "_recover_api_terminal_surface", lambda **_kwargs: True)
    monkeypatch.setattr(
        rtunnel_module,
        "_wait_for_terminal_entry_point",
        lambda **_kwargs: calls.__setitem__("entry", calls["entry"] + 1),
    )
    monkeypatch.setattr(
        rtunnel_module,
        "_open_terminal_via_dom_fallback",
        lambda **_kwargs: calls.__setitem__("fallback", calls["fallback"] + 1) or True,
    )

    result, term_name = _open_or_create_terminal(
        context=object(), page=object(), lab_frame=object()
    )
    assert result is True
    assert term_name == "api-5"
    assert calls["entry"] == 0
    assert calls["fallback"] == 0


def test_open_terminal_via_rest_api_handles_playwright_navigation_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(rtunnel_module, "_create_terminal_via_api", lambda *_args, **_kwargs: "1")

    class _Frame:
        url = "https://nb.example.com/lab"

        def goto(self, *_args, **_kwargs) -> None:
            raise rtunnel_module.PlaywrightError("navigation failed")

    terminal_ready, api_term_created, term_name = rtunnel_module._open_terminal_via_rest_api(  # noqa: SLF001
        context=object(),
        page=object(),
        lab_frame=_Frame(),
    )
    assert terminal_ready is False
    assert api_term_created is True
    assert term_name == "1"


def test_recover_api_terminal_surface_waits_for_menu_before_file_menu_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: dict[str, int] = {"file_menu": 0}

    monkeypatch.setattr(rtunnel_module, "_click_terminal_tab", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(
        rtunnel_module,
        "_wait_for_terminal_surface_progressive",
        lambda *_args, **_kwargs: False,
    )
    monkeypatch.setattr(
        rtunnel_module, "_wait_for_file_menu_ready", lambda *_args, **_kwargs: False
    )
    monkeypatch.setattr(
        rtunnel_module,
        "_open_terminal_from_file_menu",
        lambda *_args, **_kwargs: calls.__setitem__("file_menu", calls["file_menu"] + 1) or True,
    )

    assert (
        rtunnel_module._recover_api_terminal_surface(  # noqa: SLF001
            lab_frame=object(),
            page=object(),
        )
        is False
    )
    assert calls["file_menu"] == 0


# ---------------------------------------------------------------------------
# build_rtunnel_setup_commands / bootstrap probes
# ---------------------------------------------------------------------------


def test_build_rtunnel_setup_commands_installs_openssh_via_internal_ubuntu_apt() -> None:
    commands = build_rtunnel_setup_commands(
        port=31337,
        ssh_port=22222,
        ssh_public_key="ssh-ed25519 AAA",
    )
    script = "\n".join(commands)

    assert "ID" in script
    assert "VERSION_CODENAME" in script
    assert "UBUNTU_CODENAME" in script
    assert SII_UBUNTU_APT_MIRROR in script
    assert "archive.ubuntu.com" not in script
    assert "security.ubuntu.com" not in script
    assert "ports.ubuntu.com" not in script
    assert "$_OS_CODENAME main restricted universe multiverse" in script
    assert "$_OS_CODENAME-updates main restricted universe multiverse" in script
    assert "$_OS_CODENAME-security main restricted universe multiverse" in script
    assert "Dir::Etc::sourcelist=$_apt_source" in script
    assert "Dir::State::lists=$_apt_lists" in script
    assert "unset http_proxy https_proxy HTTP_PROXY HTTPS_PROXY all_proxy ALL_PROXY" in script
    assert (
        'nexus.sii.shaipower.online,.shaipower.online,shaipower.online'
        in script
    )
    assert "Acquire::http::Proxy=false" in script
    assert "Acquire::https::Proxy=false" in script
    assert "apt-cache $_apt_opts policy openssh-server" in script
    assert "apt-cache $_apt_opts policy openssh-client" in script
    assert "apt-cache $_apt_opts policy openssh-sftp-server" in script
    assert "apt-get $_apt_opts remove" in script
    assert (
        "dpkg --remove --force-depends openssh-server openssh-client openssh-sftp-server" in script
    )
    assert "--allow-downgrades" in script
    assert '"openssh-server=$_OPENSSH_SERVER_CANDIDATE"' in script
    assert '"openssh-client=$_OPENSSH_CLIENT_CANDIDATE"' in script
    assert '"openssh-sftp-server=$_OPENSSH_SFTP_CANDIDATE"' in script
    assert OPENSSH_INSTALL_FAILED_FILE in script
    assert OPENSSH_INSTALL_FAILED_MARKER in script


def test_build_rtunnel_setup_commands_dedupes_authorized_keys_and_fast_paths() -> None:
    commands = build_rtunnel_setup_commands(
        port=31337,
        ssh_port=22222,
        ssh_public_key="ssh-ed25519 AAA comment-one",
    )
    script = "\n".join(commands)

    assert "_INSPIRE_SSH_KEY_ID" in script
    assert 'awk -v k="$_INSPIRE_SSH_KEY_ID"' in script
    assert "if (!seen[k]++) print $0" in script
    assert 'getent passwd "$_INSPIRE_SSH_USER"' in script
    assert '$_INSPIRE_SSH_HOME/.ssh' in script
    assert "/root/.ssh" not in script
    assert 'AuthorizedKeysFile="$_INSPIRE_AUTHORIZED_KEYS"' in script
    assert "existing sshd and rtunnel are running; fast path" in script
    assert SETUP_DONE_MARKER in script
    assert "exit 0" in script


def test_rtunnel_presence_probe_accepts_zero_copy_kit_binary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_probe(**kwargs):  # type: ignore[no-untyped-def]
        captured.update(kwargs)
        return kwargs["markers"]["__INSPIRE_RTUNNEL_PRESENT__"]

    monkeypatch.setattr(rtunnel_module, "_probe_terminal_command_markers_via_ws", fake_probe)

    assert _check_rtunnel_present_via_ws(context=object(), lab_frame=object()) is True
    command = str(captured["command"])
    assert "/tmp/rtunnel" in command
    assert INSPIRE_BOOTSTRAP_ROOT in command
    assert f"/inspire/*/global_public/{INSPIRE_BOOTSTRAP_RELPATH}" in command
    assert INSPIRE_RTUNNEL_BIN_ENV in command
    assert "command -v rtunnel" in command
    assert "linux-${_rt_arch}/rtunnel" in command


def test_build_rtunnel_setup_commands_supports_flexible_rtunnel_lookup() -> None:
    commands = build_rtunnel_setup_commands(
        port=31337,
        ssh_port=22222,
        ssh_public_key="ssh-ed25519 AAA",
    )
    script = "\n".join(commands)

    assert INSPIRE_RTUNNEL_BIN_ENV in script
    assert INSPIRE_BOOTSTRAP_ROOT in script
    assert f"/inspire/*/global_public/{INSPIRE_BOOTSTRAP_RELPATH}" in script
    assert "/tmp/rtunnel" in script
    assert '.local/bin/rtunnel' in script
    assert "command -v rtunnel" in script
    assert 'echo "[inspire bootstrap] rtunnel=${_RT_BIN:-missing}"' in script


@pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="requires POSIX bash and executable bit semantics",
)
def test_rtunnel_lookup_shell_priority_in_real_bash(tmp_path: Path) -> None:
    def make_bin(path: Path, executable: bool = True) -> str:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        mode = stat.S_IRUSR | stat.S_IWUSR | (stat.S_IXUSR if executable else 0)
        os.chmod(path, mode)
        return str(path)

    # Replace /inspire with a sandbox root so the test exercises every fallback
    # tier deterministically regardless of host mounts.
    fake_inspire = tmp_path / "inspire"
    tmp_rt_path = tmp_path / "tmp_rtunnel"
    lookup = (
        _build_rtunnel_lookup_shell(arch_var="_RT_ARCH", bin_var="_RT_BIN")
        .replace("/inspire/", f"{fake_inspire}/")
        .replace("/tmp/rtunnel", str(tmp_rt_path))
    )

    def run_lookup(env_extra: dict[str, str], home_dir: Path, path_dir: Path) -> str:
        env = {
            "HOME": str(home_dir),
            "PATH": f"{path_dir}:/usr/bin:/bin",
        }
        env.update(env_extra)
        proc = subprocess.run(
            ["bash", "-c", f'{lookup}; printf "%s" "$_RT_BIN"'],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        return proc.stdout

    home_dir = tmp_path / "home"
    path_dir = tmp_path / "path_bin"
    home_dir.mkdir()
    path_dir.mkdir()

    # 1. Nothing exists -> empty string
    assert run_lookup({}, home_dir, path_dir) == ""

    # 2. PATH fallback works (and ignores non-executable)
    path_rt = make_bin(path_dir / "rtunnel", executable=False)
    assert run_lookup({}, home_dir, path_dir) == ""
    path_rt = make_bin(path_dir / "rtunnel", executable=True)
    assert run_lookup({}, home_dir, path_dir) == path_rt

    # 3. ~/.local/bin/rtunnel takes precedence over PATH (including under inherited failglob)
    local_rt = make_bin(home_dir / ".local" / "bin" / "rtunnel")
    assert run_lookup({}, home_dir, path_dir) == local_rt
    assert run_lookup({"BASHOPTS": "failglob"}, home_dir, path_dir) == local_rt

    # 3b. A directory at /tmp/rtunnel is ignored rather than treated as executable
    tmp_rt_path.mkdir()
    assert run_lookup({}, home_dir, path_dir) == local_rt
    tmp_rt_path.rmdir()

    # 4. /tmp/rtunnel takes precedence over ~/.local/bin/rtunnel
    tmp_rt = make_bin(tmp_rt_path)
    assert run_lookup({}, home_dir, path_dir) == tmp_rt

    # 5. Alternate storage pool (/inspire/sj-ssd3/global_public/...) beats /tmp/rtunnel
    arch = subprocess.check_output(["uname", "-m"], text=True).strip()
    norm_arch = "arm64" if arch in ("arm64", "aarch64") else "amd64"
    sj_rt = make_bin(
        fake_inspire
        / "sj-ssd3"
        / "global_public"
        / INSPIRE_BOOTSTRAP_RELPATH
        / "rtunnel"
        / f"linux-{norm_arch}"
        / "rtunnel"
    )
    assert run_lookup({}, home_dir, path_dir) == sj_rt

    # 6. Canonical /inspire/hdd/global_public/... beats alternate storage pool
    hdd_rt = make_bin(
        fake_inspire
        / "hdd"
        / "global_public"
        / INSPIRE_BOOTSTRAP_RELPATH
        / "rtunnel"
        / f"linux-{norm_arch}"
        / "rtunnel"
    )
    assert run_lookup({}, home_dir, path_dir) == hdd_rt

    # 7. Explicit INSPIRE_RTUNNEL_BIN override wins over everything (when executable)
    custom_rt = make_bin(tmp_path / "custom" / "rtunnel", executable=True)
    assert run_lookup({INSPIRE_RTUNNEL_BIN_ENV: custom_rt}, home_dir, path_dir) == custom_rt

    # 8. Non-executable INSPIRE_RTUNNEL_BIN falls through cleanly to canonical kit
    bad_custom_rt = make_bin(tmp_path / "custom" / "rtunnel_noexec", executable=False)
    assert run_lookup({INSPIRE_RTUNNEL_BIN_ENV: bad_custom_rt}, home_dir, path_dir) == hdd_rt

    # 9. Directory INSPIRE_RTUNNEL_BIN falls through cleanly to canonical kit
    custom_dir = tmp_path / "custom_dir"
    custom_dir.mkdir()
    assert run_lookup({INSPIRE_RTUNNEL_BIN_ENV: str(custom_dir)}, home_dir, path_dir) == hdd_rt


@pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="requires POSIX bash",
)
def test_inspire_rtunnel_running_matches_custom_binary_name() -> None:
    commands = build_rtunnel_setup_commands(
        port=31337,
        ssh_port=22222,
        ssh_public_key="ssh-ed25519 AAA",
    )
    fn_line = next(line for line in commands if line.startswith("_inspire_rtunnel_running()"))

    def check(rt_bin: str, fake_ps: str) -> bool:
        script = (
            "PORT=31337\n"
            f"_RT_BIN={rt_bin!r}\n"
            'ps(){ printf "%s\\n" "$FAKE_PS"; }\n'
            f"{fn_line}\n"
            "_inspire_rtunnel_running\n"
        )
        proc = subprocess.run(
            ["bash", "-c", script],
            env={"PATH": "/usr/bin:/bin", "FAKE_PS": fake_ps},
            capture_output=True,
            text=True,
            check=False,
        )
        return proc.returncode == 0

    assert check(
        "/inspire/hdd/global_public/inspire-skill-bootstrap/v1/rtunnel/linux-amd64/rtunnel",
        "root 123 1 0 00:00 ? 00:00:00 "
        "/inspire/hdd/global_public/inspire-skill-bootstrap/v1/rtunnel/linux-amd64/rtunnel "
        "22222 31337",
    )
    assert check(
        "/workspace/rtunnel-linux-arm64",
        "root 123 1 0 00:00 ? 00:00:00 /workspace/rtunnel-linux-arm64 22222 31337",
    )
    assert check(
        "/opt/my tools/custom-tunnel",
        "root 123 1 0 00:00 ? 00:00:00 /opt/my tools/custom-tunnel 22222 31337",
    )
    assert check(
        "",
        "root 123 1 0 00:00 ? 00:00:00 /tmp/rtunnel 127.0.0.1:22222 :31337",
    )
    assert not check(
        "/opt/my tools/custom-tunnel",
        "root 31337 1 0 00:00 ? 00:00:00 /opt/my tools/custom-tunnel 22222 31338",
    )
    assert not check(
        "/tmp/rtunnel",
        "root 123 1 0 00:00 ? 00:00:00 /tmp/rtunnel 22222 313370",
    )
    assert not check(
        "/opt/my tools/custom-tunnel",
        "root 31337 1 0 00:00 ? 00:00:00 awk BEGIN{bin=ENVIRON[\"_RT_MATCH_BIN\"]}",
    )
    # Port must be the trailing listening port, not a forward target or unrelated script arg.
    assert not check(
        "",
        "root 123 1 0 00:00 ? 00:00:00 /tmp/rtunnel 31337 40000",
    )
    assert not check(
        "",
        "root 123 1 0 00:00 ? 00:00:00 python3 /opt/rtunnel_watch.py 31337",
    )
    assert not check(
        "",
        "root 123 1 0 00:00 ? 00:00:00 /tmp/rtunnel 31337",
    )


def test_rtunnel_lookup_shell_validates_variable_names() -> None:
    with pytest.raises(ValueError, match="valid POSIX shell identifier"):
        _build_rtunnel_lookup_shell(arch_var="bad-name")
    with pytest.raises(ValueError, match="collides with internal lookup variable"):
        _build_rtunnel_lookup_shell(bin_var="_rt_cand")
    with pytest.raises(ValueError, match="distinct shell identifiers"):
        _build_rtunnel_lookup_shell(arch_var="_RT_SAME", bin_var="_RT_SAME")


@pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="requires POSIX bash",
)
def test_rtunnel_setup_script_syntax_and_probe_execution_in_real_bash(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    # Full setup script must pass bash syntax check.
    setup_script = "\n".join(
        build_rtunnel_setup_commands(
            port=31337,
            ssh_port=22222,
            ssh_public_key="ssh-ed25519 AAA",
        )
    )
    proc = subprocess.run(
        ["bash", "-n"],
        input=setup_script,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    # Capture and execute the exact presence-probe shell command under bash (including failglob).
    captured: dict[str, object] = {}

    def fake_probe(**kwargs):  # type: ignore[no-untyped-def]
        captured.update(kwargs)
        return None

    monkeypatch.setattr(rtunnel_module, "_probe_terminal_command_markers_via_ws", fake_probe)
    _check_rtunnel_present_via_ws(context=object(), lab_frame=object())

    probe_cmd = (
        str(captured["command"])
        .replace("/inspire/", f"{tmp_path / 'inspire'}/")
        .replace("/tmp/rtunnel", str(tmp_path / "tmp_rtunnel"))
    )
    home_dir = tmp_path / "home"
    home_dir.mkdir()
    base_env = {"HOME": str(home_dir), "PATH": "/usr/bin:/bin", "BASHOPTS": "failglob"}

    absent = subprocess.run(
        ["bash", "-c", probe_cmd],
        env=base_env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "__INSPIRE_RTUNNEL_ABSENT__" in absent.stdout
    assert "__INSPIRE_RTUNNEL_PRESENT__" not in absent.stdout

    local_rt = home_dir / ".local" / "bin" / "rtunnel"
    local_rt.parent.mkdir(parents=True)
    local_rt.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    os.chmod(local_rt, stat.S_IRUSR | stat.S_IWUSR | stat.S_IXUSR)

    present = subprocess.run(
        ["bash", "-c", probe_cmd],
        env=base_env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert "__INSPIRE_RTUNNEL_PRESENT__" in present.stdout
    assert "__INSPIRE_RTUNNEL_ABSENT__" not in present.stdout


def test_openssh_failure_probe_checks_marker_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, object] = {}

    def fake_probe(**kwargs):  # type: ignore[no-untyped-def]
        captured.update(kwargs)
        return kwargs["markers"]["__INSPIRE_OPENSSH_FAILED__"]

    monkeypatch.setattr(rtunnel_module, "_probe_terminal_command_markers_via_ws", fake_probe)

    assert _check_openssh_install_failed_via_ws(context=object(), lab_frame=object()) is True
    assert OPENSSH_INSTALL_FAILED_FILE in str(captured["command"])


# ---------------------------------------------------------------------------
# _build_batch_setup_script
# ---------------------------------------------------------------------------


def test_build_batch_setup_script_roundtrip() -> None:
    commands = [
        "PORT=31337",
        "SSH_PORT=22222",
        "mkdir -p /root/.ssh && chmod 700 /root/.ssh",
        'echo "INSPIRE_RTUNNEL_SETUP_DONE"',
    ]
    result = _build_batch_setup_script(commands)

    # Must be a single line
    assert "\n" not in result

    # Must start with echo and end with bash
    assert result.startswith("echo '")
    assert result.endswith("' | base64 -d | bash")

    # Extract and decode the base64 payload
    b64_payload = result[len("echo '") : result.index("' | base64 -d | bash")]
    decoded = base64.b64decode(b64_payload).decode()

    # Decoded script should contain all original commands
    for cmd in commands:
        assert cmd in decoded

    # Lines should be newline-separated
    lines = decoded.strip().split("\n")
    assert lines == commands


def test_build_batch_setup_script_empty() -> None:
    result = _build_batch_setup_script([])
    assert result.startswith("echo '")
    b64_payload = result[len("echo '") : result.index("' | base64 -d | bash")]
    decoded = base64.b64decode(b64_payload).decode()
    assert decoded == "\n"


# ---------------------------------------------------------------------------
# _wait_for_setup_completion
# ---------------------------------------------------------------------------


class _WaitPageStub:
    def __init__(self) -> None:
        self.wait_calls: list[int] = []

    def wait_for_timeout(self, timeout_ms: int) -> None:
        self.wait_calls.append(timeout_ms)


def test_wait_for_setup_completion_uses_short_settle_for_ws_path() -> None:
    page = _WaitPageStub()

    _wait_for_setup_completion(page=page, setup_sent_via_ws=True)

    assert page.wait_calls == [500]


def test_wait_for_setup_completion_uses_longer_settle_for_browser_path() -> None:
    page = _WaitPageStub()

    _wait_for_setup_completion(page=page, setup_sent_via_ws=False)

    assert page.wait_calls == [3000]
