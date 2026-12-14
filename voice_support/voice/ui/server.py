"""The app's page and its websocket, on the ingress port. The page has two:
Settings, the verifier's sensitivity (``settings.py``), and Debug, debug mode
for wake word verification (``wake_debug.py``) -- turning it on, listening
to and tagging what it kept, and downloading it.

Under the Supervisor the page is only ever reached through Home Assistant's
ingress, which has logged the person in, lets only administrators open it,
and says who they are (``X-Remote-User-Id``): anything else knocking on this
port is refused. Without the Supervisor the port is not opened unless asked
for (``--ui-port``), and whoever can reach it can use it.

The websocket speaks the ESPHome Device Builder's shape, because the page is
built like that one: ``server_info`` first, then commands
``{command, message_id, args}`` answered by ``{message_id, result}`` or
``{message_id, error_code, details}``, and a subscription's events as
``{message_id, event, data}``. Audio and the archive are plain GETs, so the
browser plays and downloads them itself.
"""

from __future__ import annotations

import asyncio
import html
import io
import json
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from aiohttp import WSMsgType, web

from ..settings import Settings
from ..wake_debug import WakeDebug, WakeDebugError, suggest_sensitivity

if TYPE_CHECKING:
    from ..wake_editor import WakeEditor

_LOGGER = logging.getLogger(__name__)

INGRESS_PROXY = "172.30.32.2"
"""Where the Supervisor's ingress proxy connects from."""

BASE_PLACEHOLDER = "__VOICE_BASE_HREF__"
"""In the built ``index.html``'s ``<base href>``: replaced, per request,
with where the page is mounted (``/api/hassio_ingress/<token>/`` through
ingress, ``/`` otherwise)."""

ARCHIVE_CHUNK_BYTES = 256 * 1024
"""The archive goes out in pieces this big, written as it is made."""

WAKE_DEBUG: web.AppKey[WakeDebug] = web.AppKey("wake_debug", WakeDebug)
SETTINGS: web.AppKey[Settings | None] = web.AppKey("settings")
WAKE_EDITOR: web.AppKey[WakeEditor | None] = web.AppKey("wake_editor")
FRONTEND: web.AppKey[Path | None] = web.AppKey("frontend")
VERSION: web.AppKey[str] = web.AppKey("version", str)

Handler = Callable[[web.Application, dict[str, Any]], Awaitable[Any]]


def build_ui_app(
    wake_debug: WakeDebug,
    frontend_dir: Path | None,
    version: str,
    trusted_proxy: str | None = None,
    settings: Settings | None = None,
    wake_editor: WakeEditor | None = None,
) -> web.Application:
    """The page's application. With ``trusted_proxy``, only it is let in.
    Without ``settings``, the page has none to show; without
    ``wake_editor``, no wake words to edit."""
    middlewares = [] if trusted_proxy is None else [_only_from(trusted_proxy)]
    app = web.Application(middlewares=middlewares)
    app[WAKE_DEBUG] = wake_debug
    app[SETTINGS] = settings
    app[WAKE_EDITOR] = wake_editor
    app[FRONTEND] = frontend_dir
    app[VERSION] = version
    app.add_routes(
        [
            web.get("/ws", _websocket),
            web.get("/api/wake_debug/recordings/{recording_id}.wav", _recording_audio),
            web.get("/api/wake_debug/archive.zip", _archive),
            web.get("/", _index),
            web.get("/{path:.+}", _file),
        ]
    )
    return app


def _only_from(address: str):
    @web.middleware
    async def only_from(request: web.Request, handler):
        if request.remote != address:
            _LOGGER.warning("Refused %s from %s: not ingress", request.path, request.remote)
            raise web.HTTPForbidden()
        return await handler(request)

    return only_from


# ----------------------------------------------------------------------
# The page


async def _index(request: web.Request) -> web.StreamResponse:
    folder = request.app[FRONTEND]
    index = None if folder is None else folder / "index.html"
    if (index is None) or not index.is_file():
        return web.Response(
            status=503,
            text="The page is not built: run `pnpm build` in frontend/.",
        )
    base = request.headers.get("X-Ingress-Path", "").rstrip("/") + "/"
    page = index.read_text(encoding="utf-8").replace(
        BASE_PLACEHOLDER, html.escape(base, quote=True)
    )
    return web.Response(
        text=page,
        content_type="text/html",
        headers={"Cache-Control": "no-cache"},
    )


async def _file(request: web.Request) -> web.StreamResponse:
    folder = request.app[FRONTEND]
    if folder is None:
        raise web.HTTPNotFound()
    root = folder.resolve()
    path = (root / request.match_info["path"]).resolve()
    if (root not in path.parents) or not path.is_file():
        # The page's own paths (/settings, /debug) and anything else that
        # is not a file are the page, which works out which it is.
        if "." in Path(request.match_info["path"]).name:
            raise web.HTTPNotFound()
        return await _index(request)
    # Bundles are named by their content; the rest is small.
    hashed = path.suffix in (".js", ".css") and path.parent == root
    return web.FileResponse(
        path,
        headers={
            "Cache-Control": "public, max-age=31536000, immutable"
            if hashed
            else "no-cache"
        },
    )


# ----------------------------------------------------------------------
# Recordings


async def _recording_audio(request: web.Request) -> web.StreamResponse:
    path = request.app[WAKE_DEBUG].audio_file(request.match_info["recording_id"])
    if (path is None) or not path.is_file():
        raise web.HTTPNotFound()
    # A recording never changes; FileResponse answers the range requests
    # an <audio> element seeks with.
    return web.FileResponse(
        path,
        headers={
            "Content-Type": "audio/wav",
            "Cache-Control": "private, max-age=86400, immutable",
        },
    )


async def _archive(request: web.Request) -> web.StreamResponse:
    """Every recording, or only the tagged ones (``?tagged=1``), as a zip
    made while it downloads: no copy of it is ever on disk or in memory."""
    wake_debug = request.app[WAKE_DEBUG]
    tagged_only = request.query.get("tagged", "") in ("1", "true")
    recordings = wake_debug.recordings(tagged_only=tagged_only)
    name = wake_debug.archive_name()
    response = web.StreamResponse(
        headers={
            "Content-Type": "application/zip",
            "Content-Disposition": f'attachment; filename="{name}.zip"',
            "Cache-Control": "no-store",
        }
    )
    await response.prepare(request)
    sink = _ResponseSink(response, asyncio.get_running_loop())
    try:
        count = await asyncio.to_thread(_write_archive, wake_debug, sink, recordings, name)
    except ConnectionResetError:
        _LOGGER.info("Archive download stopped before the end")
        return response
    _LOGGER.info("Archive of %d debug recordings downloaded", count)
    await response.write_eof()
    return response


def _write_archive(
    wake_debug: WakeDebug,
    sink: _ResponseSink,
    recordings: list[dict[str, Any]],
    name: str,
) -> int:
    count = wake_debug.write_archive(sink, recordings, name)
    sink.flush()
    return count


class _ResponseSink(io.RawIOBase):
    """A file the archive is written to, from a thread, that sends what it
    is given down the response on the event loop. Not seekable, which
    ``zipfile`` copes with."""

    def __init__(self, response: web.StreamResponse, loop: asyncio.AbstractEventLoop) -> None:
        super().__init__()
        self._response = response
        self._loop = loop
        self._buffer = bytearray()

    def writable(self) -> bool:
        return True

    def write(self, data) -> int:  # type: ignore[override]
        self._buffer += data
        if len(self._buffer) >= ARCHIVE_CHUNK_BYTES:
            self.flush()
        return len(data)

    def flush(self) -> None:
        if not self._buffer:
            return
        chunk = bytes(self._buffer)
        self._buffer.clear()
        # Waiting for each piece to go out is what keeps the archive from
        # piling up in memory when the browser reads slower than it is made.
        asyncio.run_coroutine_threadsafe(self._response.write(chunk), self._loop).result()


# ----------------------------------------------------------------------
# The websocket


async def _websocket(request: web.Request) -> web.WebSocketResponse:
    websocket = web.WebSocketResponse(heartbeat=30)
    await websocket.prepare(request)
    app = request.app

    outbox: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    sender = asyncio.create_task(_send_all(websocket, outbox), name="voice-ui-send")
    unsubscribe: Callable[[], None] | None = None
    # asyncio holds only weak references to tasks, so these are kept until
    # done.
    answering: set[asyncio.Task[None]] = set()

    outbox.put_nowait(
        {
            "server_version": app[VERSION],
            "user_id": request.headers.get("X-Remote-User-Id"),
            "user_name": request.headers.get("X-Remote-User-Display-Name"),
            "requires_auth": False,
        }
    )

    try:
        async for message in websocket:
            if message.type != WSMsgType.TEXT:
                continue
            try:
                command = json.loads(message.data)
                message_id = str(command["message_id"])
                name = str(command["command"])
                args = command.get("args") or {}
                if not isinstance(args, dict):
                    raise TypeError("args is not an object")
            except (KeyError, TypeError, ValueError) as err:
                outbox.put_nowait(
                    {"message_id": None, "error_code": "invalid_message", "details": str(err)}
                )
                continue

            if name == "subscribe":
                if unsubscribe is not None:
                    unsubscribe()
                unsubscribe = _subscribe(
                    app[WAKE_DEBUG], app[SETTINGS], outbox, message_id, app[WAKE_EDITOR]
                )
                continue

            handler = COMMANDS.get(name)
            if handler is None:
                outbox.put_nowait(
                    {"message_id": message_id, "error_code": "unknown_command", "details": name}
                )
                continue
            task = asyncio.create_task(_answer(handler, app, args, message_id, outbox))
            answering.add(task)
            task.add_done_callback(answering.discard)
    finally:
        if unsubscribe is not None:
            unsubscribe()
        sender.cancel()
        await asyncio.gather(sender, return_exceptions=True)
    return websocket


def _subscribe(
    wake_debug: WakeDebug,
    settings: Settings | None,
    outbox: asyncio.Queue[dict[str, Any]],
    message_id: str,
    wake_editor: WakeEditor | None = None,
) -> Callable[[], None]:
    def pusher(prefix: str) -> Callable[[str, Any], None]:
        def push(event: str, data: Any) -> None:
            outbox.put_nowait(
                {"message_id": message_id, "event": f"{prefix}/{event}", "data": data}
            )

        return push

    outbox.put_nowait({"message_id": message_id, "result": {"subscribed": True}})
    push_debug = pusher("wake_debug")
    push_debug("state", wake_debug.state())
    push_debug("recordings", wake_debug.recordings())
    unsubscribes = [wake_debug.subscribe(push_debug)]
    if settings is not None:
        push_settings = pusher("settings")
        push_settings("state", settings.state())
        unsubscribes.append(settings.subscribe(push_settings))
    if wake_editor is not None:
        push_wake_words = pusher("wake_words")
        push_wake_words("state", wake_editor.state())
        unsubscribes.append(wake_editor.subscribe(push_wake_words))

    def unsubscribe() -> None:
        for each in unsubscribes:
            each()

    return unsubscribe


async def _answer(
    handler: Handler,
    app: web.Application,
    args: dict[str, Any],
    message_id: str,
    outbox: asyncio.Queue[dict[str, Any]],
) -> None:
    try:
        result = await handler(app, args)
    except WakeDebugError as err:
        outbox.put_nowait({"message_id": message_id, "error_code": err.code, "details": str(err)})
    except (KeyError, TypeError, ValueError) as err:
        outbox.put_nowait(
            {"message_id": message_id, "error_code": "invalid_args", "details": str(err)}
        )
    except Exception as err:  # pylint: disable=broad-except
        _LOGGER.exception("Command failed")
        outbox.put_nowait(
            {"message_id": message_id, "error_code": "internal_error", "details": str(err)}
        )
    else:
        outbox.put_nowait({"message_id": message_id, "result": result})


async def _send_all(websocket: web.WebSocketResponse, outbox: asyncio.Queue[dict[str, Any]]) -> None:
    while True:
        message = await outbox.get()
        if websocket.closed:
            return
        await websocket.send_json(message)


def _str(args: dict[str, Any], key: str) -> str:
    value = args[key]
    if not isinstance(value, str) or not value:
        raise ValueError(f"{key} must be a non-empty string")
    return value


async def _ping(app: web.Application, args: dict[str, Any]) -> str:
    return "pong"


async def _enable(app: web.Application, args: dict[str, Any]) -> dict[str, Any]:
    enabled = args["enabled"]
    if not isinstance(enabled, bool):
        raise TypeError("enabled must be true or false")
    return await app[WAKE_DEBUG].set_enabled(enabled)


def _ids(args: dict[str, Any]) -> list[str]:
    ids = args["ids"]
    if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
        raise TypeError("ids must be a list of strings")
    return ids


async def _tag(app: web.Application, args: dict[str, Any]) -> list[dict[str, Any]]:
    tag = args.get("tag")
    if (tag is not None) and not isinstance(tag, str):
        raise TypeError("tag must be a string or null")
    return await app[WAKE_DEBUG].tag(_ids(args), tag)


async def _delete(app: web.Application, args: dict[str, Any]) -> list[str]:
    return await app[WAKE_DEBUG].delete(_ids(args))


async def _clear(app: web.Application, args: dict[str, Any]) -> list[str]:
    return await app[WAKE_DEBUG].clear()


async def _suggest(app: web.Application, args: dict[str, Any]) -> list[dict[str, Any]]:
    """Per wake word, what its tagged recordings would have come to at each
    sensitivity, and the one to use (``wake_debug.suggest_sensitivity``)."""
    settings = app[SETTINGS]
    if settings is None:
        raise KeyError("this app has no settings")
    return suggest_sensitivity(
        app[WAKE_DEBUG].recordings(tagged_only=True), settings.verifier
    )


async def _sensitivity(app: web.Application, args: dict[str, Any]) -> dict[str, Any]:
    """The app's sensitivity; with ``wake_word``, that wake word's own, where
    a null sensitivity gives it the app's again."""
    settings = app[SETTINGS]
    if settings is None:
        raise KeyError("this app has no settings")
    if args.get("wake_word") is None:
        return await settings.set_sensitivity(_str(args, "sensitivity"))
    sensitivity = args.get("sensitivity")
    if sensitivity is not None and not isinstance(sensitivity, str):
        raise TypeError("sensitivity must be a string or null")
    return await settings.set_sensitivity(sensitivity, _str(args, "wake_word"))


def _editor(app: web.Application) -> WakeEditor:
    editor = app[WAKE_EDITOR]
    if editor is None:
        raise KeyError("this app cannot edit its wake words")
    return editor


async def _lookup(app: web.Application, args: dict[str, Any]) -> list[dict[str, Any]]:
    editor = _editor(app)
    return await asyncio.to_thread(
        editor.lookup, _str(args, "wake_word"), _str(args, "phrase")
    )


async def _check_phonemes(app: web.Application, args: dict[str, Any]) -> str:
    editor = _editor(app)
    return await asyncio.to_thread(
        editor.check_phonemes, _str(args, "wake_word"), _str(args, "phonemes")
    )


async def _set_wake_word(app: web.Application, args: dict[str, Any]) -> dict[str, Any]:
    edit = args.get("edit") or {}
    if not isinstance(edit, dict):
        raise TypeError("edit must be an object")
    return await _editor(app).set(_str(args, "wake_word"), edit)


async def _reset_wake_word(app: web.Application, args: dict[str, Any]) -> dict[str, Any]:
    return await _editor(app).reset(_str(args, "wake_word"))


COMMANDS: dict[str, Handler] = {
    "ping": _ping,
    "wake_debug/enable": _enable,
    "wake_debug/tag": _tag,
    "wake_debug/delete": _delete,
    "wake_debug/clear": _clear,
    "wake_debug/suggest": _suggest,
    "settings/sensitivity": _sensitivity,
    "wake_words/lookup": _lookup,
    "wake_words/check_phonemes": _check_phonemes,
    "wake_words/set": _set_wake_word,
    "wake_words/reset": _reset_wake_word,
}
