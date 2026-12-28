# Changelog

## Unreleased

- **Fewer false wakes on "Hey Mycroft".** The second opinion now also
  refuses a Hey Mycroft the first check accepted when it is sure that was
  not it, as it already does for Okay Nabu and Hey Jarvis. In the one
  household that sent us Hey Mycroft recordings, the satellites heard "Hey
  Mycroft" about 20 times a day when nobody said it. The app already
  refused all but 3 of those 283; it now refuses those 3 as well, and still
  answers 20 of the 21 times it was really said, against 21 before.
- **Fewer missed "Okay Nabu" and "Hey Mycroft".** A satellite often hears
  the wake word before it has been said to the end, and the app then
  refused what it had been given. It now checks a refused Okay Nabu or Hey
  Mycroft once more, 0.3 s later, and the satellite wakes if either check
  accepts. The second opinion also overturns more of the refusals the first
  check gets wrong when the wake word is said from across a room, and is
  stricter with an Okay Nabu the first check accepted (refused above 1.6,
  or above 1.3 when a near miss fits). Of 426 recordings people sent us of
  an Okay Nabu that was really said, 354 are accepted instead of 320; of
  355 that were not Okay Nabu, 24, as before. Of 1,200 recorded Hey Mycroft
  said close by, 94.5% are accepted where 0.4.0 accepted 90.9%, and of
  1,200 said across a room, 45.8% for 38.2%. In the household above, 33 of
  its 36 recordings of a real Hey Mycroft are accepted, 24 in 0.4.0, and
  still none of the false wakes: it answers 21 of the 22 times Hey Mycroft
  was really said there. Hey Jarvis is checked as before.
- That second check takes time, and Home Assistant waits 2 s for the app.
  On a Home Assistant Green a refusal now takes 1.1 s, and 1.4 s at most,
  where it took 0.6 s; a wake word accepted at once is as fast as it was
  (0.8 s), and one the second check brings back takes 1.0 s. The app leaves
  the second check out when the first took more than 0.8 s, which is one
  refusal in five on a Green, and when another satellite that heard the
  same wake word is waiting for its own verdict. Homes where several
  satellites hear each wake word therefore get less of it: 334 of the 426
  Okay Nabu recordings per satellite, not 354.
- **Sensitivity from your tags** counts fewer recordings for Okay Nabu and
  Hey Mycroft. A wake word accepted at the first check, which a stricter
  sensitivity would have refused there, is left out: the second check was
  never made, so nothing says what it would have found. That was 58 of
  1,390 recordings replayed at every sensitivity; for the rest it agreed
  with all 4,112 replays. A refusal recorded by an older version is left
  out for the same reason.
- **Each wake word** on the **Settings** page: pick one to give it a
  **sensitivity of its own** (the others keep the app's), with the one its
  tagged recordings suggest, and to edit its **confusables**: take out a
  phrase it keeps being refused for ("hey jaws" for Hey Jarvis), or add one
  it keeps being taken for. How its words are said is under **Advanced:
  pronunciations**. The app rebuilds that wake word while the old one goes
  on working, keeps the change across restarts and updates, and **Reset**
  puts it back as it came. The image is about 14 MB larger for the tools
  that rebuild a wake word. A debug export carries the changes beside
  `wake.yaml`.
- **Sensitivity from your tags** on the **Debug** page: once you have
  tagged recordings, it shows how many each sensitivity would have got
  right, and suggests another when it gets at least two more right than the
  one in use, with a button to use it. It works the recordings out again
  from the scores kept with them, so it is instant and exact: on 258 tagged
  recordings replayed at every sensitivity, it agreed with all 774 replays.
  Of the households in them, it suggests **Fewer false wakes** for one
  (16 of 24 right instead of 12) and **Fewer misses** for another (31 of 43
  instead of 26), and leaves three as they are.
- When nobody speaks for 1.5 s after a wake word the app accepted, the app
  now tells Home Assistant it is waiting for the command
  (`stt-vad-waiting`), so that Home Assistant can ask for it with a short
  sound. It is told at most once a run, never once the command has begun,
  and not when something just sounded like speech. A Home Assistant that
  does not ask yet ignores it, and the pause is waited out as before.
  `--pause-seconds` changes the wait; 0 turns it off.
- A satellite whose audio stops after a wake word no longer stays listening
  for hours. After 5 s with no audio, the app ends the command where the
  audio stopped, and Home Assistant ends the run. A run still going 30 s
  after it began is ended the same way. Before, Home Assistant waited for
  audio that never came, and nothing else could end the run (#13). The app
  logs a warning each time, with how much audio the run got.

## 0.4.0

- "Okay Nabu" is checked more closely. A wake word the first check refused
  because it sounded more like "okay now" (or another near miss) now gets
  the second opinion too, and the second opinion can now reject a wake word
  the first check accepted when it is sure that was not it; the page says
  **Second opinion rejected what Kaldi accepted**. Of 1,868 real wake words
  recorded on Voice PEs, 91.9% are accepted instead of 87.7%. Of 787 made-up
  near misses that the wake word detector fires on, 18 are accepted instead
  of 21, and of 4,732 stretches of speech, music and television, 8 instead
  of 39 (0.3.1 measured the same way as this release). Of 138 Okay Nabu
  recordings people sent us, most because the app got them wrong, it now
  gets 109 right instead of 97.
- "Hey Jarvis" gets the same two checks. The second opinion can now accept
  a Hey Jarvis the first check refused because it sounded more like a near
  miss ("hey travis"), and reject one the first check accepted when it is
  sure that was not it. Of 120 Hey Jarvis recordings one household sent us,
  116 are now right instead of 109. That household is all we have measured
  Hey Jarvis on so far.
- **Wake word sensitivity** on a new **Settings** page in Voice Support:
  **Fewer false wakes**, **Balanced** (the default) or **Fewer misses**, for
  a home where satellites wake up when nobody called them, or don't answer
  often enough.
  It moves only close calls. At fewer false wakes, 88.0% of real wake words
  are accepted and 12 of the 787 near misses; at fewer misses, 95.0% and 37.
  A recording's details say which sensitivity it was checked at.
- Wake word debugging, **Keep wake word audio** and the recordings it kept,
  moved to their own **Debug** page.
- After a wake word the second opinion let through, speech-to-text no
  longer starts inside the wake word and hears "Abu, turn on the light": it
  starts no more than 0.3 s before the detection. Of 1,028 commands said
  after such a wake word, 72.5% keep their first word intact instead of
  70.8%, 11.7% start with a stray word instead of 13.0%, and 5.1% lose their
  first word instead of 5.0%. Wake words Kaldi accepted are not affected.
  The log now says where speech-to-text started.
- The standalone image runs as a user other than root, and on a read-only
  root filesystem (#40). On start it copied the speech model's settings into
  the image whether they had changed or not, which a user other than root may
  not do, so nothing was verified. It now writes only to `/data`, which is
  writable by any user, and a temporary file for each check; with a read-only
  root and nothing mounted at `/tmp`, that goes in `/data/tmp`.
- A wake word whose verifier is named differently from what the satellite
  says, such as a "Hey Tater" verified as `hey_tater_v10` in an image built
  with its own wake words, is now checked rather than let through as unknown
  (#38). The wake words the app ships with are not affected.
- The app is built on Home Assistant's base image `trixie-2026.11.1`, whose
  bashio 0.20.0 talks to the Supervisor over its socket when the Supervisor
  offers one (#41). The standalone image is not affected.

## 0.3.1

- Fewer near misses are accepted as "Okay Nabu". The search for the rivals a
  wake word is checked against ("okay naruto", "okay nebula", ...) is no
  longer cut short at 1500 active states, which since 0.2.2 could drop a
  rival before it won. Of 787 made-up near misses that the wake word
  detector fires on, 31 are accepted instead of 35, and of 3,997 near misses
  checked whether the detector fires or not, 151 instead of 176 ("okay
  nebula" 3 times in 500 instead of 19). Real wake words recorded on two
  Voice PEs are accepted 88.2% of the time instead of 88.5%; all 10 of the
  extra refusals were with a TV playing. The check takes a little longer:
  on a Home Assistant Green, the Kaldi decode went from a median of about
  260 ms to about 320 ms, and from about 350 ms to about 470 ms for the
  slowest tenth, well inside the Voice PE's 2 s.
- A wake word let through without being checked now says so. When Home
  Assistant names a wake word the app has no verifier for, the log says
  `accepted without a check (unknown_wake_word)`, and with **Keep wake word
  audio** on, the Voice Support page keeps it as let through unchecked. A run
  that names a wake word but brings no wake word audio (a button press, a
  follow-up, a satellite that sends none) logs
  `not checked (no wake word audio)`. Both used to be accepted without a trace,
  so a false wake that came through either way could not be told from one the
  verifier accepted.
- A satellite that names its wake words with more than the phrase, such as the
  Linux Voice Assistant's `Internal - MWW - Okay Nabu`, now has them verified.
  A name names a wake word when the wake word's words are in it, whole and in
  order, so `okaynabu` or `nokay nabu` still do not. Satellites that name one
  wake word differently are still one utterance to arbitrate, so the nearest
  answers, and the Voice Support page files them under one wake word. Home
  Assistant has to match names the same way before it asks the app about them.

## 0.3.0

- A page in the sidebar, **Voice Support**, for finding out why a wake word
  was refused or let through. With **Keep wake word audio** on, every wake
  word a satellite asks the app to verify is kept, accepted or refused: its
  audio, from up to 5 s before the detection to 1 s after, and what the app
  made of it. Play each one, see where the satellite, Kaldi and Parakeet put
  the wake word on its waveform, and tag whether it was really there; the page
  marks the ones the app got wrong. A wake word several satellites heard is
  one entry, tagged once, with the satellites that let another answer shown
  as answered elsewhere rather than rejected. Quiet recordings play louder,
  so every one is about as loud. **Download** makes a zip of the audio, the
  tags and the app's details for each, to attach to an issue. The newest 500
  are kept, and none of them are put in Home Assistant's backups. The
  page shows the app's version in its top right corner.
- The container no longer phones home to Microsoft's telemetry endpoint
  (mobile.events.data.microsoft.com) every few minutes: onnxruntime, the
  model runtime the app uses for its second opinion, has sent telemetry
  there by default on Linux since 1.29, and the app now turns it off
  before the library loads, so no such calls are made at all.
- A wake word whose decoder fails to start is no longer offered to Home
  Assistant. Before, it was still offered, and every wake word for it was
  accepted without being checked. The log says which one is missing.
- The app starts again on x86 CPUs older than x86-64-v2, such as a Proxmox VM
  with CPU type `kvm64`. numpy 2.4 needs SSE4.2 and POPCNT, so the app
  stopped at startup with this error; it now stays on numpy 2.3:

  ```txt
  NumPy was built with baseline optimizations: (X86_V2) but your machine doesn't support: (X86_V2)
  ```

  That can't last, so on such a CPU the log now warns that a future version
  will need x86-64-v2. In a virtual machine, changing the CPU type to `host`
  is enough.

- The app gives its real version, instead of 0.1.0 for every release: in
  the log, `/info`, mDNS, and the details a wake word download includes.
- A command that does not start with a spoken wake word ends when you stop
  speaking again, instead of after Home Assistant's 15 s deadline. This
  covers follow-up questions, `assist_satellite.ask_question` and
  `start_conversation`, a Voice PE woken by its button, and satellites that
  send no wake word audio, such as the ESP32-S3-BOX-3 and the Satellite1.
  Home Assistant names the satellite's wake word on these runs even though
  there is none in the audio. The app tried to verify it, waited for the
  whole run to do so, and only then looked for the end of the command.

## 0.2.2

- Wake words are verified in well under half the time on slower machines, so
  a satellite no longer runs into the Voice PE's own 2 s deadline for a
  verdict and gives up on a real wake word. On a Home Assistant Green, 81
  recorded wake words took a median 0.79 s instead of 1.32 s, and 0.86 s
  instead of 2.09 s for the slowest tenth; 18 of them took over 1.8 s
  before, none now. The Kaldi decode searches its four graphs side by side,
  keeping only the best path of each; its search for confusables has a cap
  of 1500 active states instead of none, and the other searches are a
  little narrower; and Parakeet places the wake word while Kaldi is still
  deciding. The decoders take no more memory than before, about 90 MB.
- When two satellites hear one wake word at once, the one that heard it
  better is decoded first, and Parakeet checks it first. On a Home
  Assistant Green, with the nearer one 50 ms behind the other, it answered
  in a median 1.16 s and in at most 1.63 s, against 1.42 s and 1.80 s in
  the order they arrived. The other satellite is told another one answered
  as soon as it does, instead of when its own check is over, and finding
  the end of the command no longer holds up the app while it does: on a
  Green, both together had made the farther satellite miss its 2 s and show
  a red ring.
- "Okay Nabu" is accepted as "NAB-oo", "NAH-boo" or "nuh-BOO", and no longer
  refused as the made-up rivals "naboo", "nahbu", "nabou" and "nabby". British
  speakers were refused a third of the time, mostly as `confusable: 'naboo'`
  or `'nabby'`. On the Wake Word Collective's English-speaking recordings,
  92.5% of British wake words are now accepted instead of 65.5%, 93.1% of
  American ones instead of 73.0%, and 93.8% of Australian and New Zealand
  ones instead of 64.7%.
- A run Home Assistant hangs up on while Parakeet is placing or
  second-guessing its wake word keeps the model until that call is done,
  instead of the next run's call starting beside it. Two at once on a
  Home Assistant Green slowed both, so a run cut off at the satellite's
  deadline could make the next one miss it too.
- When several satellites hear one wake word, the one that heard it best
  answers, not the first one verified. A satellite is checked straight away
  only if it heard the wake word better than every one already being checked,
  so the nearest no longer waits behind every other one for the decoder, and
  most of the others are told another satellite answered without their audio
  being decoded. If the satellite that heard it best refuses it, the next best
  is checked, unless the first heard it clearly better (6 dB).

## 0.2.1

- Runs on x86-64 CPUs without AVX2, such as the Dell Optiplex 990's Sandy
  Bridge: pysilero-vad 3.4.0 required AVX2, FMA and F16C and crashed the app
  at startup without them. 3.4.1 picks its instructions at runtime.
- A wake word rejected as `confusable` names the word that beat it in the
  log: "okay nabu: rejected (confusable: 'naruto')".

## 0.2.0

- A second opinion from Parakeet's CTC head on a wake word Kaldi refused as
  not the wake word (`prefix` or `last`): of the wake words the detector
  caught on the office-multicap corpus, 91% are now accepted instead of 69%.
  The model (174 MB) is downloaded the first time the app starts.
- Speech-to-text now starts where Parakeet's CTC head finds the wake phrase
  ending, so a command said straight after the wake word keeps its first
  word more often.
- The Kaldi decoder no longer gets out of step when a run ends while its
  wake word is being verified, which made every later verdict the previous
  one's; a decode that fails no longer refuses the wake word.

## 0.1.0

- First release. Home Assistant's `voice_support` integration streams a whole
  interaction's audio over a websocket, and the app answers three things: was
  that really the wake word, where does the command begin, and where does it
  end.
