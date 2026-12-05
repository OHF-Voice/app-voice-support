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
it up; there is nothing to fill in and nothing to configure.

The first time it starts, the app downloads a speech model of about 174 MB
(NVIDIA's Parakeet, licensed CC-BY-4.0) that it uses to give a second opinion
when the first check refuses a wake word, and to find where your command
begins. Until the download has finished, wake words are checked without it.

## When it gets a wake word wrong

If the app refuses you when you did say the wake word, or lets something
through that was not, it can keep what your satellites heard so you can see
why. Open **Voice Support** in the sidebar and turn on **Keep wake word
audio**. From then on, every wake word a satellite asks the app to check is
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
sensitivity** you set on the satellite. Nothing here is configured.

## If the app is stopped

Nothing stops working. Wake words are accepted without the second look, and
Home Assistant finds the end of your command itself, which is how your
satellites behave without this app at all.

[issues]: https://github.com/OHF-Voice/app-voice-support/issues
