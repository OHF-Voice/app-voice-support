"""Verifying a wake word with the vendored Kaldi decoder.

The detector on the device is a small streaming classifier. This re-decodes
the window it fired on against explicit grammars -- the wake phrase, free
background speech, the phrase minus its last word, and the phrase's known
confusables -- and accepts only when the phrase beats background on its
prefix and on its last word, and no confusable beats it by much. Those are
three separate decisions, and they fail separately: "okay now" loses on the
last word, "okay naruto" loses on the confusable margin.

The same decode aligns the phrase, so it also says where the wake word ends.
That is a better boundary for speech-to-text than the detection itself,
which is only where a threshold was crossed; Parakeet's CTC head, once it is
loaded (``ctc_wake``), places it better still, and gives a second opinion on
a refusal (`prefix` or `last`, and for some wake words `confusable`), and for
some wake words on an acceptance too (the veto).

What Parakeet reads does not depend on Kaldi's answer -- the second opinion's
window ends at the detection, and placement reads from a fixed distance
before it -- so its encoder runs beside the Kaldi decode rather than after it,
and only the scoring waits for the verdict. On a Home Assistant Green that
took an accepted wake word from a median 999 ms to 752 ms, and one refused
then overturned from 1334 ms to 827 ms. Work the verdict turns out not to
need is dropped if it has not started.

The decoding itself is vendored in ``kaldi/`` rather than depended on. What
this module adds is the app's shape around it: the graphs and the resident
decoders brought up once at startup, the retry, the second opinion and the
boundary.

A detector that fires before the speaker has finished leaves the last
phoneme outside the window, and the thresholds are then applied to a truncated phrase. When
the alignment puts the end of the phrase hard against the end of the window,
that is what happened, and the fix is to slide the window forward over audio
from after the detection. The experimental app measured this both ways
across four speakers: sliding always cost two of them (-1.4 and -2.8 points)
what it gained the one being truncated, while sliding only on a pinned split
gained +3.8 and +0.7 and took nothing from anyone. So the window grows only
when the alignment asks for it, and the app waits for that much more of the
run to arrive rather than asking Home Assistant for it.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import shutil
import tempfile
import time
import wave
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import wake_edits
from .wake_edits import WakeEdit, kaldi_edits
from .kaldi import (
    ConfigError,
    PreparedModel,
    WakeWordConfig,
    build_signature,
    ResidentDecoder,
    ServiceConfig,
    SharedDecoder,
    SpeechTools,
    Verifier as KaldiDecode,
    VerifyResult,
    load_config,
    maybe_start_decoder,
    maybe_start_shared_decoder,
    prepare_model,
    train_wake_word,
)
from .protocol import (
    SAMPLE_CHANNELS,
    SAMPLE_RATE,
    SAMPLE_WIDTH,
    WakeWordInfo,
    bytes_to_ms,
    ms_to_bytes,
)
from .verify import (
    SPLIT_KALDI,
    SPLIT_NONE,
    SPLIT_PLACED,
    UNKNOWN_WAKE_WORD,
    MoreAudio,
    Verdict,
    Verifier,
    VerifyRequest,
)

from .ctc_wake import KALDI_LEAD, PLACE_BEFORE_SECONDS

if TYPE_CHECKING:
    from .ctc_wake import CtcWake, Encoded
    from .wake_ratio import RatioVerdict

_LOGGER = logging.getLogger(__name__)

TAIL_MS = 300
"""How far the window slides when the wake phrase ran off its end, and how
far past the detection the end of the phrase is looked for."""

SECOND_LOOK_BY = 0.8
"""A refusal is looked at again (``ctc_wake.WakeWordCtc.second_look``) only
if it came within this many seconds of the run reaching the app. Home
Assistant accepts a detection it has no verdict for after 2 s, so a refusal
that comes late is a false wake, and the second look is one more decode: on a
Home Assistant Green 0.5 s, 0.75 s at most, beside the encoder. There a lone
satellite's first refusal comes in a median 0.62 s and nine in ten within
0.9 s. A machine too slow for that, a busy one, and a satellite that waited
its turn behind a clearer one have a first refusal that comes later, and
theirs stands."""

EDGE_SECONDS = 0.03
"""The alignment is "at the end" of the window within this much of it."""

RATIO_WINDOW_MS = 1500
"""The second opinion's window, ending where Kaldi's did: the pre-roll it
was calibrated on."""

DECODES_KEPT = 16
"""Windows whose decodes are remembered, for a verifier asked again once more
audio has arrived."""

ENCODINGS_KEPT = 8
"""Slices whose Parakeet encodings are remembered, for the same reason."""

OPINION = "Parakeet second opinion"
PLACEMENT = "Parakeet boundary placement"

VETOED = "vetoed"
"""Why a wake word Kaldi accepted was refused: Parakeet's score for it was
far above its threshold (``ctc_wake.WakeWordCtc.veto``)."""

OVERTURNED_BEFORE_DETECTION = 0.3
"""The furthest before the detection, in seconds, that speech-to-text starts
after a refusal the second opinion overturned. Kaldi's end of the phrase is
then from the alignment it refused, which can end inside the wake word, and
speech-to-text heard "Abu," before the command. 0.2 s keeps as many
commands intact but loses more first words (README, "Where the command
begins")."""

BYTE_RATE = SAMPLE_RATE * SAMPLE_WIDTH

class KaldiVerifier(Verifier):
    """The vendored decoder, with one decode per configured wake word.

    Everything is brought up at startup -- the tools checked, the acoustic
    model prepared, a graph built or found in the cache for each wake word,
    and a resident decoder started for it -- so the first wake word of the
    day costs what the rest do, and ``/info`` is true as soon as it answers.
    """

    def __init__(
        self,
        config_path: Path,
        train_dir: Path | None = None,
        split: str = SPLIT_PLACED,
        edits_dir: Path | None = None,
    ) -> None:
        self.config_path = Path(config_path)
        self.split = split
        self.base_config: ServiceConfig = load_config(self.config_path)
        """The wake words as the file has them, before anyone's edits."""
        self.edits_dir = Path(edits_dir) if edits_dir is not None else None
        """Where a person's edits to the wake words (``wake_edits.FILE``) and
        the graphs built for them (``wake_edits.TRAIN_FOLDER``) are kept:
        None for none."""
        self.edits: dict[str, WakeEdit] = (
            wake_edits.read(self.edits_dir / wake_edits.FILE) if self.edits_dir else {}
        )
        self.edit_errors: dict[str, str] = {}
        """Why a saved edit was not applied, by wake word."""
        self.config: ServiceConfig = (
            load_config(self.config_path, kaldi_edits(self.edits), self.edit_errors)
            if kaldi_edits(self.edits)
            else self.base_config
        )
        for wake_id, error in self.edit_errors.items():
            _LOGGER.error("Edit of %s not applied: %s", wake_id, error)
        if train_dir is not None:
            # Graphs are cached build output, not configuration: in the app
            # they belong in /data, which survives an update, and not in the
            # image beside the config that named them.
            self.base_config.train_dir = Path(train_dir)
            self.config.train_dir = Path(train_dir)
        self._models: dict[str, PreparedModel] = {}
        self._tools: SpeechTools | None = None
        self._editing = asyncio.Lock()
        self._building: set[str] = set()
        """Wake words whose edit is being built."""
        self._edit_listeners: list[Callable[[], None]] = []
        self._decodes: dict[str, KaldiDecode] = {}
        self._pools: list[ResidentDecoder] = []
        self._shared: list[SharedDecoder] = []
        self._decoding: set[asyncio.Task[VerifyResult]] = set()
        self._decoded: dict[tuple[str, bytes], VerifyResult] = {}
        self._in_flight: dict[tuple[str, bytes], asyncio.Task[VerifyResult]] = {}
        self._encodings: dict[tuple[str, bytes], asyncio.Task[Encoded]] = {}
        self.ctc: CtcWake | None = None
        """Parakeet's CTC head, once it is downloaded and loaded."""

    @property
    def wake_words(self) -> list[WakeWordInfo]:
        return [
            WakeWordInfo(id=wake_id, phrase=wake.phrase_text)
            for wake_id, wake in self.config.wake_words.items()
            if wake_id in self._decodes
        ]

    def knows(self, wake_word: str) -> bool:
        """Use the same lookup here and when verifying a candidate."""
        wake = self.config.resolve(wake_word)
        return wake is not None and wake.id in self._decodes

    async def start(self) -> None:
        tools = self._tools = SpeechTools.from_dir(self.config.tools_dir)
        self._models = {
            model_id: prepare_model(
                model_id, model_config.directory, self.config.train_dir
            )
            for model_id, model_config in self.config.models.items()
        }

        graph_dirs: dict[str, Path] = {}
        for wake_id, wake_word in list(self.config.wake_words.items()):
            try:
                graph_dirs[wake_id] = await self._train(wake_word)
            except Exception as err:  # pylint: disable=broad-except
                base = self.base_config.wake_words[wake_id]
                if wake_word is base:
                    raise
                # Better the wake word as shipped than none at all.
                _LOGGER.exception("Edit of %s not applied: its graphs failed", wake_id)
                self.edit_errors[wake_id] = f"Its graphs could not be built: {err}"
                _use_wake_word(self.config, base)
                graph_dirs[wake_id] = await self._train(base)

        self._decodes, self._pools, self._shared = await self._decoders(
            self.config, graph_dirs, tools
        )

    async def _train(self, wake_word: WakeWordConfig) -> Path:
        """Build the graphs for ``wake_word``, or find them built.

        As the file has it, they are the ones the image was built with. As
        someone edited it, they go under the edits folder, a folder per
        build: a decoder still running on the graphs the edit replaces is
        not left reading files rebuilt under it."""
        assert self._tools is not None
        model = self._models[wake_word.model]
        if not self._edited(wake_word):
            return await train_wake_word(wake_word, model, self.config.train_dir, self._tools)
        assert self.edits_dir is not None
        root = self.edits_dir / wake_edits.TRAIN_FOLDER / build_signature(wake_word)[:16]
        return await train_wake_word(wake_word, model, root, self._tools)

    def _edited(self, wake_word: WakeWordConfig) -> bool:
        base = self.base_config.wake_words.get(wake_word.id)
        if wake_word is base:
            return False
        return base is None or build_signature(wake_word) != build_signature(base)

    async def _decoders(
        self, config: ServiceConfig, graph_dirs: dict[str, Path], tools: SpeechTools
    ) -> tuple[dict[str, KaldiDecode], list[ResidentDecoder], list[SharedDecoder]]:
        """Decoders for every wake word of ``config``, started."""
        models = self._models
        decodes: dict[str, KaldiDecode] = {}
        pools: list[ResidentDecoder] = []
        shared_pools: list[SharedDecoder] = []

        # One set of decoders for every wake word, where the models allow it:
        # the acoustic model is nearly all of what a decoder costs resident,
        # and it is the same one for all of them. The set is one process per
        # decoder group (pool.SharedDecoder). Wake words from different
        # models keep their own, since the model is what is being shared.
        shared: dict[str, SharedDecoder] = {}
        if config.resident_decoders:
            by_model: dict[str, dict[str, Path]] = {}
            for wake_id, wake_word in config.wake_words.items():
                by_model.setdefault(wake_word.model, {})[wake_id] = graph_dirs[
                    wake_id
                ]
            for model_id, dirs in by_model.items():
                pool = await maybe_start_shared_decoder(
                    None, models[model_id], dirs, tools, config.decoder
                )
                if pool is not None:
                    shared_pools.append(pool)
                    shared.update(dict.fromkeys(dirs, pool))

        # Released images can omit the command-line decoder tools. In that
        # case a phrase whose resident decoder failed cannot be verified.
        subprocess_available = all(
            shutil.which(program, path=tools.extended_env["PATH"]) is not None
            for program in (
                "online2-wav-nnet3-latgen-faster",
                "lattice-1best",
                "lattice-align-words",
                "lattice-best-path",
                "nbest-to-ctm",
            )
        )
        for wake_id, wake_word in config.wake_words.items():
            model = models[wake_word.model]
            graph_dir = graph_dirs[wake_id]
            pool: object | None = None
            if wake_id in shared:
                pool = shared[wake_id].view(wake_id)
            elif config.resident_decoders:
                # Without the daemon every decode spawns a Kaldi process
                # instead, which works and is slower: on one window of
                # "okay nabu", 42 ms against roughly 200 ms.
                pool = await maybe_start_decoder(
                    None, model, graph_dir, tools, config.decoder
                )
                if pool is not None:
                    pools.append(pool)
            if pool is None and not subprocess_available:
                _LOGGER.warning("No available Kaldi decoder for %s", wake_id)
                continue
            decodes[wake_id] = KaldiDecode(
                wake_word, model, graph_dir, tools, pool, config.decoder
            )
            _LOGGER.debug("Ready to verify %s", wake_id)
        return decodes, pools, shared_pools

    async def stop(self) -> None:
        pools, self._pools = self._pools, []
        shared, self._shared = self._shared, []
        self._decodes = {}
        await asyncio.gather(
            *(pool.stop() for pool in (*pools, *shared)), return_exceptions=True
        )

    # -- Edits from the page ------------------------------------------------

    @property
    def editable(self) -> bool:
        """Whether wake words can be edited here: somewhere to keep the
        edits, and the tools to build their graphs with."""
        return (
            self.edits_dir is not None
            and self._tools is not None
            and self._tools.can_build_graphs()
        )

    def building(self, wake_id: str) -> bool:
        return wake_id in self._building

    def subscribe_edits(self, listener: Callable[[], None]) -> Callable[[], None]:
        """Call ``listener()`` whenever an edit starts building or is in."""
        self._edit_listeners.append(listener)

        def unsubscribe() -> None:
            if listener in self._edit_listeners:
                self._edit_listeners.remove(listener)

        return unsubscribe

    def _edits_changed(self) -> None:
        for listener in list(self._edit_listeners):
            listener()

    async def apply_edit(self, wake_id: str, edit: WakeEdit | None) -> None:
        """Verify ``wake_id`` with ``edit`` from now on (None, or an empty
        edit: as the file has it), and keep it for the next start.

        The wake word's graphs are built, and a decoder started on them,
        while the current one goes on verifying; the change is made only
        once that has worked, and only then saved. An edit of Parakeet's
        words alone builds no graphs of Kaldi's. A ``ConfigError`` says
        what in the edit cannot be.
        """
        if wake_id not in self.base_config.wake_words:
            raise KeyError(wake_id)
        if not self.editable:
            raise RuntimeError("wake words cannot be edited in this install")
        assert self.edits_dir is not None and self._tools is not None

        async with self._editing:
            edits = dict(self.edits)
            if edit is None or edit.empty:
                edits.pop(wake_id, None)
            else:
                edits[wake_id] = edit
            errors: dict[str, str] = {}
            config = await asyncio.to_thread(
                load_config, self.config_path, kaldi_edits(edits), errors
            )
            if wake_id in errors:
                raise ConfigError(errors[wake_id])
            config.train_dir = self.config.train_dir

            if self._same_graphs(config):
                self._building.add(wake_id)
                self._edits_changed()
                try:
                    await asyncio.to_thread(
                        wake_edits.write, self.edits_dir / wake_edits.FILE, edits
                    )
                    self.edits = edits
                    self.edit_errors = errors
                    await asyncio.to_thread(self._sync_ctc)
                finally:
                    self._building.discard(wake_id)
                _LOGGER.info(
                    "%s %s", wake_id, "edited" if wake_id in edits else "back as shipped"
                )
                self._edits_changed()
                return

            self._building.add(wake_id)
            self._edits_changed()
            try:
                graph_dirs = {}
                for other_id, wake_word in config.wake_words.items():
                    graph_dirs[other_id] = await self._train(wake_word)
                decodes, pools, shared = await self._decoders(config, graph_dirs, self._tools)
                if wake_id not in decodes:
                    await _stop_all(pools, shared)
                    raise RuntimeError(f"no decoder could be started for {wake_id}")
                try:
                    await asyncio.to_thread(
                        wake_edits.write, self.edits_dir / wake_edits.FILE, edits
                    )
                except BaseException:
                    await _stop_all(pools, shared)
                    raise
            finally:
                self._building.discard(wake_id)

            old_pools, old_shared = self._pools, self._shared
            in_flight = set(self._decoding)
            self.config = config
            self._decodes, self._pools, self._shared = decodes, pools, shared
            self.edits = edits
            self.edit_errors = errors
            # What the old graphs decided is not what these would.
            self._decoded.clear()
            self._in_flight.clear()
            await asyncio.to_thread(self._sync_ctc)
            _LOGGER.info(
                "%s %s", wake_id, "edited" if wake_id in edits else "back as shipped"
            )
            self._edits_changed()

        # The old decoders finish what they were given first: a resident
        # decoder stopped halfway through a request leaves it unanswered.
        if in_flight:
            await asyncio.wait(in_flight, timeout=30)
        await _stop_all(old_pools, old_shared)
        await asyncio.to_thread(self._clean_edited_graphs, set(graph_dirs.values()))

    def _clean_edited_graphs(self, in_use: set[Path]) -> None:
        """Remove the builds of edits no wake word uses any more."""
        if self.edits_dir is None:
            return
        root = self.edits_dir / wake_edits.TRAIN_FOLDER
        if not root.is_dir():
            return
        keep = {
            path.resolve().relative_to(root.resolve()).parts[0]
            for path in in_use
            if path.resolve().is_relative_to(root.resolve())
        }
        for build in root.iterdir():
            if build.name not in keep:
                shutil.rmtree(build, ignore_errors=True)

    def _same_graphs(self, config: ServiceConfig) -> bool:
        """Whether ``config`` builds every wake word's graphs as the
        running one does."""
        running = self.config.wake_words
        return set(config.wake_words) == set(running) and all(
            build_signature(wake_word) == build_signature(running[wake_id])
            for wake_id, wake_word in config.wake_words.items()
        )

    def _sync_ctc(self, ctc: CtcWake | None = None) -> None:
        """Parakeet's spellings and rivals for every wake word, as people
        edited them. Blocking: a changed wake word's graphs are rebuilt."""
        ctc = ctc or self.ctc
        if ctc is None:
            return
        for wake_id in self.base_config.wake_words:
            edit = self.edits.get(wake_id) or WakeEdit()
            ctc.edit(wake_id, edit.spellings, edit.rivals)

    async def verify(
        self, request: VerifyRequest, pcm: bytes, final: bool
    ) -> Verdict | MoreAudio:
        wake = self.config.resolve(request.wake_word_phrase)
        if wake is None or wake.id not in self._decodes:
            # Home Assistant asked about a wake word /info never offered.
            return Verdict(accepted=True, reason=UNKNOWN_WAKE_WORD)

        start, end = self._window(request, len(pcm))
        tail = ms_to_bytes(TAIL_MS)
        ctc = self.ctc if (self.ctc is not None and self.ctc.knows(wake.id)) else None
        may_place = ctc is not None and self.split == SPLIT_PLACED
        has_tail = len(pcm) >= end + tail or final

        # Parakeet's encoder, beside the decode rather than after it: the
        # second opinion's window now, placement's once the audio past the
        # detection is in. Whether either is needed is Kaldi's to say. For a
        # wake word whose refusals are looked at again, placement's encoding
        # is the later window's second opinion as well (_opinion).
        speculative: list[asyncio.Task[Encoded]] = []
        if ctc is not None:
            if opinion_pcm := self._opinion_pcm(pcm, end):
                speculative.append(self._encode(ctc, OPINION, opinion_pcm))
            if has_tail and (may_place or ctc.looks_again(wake.id)):
                speculative.append(self._encode(ctc, PLACEMENT, self._placement_pcm(pcm, end)))

        decoding = self._background(self._decode(wake.id, pcm[start:end]))
        if may_place and not has_tail:
            # Placement will need the audio past the detection. If Kaldi has
            # not answered by the time it should be here, fetch it now, so
            # that placement's encoder starts while the decode is running.
            missing_ms = TAIL_MS - bytes_to_ms(len(pcm) - end)
            done, _ = await asyncio.wait({decoding}, timeout=max(0, missing_ms) / 1000)
            if not done:
                return MoreAudio(ms=missing_ms)

        try:
            verdict = await self._judged(
                wake.id, pcm, final, start, end, await asyncio.shield(decoding), ctc, request
            )
        except BaseException:
            self._drop(speculative)
            raise
        if isinstance(verdict, Verdict):
            self._drop(speculative)
        return verdict

    async def _judged(
        self,
        wake_id: str,
        pcm: bytes,
        final: bool,
        start: int,
        end: int,
        result: VerifyResult,
        ctc: CtcWake | None,
        request: VerifyRequest | None = None,
    ) -> Verdict | MoreAudio:
        """The verdict, once Kaldi has decoded the window."""
        tail = ms_to_bytes(TAIL_MS)
        if result.error is not None:
            return self._unverified(result)
        if ctc is not None and ctc.looks_again(wake_id):
            return await self._looked_twice(
                wake_id, pcm, final, start, end, result, ctc, request
            )
        offset = start
        if (not result.accepted) and self._ran_into_edge(result, end - start):
            # The phrase ended at the edge of the window, which means the
            # detector fired before the speaker had finished and the
            # thresholds were applied to a phrase that had not finished
            # inside it. Slide the window forward over audio from after the
            # detection.
            if len(pcm) < end + tail and not final:
                return MoreAudio(ms=TAIL_MS - bytes_to_ms(len(pcm) - end))
            # A satellite that stopped streaming is judged on what there is.
            if len(pcm) >= end + tail:
                retry = await self._decode(wake_id, pcm[start + tail : end + tail])
                if (retry.error is None) and (retry.accepted or (retry.split is not None)):
                    result, offset = retry, start + tail
        return await self._settled(wake_id, pcm, final, start, end, result, offset, ctc)

    async def _looked_twice(
        self,
        wake_id: str,
        pcm: bytes,
        final: bool,
        start: int,
        end: int,
        result: VerifyResult,
        ctc: CtcWake,
        request: VerifyRequest | None,
    ) -> Verdict | MoreAudio:
        """The verdict for a wake word whose refusals are looked at again
        (``ctc_wake.WakeWordCtc.second_look``): Kaldi and Parakeet on the
        window ending at the detection, and if they refuse it, both again on
        the window ``TAIL_MS`` later. Either acceptance wakes.

        Unlike the slide above, the later window does not replace the first
        before Parakeet is asked, and it is not kept for phrases against the
        window's edge: sliding whenever Kaldi refused took wake words away
        that Parakeet would have overturned on the first window.

        Home Assistant accepts a detection it has no verdict for after 2 s,
        so a refusal that comes late is a false wake, and Parakeet's encoder
        takes one slice at a time, about a third of a second each on a Home
        Assistant Green. The later window therefore costs no encoding of its
        own: its second opinion is read from placement's (_opinion), which
        has been under way since the audio past the detection came in. What
        the second look adds is one decode. A first refusal that came too
        late for that stands (``SECOND_LOOK_BY``), and so does one that
        another satellite's run is waiting on: on a Green that run would have
        its own verdict 0.5 s later, close to the 2 s. Neither holds for a
        phrase against the window's edge, which the slide above has always
        decoded again: that takes no longer than it did.
        """
        tail = ms_to_bytes(TAIL_MS)
        first = await self._settled(wake_id, pcm, final, start, end, result, start, ctc)
        if isinstance(first, MoreAudio) or first.accepted:
            return first
        slid = (not result.accepted) and self._ran_into_edge(result, end - start)
        if request is not None and not slid:
            if request.held_up is not None and (others := request.held_up()) > 0:
                first.detail["no_second_look"] = f"{others} more waiting"
                return first
            if request.arrived is not None:
                waited = time.monotonic() - request.arrived
                if waited > SECOND_LOOK_BY:
                    first.detail["no_second_look"] = f"refused after {round(waited * 1000)} ms"
                    return first
        if len(pcm) < end + tail:
            if not final:
                return MoreAudio(ms=TAIL_MS - bytes_to_ms(len(pcm) - end))
            # A satellite that stopped streaming is judged on what there is.
            first.detail["no_second_look"] = "no more audio"
            return first
        retry = await self._decode(wake_id, pcm[start + tail : end + tail])
        if retry.error is not None:
            first.detail["no_second_look"] = "decode failed"
            return first
        second = await self._settled(
            wake_id, pcm, final, start, end, retry, start + tail, ctc
        )
        if isinstance(second, MoreAudio):
            return second
        # Both looks are kept, the one not reported in brief: what each
        # would have been at another sensitivity is worked out from them
        # (``CtcWake.judged_at``).
        if not (second.accepted or retry.split is not None):
            # Nothing in the later window to report: the first refusal stands.
            first.detail["second_look"] = self._look(second)
            return first
        second.detail["first_look"] = self._look(first)
        return second

    @staticmethod
    def _look(verdict: Verdict) -> dict[str, Any]:
        """What one look came to, to keep beside the look that is reported."""
        kept = ("accepted", "rejected_by", "confusable_margin", "error", "second_opinion")
        return {"reason": verdict.reason, **{k: verdict.detail.get(k) for k in kept}}

    async def _settled(
        self,
        wake_id: str,
        pcm: bytes,
        final: bool,
        start: int,
        end: int,
        result: VerifyResult,
        offset: int,
        ctc: CtcWake | None,
    ) -> Verdict | MoreAudio:
        """What Parakeet makes of Kaldi's ``result`` for the window that
        starts ``offset`` bytes into the run, and where the command begins.
        ``start`` and ``end`` are the window that ends at the detection."""
        tail = ms_to_bytes(TAIL_MS)
        # The window the encoder started on, unless the retry moved it.
        window_end = offset + (end - start)
        sensitivity = self.sensitivity_for(wake_id)
        second_opinion = (
            ctc is not None
            and (not result.accepted)
            and result.rejected_by in ctc.overrides(wake_id)
        )

        # An acceptance can still be refused, and that is known before any
        # waiting for the audio placement needs, so a refusal is not held up.
        veto: RatioVerdict | None = None
        if ctc is not None and result.accepted and ctc.vetoes(wake_id):
            if (encoded := await self._opinion(ctc, wake_id, pcm, window_end, end)) is not None:
                veto = await ctc.veto(
                    wake_id, result.confusable_margin, encoded, sensitivity
                )
        vetoed = veto is not None and veto.overturned

        placing = (
            ctc is not None
            and self.split == SPLIT_PLACED
            and result.split is not None
            and ((result.accepted and not vetoed) or second_opinion)
        )
        if placing and len(pcm) < end + tail and not final:
            # Placement hears past the detection, as far as the retry does.
            return MoreAudio(ms=TAIL_MS - bytes_to_ms(len(pcm) - end))

        verdict = self._verdict(result, offset)
        if veto is not None:
            verdict.detail["second_opinion"] = {
                "vetoed": vetoed,
                "score": veto.score,
                "rival": veto.rival,
                "rival_margin": veto.rival_margin,
            }
            if vetoed:
                verdict = replace(verdict, accepted=False, reason=VETOED)
        if second_opinion:
            assert ctc is not None
            encoded = await self._opinion(ctc, wake_id, pcm, window_end, end)
            opinion = (
                await ctc.second_opinion(wake_id, result.rejected_by, encoded, sensitivity)
                if encoded is not None
                else None
            )
            if opinion is not None:
                verdict.detail["second_opinion"] = {
                    "overturned": opinion.overturned,
                    "score": opinion.score,
                    "rival": opinion.rival,
                    "rival_margin": opinion.rival_margin,
                }
                if opinion.overturned:
                    verdict = replace(
                        verdict,
                        accepted=True,
                        reason=f"overturned_{result.rejected_by}",
                        confusable=None,
                    )
        if verdict.accepted and result.split is not None:
            verdict = await self._boundary(verdict, wake_id, result, offset, pcm, end, ctc)
        return verdict

    # ------------------------------------------------------------------

    def _window(self, request: VerifyRequest, available: int) -> tuple[int, int]:
        """Which bytes of the window to decode.

        It ends at the detection, because that is where the wake word ends.
        It starts at most ``max_window_seconds`` earlier: decode time is
        roughly linear in window length, and the cap is also what the
        configured confusables were measured against. So what is dropped
        from a long pre-roll is its oldest audio, not the wake word.
        """
        end = min(
            ms_to_bytes(request.wake_word_audio_ms)
            if request.wake_word_audio_ms > 0
            else available,
            available,
        )
        return max(0, end - ms_to_bytes(self.config.max_window_seconds * 1000)), end

    async def _boundary(
        self,
        verdict: Verdict,
        wake_id: str,
        result: VerifyResult,
        offset: int,
        pcm: bytes,
        end: int,
        ctc: CtcWake | None,
    ) -> Verdict:
        """Where speech-to-text should start, for an accepted wake word:
        where Parakeet places the end of the phrase, never before Kaldi's end
        of it, and for a refusal that was overturned never more than
        ``OVERTURNED_BEFORE_DETECTION`` before the detection. ``end`` is the
        detection, in bytes into ``pcm``."""
        if self.split == SPLIT_NONE:
            return verdict
        assert result.split is not None
        offset_s = bytes_to_ms(offset) / 1000
        kaldi_end = offset_s + result.split
        # Kaldi refused it: its end is from an alignment it did not believe.
        earliest = (
            0.0
            if result.accepted
            else bytes_to_ms(end) / 1000 - OVERTURNED_BEFORE_DETECTION
        )
        if self.split == SPLIT_KALDI:
            return replace(verdict, wake_word_audio_ms=round(max(kaldi_end, earliest) * 1000))
        if ctc is None:
            # The CTC head is not there yet (or knows no such wake word).
            return replace(
                verdict,
                wake_word_audio_ms=round(max(kaldi_end + KALDI_LEAD, earliest) * 1000),
            )

        placement_pcm = self._placement_pcm(pcm, end)
        encoded = await asyncio.shield(self._encode(ctc, PLACEMENT, placement_pcm))
        placed, spelled = await ctc.place(
            wake_id, encoded, self._placement_start(end) / BYTE_RATE, kaldi_end
        )
        verdict.detail["placed_ms"] = round(placed * 1000)
        verdict.detail["placed_as"] = spelled
        return replace(verdict, wake_word_audio_ms=round(max(placed, earliest) * 1000))

    def attach_ctc(self, ctc: CtcWake) -> None:
        """Verify with Parakeet as well from now on. Blocking: edited wake
        words' graphs are built first, so that none is judged with words a
        person changed; then again for an edit saved meanwhile."""
        self._sync_ctc(ctc)
        self.ctc = ctc
        self._sync_ctc()

    def judged_at(
        self, wake_id: str, detail: dict[str, Any], sensitivity: str
    ) -> bool | None:
        if self.ctc is None:
            return None
        return self.ctc.judged_at(wake_id, detail, sensitivity)

    def describe(self) -> dict[str, Any]:
        return {
            "name": "kaldi",
            "edited": sorted(self.edits),
            "split": self.split,
            # Parakeet arrives a while after startup, once downloaded.
            "second_opinion": self.ctc is not None,
            "sensitivity": self.sensitivity,
            "wake_word_sensitivity": self.wake_word_sensitivity,
            "max_window_seconds": self.config.max_window_seconds,
        }

    async def _decode(self, wake_id: str, window: bytes) -> VerifyResult:
        # A verifier asked to wait for more audio is asked again with all of
        # it, and decodes the same windows: those are remembered, and one
        # still being decoded is waited for rather than started again.
        key = (wake_id, hashlib.blake2b(window, digest_size=16).digest())
        if (known := self._decoded.get(key)) is not None:
            return known
        # A resident decoder answers requests in the order they came, so one
        # given up halfway leaves its answer to be read by the next request as
        # its own, and deletes the file it was still to read. The run that
        # wanted it may be cancelled; the decode runs to its end regardless.
        task = self._in_flight.get(key)
        if task is None:
            task = asyncio.ensure_future(self._decode_window(wake_id, window))
            self._in_flight[key] = task
            self._decoding.add(task)
            task.add_done_callback(self._decoding.discard)
            task.add_done_callback(lambda _task: self._in_flight.pop(key, None))
        result = await asyncio.shield(task)
        if result.error is None:
            self._decoded[key] = result
            while len(self._decoded) > DECODES_KEPT:
                self._decoded.pop(next(iter(self._decoded)))
        return result

    async def _decode_window(self, wake_id: str, window: bytes) -> VerifyResult:
        # The decoder reads a WAV file, not a buffer.
        with tempfile.NamedTemporaryFile(suffix=".wav") as temp:
            with wave.open(temp.name, "wb") as wav_file:
                wav_file.setnchannels(SAMPLE_CHANNELS)
                wav_file.setsampwidth(SAMPLE_WIDTH)
                wav_file.setframerate(SAMPLE_RATE)
                wav_file.writeframes(window)
            return await self._decodes[wake_id].verify(Path(temp.name))

    def _background(self, coro) -> asyncio.Task:
        """``coro`` as a task the verifier keeps hold of, so that one it
        returns without waiting for runs on and is found again."""
        task = asyncio.ensure_future(coro)
        self._decoding.add(task)
        task.add_done_callback(self._decoding.discard)
        task.add_done_callback(_retrieve)
        return task

    def _encode(self, ctc: CtcWake, stage: str, pcm: bytes) -> asyncio.Task[Encoded]:
        """Parakeet's encoder over ``pcm``: started now, or already under way
        or done for the same audio."""
        key = (stage, hashlib.blake2b(pcm, digest_size=16).digest())
        task = self._encodings.get(key)
        if task is None or task.cancelled():
            task = asyncio.ensure_future(ctc.encode(stage, pcm))
            task.add_done_callback(_retrieve)
            self._encodings[key] = task
            while len(self._encodings) > ENCODINGS_KEPT:
                old = self._encodings.pop(next(iter(self._encodings)))
                if not old.done():
                    old.cancel()
        return task

    @staticmethod
    def _drop(tasks: list[asyncio.Task[Encoded]]) -> None:
        """Encodings the verdict did not need: one that has not reached the
        model never will, and one that has finishes holding it (ctc_wake)."""
        for task in tasks:
            if not task.done():
                task.cancel()

    async def _opinion(
        self, ctc: CtcWake, wake_id: str, pcm: bytes, window_end: int, end: int
    ) -> Encoded | None:
        """The encoder's view of the second opinion's window, the one that
        ends ``window_end`` bytes into the run; None when there is no audio
        for it. ``end`` is the detection.

        For the later window of a wake word whose refusals are looked at
        again, that is placement's encoding without its lead: placement reads
        from ``PLACE_BEFORE_SECONDS`` before the detection to ``TAIL_MS``
        past it, and the later window is the last ``RATIO_WINDOW_MS`` of
        that. Its scores are not those of the window encoded on its own (a
        quarter of them differ by more than 0.3), but they accept as many
        wake words and no more of anything else (ctc_wake.py), and a second
        look then waits for one decode rather than a decode and an encoding.
        """
        opinion_pcm = self._opinion_pcm(pcm, window_end)
        if not opinion_pcm:
            return None
        if window_end > end and ctc.looks_again(wake_id):
            placement_pcm = self._placement_pcm(pcm, end)
            encoded = await asyncio.shield(self._encode(ctc, PLACEMENT, placement_pcm))
            lead = (len(placement_pcm) - len(opinion_pcm)) / BYTE_RATE
            return ctc.without_lead(encoded, lead)
        return await asyncio.shield(self._encode(ctc, OPINION, opinion_pcm))

    @staticmethod
    def _opinion_pcm(pcm: bytes, window_end: int) -> bytes:
        """The second opinion's window: the pre-roll it was calibrated on,
        ending where Kaldi's did."""
        return pcm[max(0, window_end - ms_to_bytes(RATIO_WINDOW_MS)) : window_end]

    @staticmethod
    def _placement_start(end: int) -> int:
        return max(0, end - ms_to_bytes(PLACE_BEFORE_SECONDS * 1000))

    def _placement_pcm(self, pcm: bytes, end: int) -> bytes:
        """Placement's audio: from ``PLACE_BEFORE_SECONDS`` before the
        detection to ``TAIL_MS`` past it, or as far as there is."""
        return pcm[self._placement_start(end) : end + ms_to_bytes(TAIL_MS)]

    @staticmethod
    def _ran_into_edge(result: VerifyResult, window_bytes: int) -> bool:
        """Did the wake phrase end at the very end of the window?

        Then the aligner had nowhere else to put it, and the thresholds were
        applied to a phrase that had not finished inside the window.
        """
        if result.split is None:
            return False
        return result.split >= (window_bytes / (SAMPLE_RATE * SAMPLE_WIDTH)) - EDGE_SECONDS

    @staticmethod
    def _unverified(result: VerifyResult) -> Verdict:
        """A decode that failed says nothing about the audio, and refusing on
        its behalf would silence the satellite."""
        return Verdict(accepted=True, reason="error", detail=result.to_dict())

    def _verdict(self, result: VerifyResult, offset: int) -> Verdict:
        """The library's result, with its times moved back to the window's start."""
        split_ms = result.split_ms
        if split_ms is not None:
            split_ms += bytes_to_ms(offset)
        detail = result.to_dict()
        if offset:
            detail["offset_ms"] = bytes_to_ms(offset)
        if split_ms is not None:
            # Always reported, so the alignment can be compared against
            # whatever boundary is sent.
            detail["split_ms"] = split_ms
        return Verdict(
            accepted=result.accepted,
            reason=result.rejected_by,
            confusable=(result.confusable_words or None)
            if result.rejected_by == "confusable"
            else None,
            detail=detail,
        )


def _use_wake_word(config: ServiceConfig, wake_word: WakeWordConfig) -> None:
    """Put ``wake_word`` in ``config`` in place of the one with its id."""
    config.wake_words[wake_word.id] = wake_word
    for name, known in list(config.by_name.items()):
        if known.id == wake_word.id:
            config.by_name[name] = wake_word


async def _stop_all(pools: list[ResidentDecoder], shared: list[SharedDecoder]) -> None:
    await asyncio.gather(*(pool.stop() for pool in (*pools, *shared)), return_exceptions=True)


def _retrieve(task: asyncio.Task) -> None:
    """Read a finished task's error, so that one nobody waited for is not
    reported as never retrieved."""
    if not task.cancelled() and (error := task.exception()) is not None:
        _LOGGER.debug("Background verification work failed: %r", error)
