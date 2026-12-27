"""Run the app.

There is nothing to configure here: the port is fixed, the verifier is
whichever one finds its models, and what Home Assistant needs to know it asks
for. The one choice left to a person, the sensitivity, is made on the app's
page (``settings.py``).
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import tempfile
import time
from pathlib import Path

# Since 1.29, the onnxruntime this app bundles sends telemetry to
# mobile.events.data.microsoft.com by default on Linux. This app sends
# nothing to anyone, and an add-on's operator cannot set environment
# variables, so the opt-out goes here, before anything in this process can
# import onnxruntime.
os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")

from aiohttp import web

from . import NAME, __version__, cpu, vad, wake_edits
from .downloads import default_models_dir, ensure_model
from .mdns import Advertiser
from .server import build_app
from .settings import FILE as SETTINGS_FILE
from .settings import Settings
from .verify import SPLIT_PLACED, SPLITS, Verifier, load_verifier
from .wake_debug import FOLDER as WAKE_DEBUG_FOLDER
from .wake_debug import WakeDebug

_LOGGER = logging.getLogger(__name__)

DEFAULT_PORT = 10900

_DIR = Path(__file__).parent.parent
_FRONTEND = _DIR / "frontend"
"""The built page: copied here in the image, built here by ``pnpm build``
(``frontend/dist``) in a checkout."""


def _default_data_dir() -> Path:
    """The Supervisor's ``/data``, which survives updates."""
    data = Path("/data")
    return data if data.is_dir() else _DIR / "var"


def _ensure_temp_dir(data_dir: Path) -> None:
    """Every decode goes through a temporary WAV file. On a read-only root
    with nothing mounted at /tmp there is nowhere for it, so the data
    directory, which has to be writable anyway, lends a folder."""
    try:
        tempfile.gettempdir()
        return
    except FileNotFoundError:
        pass
    folder = data_dir / "tmp"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryFile(dir=folder):
            pass
    except OSError as err:
        _LOGGER.error(
            "No writable temporary folder, and none in %s either (%s): wake words"
            " cannot be checked. Mount a tmpfs at /tmp.",
            data_dir,
            err,
        )
        return
    tempfile.tempdir = str(folder)
    _LOGGER.warning("No writable temporary folder; using %s", folder)


def _frontend_dir() -> Path | None:
    for folder in (_FRONTEND / "dist", _FRONTEND):
        if (folder / "index.html").is_file():
            return folder
    return None


def main() -> None:
    parser = argparse.ArgumentParser(prog="voice")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument(
        "--wake-config",
        default=str(_DIR / "wake.yaml"),
        help="Wake word verifier configuration",
    )
    parser.add_argument(
        "--train-dir",
        help="Where wake word decoding graphs are built (default: beside the config)",
    )
    parser.add_argument(
        "--split",
        choices=SPLITS,
        default=SPLIT_PLACED,
        help=(
            "Which boundary to send back for speech-to-text to start at: "
            "placed (default) where Parakeet's CTC head ends the wake phrase, "
            "kaldi where the Kaldi decode aligned its end, none the "
            "satellite's own"
        ),
    )
    parser.add_argument(
        "--models-dir",
        help=(
            "Where Parakeet's CTC model is downloaded to (default: /data/models"
            " in the app, var/models beside it otherwise)"
        ),
    )
    parser.add_argument(
        "--no-ctc",
        action="store_true",
        help="Verify with Kaldi alone: no second opinion, no CTC download",
    )
    parser.add_argument(
        "--build-graphs",
        action="store_true",
        help=(
            "Build the decoding graphs for every configured wake word and"
            " exit. The image is built this way so that it can ship without"
            " the trainer"
        ),
    )
    parser.add_argument(
        "--no-mdns",
        action="store_true",
        help=(
            "Do not advertise on the local network. An app installed by the"
            " Supervisor is found through it instead"
        ),
    )
    parser.add_argument(
        "--data-dir",
        help=(
            "Where debug mode keeps wake word audio (default: /data in the"
            " app, var/ beside it otherwise)"
        ),
    )
    parser.add_argument(
        "--ui-port",
        type=int,
        help=(
            "Serve the app's page on this port (the app's ingress port). Off"
            " unless given: without ingress in front of it, whoever reaches"
            " the port can use it"
        ),
    )
    parser.add_argument(
        "--ui-trusted-proxy",
        help=(
            "Refuse the page to anything but this address (the Supervisor's"
            " ingress proxy)"
        ),
    )
    parser.add_argument(
        "--pause-seconds",
        type=float,
        default=1.5,
        help=(
            "Tell Home Assistant the app is waiting for the command when"
            " nobody has spoken this long after an accepted wake word, so that"
            " it can ask for it (default: 1.5; 0 never tells it)"
        ),
    )
    parser.add_argument("--debug", action="store_true")
    parser.add_argument(
        "--prepared-wake-dir",
        type=Path,
        help="Local prepared catalog packages and active.json, reloaded on SIGHUP",
    )
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    if missing := cpu.missing_x86_64_v2():
        _LOGGER.warning(
            "This CPU does not support x86-64-v2 (missing: %s). This version "
            "still runs on it, but a future version will not. If Home "
            "Assistant runs in a virtual machine, change its CPU type to "
            "'host' (in Proxmox: Hardware > Processors > Type).",
            " ".join(missing),
        )

    asyncio.run(_run(args))


async def _run(args: argparse.Namespace) -> None:
    data_dir = Path(args.data_dir) if args.data_dir else _default_data_dir()
    _ensure_temp_dir(data_dir)
    verifier = load_verifier(
        Path(args.wake_config) if args.wake_config else None,
        Path(args.train_dir) if args.train_dir else None,
        split=args.split,
        # The image's graphs are built as wake.yaml has them, never edited.
        edits_dir=None if args.build_graphs else data_dir,
    )
    try:
        await verifier.start()
    except Exception:  # pylint: disable=broad-except
        # Better to serve an app that verifies nothing than to leave Home
        # Assistant waiting on a container that restarts forever.
        _LOGGER.exception("Verifier failed to start; nothing will be verified")
        from .verify import NoVerifier

        verifier = NoVerifier()

    words = ", ".join(w.id for w in verifier.wake_words)
    _LOGGER.info("Verifying: %s", words or "(nothing)")

    if args.build_graphs:
        # start() built them on the way past; nothing else here is wanted.
        await verifier.stop()
        if not words:
            raise SystemExit("No wake words were built")
        return

    began = time.monotonic()
    vad.preload()
    _LOGGER.debug("Detectors ready in %.0f ms", (time.monotonic() - began) * 1000)

    wake_config = Path(args.wake_config) if args.wake_config else None
    settings = Settings(data_dir / SETTINGS_FILE, verifier)
    await asyncio.to_thread(settings.load)

    def about() -> dict:
        return {
            "name": NAME,
            "version": __version__,
            "verifier": verifier.describe(),
            "wake_words": [w.to_json() for w in verifier.wake_words],
        }

    wake_debug = WakeDebug(
        data_dir / WAKE_DEBUG_FOLDER,
        about=about,
        # With a person's edits to it, from the Settings page, when there
        # are any: the recordings were checked with both.
        config_files=(
            [wake_config, data_dir / wake_edits.FILE] if wake_config is not None else []
        ),
    )
    await asyncio.to_thread(wake_debug.load)

    catalog = None
    if args.prepared_wake_dir is not None:
        from .prepared_catalog import PreparedCatalog
        from .wake_kaldi import KaldiVerifier

        if isinstance(verifier, KaldiVerifier):
            catalog = PreparedCatalog(verifier, args.prepared_wake_dir)
        else:
            _LOGGER.warning("Prepared wake words need a running Kaldi verifier")

    app = build_app(
        verifier,
        NAME,
        __version__,
        wake_debug=wake_debug,
        pause_seconds=args.pause_seconds if args.pause_seconds > 0 else None,
        prepared_catalog=catalog.loaded_digests if catalog is not None else None,
    )
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.TCPSite(runner, args.host, args.port)
    await site.start()
    _LOGGER.info("%s %s listening on %s:%s", NAME, __version__, args.host, args.port)

    ui_runner = None
    if args.ui_port:
        from .ui.server import build_ui_app

        frontend = _frontend_dir()
        if frontend is None:
            _LOGGER.warning("The page is not built (%s)", _FRONTEND)
        ui_runner = web.AppRunner(
            build_ui_app(
                wake_debug,
                frontend,
                __version__,
                args.ui_trusted_proxy,
                settings=settings,
                wake_editor=_wake_editor(verifier),
            ),
            access_log=None,
        )
        await ui_runner.setup()
        await web.TCPSite(ui_runner, args.host, args.ui_port).start()
        _LOGGER.info("Page on %s:%s", args.host, args.ui_port)

    advertiser = None
    if not args.no_mdns:
        advertiser = Advertiser(args.port)
        await advertiser.start()

    # Served from the start: until the model is downloaded and loaded,
    # wake words are verified with Kaldi alone.
    ctc_task = None
    if verifier.wake_words and not args.no_ctc:
        models_dir = Path(args.models_dir) if args.models_dir else default_models_dir(_DIR)
        ctc_task = asyncio.create_task(_attach_ctc(verifier, models_dir), name="voice-ctc")

    try:
        await asyncio.Event().wait()
    finally:
        if catalog is not None:
            await catalog.stop()
        if ctc_task is not None:
            ctc_task.cancel()
        if advertiser is not None:
            await advertiser.stop()
        if ui_runner is not None:
            await ui_runner.cleanup()
        await runner.cleanup()
        await wake_debug.stop()
        await verifier.stop()


def _wake_editor(verifier: Verifier):
    """The page's wake word editor, for a verifier that has wake words to
    edit."""
    from .wake_kaldi import KaldiVerifier

    if not isinstance(verifier, KaldiVerifier) or not verifier.wake_words:
        return None
    from .wake_editor import WakeEditor

    return WakeEditor(verifier)


async def _attach_ctc(verifier: Verifier, models_dir: Path) -> None:
    """Download Parakeet's CTC model if it is not there, and hand it over."""
    folder = await ensure_model(models_dir)
    try:
        from .ctc_wake import CtcWake

        began = time.monotonic()
        ctc = await asyncio.to_thread(
            CtcWake.load, folder, [w.id for w in verifier.wake_words]
        )
    except Exception:  # pylint: disable=broad-except
        _LOGGER.exception("Cannot load %s; verifying with Kaldi alone", folder)
        return
    # Edited wake words' graphs are built as it is attached.
    await asyncio.to_thread(verifier.attach_ctc, ctc)
    _LOGGER.info(
        "Second opinion and placement ready (%.1f s)", time.monotonic() - began
    )


if __name__ == "__main__":
    main()
