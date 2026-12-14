# Voice Support

A second opinion on what your voice satellites hear.

Your satellite listens for its wake word on the device itself, which has to be
quick and cheap, so it is deliberately a little eager — better to wake at the
television now and then than to miss you. This app is the second look. When a
satellite wakes up, Home Assistant sends the recording of what it heard to this
app, which checks it against a much larger model and says whether that really
was the wake word.

If it was not, the command is dropped and nothing happens: no light turns on
because the television said something that sounded like "okay nabu".

It also listens for the end of what you said. Home Assistant decides you have
finished talking from the audio alone, on a budget; this app has more to work
with, and is better at hearing quiet voices and children, so commands are less
often cut off mid-sentence or left waiting.

When more than one satellite hears you, the one that heard you best answers
and the others go back to sleep, instead of whichever happened to be first.

## Setup

There is none. Install the app, start it, and Home Assistant will offer to set
it up; there is nothing to fill in.

The first time it starts, the app downloads a speech model of about 174 MB
(NVIDIA's Parakeet, licensed CC-BY-4.0) that it uses to give a second opinion
on the first check, and to find where your command begins. Until the
download has finished, wake words are checked without it.

## Wake word sensitivity

If your satellites wake up when nobody called them, or often don't answer
when you did, open **Voice Support** in the sidebar, go to **Settings**, and
choose a **Wake word sensitivity**:

- **Fewer false wakes** rejects more of what only sounds like the wake word.
  Now and then you'll have to say it again.
- **Balanced** is the default.
- **Fewer misses** accepts more wake words said quickly, quietly or with an
  accent. Expect the odd false wake.

It changes only close calls: a wake word said clearly is accepted at every
setting, and talk that sounds nothing like it is rejected at every setting.
It applies to all your satellites at once, from the next wake word on. Not
sure which? Keep and tag what your satellites hear (below), and the
**Debug** page suggests one. If neither direction helps, send the
recordings to us.

If only one wake word is the trouble, give it a sensitivity of its own under
**Each wake word**; the others keep the one above. The steps were measured
on Okay Nabu, and move Hey Jarvis and Hey Mycroft by the same amounts.

## Confusables, pronunciations and spellings

Each wake word comes with a list of phrases it must not be taken for, its
_confusables_ ("okay now" for Okay Nabu, "hey jaws" for Hey Jarvis), and
with the ways its words are said. When what a satellite heard fits a
confusable better than the wake word, the wake word is refused.

If one confusable keeps costing you real wake words, or something that is
not on the list keeps waking your satellites, you can change them. Open
**Voice Support** in the sidebar, go to **Settings**, and pick the wake word
under **Confusables, pronunciations and spellings**:

- Press × on a confusable to take it out, and the arrow to put it back.
- Type a phrase and press **Add** to add one. If it has a word the app does
  not know, it asks how that word is said, as phonemes. **Phonemes you can
  use** lists them, each with a common word it is in ("ɑ" as in "hot").
- Add or take out pronunciations of the wake word's own words the same way,
  for instance "jarvis" said without its r.

Under **Second opinion** are the words the second opinion listens for, with
Parakeet, the speech model the app downloads:

- **Spellings** are how it writes the wake word ("okay naboo" as well as
  "okay nabu"). It scores the one marked **scored**, which cannot be taken
  out, since its thresholds were set for that spelling. It uses all of them
  to find where the wake word ends and your command starts. A spelling can
  be just the start of the wake word, like "okay now"; your command still
  starts after the whole wake word.
- **Rivals** are near misses that keep a refusal standing. When the first
  check refuses a wake word, the second opinion can accept it after all,
  but not when a rival fits what was heard clearly better. Adding or
  taking out a confusable does the same to the rivals; change them here
  when they should differ.

These are written in the letters a to z only, as Parakeet writes words.

What you add is shown in green and what you take out in red, struck
through. Nothing changes until you press **Save**. The app then rebuilds that wake
word and goes on checking with the old one until the new one is ready; a
change to the spellings or rivals alone is in use at once. **Reset** puts
the wake word back as it came.

The lists that come with the app were tuned on recordings; your changes are
not, so change one thing at a time and keep wake word audio (below) to see
whether it helped. Taking a confusable out lets through more of what sounds
like it. Your changes apply to all your satellites and are kept when the app
restarts or is updated. If an update leaves one that no longer works, the
page says so, and that wake word is checked as it came.

## When it gets a wake word wrong

If the app refuses you when you did say the wake word, or lets something
through that was not, it can keep what your satellites heard so you can see
why. Open **Voice Support** in the sidebar, go to **Debug**, and turn on
**Keep wake word audio**. From then on, every wake word a satellite asks the app to check is
kept, accepted or refused: the audio from a few seconds before it to a second
after, and what the app made of it.

Each one has a play button. Listen, then press **Wake word** if the wake word
was really there or **Not it** if it was not. Quiet recordings are played
louder, so that they all sound about as loud; turn off **Even out loudness**
to hear them as the satellite sent them. The page points out the ones the
app got wrong: a wake word it refused is marked **Missed**, and one it
accepted that was not there is a **False wake**. Open a recording for the
details, such as how each check scored it, where it decided your command
starts, and which other satellites heard it.

When several satellites hear you say the wake word, that is one row, showing
the satellite that answered; open it to listen to the others. Tagging the row
tags all of them. Each of the others says **Answered elsewhere**: it went
back to sleep because a satellite that heard you better answered, which is
how it should be.

Once you have tagged some, **Sensitivity from your tags** shows what each
wake word sensitivity would have done with them: how many it gets right,
how many false wakes it lets through and how many wake words it misses. When
another sensitivity gets at least two more of them right than the one you
use, it says so, and **Use** gives that wake word that sensitivity. It needs
at least 5 recordings tagged **Wake word** and 5 tagged **Not it**: tag the
ones it got right too, not only its mistakes, or it can't tell what a change
would cost. Recordings kept before this version can't be counted.

**Download** makes a zip of the recordings, all of them or only the ones you
tagged, with your tags and everything the app knew about each. That zip is
what helps improve the wake word checks: attach it to an issue on
[GitHub][issues].

The recordings stay on your Home Assistant and are not sent anywhere. The
newest 500 are kept; past that, the oldest one you have not tagged is deleted
first. They are not included in Home Assistant's backups. Turn the switch off
when you are done, and use **Delete all** to remove what was kept.

## What it works with

Satellites that send Home Assistant the audio from just before they woke up.
ESPHome voice satellites do this on firmware that supports wake word audio.
Satellites that do not are unaffected: they wake up exactly as they do today.

It currently verifies **Okay Nabu**, **Hey Jarvis** and **Hey Mycroft**, in
English. Any other wake word, including a custom one, is left alone.

How long a pause ends your command is still the **voice assistant
sensitivity** you set on the satellite. The wake word sensitivity here does
not change it.

On x86-64, a future version will need a CPU with x86-64-v2 (SSE4.2 and POPCNT,
among others), which most CPUs made since about 2010 have. If Home Assistant
runs in a virtual machine, its CPU type has to pass these through: in Proxmox,
a CPU type of `kvm64` hides them, so choose `host` (or `x86-64-v2-AES` or
newer) instead. This version still runs without it, and says so in its log.

## If the app is stopped

Nothing stops working. Wake words are accepted without the second look, and
Home Assistant finds the end of your command itself, which is how your
satellites behave without this app at all.

[issues]: https://github.com/OHF-Voice/app-voice-support/issues
