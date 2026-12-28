# Voice Support

A second opinion on what your voice satellites hear.

A satellite's wake word detector is a small classifier running on every frame
of audio, on a microcontroller, tuned to fire cheaply — because a device that
misses its name is worse than one that occasionally answers the television.
Home Assistant's own end-of-command detection is a handful of thresholds over
the same stream. Both are what fits where they run.

This app is the other half of that trade. Home Assistant streams it a whole
interaction's audio, and it answers three questions: was that really the wake
word, where does the command begin, and where does it end.

There is nothing to configure. Install it, and Home Assistant finds it. Its one
page is for debugging wake words: keeping what satellites heard, tagging it,
and downloading it (below).

## What it needs from Home Assistant

The wake word is only second-guessed when all of this is true, and nothing
breaks when it isn't:

- the satellite sends the audio it buffered before the detection — on ESPHome
  devices, wake word audio;
- the app has a model for that wake word (`GET /info` says which);
- the `voice_support` integration is set up, which the Supervisor arranges when
  the app starts.

Otherwise the detection stands exactly as the device reported it. Finding the
end of the command needs none of that, and happens for every run.

## How a run goes

```
HA  -> text    {"type": "run-start", "wake_word_phrase": "okay nabu", "wake_word_audio_ms": 1000, ...}
HA  -> binary  16 kHz 16-bit mono PCM, continuously
HA  -> text    {"type": "audio-end"}
app -> text    {"type": "wake-word-end", "wake_word_output": {"wake_word_audio_ms": 1000}}
app -> text    {"type": "stt-vad-start", "timestamp": 1840}
app -> text    {"type": "stt-vad-end", "timestamp": 4120}
```

One websocket per run, on `/run`. [PROTOCOL.md](PROTOCOL.md) is the whole
agreement: every message, and the rules that are not messages — reading audio
separately from making sense of it, who gets to end the command, and what each
failure falls back to.

The events back are Home Assistant's own pipeline events, so nothing in
between has to translate them. `wake_word_audio_ms` is where the wake phrase
ends, which is already where speech-to-text starts.

## Was it the wake word

Kaldi re-decodes the 1.4 s before the detection against the wake phrase,
free speech, the phrase without its last word, and its confusables
(`wake.yaml`), and refuses on any of three tests: `prefix` and `last` (is
this the wake word or just speech) and `confusable` ("okay nabu" or "okay
now"). On its own it is too strict for some voices: on the office-multicap
corpus (four Voice PEs, six speakers, the detector at 0.40) it verified 69%
of the wake words the detector caught, and 25% of a child's.

A refusal gets a second opinion from Parakeet's CTC head
(`voice/wake_ratio.py`, from voice-incubator): how much worse "okay nabu"
explains the pre-roll than ordinary speech does, per frame, with near misses
as rivals. Below the wake word's threshold the refusal is overturned. A
`confusable` refusal is put to it as well as a `prefix` or `last` one, since
Kaldi loses "nabu" to "now" on 90 of the 163 real wake words it refuses that
way, and refused 3 of one household's 52 Hey Jarvis as confusables that
Parakeet scored 0.06-0.22. With it, on the office-multicap corpus, 91% of
those wake words were verified, the child's 88%. The threshold can differ by
refusal (`WakeWordCtc.thresholds`): a `prefix` refusal is Kaldi's commonest
mistake on a wake word said from across a room, so Okay Nabu overturns one
up to 1.3 and Hey Mycroft up to 1.4, where their other refusals are
overturned up to 1.1 and 1.2 (1.0 for Hey Mycroft's `confusable`).

An Okay Nabu that Kaldi accepts is put to Parakeet as well, which refuses it
(`vetoed`) when it scores the window above 1.6, or above 1.3 when Kaldi
found a confusable that explains it at least 0.03 per frame better than the
wake phrase, short of the 0.1 that refuses it (`voice/ctc_wake.py`). Most
real wake words are clear of that margin; most near misses Kaldi accepts are
not. A Hey Jarvis that Kaldi accepts is refused above 2.0 only: that
household's 3 false wakes scored 2.13-2.71, its real wake words Kaldi
accepted 1.38 at most. There is no Hey Jarvis corpus to check that against
yet, and its settings are as they were in 0.4.0. A Hey Mycroft that Kaldi
accepts is refused above 1.75: in the one household that sent us Hey
Mycroft, its detector fired about 20 times a day when nobody said it. Kaldi
accepted 4 of those, which Parakeet scored 1.80-2.26, against 1.63 at most
for all but one (3.28) of the real wake words Kaldi accepted.

A refusal of Okay Nabu or Hey Mycroft, Kaldi's or the veto's, is looked at
again on the window 0.3 s later (`WakeWordCtc.second_look`, "The retry"
below), and an acceptance there wakes.

The thresholds move with the sensitivity a person picks on the app's page
(`voice/settings.py`, stored in `<data>/settings.json`). Measured on 1,868
real Okay Nabu windows from Voice PEs' NS and AEC taps (people, the Wake
Word Collective and TTS played in a room), 3,997 synthesized near misses
(787 the detector fires on) and 4,732 windows of speech, music, a quiet room
and television (the detector never fires on them; cut where it would at a
0.05 cutoff, and every 10 s):

| Sensitivity             | Overturn | Veto | Real  | Near misses fired | All near misses | Speech, TV |
| ----------------------- | -------- | ---- | ----- | ----------------- | --------------- | ---------- |
| Fewer false wakes       | 0.9      | 1.4  | 88.0% | 12                | 67              | 4          |
| Balanced (the default)  | 1.1      | 1.65 | 91.9% | 18                | 110             | 8          |
| Fewer misses            | 1.3      | 1.7  | 95.0% | 37                | 208             | 24         |
| 0.3.1 (no `confusable`) | 1.2      | —    | 87.7% | 21                | 136             | 39         |

That table is 0.4.0's settings: every refusal overturned at the one
threshold, the vetoes at the figure shown and 2.0, and no second look. What
came after was measured on other audio (`voice/ctc_wake.py` has it step by
step): 781 recordings people reported from 27 satellites, 1,632 Okay Nabu
said across a room by four people on Voice PE taps with a command straight
after (the detector hears 829 of them at its 0.85 cutoff), 1,200 synthesized
near misses played over those taps, and 116 h of dinner-table speech, read
speech and an office in which the detector was let fire at a 0.05 cutoff
(1,746 times) so that there was something to count.

| Okay Nabu, balanced            | Reported wake words | Room wake words | Near misses | Reported false wakes | Speech, 116 h |
| ------------------------------ | ------------------- | --------------- | ----------- | -------------------- | ------------- |
| 0.4.0                          | 320 of 426 (75.1%)  | 802             | 16          | 24 of 355            | 21            |
| vetoes at 1.6 and 1.3          | 315 (73.9%)         | 800             | 14          | 14                   | 8             |
| and the second look            | 331 (77.7%)         | 810             | 14          | 18                   | 13            |
| and `prefix` overturned at 1.3 | 354 (83.1%)         | 810             | 14          | 24                   | 19            |

So the last row is 0.4.0's false wakes with 34 more of the reported wake
words, and the row above it is three quarters of 0.4.0's false wakes with 11
more: fewer false wakes is close to that row (`prefix` at 1.1, the veto at
1.05: 75.4% and 12 of the 355, where 0.4.0's fewer false wakes had 69.5% and
10). Fewer misses stops at 1.3 for every refusal (`WakeWordCtc.ceiling`):
85.7% and 31, where 0.4.0's had 82.9% and 33.

Both tables have every refusal looked at again. A Home Assistant Green has
the time for that on about four refusals in five: of the wake words the
second look brought back in the timing runs, the Green kept 69 of 74. A
refusal another satellite is waiting on is looked at again only as 0.4.0
did, when the phrase ran into the window's edge ("The retry" below). Each
satellite of several then verifies 334 of the 426 reported Okay Nabu and 18
of the 355 false wakes, and for Hey Mycroft 89.6% close, 40.8% across a
room, 31 of 36 reported, 48 not-it phrases and no reported false wake: the
thresholds and vetoes without the second look. For Okay Nabu that is at or
past 0.4.0 but for the room wake words (800 against 802); for Hey Mycroft
it is past the veto alone (the table's second row), and 1.3 points short of
0.4.0's close wake words, which is what the veto costs. Of 87 Okay Nabu
recordings that arrived after all of this was set (19 wake words, 68 not),
0.4.0 accepts 15 and 2 and this 16 to 18, from one run to the next (Kaldi
dithers its features), and 3.

| Hey Mycroft, balanced, detector at 0.95 | Close | Across a room | Then a command | Reported wake words | Not it | Reported false wakes | Speech, 116 h |
| --------------------------------------- | ----- | ------------- | -------------- | ------------------- | ------ | -------------------- | ------------- |
| 0.4.0                                   | 90.9% | 38.2%         | 90.5%          | 24 of 36            | 66     | 4 of 292             | 74            |
| a veto above 1.75                       | 87.3% | 36.4%         | 87.0%          | 23                  | 41     | 0                    | 9             |
| and the second look                     | 93.3% | 41.5%         | 93.3%          | 25                  | 51     | 0                    | 15            |
| `prefix` at 1.4, `confusable` at 1.0    | 94.5% | 45.8%         | 94.7%          | 33                  | 56     | 0                    | 38            |
| `prefix` at 1.5 instead                 | 95.0% | 47.3%         | 95.3%          | 34                  | 60     | 1                    | 60            |

The fourth row is what the app does. The veto was set on one household's
recordings, where it cost one wake word of 21; on these it costs 3.6 points
of the close wake words, and the second look brings back twice that.
`prefix` stops at 1.4 because 1.5 lets one of that household's false wakes
back in, and half as many again of the windows of overheard speech, for 1.5
points across a room.

Percent of every wake word said (1,200 close, 1,200 across a room, 600 with
a command straight after), heard by the detector or not; "not it" is of 2,430
recorded phrases that are not the wake word, and the speech is the same
116 h with the detector at a 0.10 cutoff. The detector's own cutoff is the
other half of this, and it is set on the satellite, not here: at 0.87
instead of 0.95, with the fourth row's settings, 95.5%, 48.7% and 96.0%, the
same 33 of 36, 57 phrases that are not it, no reported false wakes, and none
accepted in the 116 h at either cutoff. For Okay Nabu a lower
cutoff buys more and costs more: at 0.69 instead of 0.85 the room wake words
verified go from 810 to 984 of the 1,632, the near misses from 14 to 28 of
the 1,200, and nothing in the 116 h is accepted at either.

Of 138 Okay Nabu recordings users sent (`pytest -m audio`), most because the
app got them wrong, balanced gets 109 right, 0.3.1 97. The four households
that sent them do best at different steps: two at fewer misses (49 of 51,
31 of 43), two at fewer false wakes (31 of 33, 8 of 11).

The veto moves less than the overturn threshold, to 1.05 and 1.35. It was
1.65 for the sake of two of one household's real wake words (1.54 and 1.61);
at 1.3 it refuses 3 more of the 426 reported wake words and 6 of the 20
reported false wakes left to it, and the second look brings back more than
it costs. The veto of any acceptance (above 1.6) stays where it is at every
step. Hey Mycroft's thresholds move by the same 0.2, up to its ceiling of
1.5, measured on the audio above: fewer false wakes 93.4% close and none
of the 292 reported false wakes, fewer misses 95.8% and 1. Its veto does
not move. Hey Jarvis's move by 0.2, untested.

## Which satellite answers

Several satellites in earshot of one person open one run each for the same
wake word. Verifying them all, first come first served, put the nearest
satellite behind every other one at the decoder, and Home Assistant then let
the first one accepted take the wake word. Now the runs of one wake word that
arrive within 1 s of each other are one utterance (`voice/arbitration.py`,
from voice-incubator). The satellite that heard it furthest above its
background answers, and the rest are told `answered_elsewhere`, most without
being decoded.

How far above the background is the 90th percentile of the wake word audio's
20 ms frame levels minus the 10th, in dB. A run is verified as soon as it
arrives if it heard the wake word better than every run already in the
running. The first one always does: holding it for satellites that may never
come would slow every wake word in a home with one. A clearer run that
arrives meanwhile starts at once too, and its verdict decides. A run that
heard it worse than one already being verified waits, and is decoded only if
that one is refused. With satellites arriving in an order that has nothing to
do with distance, N of them start about 1 + 1/2 + ... + 1/N decodes, not N.

A refusal passes the turn to the next clearest still waiting, unless the
refusing satellite heard it 6 dB clearer than the rest, in which case nobody
answers. Every run has its answer within 1.5 s, inside Home Assistant's 2 s
deadline.

In a test with two Voice PEs in one room, arrivals came 16–70 ms apart, and
the farther one arrived first 3 times in 7. Back when a clearer run waited
for the one being verified, those three took 416–490 ms to reach a verdict
against about 290 ms otherwise.

One info line per decision names every satellite, its clarity and how long
after the first it arrived. That spread is what would justify holding the
first run briefly, if nearer satellites turn out to arrive too late.

The level is measured on the audio Home Assistant sends. From an ESPHome
satellite that is the channel its speech-to-text asks for: the non-enhanced
one for Home Assistant Cloud, which wants neither noise suppression nor
automatic gain, and the enhanced one otherwise, whose gain control flattens
how near the talker was.

## Where the command begins

The detection is a poor place to start speech-to-text: the detector fires as
the short pause after the wake word ends, so a command said straight after
it loses its first word ("turn on the ceiling light" heard as "on the
ceiling light"). Parakeet's CTC head finds the wake phrase again, as
voice-incubator does to split a call, given 0.3 s past the detection, and
speech-to-text starts there -- never earlier than 20 ms after Kaldi's own
end of the phrase. Measured with Parakeet's transducer starting cold at the
cut, of commands after accepted wake words:

| cut              | first word intact | first word lost | a stray word first |
| ---------------- | ----------------- | --------------- | ------------------ |
| the detection    | 77%               | 16%             | 7%                 |
| Kaldi's end      | 77%               | 11%             | 12%                |
| placed (default) | 81%               | 12%             | 7%                 |

After a refusal the second opinion overturned, Kaldi's end is from the
alignment it refused, which can end inside the wake word, and Parakeet's
placement can follow it there: speech-to-text heard "Abu, turn on the
light". So after such a refusal it never starts more than 0.3 s before the
detection. Measured the same way, on 1,028 commands said after an "Okay
Nabu" that was overturned at balanced (office recordings of four speakers,
each run through the verifier as the app runs it):

| cut                                | first word intact | first word lost | a stray word first |
| ---------------------------------- | ----------------- | --------------- | ------------------ |
| placed                             | 70.8%             | 5.0%            | 13.0%              |
| placed, at most 0.3 s before (now) | 72.5%             | 5.1%            | 11.7%              |
| placed, at most 0.2 s before       | 72.6%             | 5.6%            | 11.2%              |

It moves 12% of those boundaries (17% after `last`, 9% after `prefix`, 2%
after `confusable`). A wake word Kaldi accepted keeps its placement: the
same floor would move 14 of 1,903 and gain nothing. The info log says where
speech-to-text started, beside the detection, and after an overturned
refusal also Kaldi's and Parakeet's ends.

`--split kaldi` and `--split none` send the others.

## The model it downloads

The second opinion and the placement need Parakeet TDT-CTC 110M's encoder and
CTC head (int8, about 174 MB; NVIDIA's, CC-BY-4.0), which the app downloads
the first time it starts, checks against their SHA-256, and keeps in
`/data/models` (`var/models` outside the Supervisor, or `--models-dir`). Until
then it verifies with Kaldi alone and starts speech-to-text just after
Kaldi's end of the phrase. `--no-ctc` keeps it that way.

## Where the command ends

Silero VAD and microVAD run on the same audio and the louder of the two is
believed, because each is deaf to things the other hears: a child's commands,
loud and clear to speech-to-text, were 0.3 s of speech to Silero and left the
command unstarted for 15 s, where microVAD heard a third of them as speech.
microVAD in turn hears more of what is not speech.

Two things come from the wake word audio, which the app has in hand because
the whole run is streamed to it. Silero hears the command raised to a level it
can work with when the wake word was quiet, and it hears the wake word first —
started cold at the split it scored a command said straight after the wake
word ~0.4, where it had heard speech all along ~0.8. Only the detector's copy
is touched; the audio Home Assistant holds is as it came.

Home Assistant sends the silence the person's voice activity sensitivity asks
for, and the app adds a constant to it: that number is calibrated against Home
Assistant's own segmenter, and against these two detectors the same wait is
longer. The three choices keep their spacing, which is the part that has to
survive — it is a promise about how long someone may pause, not a tuning of
this detector.

## The verifier

Kaldi, vendored in [voice/kaldi](voice/kaldi): four grammar-constrained
decodes of one acoustic model — the wake phrase, free background speech, the phrase minus its
last word, and the phrase's known confusables. The wake word is accepted when
the phrase beats background on its prefix _and_ on its last word, and no
confusable beats it by much. Those are three separate decisions and they fail
separately: "okay now" loses on the last word, "okay naruto" on the confusable
margin.

`wake.yaml` is where the phrases, confusables, pronunciations and thresholds
live, with the measurements behind each number.

The code is a copy of [wyoming-wake-kaldi][]'s, not a dependency on it. That
project is a Wyoming server, and this app does not speak Wyoming to it -- it
reached past the server into internals nobody promised to keep. Dropping the
server left code that imports nothing but the standard library and PyYAML, so
there is no package to install and no Wyoming to carry. A copy under a name of
its own also cannot be shadowed by an installed or editable copy of the
original, which is a failure that looks like a wrong answer rather than an
import error. `voice/kaldi/__init__.py` says what was changed.

### Editing a wake word

The Settings page edits a wake word's confusables and, under Advanced, the
pronunciations of its words (`voice/wake_editor.py`). The server also takes
edits to the words of Parakeet's second opinion on it, its spellings and its
rivals, but the page doesn't show them: an added spelling only moves where
the command starts, and rivals that differ from the confusables changed no
verdicts on the recordings we have. An edit is kept as what was added
to and taken from the shipped lists (`wake.yaml`'s, and `WAKE_WORDS` in
`voice/ctc_wake.py`), in `<data>/wake_words.json`, so a release that
changes the shipped lists still applies it (`wake_edits.WakeEdit`). Its
graphs are built under `<data>/wake-train/<signature>`, and found there
again on the next start.

Saving builds the wake word's four graphs and starts a decoder on all twelve
while the old one goes on verifying, swaps them, and stops the old one once
its decodes are done (`KaldiVerifier.apply_edit`): about 2 s on a desktop
PC, not yet timed on a Home Assistant Green. An edit that leaves Kaldi's
graphs as they are -- spellings and rivals alone, sent without the page --
skips all that; either
way Parakeet's graphs for the wake word are rebuilt, about 10 ms on a
desktop PC. A saved edit that no longer loads, after an update, leaves that
wake word as shipped and the page shows why.

The second opinion scores the first shipped spelling, which cannot be taken
out (`edited_spellings`, and the editor refuses it): `threshold` and `veto`
were set for it, and the next one left could be "okay now". Every spelling
places the end of the wake word; one that is also a rival is no rival. A
spelling may be only the start of the wake word ("okay now" of "okay
na|bu"); voice-incubator marked those so as to end the phrase no earlier
than Kaldi did, which placement here never does anyway (`KALDI_LEAD`), so
the mark is gone. The
page keeps the rivals in step with the confusables: one added there is
added as a rival too, unless it is a spelling or written in `/ipa/`, and
one taken out is taken out of the rivals. A shipped confusable put back
puts back its rival only if it had one, since Okay Nabu's rivals leave out
25 of its confusables on purpose. A debug export carries
`wake_words.json` beside `wake.yaml`.

Each wake word can also have a sensitivity of its own (`settings.json`'s
`wake_words`, `Verifier.sensitivity_for`), which a recording reports as the
one it was checked at. The page sets it beside the confusables, with the
one its tagged recordings suggest (`wake_debug/suggest`, shared with the
Debug page's card through `util/sensitivity-suggestions.ts`).

For this the image keeps what building graphs runs
(`SpeechTools.graph_tools`): thirteen Kaldi programs, three of OpenFST's,
`mkgraph.sh`, Kaldi's `make_lexicon_fst.py` and the model's tree. Most of
the libraries they link the decoder already did, so the image grew by
about 14 MB (458 to 471 MB, standalone). Kaldi's `prepare_lang.sh` is not among them: it needs Perl with
modules Debian's `perl-base` lacks, another ~50 MB. `voice/kaldi/lang.py`
does its part in Python instead, and `tests/test_lang.py` checks its output
against the script's, file for file; the image's twelve graphs are
byte-identical either way.

### The retry

A detector that fires before the speaker has finished leaves the last phoneme
outside the window, and the thresholds are then applied to a truncated phrase.
When the alignment puts the end of the phrase hard against the end of the
window, that is what happened, and the window slides forward over audio from
after the detection.

Only then. Measured across four speakers in the experimental app, sliding
_always_ cost two of them (-1.4 and -2.8 points) what it gained the one being
truncated; sliding only on a pinned split gained +3.8 and +0.7 and took nothing
from anyone. Audio for the whole run is already arriving, so this is the app
waiting rather than asking Home Assistant for anything.

That slide puts the later window in place of the first before Parakeet is
asked, which is what made sliding always cost: Parakeet would have
overturned the first window's refusal and was never asked about it. Okay
Nabu and Hey Mycroft do it the other way round (`WakeWordCtc.second_look`).
Kaldi and Parakeet judge the window that ends at the detection; if they
refuse it, for whatever reason, both judge the window 0.3 s later, and
either acceptance wakes. Against the pinned slide, with 0.4.0's thresholds,
Hey Mycroft's close wake words went from 90.9% to 94.4% and those across a
room from 38.2% to 42.3%, where sliding always gave 94.1% and 41.2%; Okay
Nabu's reported wake words from 75.1% to 78.9%, where sliding always gave
78.2%.

Home Assistant accepts a detection it has no verdict for after 2 s, so a
refusal that comes late is a false wake, and the second look is fitted to
that on a Home Assistant Green ("How long it takes" below):

- **It adds one Kaldi decode and no encoding.** Parakeet's opinion of the
  later window is read from the encoding placement already has, which ends
  where that window ends; the frames before the window are dropped
  (`CtcWake.without_lead`). An encoding of its own for the later window put
  the verdict 0.2-0.3 s later still. The score differs a little from the one an
  encoding of that window alone gives (0.31 standard deviation, no bias),
  and every figure above is with the one the app reads.
- **A refusal that took more than 0.8 s stands** (`SECOND_LOOK_BY`,
  `detail.no_second_look`): the second decode is 0.5-0.6 s on a Green while
  the encoder runs. One refusal in five came too late there.
- **So does one that another satellite's run waits on**
  (`VerifyRequest.held_up`): that run is verified after this one, or beside
  it at the same decoder, and it already has the least time.
- **Neither holds for a phrase against the window's edge**, the one case
  the slide always decoded again: it takes no longer than it did.
- **The verdict keeps both looks.** Its detail is the look it reports, the
  later one when that accepted or found a phrase to place, with the other
  in brief beside it (`detail.first_look`, `detail.second_look`: Kaldi's
  verdict and Parakeet's score), so that the Debug page can work the
  verdict out again at another sensitivity ("A sensitivity from the tags"
  below).

### How long it takes

The Voice PE gives up on a verdict 2 s after it starts streaming, and the run
reaches the app a little after that. On a Home Assistant Green (4x
Cortex-A55), from the run's first audio to the verdict, over 81 recorded wake
word windows with the 0.3 s after the detection arriving in real time: a
median 0.79 s, 0.86 s for the slowest tenth, 1.03 s at most. The same windows
took 1.32 s, 2.09 s and 3.16 s before the changes below, and 18 of the 81
took longer than 1.8 s. Those figures are with the confusable search capped,
as it was from 0.2.2 to 0.3.0; it is uncapped again now (below).

- **The Kaldi decode** is about 0.26 s of that on the Green (0.44 s at most).
  One process, shared by every wake word, runs the neural net once (about
  70 ms) and each of the four graph searches in a thread of its own, keeping
  only the best path rather than a lattice (Kaldi's `FasterDecoder`). In two
  processes with lattices it took 0.57 s, and in one 0.82 s; costs and
  alignments came out the same. The decoders take 90 MB resident.
- **The searches are narrowed**, except the confusable one: the other three
  have a beam of 8 instead of 10 (`decoder.beam`), 9% off. The confusable
  search keeps a beam of 10 (`decoder.confusable_beam`): at 8 it accepted
  106 of 787 near misses, against 96. It is not capped
  (`decoder.confusable_max_active: 0`). A cap of 1500 took 17% off the
  decode, but let near misses through: 35 of the 787 against 31, and 176
  of 3,997 TTS near misses against 151 ("okay nebula" 19 of 500 against 3).
  On the Green, over 300 wake word and near-miss windows in three rounds,
  the decode without the cap took a median 23% longer (290-370 ms against
  250-300 ms) and 90-150 ms more for the slowest tenth (450-590 ms).
- **Parakeet's encoder**, about 0.34 s a slice on the Green, runs beside the
  decode rather than after it, for the second opinion's window and for
  placement's. Placement reads from 1.5 s before the detection, so it needs
  nothing from Kaldi until it scores.
- **A second look** (above) is the slowest verdict one satellite gets. Over
  174 Okay Nabu and Hey Mycroft windows in two rounds, about a third of
  them accepted at once, a third on the second look and a third never:
  accepted at once a median 0.81 s, 0.86 s for the slowest tenth, 1.04 s at
  most (0.80, 0.91 and 1.71 s in 0.4.0); accepted on the second look 1.03,
  1.33 and 1.65 s; refused after it 1.10, 1.33 and 1.44 s; refused with no
  time for it 0.89, 0.99 and 1.05 s (a refusal in 0.4.0: 0.62, 0.90 and
  1.12 s).
  Started as its own decode and encoding once Kaldi had refused, the second
  look took 1.3 s, 1.7 s and 2.0 s to refuse.
- **When two satellites are verified at once**, the one that heard the wake
  word better goes first at the decoder and at Parakeet: it is the one that
  answers. Two satellites 50 ms apart, the later one nearer: the nearer one's
  verdict took a median 1.16 s, 1.32 s for the slowest tenth and 1.63 s at
  most, against 1.42, 1.68 and 1.80 s in arrival order, and 1.64, 2.16 and
  2.82 s before the decoder's threads. What both refuse is the slow case,
  the second waiting its turn for the first's refusal: over 58 such windows
  its verdict took 1.38, 1.83 and 2.05 s (1.39, 1.87 and 2.11 s in 0.4.0).
  That is why a refusal another satellite waits on is not looked at again:
  with a second look, the first satellite's own refusal took 1.57, 2.08 and
  2.28 s beside the second's.

Tried and dropped, for changing nothing: compiling the decoder and Kaldi's
search for the A55 (`-O3 -mcpu=cortex-a55`), a decoder typed for the graphs'
`ConstFst`, and taking the best path without determinizing a lattice. The
search is bound by memory, not by instructions. A 1.2 s window saved 7% and
changed 305 of 7,042 verdicts both ways; the confusables were measured
against 1.4 s. Also dropped: a `max_active` below 500 (300 refused 0.2% more
wake words, 200 0.8% more), splitting the confusables across graphs searched
side by side (slower: each repeats the filler loop), and two copies of the
decoder for two satellites (the Green's four cores are already busy).

On a desktop x86 the decode is about 20 ms, and an accepted wake word waits
mostly for the 0.3 s past the detection that placement reads.

## Debugging wake words

Debug mode keeps every wake word the app is asked to verify, so that someone
can listen to what was accepted and refused, say which really were the wake
word, and hand the lot to whoever is tuning the verifier. It is
`voice/wake_debug.py`, behind the app's page.

- **Turning it on.** The switch on the page (**Voice Support** in the sidebar,
  through ingress). It is kept in `/data/wake_debug/settings.json`, so it
  survives restarts and updates.
- **What is kept.** Every run whose `run-start` names a wake word the app
  verifies, whatever became of it: accepted, refused, told another satellite
  answered, or ended before it was decided. The run's audio from up to 5 s
  before the detection to 1 s after it, as much of that as arrives within 3 s,
  as a WAV; beside it, a JSON of what the app made of it: the verdict with
  Kaldi's scores, the second opinion and Parakeet's placement, the boundary
  sent to Home Assistant, how long the answer took, the clarity, and every
  satellite that heard the same wake word. Both are written after the run has
  its answer, in the background, so no run waits on the disk.
- **How many.** The newest 500. Past that, the oldest untagged recording makes
  room, and the oldest tagged one only when all are tagged.
- **One wake word, several satellites.** Runs the arbiter compared share an
  `utterance` id, and the page shows them as one row: the run that decided
  it (the one that answered; else the clearest the verifier judged), with the
  others nested inside. A run told `answered_elsewhere` is shown as
  _Answered elsewhere_, not _Rejected_, with who answered and what its own
  verifier made of it: Home Assistant was told it was rejected, but the wake
  word was answered. `refused_elsewhere` stays _Rejected_, since nobody
  answered. The counts and the filters are of wake words, by the deciding
  run; a satellite filter keeps a wake word any satellite of it heard.
- **Tags.** `wake_word` or `not_wake_word`, kept in the recording's JSON.
  Tagging a wake word's row tags every satellite's recording of it, since
  they all heard the same thing; a nested row tags its own, for audio that
  did not carry the wake word as far. The page holds each tag against the
  verdict: a refused wake word tagged as real was _missed_, an accepted one
  tagged as not is a _false wake_. A run another satellite answered before
  it was decoded, or one accepted because verifying failed, has no verdict
  to hold a tag against.
- **A sensitivity from the tags.** `wake_debug/suggest` judges every tagged
  recording again at each sensitivity, from what its verdict kept: Kaldi's
  result, and the score and rival margin behind a second opinion or a veto
  (`Verifier.judged_at`, by `ctc_wake`'s own limits, so the two cannot drift
  apart). Nothing is decoded again, so it is instant, and exact for a
  recording kept by this version: on the 258 clips of the wake audio suite,
  replayed at each sensitivity, it agreed with all 774 verdicts. A recording
  whose verdict kept too little (from before the veto, or before
  `confusable` refusals were scored; never decoded) is counted as skipped.
  Okay Nabu and Hey Mycroft wake on either of two looks ("The retry"
  above), and a verdict that took both kept both, so it is judged again
  from both. One accepted at the first look kept only that: at a
  sensitivity that would have refused it there, nothing says what the later
  window held, and the recording is skipped; so is a refusal from before
  the second look. On 1,390 recordings replayed at each sensitivity, that
  was 58 (49 Okay Nabu, 9 Hey Mycroft, all for fewer false wakes), and the
  other 4,112 verdicts agreed. Guessing instead that the later window would
  have refused them too would have been wrong for 18 of the 58: it brought
  back 17 of their 48 wake words and 1 of their 10 false wakes. Leaving
  them out flatters fewer false wakes, since most of them are wake words it
  would have missed: over all 868 Okay Nabu recordings it gets 22 fewer
  right than balanced, and over the 819 counted, 5 fewer.
  A wake word several satellites heard counts once, accepted if any would
  have been. The page suggests the sensitivity with the most right when it
  beats the one in use by at least 2 (`SUGGEST_MIN_GAIN`), with at least 5
  of each tag (`SUGGEST_MIN_EACH`), so that a household that tagged only its
  misses is not sent to fewer misses for free. Edits to a wake word's
  confusables or pronunciations change what Kaldi would say, which the kept
  verdicts do not know.
- **The archive.** `GET /api/wake_debug/archive.zip`, or `?tagged=1` for the
  tagged ones, is a zip streamed as it is written, with no copy on disk:
  `audio/<id>.wav`, `metadata.json` (the app's version, verifier settings and
  wake words, and every recording's record), `wake.yaml`, and a README that
  says what each field means. Home Assistant's own pipeline is not in it: what
  the app is told about a run is the `run-start`, and that, with what the app
  did, is what is kept.
- **Loudness.** Satellites send what their microphones heard: in 31 calls
  recorded on a Voice PE, the wake word's loudest stretch was at a median of
  -36 dBFS and as low as -44. Each recording keeps its level
  (`audio.level_db`, measured as clarity is), and the page plays it with
  that brought to -20 dBFS, at most 36 dB louder or 12 dB quieter, through a
  limiter at -3 dBFS. **Even out loudness** switches it off. The WAVs and the
  archive keep the satellite's own level.
- **Backups.** `wake_debug/recordings` is in `backup_exclude`: up to 500
  recordings of the household are not something to copy into every backup.
  The switch is backed up.

The page is built from `frontend/` with the ESPHome Device Builder's stack and
look (Lit, Home Assistant's Web Awesome, rspack), served on the ingress port
(8099) to the Supervisor's ingress proxy and nothing else. It speaks the
Device Builder's websocket shape over `/ws`, and serves each recording's WAV
and the archive over HTTP beside it (`voice/ui/server.py`).

## Failing open

Every failure path accepts the detection: an app that is down, slow, confused,
or has no model for the wake word. Wrongly accepting costs one unwanted
command; wrongly refusing costs a device that no longer answers its name. Only
a verifier that ran and said no refuses, or another satellite that heard the
same wake word better and answers it.

The same holds for the command's end. An app that goes away mid-run ends the
command where it went, and one that stays connected but never ends it is cut
off at Home Assistant's cap of 15 s, because one app going quiet must not
leave a command that never ends.

## Building

The Kaldi and OpenFST binaries and the acoustic model are ~255 MB that no
package index serves, so they are staged before the image is built:

```bash
script/stage_build [path to a wyoming-wake-kaldi checkout]
```

The decoder daemon is built from the vendored source against those binaries.
Without it every decode spawns its own Kaldi process, which works: on one
window of "okay nabu", 42 ms with the daemon against roughly 200 ms without.

```bash
bash voice/kaldi/decoderd/build.sh "$PWD/local/wake-kaldi-tools"
```

An image built without any of this still builds and still runs. It reports no
wake words, and Home Assistant never asks it anything.

## Running it while working on it

The app is an ordinary server, so it does not have to be an app to be used.
Run it from a checkout:

```bash
python3 -m voice --port 10900 --wake-config wake.yaml --train-dir var/wake-train
```

and add it in Home Assistant from **Settings → Devices & services → Add
integration → Voice**, which asks for a host and port when there is no
Supervisor to install an app from. Without `local/` staged it will start and
report no wake words, which is enough to exercise everything but the decode.

The page is off unless asked for. Build it once, and serve it beside the app;
recordings go in `--data-dir`, which is `/data` when there is one and `var/`
otherwise:

```bash
cd frontend && corepack pnpm install && corepack pnpm build && cd ..
python3 -m voice --port 10900 --ui-port 8099 --data-dir var
```

or, while working on the page, run its dev server too (it proxies `/ws` and
`/api` to 8099):

```bash
cd frontend && corepack pnpm dev    # http://localhost:5173
```

The standalone image serves the page the same way: pass `--ui-port`, publish
the port, and mount a volume at `/data` to keep what it records.

The standalone image runs as any user (`user: 3000:3000` in Compose,
`runAsUser` in Kubernetes). It writes only to `/data`, which a new named
volume starts out writable by everyone; a bind mount or a Kubernetes volume
has to be writable by that user (`fsGroup`). It also writes a temporary WAV
file for every wake word it checks, so on a read-only root
(`read_only: true`, `readOnlyRootFilesystem: true`) mount a tmpfs at `/tmp`
too. Without one it falls back to `/data/tmp`.

For a development tree, `local/wake-kaldi-tools` and `local/wake-kaldi-models`
can be symlinks into a wyoming-wake-kaldi checkout rather than copies.
`script/stage_build` makes real copies, which is what a Docker build needs.

## Tests

```bash
python3 -m pytest
```

### Wake words people reported

`tests/test_wake_audio.py` replays wake words people reported through the
real verifier, and checks each against what it really was. The audio is
never committed: it is people's voices, and this repository is public. It
goes in `var/wake-audio/` (git ignores `var/`):

```
var/wake-audio/
  okay-nabu/           any spelling of a wake word the verifier has
    positives/*.wav    the wake word: must be accepted
    negatives/*.wav    not the wake word: must be rejected
```

WAVs from the debug page go in as they are. Where the satellite's detection
falls matters, and it is 1500 ms into every one of them: Home Assistant hands
the app 1.5 s of audio before an ESPHome satellite's detection. On 51 tagged
recordings from one household, moving it 100–700 ms either way turned 4 of
15 rejected near misses into accepted ones. A WAV made any other way should
be trimmed to the same shape, the phrase ending about 1.3 s in, or have a
`<name>.json` beside it: `{"detection_ms": 2300}`, or the debug page's own
record of it, whose answer then shows beside today's.

A table of every clip's verdict is printed at the end. These are off unless
asked for, since a clip the verifier still gets wrong fails:

```bash
python3 -m pytest -m audio
```

They run at the balanced sensitivity; to replay them at another, set
`WAKE_AUDIO_SENSITIVITY` to `fewer_false_wakes` or `fewer_misses`.

They need what the app needs to verify: Kaldi staged (`script/stage_build`)
and Parakeet in `var/models`, which the app downloads on its first start, or:

```bash
python3 -c 'import asyncio, pathlib; from voice.downloads import ensure_model; asyncio.run(ensure_model(pathlib.Path("var/models")))'
```

Without either, or without any clips, they are skipped.

A replay gives the app's verdict to the last digit only with what the image
runs: its Kaldi build (rhasspy-speech at the revision the `Dockerfile` pins,
and `verify_decoderd` built against it with
`voice/kaldi/decoderd/build.sh`), its onnxruntime and numpy, and one OpenBLAS
thread (`tests/conftest.py` sets that). With other versions, Kaldi's and
Parakeet's scores move by a few hundredths or thousandths, which turns a
wake word right at a threshold.

[wyoming-wake-kaldi]: https://github.com/OHF-Voice/wyoming-wake-kaldi
