# The protocol

What Home Assistant and this app say to each other.

Two things are asked of the app: what it can do (`GET /info`) and one run
(a websocket at `/run`). A run is one interaction — audio arrives from the
moment a satellite starts streaming until the stream ends — and the app is
sent that audio whether or not there is a wake word to verify, because
endpointing, and later speaker identification, need the same stream.

## Being found

Installed as an app, the Supervisor knows where it put it and tells Home
Assistant. Anywhere else — the standalone image, a checkout, a Home
Assistant on another machine — the app says so itself, over mDNS:

```
Voice Support (hostname)._voice-support._tcp.local.   port 10900
```

Named after the integration that looks for it, the way `_wyoming` and
`_esphomelib` are named after theirs: where the code is hosted may change,
what it speaks will not. Only the address is advertised, because `GET
/info` answers everything else and nothing in a TXT record has to be kept
in step with it.

`--no-mdns` turns it off.

## `GET /info`

```json
{
  "name": "Voice Support",
  "version": "1.0",
  "api_version": 1,
  "wake_words": [{ "id": "okay_nabu", "phrase": "okay nabu" }],
  "max_run_ms": 30000
}
```

`wake_words` is a standing decision, not a per-detection one: a satellite told
to send wake word audio detects at a lower threshold, trusting that something
downstream will catch what that lets through, so Home Assistant has to know
before a detection whether anything will. An app that reports none is still
sent audio, and still endpoints.

`max_run_ms` is how much audio the app will hold. Home Assistant does not need
it to function, but a ceiling that only shows up as silence is a ceiling
nobody can debug.

When a prepared catalog is enabled, the app includes `prepared_catalog: true`
and `prepared_bundle_digests`, a map of wake-word IDs to the SHA-256 of each
loaded package's `bundle.json`. An empty map means the app supports this
confirmation and has loaded no prepared packages. Built-in and manually
configured phrases have no entry. The app reports a digest only after its
decoder started and the same ID is present in `wake_words`. The digest
identifies the source package. Local changes in the wake word editor leave
this digest unchanged.

## One run

```
HA  -> text    {"type": "run-start", ...}
HA  -> binary  16 kHz 16-bit mono PCM, continuously
HA  -> text    {"type": "audio-end"}
```

One websocket per run. Audio frames have nowhere to carry a run id, so a
shared connection would mean tagging every chunk of every satellite's audio;
a connection on the Supervisor's network costs a handshake, and a run that
wedges then takes nothing else with it.

`run-start`:

```json
{
  "type": "run-start",
  "satellite_id": "assist_satellite.kitchen",
  "wake_word_phrase": "okay nabu",
  "wake_word_audio_ms": 1500,
  "silence_seconds": 0.7
}
```

A phrase may have more text before or after the wake word, such as a
satellite's `Internal - MWW - Okay Nabu`. It names a wake word when the wake
word's words are in it, whole and in order; case and the separators between
words don't count, so `okay nabu 2` names `okay_nabu` and `okaynabu` or
`nokay nabu` do not. When it names more than one, the one with the most words
wins. The app answers with the phrase it was given.

`wake_word_phrase` names a wake word only when Home Assistant wants it
verified: the satellite sent wake word audio, and the phrase names a wake
word the app offered in `/info`. Otherwise it is `null`, and the app only endpoints. That covers a
button press, a follow-up question, and a satellite that sends no wake word
audio. `wake_word_audio_ms` is where the detection ended in the audio, `0`
when there is no wake word audio. It is sent with a wake word Home Assistant
does not ask to have verified too, because it is still where the command
starts. Home Assistant 2026.12 names the satellite's wake word even with no
wake word audio; the app treats a phrase with `wake_word_audio_ms: 0` as no
wake word, because verifying it would mean waiting for the whole run.
`silence_seconds` is the user's VAD sensitivity, already resolved
to seconds by Home Assistant; `null` means do not endpoint at all, which is
what a run with voice activity detection switched off looks like.

The audio format is fixed. There is no resampling in the app, and a format
field would only suggest otherwise.

## What the app says back

```json
{"type": "wake-word-end",
 "wake_word_output": {"wake_word_phrase": "okay nabu",
                      "wake_word_audio_ms": 1480}}

{"type": "wake-word-rejected",
 "wake_word_output": {"wake_word_phrase": "okay nabu", "reason": "last"}}

{"type": "stt-vad-start", "timestamp": 1840}

{"type": "stt-vad-waiting", "timestamp": 1800}

{"type": "stt-vad-end", "timestamp": 4120}

{"type": "error", "code": "...", "message": "..."}
```

These are Home Assistant's own pipeline events, with their own names and their
own fields, and they are passed through rather than translated. The split is
not a new idea needing a new message: `wake_word_audio_ms` in `wake-word-end`
is already where speech-to-text starts. `stt-vad-start` and `stt-vad-end` are
what satellites animate on today, so an app that endpoints without sending
them would leave devices looking dead while someone talks to them.

`timestamp` is milliseconds from the first audio byte of the run, which is the
same clock Home Assistant's chunks already carry.

`stt-vad-waiting` says the wake word was accepted and nobody has spoken since:
someone said the wake word and paused, waiting to hear that they were heard.
Home Assistant may then end speech-to-text and ask for the command: its reply
is a short sound that continues the conversation, so the satellite listens for
the command in a run of its own. It is sent at most once a run, only after a
wake word the app verified, never after `stt-vad-start`, and only when nothing
has sounded like speech for a moment, so that it does not land on a command
just begun. A Home Assistant that does not know it, or does not ask, ignores
it: the pause is waited out as before, in silence. (Prototype: the name and
the timing, 1.5 s after the wake word by default, are not settled. On a Voice
PE, Home Assistant's sound starts about 0.1 s after this message. At 0.7 s, a
command begun about 0.4 s after the wake word was asked over: the app had not
yet heard it as speech, and the satellite closed its microphone for the sound
(2 of 2 in a speaker test, against 0 of 9 begun 0.3-0.5 s after it at 1.5 s).
The cost of a long one: someone who waits to be asked waits longer. Someone
who pauses about that long and then speaks into the sound loses their words
until the satellite listens again, about a second after the sound starts.)

A rejection ends the run. The app sends nothing else and Home Assistant closes
the connection.

`reason` is for logs. Besides the verifier's own (`prefix`, `last`,
`confusable`), two say the run lost to another satellite's run (below):
`answered_elsewhere`, and `refused_elsewhere` when a satellite that heard the
wake word clearly better refused it.

## Several satellites, one wake word

Several satellites that hear one wake word open one run each, and nothing in a
run says the others exist. The app groups them: runs with the same wake word
whose `run-start`s arrive within 1 s of the first are one utterance, told apart
by `satellite_id` (a run without one is a satellite of its own).

The satellite that heard the wake word furthest above its background answers.
The others are sent `wake-word-rejected` with `answered_elsewhere`, most without
their audio being decoded. A run is verified as soon as it arrives if it heard
the wake word better than every other run still in the running. That includes
the first run, and a clearer one that arrives while another is being verified,
which does not wait for it. A run that heard it worse than one already being
verified waits, so the nearest satellite never queues at the decoder behind the
others. No satellite is told anything until the clearest run accepted is known.
A run that arrives after one was chosen is not verified.

If the clearest run is refused, the next clearest still waiting is verified,
unless the refusing satellite heard the wake word at least 6 dB more clearly
than any other run. Then its refusal stands for every run of the utterance
(`refused_elsewhere`).

Every run of an utterance has its answer within 1.5 s of arriving, inside Home
Assistant's 2 s deadline. A run still waiting then is told
`answered_elsewhere`, because the run being verified will answer. A run already
accepted then answers, because nobody else has.

Home Assistant's own duplicate cooldown still applies, and only the run that
answers ever reaches it.

The app does not send `stt-start` or `stt-end`. Those are the speech-to-text
stage, and the app is not running speech-to-text.

Ordering is the obvious one: `wake-word-end` before `stt-vad-start` before
`stt-vad-end`. Reaching `max_run_ms` ends the run with an ordinary
`stt-vad-end`, and the app writes a line to its log saying that is what
happened — Home Assistant is told where the boundary is, not why.

So does audio that stops coming. After 5 s with no audio, or 30 s after
`run-start` whatever the audio has done, and only while Home Assistant has not
sent `audio-end`, the app sends `stt-vad-end` at the end of the audio it has
and closes the connection. A run it was not asked to endpoint is closed with
nothing sent. This is sent at whatever point the run has reached, so it can
come with no wake word verdict before it: Home Assistant's 2 s for a verdict
ran out long before, and it went on as if the wake word were accepted. Home
Assistant needs it because its 15 s cap counts the audio it has passed on,
and it notices the app going away only when more audio arrives. With none
arriving, nothing else ends the run, and a satellite that stopped streaming
after its wake word stayed listening for hours
([#13](https://github.com/OHF-Voice/app-voice-support/issues/13)).

## Reading audio is not analysing it

Audio arrives for the whole run while a verification holds the decoder for
roughly 120 ms. Draining the socket and analysing what was drained have to be
separate tasks inside the app, into a buffer bounded by `max_run_ms`; an app
that reads only as fast as it decodes stalls the socket and grows a queue
behind it in Home Assistant. The app keeps draining to `audio-end` even after
it has stopped having opinions, so the connection always closes cleanly.

## Who ends the stream

The app is authoritative on endpointing while it is connected. Home Assistant
does not run its own segmenter beside a run that listens, and the first end
from any source wins: the app, a speech-to-text engine that cuts off early,
the input stream running out, or Home Assistant's cap of 15 s on the command.

Every event has a deadline, and every deadline fails open. No wake word
verdict in time and the detection stands as the satellite reported it; no
`stt-vad-start` and the satellite's own `wake_word_audio_ms` is the boundary.
No `stt-vad-end`, and the command ends where the app went away: it closed the
connection, sent `error`, or stopped taking audio. Home Assistant notices
those at its next chunk of audio, so an app that endpoints also ends a run
whose audio stopped (above). An app that stays
connected and says nothing holds the command to the 15 s cap, so an app that
endpoints has to answer every run it was asked to endpoint. An app Home
Assistant cannot reach gets no run, and Home Assistant's own segmenter finds
the end of the command as it does without the app. The app is in the path of
every run now, not only of detections, so one wedged app must not be able to
end every interaction. Wrongly accepting costs one unwanted command;
wrongly refusing costs an assistant that stops answering its name.

## Timestamps refer to the audio Home Assistant sent

That is what makes reporting boundaries enough. It stops being enough the day
the app cleans audio, because then nobody else has the audio the boundaries
describe — and at that point the app is responsible for the audio reaching
speech-to-text, which is a new message rather than a quiet change of meaning
here.

## Left out on purpose

Speaker identification, audio cleanup and the stream it would imply, and
anything from the audio-capable `conversation` entities. Also two channels of
audio: ESPHome devices with multi-channel audio send an enhanced and a
non-enhanced stream, and Home Assistant already throws one away before the
pipeline sees it, so giving the app both is a pipeline change rather than a
protocol one. Gain the app can do itself; noise reduction it cannot, and
whether that costs anything is a measurement nobody has made.

`api_version` is how any of those arrive.
