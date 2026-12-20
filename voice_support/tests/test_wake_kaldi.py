"""What the Kaldi backend decides around the decoder.

What the four decodes mean is the vendored code's business and is tested
where it came from. What is tested here is what this app does with them:
when the alignment puts the end of the wake phrase against the end of the
window, the detector fired before the speaker finished, and the window has
to slide rather than the phrase be judged truncated; a refusal the wake word
lets the CTC head overturn goes to it for a second opinion, and for a wake
word it can veto, so does an acceptance; and an accepted wake word says where
speech-to-text should start.

The decodes and the CTC head are scripted, so this runs without the 255 MB
of Kaldi binaries and model data that staging brings in, or the CTC model.
"""

import asyncio
import sys
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from voice.kaldi.config import ServiceConfig  # noqa: E402
from voice.protocol import ms_to_bytes  # noqa: E402
from voice.verify import (  # noqa: E402
    BALANCED,
    FEWER_FALSE_WAKES,
    FEWER_MISSES,
    SPLIT_KALDI,
    SPLIT_NONE,
    SPLIT_PLACED,
    MoreAudio,
    Verdict,
    VerifyRequest,
)
from voice.wake_kaldi import (  # noqa: E402
    OPINION,
    OVERTURNED_BEFORE_DETECTION,
    PLACEMENT,
    RATIO_WINDOW_MS,
    SECOND_LOOK_BY,
    TAIL_MS,
    VETOED,
    KaldiVerifier,
)
from voice.wake_ratio import OVERRIDABLE, RatioVerdict  # noqa: E402

PREROLL_MS = 1000
PREROLL = ms_to_bytes(PREROLL_MS)
TAIL = ms_to_bytes(TAIL_MS)
REQUEST = VerifyRequest(wake_word_phrase="okay nabu", wake_word_audio_ms=PREROLL_MS)


def result(
    accepted,
    split=None,
    rejected_by=None,
    error=None,
    wake_start=None,
    confusable_words="",
    confusable_margin=None,
):
    """One of the library's verdicts, as far as this module reads it."""
    return SimpleNamespace(
        accepted=accepted,
        rejected_by=rejected_by,
        confusable_words=confusable_words,
        confusable_margin=confusable_margin,
        split=split,
        split_ms=None if split is None else int(split * 1000),
        wake_start=wake_start,
        error=error,
        to_dict=lambda: {"accepted": accepted, "rejected_by": rejected_by},
    )


class Verifier(KaldiVerifier):
    """A KaldiVerifier whose decodes are scripted."""

    def __init__(self, results, split=SPLIT_KALDI, ctc=None):
        self._results = list(results)
        self.split = split
        self.ctc = ctc
        self.windows = []
        self.decoded = []
        self._decodes = {"okay_nabu": None}
        self._decoded = {}
        self._decoding = set()
        self._in_flight = {}
        self._encodings = {}
        self._pools = []
        self.config = SimpleNamespace(
            max_window_seconds=1.4,
            wake_words={},
            resolve=lambda name: SimpleNamespace(id="okay_nabu"),
        )

    async def _decode(self, wake_id, window):
        self.windows.append(len(window))
        self.decoded.append(window)
        return self._results.pop(0)


async def verify(verifier, audio_ms, final=False, request=REQUEST):
    return await verifier.verify(request, bytes(ms_to_bytes(audio_ms)), final)


def test_knows_spoken_alias_of_versioned_model():
    verifier = Verifier([])
    wake = SimpleNamespace(id="hey_tater_v10")
    verifier.config = ServiceConfig(
        models={},
        wake_words={wake.id: wake},
        by_name={wake.id: wake, "hey_tater": wake},
    )
    verifier._decodes = {wake.id: None}
    assert verifier.knows("Hey Tater")
    assert verifier.knows(wake.id)
    assert not verifier.knows("Hey Potato")
    verifier._decodes.clear()
    assert not verifier.knows("Hey Tater")


@pytest.mark.asyncio
async def test_accepted_at_once():
    verifier = Verifier([result(True, split=0.5)])
    answer = await verify(verifier, PREROLL_MS)
    assert isinstance(answer, Verdict)
    assert answer.accepted
    assert answer.wake_word_audio_ms == 500
    assert verifier.windows == [PREROLL]


@pytest.mark.asyncio
async def test_a_rejection_that_did_not_run_off_the_end_stands():
    verifier = Verifier(
        [result(False, split=0.5, rejected_by="confusable", confusable_words="naruto")]
    )
    answer = await verify(verifier, PREROLL_MS)
    assert isinstance(answer, Verdict)
    assert not answer.accepted
    assert answer.reason == "confusable"
    assert answer.confusable == "naruto"
    # No retry: the phrase finished inside the window.
    assert verifier.windows == [PREROLL]


@pytest.mark.asyncio
async def test_a_rejection_with_no_alignment_stands():
    verifier = Verifier([result(False, split=None, rejected_by="prefix")])
    answer = await verify(verifier, PREROLL_MS)
    assert isinstance(answer, Verdict)
    assert not answer.accepted
    assert verifier.windows == [PREROLL]


@pytest.mark.asyncio
async def test_a_phrase_against_the_edge_asks_for_more():
    verifier = Verifier([result(False, split=1.0, rejected_by="last")])
    answer = await verify(verifier, PREROLL_MS)
    assert answer == MoreAudio(ms=TAIL_MS)


@pytest.mark.asyncio
async def test_the_window_slides_once_the_audio_is_there():
    verifier = Verifier(
        [result(False, split=1.0, rejected_by="last"), result(True, split=0.8)]
    )
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert isinstance(answer, Verdict)
    assert answer.accepted
    # Same length of window, started a tail later, and the split with it
    assert verifier.windows == [PREROLL, PREROLL]
    assert answer.wake_word_audio_ms == 800 + TAIL_MS
    assert answer.detail["offset_ms"] == TAIL_MS


@pytest.mark.asyncio
async def test_the_first_rejection_stands_if_the_retry_also_fails():
    verifier = Verifier(
        [
            result(False, split=1.0, rejected_by="last"),
            result(False, split=None, rejected_by="prefix"),
        ]
    )
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert isinstance(answer, Verdict)
    assert not answer.accepted
    assert answer.reason == "last"


@pytest.mark.asyncio
async def test_audio_that_is_not_coming_is_not_waited_for():
    verifier = Verifier([result(False, split=1.0, rejected_by="last")])
    answer = await verify(verifier, PREROLL_MS, final=True)

    assert isinstance(answer, Verdict)
    assert not answer.accepted


@pytest.mark.asyncio
async def test_the_window_is_capped_and_ends_at_the_detection():
    verifier = Verifier([result(True, split=1.2)])
    answer = await verifier.verify(
        VerifyRequest(wake_word_phrase="okay nabu", wake_word_audio_ms=3000),
        # Count the samples, so the window's position shows in them.
        b"".join(i.to_bytes(2, "little") for i in range(ms_to_bytes(3000) // 2)),
        False,
    )

    assert verifier.windows == [ms_to_bytes(1400)]
    # It is the last 1.4 s of the pre-roll, not the first
    assert verifier.decoded[0][:2] == (ms_to_bytes(1600) // 2).to_bytes(2, "little")
    # ...and the split it reports is still measured from the audio's start
    assert isinstance(answer, Verdict)
    assert answer.wake_word_audio_ms == 1200 + 1600


@pytest.mark.asyncio
async def test_a_wake_word_it_was_never_offered():
    verifier = Verifier([])
    verifier.config.resolve = lambda name: None
    answer = await verify(verifier, PREROLL_MS)

    assert isinstance(answer, Verdict)
    assert answer.accepted
    assert answer.reason == "unknown_wake_word"


@pytest.mark.asyncio
async def test_no_split_keeps_the_detection():
    """The alignment is reported, but the pipeline keeps its own boundary."""
    verifier = Verifier([result(True, split=0.5)], split=SPLIT_NONE)
    answer = await verify(verifier, PREROLL_MS)
    assert answer.accepted
    assert answer.wake_word_audio_ms is None
    assert answer.detail["split_ms"] == 500


@pytest.mark.asyncio
async def test_placed_without_the_ctc_head_is_just_after_kaldi():
    verifier = Verifier([result(True, split=0.5)], split=SPLIT_PLACED)
    answer = await verify(verifier, PREROLL_MS)
    assert answer.accepted
    assert answer.wake_word_audio_ms == 520


@pytest.mark.asyncio
async def test_a_refusal_never_offers_a_split():
    """A wake word that was refused has no boundary worth sending."""
    verifier = Verifier([result(False, split=0.5, rejected_by="last")], split=SPLIT_KALDI)
    answer = await verify(verifier, PREROLL_MS)
    assert not answer.accepted
    assert answer.wake_word_audio_ms is None
    assert answer.detail["split_ms"] == 500


@pytest.mark.asyncio
async def test_a_failed_decode_is_not_a_refusal():
    verifier = Verifier([result(False, rejected_by="error", error="decoder: ERR")])
    answer = await verify(verifier, PREROLL_MS)

    assert isinstance(answer, Verdict)
    assert answer.accepted
    assert answer.reason == "error"
    assert answer.wake_word_audio_ms is None


@pytest.mark.asyncio
async def test_a_failed_retry_leaves_the_first_verdict():
    verifier = Verifier(
        [
            result(False, split=1.0, rejected_by="last"),
            result(False, rejected_by="error", error="decoder: ERR"),
        ]
    )
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert isinstance(answer, Verdict)
    assert not answer.accepted
    assert answer.reason == "last"


class SlowVerifier(KaldiVerifier):
    """A KaldiVerifier whose one decode waits to be released."""

    def __init__(self):
        self.release = asyncio.Event()
        self.finished = False
        self._decoding = set()
        self._decoded = {}
        self._in_flight = {}
        self._encodings = {}

    async def _decode_window(self, wake_id, window):
        await self.release.wait()
        self.finished = True
        return result(True, split=0.5)


@pytest.mark.asyncio
async def test_a_cancelled_run_still_finishes_its_decode():
    """The decoder answers in order, so a decode given up halfway would leave
    its answer for the next request to read as its own."""
    verifier = SlowVerifier()
    waiting = asyncio.create_task(verifier._decode("okay_nabu", b""))
    await asyncio.sleep(0)
    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting

    verifier.release.set()
    await asyncio.gather(*verifier._decoding)
    assert verifier.finished
    assert not verifier._decoding


class Ctc:
    """The CTC head, scripted: the encoder, a second opinion, a veto and a
    placement. An encoding stands for the audio it was given: its length.
    ``vetoed`` None is a wake word it has no veto for."""

    def __init__(
        self, overturned=False, placed=0.9, overrides=OVERRIDABLE, vetoed=None, second_look=False
    ):
        self.second_look = second_look
        self.overturned = overturned
        self.placed = placed
        self._overrides = frozenset(overrides)
        self.vetoed = vetoed
        self.encoded = []
        self.judged = []
        self.vetoes_asked = []
        self.places = []

    def knows(self, wake_id):
        return wake_id == "okay_nabu"

    def overrides(self, wake_id):
        return self._overrides

    def vetoes(self, wake_id):
        return self.vetoed is not None

    def looks_again(self, wake_id):
        return self.second_look

    def without_lead(self, encoded, seconds):
        return encoded - ms_to_bytes(seconds * 1000)

    async def encode(self, stage, pcm):
        self.encoded.append((stage, len(pcm)))
        return len(pcm)

    async def second_opinion(self, wake_id, rejected_by, encoded, sensitivity=BALANCED):
        self.judged.append((rejected_by, encoded, sensitivity))
        # A list is one answer per window asked about, in order.
        overturned = (
            self.overturned.pop(0) if isinstance(self.overturned, list) else self.overturned
        )
        return RatioVerdict(overturned, score=1.0 if overturned else 2.0)

    async def veto(self, wake_id, margin, encoded, sensitivity=BALANCED):
        self.vetoes_asked.append((margin, encoded, sensitivity))
        return RatioVerdict(self.vetoed, score=2.5 if self.vetoed else 0.5)

    async def place(self, wake_id, encoded, offset, kaldi_end):
        self.places.append((encoded, offset, kaldi_end))
        return self.placed, "okay nabu"


@pytest.mark.asyncio
async def test_placement_hears_past_the_detection():
    ctc = Ctc(placed=1.05)
    accepted = result(True, split=0.9, wake_start=0.2)
    verifier = Verifier([accepted, accepted], split=SPLIT_PLACED, ctc=ctc)

    assert await verify(verifier, PREROLL_MS) == MoreAudio(ms=TAIL_MS)
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert answer.accepted
    assert answer.wake_word_audio_ms == 1050
    # From 1.5 s before the detection (all of a 1 s pre-roll) to the tail,
    # read from the start of the run; Kaldi's end too
    assert ctc.places == [(PREROLL + TAIL, 0.0, 0.9)]


class Remembering(Verifier):
    """Scripted below the memo, so that what is remembered shows."""

    async def _decode(self, wake_id, window):
        return await KaldiVerifier._decode(self, wake_id, window)

    async def _decode_window(self, wake_id, window):
        self.windows.append(len(window))
        return self._results.pop(0)


@pytest.mark.asyncio
async def test_a_second_try_does_not_decode_again():
    """Asked again with more audio, the windows already decoded are not."""
    verifier = Remembering([result(True, split=0.9)], split=SPLIT_PLACED, ctc=Ctc())
    audio = bytes(range(256)) * (ms_to_bytes(PREROLL_MS + TAIL_MS) // 256 + 1)

    assert isinstance(await verifier.verify(REQUEST, audio[:PREROLL], False), MoreAudio)
    answer = await verifier.verify(REQUEST, audio[: PREROLL + TAIL], False)

    assert answer.accepted
    assert verifier.windows == [PREROLL]


@pytest.mark.asyncio
async def test_a_second_opinion_overturns_a_last_refusal():
    ctc = Ctc(overturned=True, placed=0.95)
    verifier = Verifier(
        [result(False, split=0.8, rejected_by="last")], split=SPLIT_PLACED, ctc=ctc
    )
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert answer.accepted
    assert answer.reason == "overturned_last"
    assert answer.wake_word_audio_ms == 950
    assert answer.detail["second_opinion"]["overturned"]
    # The pre-roll it was calibrated on, ending where Kaldi's window did
    assert ctc.judged == [("last", ms_to_bytes(min(RATIO_WINDOW_MS, PREROLL_MS)), BALANCED)]


DETECTION = PREROLL_MS / 1000
"""Where the requests above say the wake word ended, in seconds."""


@pytest.mark.asyncio
async def test_an_overturned_refusal_starts_near_the_detection():
    """Kaldi's end of the phrase is from the alignment it refused, which can
    end inside the wake word, and Parakeet's placement can follow it there:
    speech-to-text starts no earlier than a little before the detection."""
    ctc = Ctc(overturned=True, placed=0.5)
    verifier = Verifier(
        [result(False, split=0.45, rejected_by="last")], split=SPLIT_PLACED, ctc=ctc
    )
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert answer.reason == "overturned_last"
    assert answer.wake_word_audio_ms == round((DETECTION - OVERTURNED_BEFORE_DETECTION) * 1000)
    # Both ends are still reported as they were
    assert answer.detail["split_ms"] == 450
    assert answer.detail["placed_ms"] == 500


@pytest.mark.asyncio
async def test_an_overturned_refusal_keeps_a_later_placement():
    later = DETECTION - OVERTURNED_BEFORE_DETECTION + 0.1
    ctc = Ctc(overturned=True, placed=later)
    verifier = Verifier(
        [result(False, split=0.45, rejected_by="prefix")], split=SPLIT_PLACED, ctc=ctc
    )
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert answer.reason == "overturned_prefix"
    assert answer.wake_word_audio_ms == round(later * 1000)


@pytest.mark.asyncio
async def test_an_overturned_refusal_starts_near_the_detection_on_kaldi_s_split():
    ctc = Ctc(overturned=True)
    verifier = Verifier(
        [result(False, split=0.45, rejected_by="last")], split=SPLIT_KALDI, ctc=ctc
    )
    answer = await verify(verifier, PREROLL_MS)

    assert answer.reason == "overturned_last"
    assert answer.wake_word_audio_ms == round((DETECTION - OVERTURNED_BEFORE_DETECTION) * 1000)


@pytest.mark.asyncio
async def test_an_acceptance_placed_early_is_left_there():
    """Kaldi believed its alignment: a placement well before the detection
    is the speaker's pause, not a wake word cut short."""
    ctc = Ctc(placed=0.5)
    accepted = result(True, split=0.45)
    verifier = Verifier([accepted, accepted], split=SPLIT_PLACED, ctc=ctc)

    assert await verify(verifier, PREROLL_MS) == MoreAudio(ms=TAIL_MS)
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert answer.reason is None
    assert answer.wake_word_audio_ms == 500


@pytest.mark.asyncio
async def test_a_second_opinion_can_keep_a_refusal():
    ctc = Ctc(overturned=False)
    verifier = Verifier(
        [result(False, split=0.8, rejected_by="prefix")], split=SPLIT_PLACED, ctc=ctc
    )
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert not answer.accepted
    assert answer.reason == "prefix"
    assert answer.wake_word_audio_ms is None
    assert ctc.places == []


@pytest.mark.asyncio
async def test_a_refusal_is_looked_at_again_a_little_later():
    # Kaldi refuses both windows; Parakeet keeps the first and overturns the second
    ctc = Ctc(overturned=[False, True], placed=0.95, second_look=True)
    verifier = Verifier(
        [
            result(False, split=0.5, rejected_by="prefix"),
            result(False, split=0.6, rejected_by="last"),
        ],
        split=SPLIT_PLACED,
        ctc=ctc,
    )
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert answer.accepted
    assert answer.reason == "overturned_last"
    # The first look is kept in brief beside the later one, to judge the
    # verdict again from at another sensitivity
    first = answer.detail["first_look"]
    assert first["reason"] == "prefix"
    assert (first["accepted"], first["rejected_by"]) == (False, "prefix")
    assert first["second_opinion"]["overturned"] is False
    assert "second_look" not in answer.detail
    # Both windows whole, the later one TAIL_MS on, and Parakeet asked of each
    assert verifier.windows == [PREROLL, PREROLL]
    assert [refusal for refusal, _, _ in ctc.judged] == ["prefix", "last"]
    # The later window's opinion is placement's encoding without its lead:
    # one encoding of the first window, one of placement's slice, no third
    assert [stage for stage, _ in ctc.encoded] == [OPINION, PLACEMENT]
    assert ctc.judged[1][1] == ms_to_bytes(min(RATIO_WINDOW_MS, PREROLL_MS + TAIL_MS))


@pytest.mark.asyncio
async def test_a_refusal_that_stands_keeps_what_the_later_window_came_to():
    # Kaldi finds no phrase in the later window, so the first refusal is the
    # one reported, with the later look in brief beside it
    ctc = Ctc(overturned=False, second_look=True)
    verifier = Verifier(
        [
            result(False, split=0.5, rejected_by="prefix"),
            result(False, rejected_by="short"),
        ],
        split=SPLIT_PLACED,
        ctc=ctc,
    )
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert not answer.accepted
    assert answer.reason == "prefix"
    assert "offset_ms" not in answer.detail
    later = answer.detail["second_look"]
    assert (later["accepted"], later["rejected_by"]) == (False, "short")
    assert "first_look" not in answer.detail and "no_second_look" not in answer.detail


@pytest.mark.asyncio
async def test_the_second_look_does_not_wait_for_a_pinned_phrase():
    # The phrase is nowhere near the window's edge, and it is still looked at again
    ctc = Ctc(overturned=False, second_look=True)
    verifier = Verifier(
        [result(False, split=0.4, rejected_by="prefix"), result(True, split=0.7)],
        split=SPLIT_PLACED,
        ctc=ctc,
    )
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert answer.accepted
    assert answer.reason is None
    assert answer.detail["offset_ms"] == TAIL_MS


@pytest.mark.asyncio
async def test_the_second_look_asks_for_the_audio_it_needs():
    ctc = Ctc(overturned=False, second_look=True)
    verifier = Verifier(
        [result(False, split=0.4, rejected_by="prefix")], split=SPLIT_PLACED, ctc=ctc
    )
    answer = await verify(verifier, PREROLL_MS + 100)

    assert isinstance(answer, MoreAudio)
    assert answer.ms == TAIL_MS - 100
    assert verifier.windows == [PREROLL]


@pytest.mark.asyncio
async def test_a_run_that_ended_is_not_looked_at_again():
    ctc = Ctc(overturned=False, second_look=True)
    verifier = Verifier(
        [result(False, split=0.4, rejected_by="prefix")], split=SPLIT_PLACED, ctc=ctc
    )
    answer = await verify(verifier, PREROLL_MS + 100, final=True)

    assert not answer.accepted
    assert answer.reason == "prefix"
    assert verifier.windows == [PREROLL]
    assert answer.detail["no_second_look"] == "no more audio"


@pytest.mark.asyncio
async def test_a_refusal_that_came_late_is_not_looked_at_again():
    # Home Assistant accepts what it has no verdict for after 2 s
    ctc = Ctc(overturned=False, second_look=True)
    verifier = Verifier(
        [result(False, split=0.4, rejected_by="prefix"), result(True, split=0.7)],
        split=SPLIT_PLACED,
        ctc=ctc,
    )
    late = replace(REQUEST, arrived=time.monotonic() - SECOND_LOOK_BY - 0.1)
    answer = await verify(verifier, PREROLL_MS + TAIL_MS, request=late)

    assert not answer.accepted
    assert answer.reason == "prefix"
    assert answer.detail["no_second_look"].startswith("refused after")
    assert verifier.windows == [PREROLL]


@pytest.mark.asyncio
async def test_a_refusal_another_satellite_waits_on_is_not_looked_at_again():
    ctc = Ctc(overturned=False, second_look=True)
    verifier = Verifier(
        [result(False, split=0.4, rejected_by="prefix"), result(True, split=0.7)],
        split=SPLIT_PLACED,
        ctc=ctc,
    )
    request = replace(REQUEST, arrived=time.monotonic(), held_up=lambda: 1)
    answer = await verify(verifier, PREROLL_MS + TAIL_MS, request=request)

    assert not answer.accepted
    assert answer.detail["no_second_look"] == "1 more waiting"
    assert verifier.windows == [PREROLL]


@pytest.mark.asyncio
async def test_a_phrase_against_the_edge_is_looked_at_again_whoever_waits():
    """The slide has always decoded it again, so this costs no time it did
    not: late, or with another satellite waiting, it is still looked at."""
    ctc = Ctc(overturned=False, second_look=True)
    pinned = PREROLL_MS / 1000 - 0.01
    verifier = Verifier(
        [result(False, split=pinned, rejected_by="last"), result(True, split=0.7)],
        split=SPLIT_PLACED,
        ctc=ctc,
    )
    late = time.monotonic() - SECOND_LOOK_BY - 0.1
    request = replace(REQUEST, arrived=late, held_up=lambda: 1)
    answer = await verify(verifier, PREROLL_MS + TAIL_MS, request=request)

    assert answer.accepted
    assert "no_second_look" not in answer.detail
    assert len(verifier.windows) == 2


@pytest.mark.asyncio
async def test_a_refusal_that_came_in_time_is_looked_at_again():
    ctc = Ctc(overturned=False, second_look=True)
    verifier = Verifier(
        [result(False, split=0.4, rejected_by="prefix"), result(True, split=0.7)],
        split=SPLIT_PLACED,
        ctc=ctc,
    )
    request = replace(REQUEST, arrived=time.monotonic(), held_up=lambda: 0)
    answer = await verify(verifier, PREROLL_MS + TAIL_MS, request=request)

    assert answer.accepted
    assert verifier.windows == [PREROLL, PREROLL]


@pytest.mark.asyncio
async def test_two_refusals_stand():
    ctc = Ctc(overturned=False, second_look=True)
    verifier = Verifier(
        [
            result(False, split=0.4, rejected_by="prefix"),
            result(False, split=0.6, rejected_by="confusable", confusable_words="okay now"),
        ],
        split=SPLIT_PLACED,
        ctc=ctc,
    )
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert not answer.accepted
    # The later window is the one reported: it holds more of what was said
    assert answer.reason == "confusable"
    assert answer.detail["first_look"]["reason"] == "prefix"
    assert answer.wake_word_audio_ms is None


@pytest.mark.asyncio
async def test_a_veto_is_looked_at_again_too():
    ctc = Ctc(vetoed=True, second_look=True)
    verifier = Verifier(
        [result(True, split=0.8, confusable_margin=0.05), result(True, split=0.9)],
        split=SPLIT_PLACED,
        ctc=ctc,
    )
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert not answer.accepted
    assert answer.reason == VETOED
    assert len(ctc.vetoes_asked) == 2
    assert answer.detail["first_look"]["reason"] == VETOED


@pytest.mark.asyncio
async def test_an_acceptance_is_not_looked_at_again():
    ctc = Ctc(second_look=True)
    verifier = Verifier([result(True, split=0.8)], split=SPLIT_PLACED, ctc=ctc)
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert answer.accepted
    assert verifier.windows == [PREROLL]
    assert "first_look" not in answer.detail


@pytest.mark.asyncio
async def test_a_confusable_stands_where_the_wake_word_keeps_it():
    """A wake word whose second opinion may not overturn `confusable`:
    telling "jarvis" from its confusables is left to Kaldi's lexicon."""
    ctc = Ctc(overturned=True)
    verifier = Verifier(
        [result(False, split=0.8, rejected_by="confusable")], split=SPLIT_PLACED, ctc=ctc
    )
    # No waiting either: there is nothing to place
    answer = await verify(verifier, PREROLL_MS)

    assert not answer.accepted
    assert answer.reason == "confusable"
    assert ctc.judged == []


@pytest.mark.asyncio
async def test_a_confusable_is_overturned_where_the_wake_word_allows_it():
    ctc = Ctc(overturned=True, placed=0.95, overrides=OVERRIDABLE | {"confusable"})
    verifier = Verifier(
        [result(False, split=0.8, rejected_by="confusable", confusable_words="now")],
        split=SPLIT_PLACED,
        ctc=ctc,
    )
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert answer.accepted
    assert answer.reason == "overturned_confusable"
    # It was not "now" after all
    assert answer.confusable is None
    assert answer.wake_word_audio_ms == 950
    assert [rejected_by for rejected_by, _, _ in ctc.judged] == ["confusable"]


@pytest.mark.asyncio
async def test_parakeet_can_refuse_what_kaldi_accepted():
    """Said as soon as it is known: nothing waits for the audio placement
    would have needed."""
    ctc = Ctc(vetoed=True)
    verifier = Verifier(
        [result(True, split=0.9, confusable_margin=0.05)], split=SPLIT_PLACED, ctc=ctc
    )
    answer = await verify(verifier, PREROLL_MS)

    assert isinstance(answer, Verdict)
    assert not answer.accepted
    assert answer.reason == VETOED
    assert answer.wake_word_audio_ms is None
    assert answer.detail["second_opinion"]["vetoed"]
    assert answer.detail["second_opinion"]["score"] == 2.5
    # Kaldi's margin, and the second opinion's window
    assert ctc.vetoes_asked == [(0.05, ms_to_bytes(min(RATIO_WINDOW_MS, PREROLL_MS)), BALANCED)]
    assert ctc.places == []


@pytest.mark.asyncio
async def test_an_acceptance_parakeet_lets_stand_is_placed():
    ctc = Ctc(vetoed=False, placed=1.05)
    accepted = result(True, split=0.9, confusable_margin=0.0)
    verifier = Verifier([accepted, accepted], split=SPLIT_PLACED, ctc=ctc)

    assert await verify(verifier, PREROLL_MS) == MoreAudio(ms=TAIL_MS)
    answer = await verify(verifier, PREROLL_MS + TAIL_MS)

    assert answer.accepted
    assert answer.reason is None
    assert answer.wake_word_audio_ms == 1050
    assert answer.detail["second_opinion"] == {
        "vetoed": False,
        "score": 0.5,
        "rival": None,
        "rival_margin": None,
    }


@pytest.mark.asyncio
async def test_no_veto_is_asked_for_a_wake_word_without_one():
    ctc = Ctc(vetoed=None)
    verifier = Verifier([result(True, split=0.9)], split=SPLIT_KALDI, ctc=ctc)
    answer = await verify(verifier, PREROLL_MS)

    assert answer.accepted
    assert ctc.vetoes_asked == []
    assert "second_opinion" not in answer.detail


@pytest.mark.asyncio
async def test_the_sensitivity_reaches_the_second_opinion_and_the_veto():
    ctc = Ctc(overturned=True, vetoed=False)
    verifier = Verifier(
        [result(False, split=0.8, rejected_by="last"), result(True, split=0.8)],
        split=SPLIT_KALDI,
        ctc=ctc,
    )
    verifier.set_sensitivity(FEWER_MISSES)

    assert (await verify(verifier, PREROLL_MS)).reason == "overturned_last"
    assert (await verify(verifier, PREROLL_MS)).accepted
    assert [sensitivity for _, _, sensitivity in ctc.judged] == [FEWER_MISSES]
    assert [sensitivity for _, _, sensitivity in ctc.vetoes_asked] == [FEWER_MISSES]


@pytest.mark.asyncio
async def test_a_wake_words_own_sensitivity_reaches_the_second_opinion():
    ctc = Ctc(overturned=True, vetoed=False)
    verifier = Verifier(
        [result(False, split=0.8, rejected_by="last")], split=SPLIT_KALDI, ctc=ctc
    )
    verifier.set_sensitivity(FEWER_MISSES)
    verifier.set_wake_word_sensitivity("okay_nabu", FEWER_FALSE_WAKES)

    assert (await verify(verifier, PREROLL_MS)).reason == "overturned_last"
    assert [sensitivity for _, _, sensitivity in ctc.judged] == [FEWER_FALSE_WAKES]


def test_an_unknown_sensitivity_is_refused():
    verifier = Verifier([])
    with pytest.raises(ValueError):
        verifier.set_sensitivity("very")
    assert verifier.sensitivity == BALANCED


class SlowPlacing(Verifier):
    """Real decode bookkeeping, a decoder released by hand, and the CTC head."""

    def __init__(self, ctc, answer):
        super().__init__([], split=SPLIT_PLACED, ctc=ctc)
        self.release = asyncio.Event()
        self.answer = answer
        self.decodes = 0

    async def _decode(self, wake_id, window):
        return await KaldiVerifier._decode(self, wake_id, window)

    async def _decode_window(self, wake_id, window):
        self.decodes += 1
        await self.release.wait()
        return self.answer


@pytest.mark.asyncio
async def test_parakeet_works_while_a_slow_decode_runs():
    """Kaldi has not answered by the time the audio past the detection is
    due: the verifier fetches it, and placement's encoder starts beside the
    decode instead of after it."""
    ctc = Ctc(placed=1.05)
    verifier = SlowPlacing(ctc, result(True, split=0.9, wake_start=0.2))

    assert await verify(verifier, PREROLL_MS) == MoreAudio(ms=TAIL_MS)
    assert ctc.encoded == [(OPINION, PREROLL)]

    asking = asyncio.create_task(verify(verifier, PREROLL_MS + TAIL_MS))
    await asyncio.sleep(0.05)
    assert not asking.done()
    assert ctc.encoded == [(OPINION, PREROLL), (PLACEMENT, PREROLL + TAIL)]

    verifier.release.set()
    answer = await asking
    assert answer.accepted
    assert answer.wake_word_audio_ms == 1050
    # Asked again, the verifier waited for the decode it had started
    assert verifier.decodes == 1


@pytest.mark.asyncio
async def test_a_quick_decode_is_not_held_up_for_the_audio_past_the_detection():
    """A refusal that needs no placement is said as soon as Kaldi says it."""
    ctc = Ctc()
    verifier = Verifier([result(False, split=0.8, rejected_by="confusable")], split=SPLIT_PLACED, ctc=ctc)

    answer = await asyncio.wait_for(verify(verifier, PREROLL_MS), timeout=TAIL_MS / 2000)

    assert answer.reason == "confusable"


class Blocking(Ctc):
    """A CTC head whose encoder never finishes on its own."""

    async def encode(self, stage, pcm):
        self.encoded.append((stage, len(pcm)))
        await asyncio.Event().wait()


@pytest.mark.asyncio
async def test_parakeet_work_the_verdict_does_not_need_is_dropped():
    ctc = Blocking()
    verifier = Verifier([result(False, split=0.8, rejected_by="confusable")], split=SPLIT_PLACED, ctc=ctc)

    answer = await verify(verifier, PREROLL_MS + TAIL_MS)
    await asyncio.sleep(0)

    assert answer.reason == "confusable"
    assert [stage for stage, _ in ctc.encoded] == [OPINION, PLACEMENT]
    assert all(task.cancelled() for task in verifier._encodings.values())



@pytest.mark.asyncio
@pytest.mark.parametrize("subprocess_available", [False, True])
async def test_advertises_only_wake_words_with_a_usable_decoder(
    monkeypatch, tmp_path, subprocess_available
):
    from voice import wake_kaldi

    model = SimpleNamespace(directory=tmp_path)
    good = SimpleNamespace(id="good", phrase_text="good", model="en")
    bad = SimpleNamespace(id="bad", phrase_text="bad", model="en")
    config = SimpleNamespace(
        models={"en": model},
        wake_words={"good": good, "bad": bad},
        tools_dir=tmp_path,
        train_dir=tmp_path,
        resident_decoders=True,
        decoder=None,
        resolve=lambda phrase: bad,
    )
    monkeypatch.setattr(wake_kaldi, "load_config", lambda _path: config)
    monkeypatch.setattr(wake_kaldi, "prepare_model", lambda *_args: model)
    monkeypatch.setattr(
        wake_kaldi.shutil,
        "which",
        lambda program, **kwargs: program if subprocess_available else None,
    )

    async def train(wake_word, *_args):
        return tmp_path / wake_word.id

    async def shared_decoder(*_args):
        return None

    async def resident_decoder(_name, _model, graph_dir, *_args):
        return object() if graph_dir.name == "good" else None

    monkeypatch.setattr(wake_kaldi, "train_wake_word", train)
    monkeypatch.setattr(wake_kaldi, "maybe_start_shared_decoder", shared_decoder)
    monkeypatch.setattr(wake_kaldi, "maybe_start_decoder", resident_decoder)

    verifier = KaldiVerifier(tmp_path / "wake.yaml")
    await verifier.start()
    expected = ["good", "bad"] if subprocess_available else ["good"]
    assert [word.id for word in verifier.wake_words] == expected
    if not subprocess_available:
        verdict = await verify(verifier, PREROLL_MS)
        assert verdict.accepted
        assert verdict.reason == "unknown_wake_word"
