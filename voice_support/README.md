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
as rivals. Below the wake word's threshold the refusal is overturned. For
Hey Mycroft only a `prefix` or `last` refusal is put to it; for Okay Nabu
and Hey Jarvis a `confusable` one is too, since Kaldi loses "nabu" to "now"
on 90 of the 163 real wake words it refuses that way, and refused 3 of one
household's 52 Hey Jarvis as confusables that Parakeet scored 0.06-0.22. With it, on the
office-multicap corpus, 91% of those wake words were verified, the child's
88%.

An Okay Nabu that Kaldi accepts is put to Parakeet as well, which refuses it
(`vetoed`) when it scores the window above 2.0, or above 1.65 when Kaldi
found a confusable that explains it at least 0.03 per frame better than the
wake phrase, short of the 0.1 that refuses it (`voice/ctc_wake.py`). Most
real wake words are clear of that margin; most near misses Kaldi accepts are
not. A Hey Jarvis that Kaldi accepts is refused above 2.0 only: that
household's 3 false wakes scored 2.13-2.71, its real wake words Kaldi
accepted 1.38 at most. There is no Hey Jarvis corpus to check that against
yet. A Hey Mycroft that Kaldi accepts is refused above 1.75: in the one
household that sent us Hey Mycroft, its detector fired about 20 times a day
when nobody said it. Kaldi accepted 4 of those, which Parakeet scored
1.80-2.26, against 1.63 at most for all but one (3.28) of the real wake words
Kaldi accepted.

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

Of 138 Okay Nabu recordings users sent (`pytest -m audio`), most because the
app got them wrong, balanced gets 109 right, 0.3.1 97. The four households
that sent them do best at different steps: two at fewer misses (49 of 51,
31 of 43), two at fewer false wakes (31 of 33, 8 of 11).

The veto moves less than the overturn threshold, to 1.4 and 1.7: at 1.5,
balanced refused two of one household's real wake words (1.54 and 1.61), and
moving fewer misses' up as far lets through false wakes scored 1.78 and
1.80. The veto above 2.0 stays where it is at every step. Hey Jarvis's and
Hey Mycroft's thresholds move by the same 0.2, untested.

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
- **When two satellites are verified at once**, the one that heard the wake
  word better goes first at the decoder and at Parakeet: it is the one that
  answers. Two satellites 50 ms apart, the later one nearer: the nearer one's
  verdict took a median 1.16 s, 1.32 s for the slowest tenth and 1.63 s at
  most, against 1.42, 1.68 and 1.80 s in arrival order, and 1.64, 2.16 and
  2.82 s before the decoder's threads.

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

### Load a locally prepared wake word

Start the app with `--prepared-wake-dir /path/to/prepared` to read selected
Kaldi packages from a trusted administrator-managed directory. Each wake word ID has
its own directory with `bundle.json`, `wake.yaml`, and the prebuilt graphs.
The package's graph signature must match its phrase recipe and the running
verifier must use the same acoustic model.

Write `active.json` as a map from wake word ID to the SHA-256 of
`<wake_id>/bundle.json`. The app reads the file at startup. Replace the
file atomically and send the app SIGHUP to load additional packages. Use a
new ID for a different package. Restart the app to rebuild its set of loaded
packages from the current list.

Inspect `GET /info` for the exact digest after its decoder is ready. The
built-in words continue to use their configured decoders during loading.

The wake word editor shows each loaded phrase alongside the built-in ones.
It saves changes to pronunciations and confusables in the app's data directory.
Reset restores the packaged graphs. Keep each package in place and unchanged
while the app runs. The digest identifies the original package even when
local edits are active.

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
