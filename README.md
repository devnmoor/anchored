# Anchored

[![CI](https://github.com/devnmoor/anchored/actions/workflows/ci.yml/badge.svg)](https://github.com/devnmoor/anchored/actions/workflows/ci.yml)

**A focus tool for ADHD that notices when you've drifted, uses a vision model to tell you exactly
where you left off, and learns which kind of message gets *you* back fastest.**

Most focus apps either block websites or count how long you were "off task." Anchored works on
the moment that actually costs the most: getting back. When you've been away from your work for
too long, it looks at what you were doing and what you're doing now, and writes a short, specific
message that hands your working memory back to you, so you don't have to rebuild it. A
multi-armed bandit then learns, per person, which message style brings them back quickest.

![The alert: a blurred view of your screen with a message that names where you left off](docs/alert.png)

<sub>Alert in demo mode (`anchored --demo`). In a real session the message is written from your own screen.</sub>

> **Status:** v1.0. Desktop app for macOS and Windows, plus Linux (X11). Includes the learning
> engine, earned breaks and progress tracking, focus lock, shared sessions and webcam presence.

## Why it's built this way

The messaging design comes from two well-documented parts of ADHD
(notes in [`research/`](research/)):

- **Time blindness.** Once a distraction becomes "now," the original task stops feeling real.
  The message makes the task and the time left concrete again.
- **Switching costs.** Getting back into a task takes effort. Anchored lowers that cost by naming
  exactly where you were, so the next step is obvious, and by bringing your app back to the front
  when you click "Back to it."

Messages never use guilt. Distraction is treated as something that happens, not a failure.

## How it works

```mermaid
stateDiagram-v2
    [*] --> FOCUSED: session starts
    FOCUSED --> DISTRACTED: you leave your focus app (or the screen)
    DISTRACTED --> FOCUSED: you come back in time
    DISTRACTED --> ALERT: away too long
    ALERT --> RECOVERING: back to it
    ALERT --> BREAK: take a break
    BREAK --> RECOVERING: break ends
    RECOVERING --> FOCUSED: back and stayed back
    RECOVERING --> DISTRACTED: no return before the timeout
    FOCUSED --> [*]: focus goal reached
```

1. **Session setup.** What you're working on, how many minutes of focus (25 or more), the app you
   should be in (picked from the apps that are open), any other apps that also count, how urgent it
   is, and what it's for.
2. **Monitoring.** A background thread checks the frontmost app twice a second by *process name*
   (AppleScript on macOS, Win32 on Windows, `xprop` on Linux), so switching files inside your
   editor never counts as a distraction. Focus time only accumulates while you're in a focus app:
   a 25-minute session means 25 minutes of actual focus.
3. **Screenshots.** While you're focused, Anchored keeps one recent screenshot of your work
   (every 20 s), and takes another of whatever pulled you away when the alert fires. Both are
   downscaled, kept in your data folder, and deleted when the session ends.
4. **The alert.** After 5 minutes away (configurable), a full-screen alert opens over a blurred
   view of your screen. Both screenshots and the session context go to an OpenAI vision model,
   which writes four sentences:
   1. what you were doing, with specifics from the screen (file, section, line), not just the app name
   2. one concrete next action
   3. your goal and how urgent it is
   4. what pulled you away, then a closing line in the **prompt style** the learner picked
5. **Back to it, or a break.** "Back to Code" brings your app to the front. Breaks are earned
   (1 minute per 5 focused minutes); if you have none banked, the alert offers a 2-minute reset.
6. **Learning.** Anchored measures how long it takes you to get back *and stay back*, and uses it
   to update which style it picks next time (below).
7. **Wrap-up.** A summary of the session, your streak, and what it has learned so far.

| Setup | Status card | Summary |
| --- | --- | --- |
| ![Setup](docs/setup.png) | ![Status](docs/status.png) | ![Summary](docs/summary.png) |

<sub>Summary shown with demo data from a scripted session.</sub>

### Prompt styles

| Style         | How the message closes                                     |
| ------------- | ---------------------------------------------------------- |
| `urgency`     | Makes the time remaining feel immediate                    |
| `specificity` | Names exactly where you left off                           |
| `momentum`    | Frames going back as finishing something you'd nearly done |
| `social`      | Points out that others in your shared session are still focused (only offered in a shared session, with real numbers) |

## Learning which message works for you

Choosing a prompt style is a **multi-armed bandit** problem: each style is an arm, each alert is a
pull, and the feedback arrives a few seconds later.

- **Reward.** *Return latency* is the time from dismissing the alert to being back in your focus
  app, counted only once you've **stayed** there for 45 s, so bouncing straight back out doesn't
  count as success. The reward is `exp(-latency / 60 s)`, which lies in [0, 1]. If you're not
  back within 5 minutes the reward is 0.
- **What it doesn't learn from.** Alerts where you chose a break, returns forced by focus lock,
  and alerts cut short by ending the session are all logged but never used as rewards, because
  they don't say anything about the message.
- **Policy.** Thompson sampling with a Beta posterior per style, updated with the fractional
  reward (`α += r, β += 1 − r`). New users start from a weak prior that leans slightly toward
  `urgency`, so the first alerts are sensible and every style still gets tried early. UCB1 and a
  fixed style are available as alternatives (`policy` in settings), and an optional discount
  factor fades old evidence for preferences that drift.
- **Context.** The `social` arm is only available when a shared session has other people in it,
  so the model never states a number that isn't true.

### Does it help? Simulation

`anchored simulate` runs every policy against the same 500 simulated people, each with a different
typical return latency per style (log-normal, 5-minute timeout). In the *habituation* scenario a
style gets less effective each time it's used and slowly recovers when rested.

![Learning curves: Thompson sampling's return latency falls fastest; the fixed style gets worse under habituation](docs/simulation.png)

| Policy | Stationary: mean latency | Stationary: last 20 alerts | Habituation: mean latency | Habituation: last 20 alerts |
| --- | ---: | ---: | ---: | ---: |
| fixed (always `urgency`, the original behaviour) | 55.9 s | 56.0 s | 96.3 s | 117.7 s |
| random | 57.8 s | 58.2 s | 67.0 s | 71.0 s |
| UCB1 | 46.7 s | 43.9 s | 53.3 s | 53.6 s |
| Thompson, discounted (γ = 0.97) | 42.1 s | 39.3 s | 51.1 s | 52.7 s |
| **Thompson (default)** | **39.1 s** | **34.5 s** | **48.9 s** | **49.4 s** |

<sub>500 simulated users × 60 alerts, seed 7. Reproduce with `anchored simulate --plot curves.png`.</sub>

Thompson sampling cuts the mean return time by about 30% against a fixed style when preferences
are stable, and by about half when a fixed style wears off. Discounting was expected to help in
the habituation case, but in these simulations it didn't (forgetting costs more than it gains at
this noise level), so the default discount is 1.0. Simulated users aren't real ones: the point of
logging every alert is to check this against real sessions.

## Features

- **Earned breaks.** Every 5 focused minutes earns 1 minute of break, up to 5 minutes at a time.
  End a break early and the unused time goes back in the bank.
- **Progress tracking.** Every session and alert is logged locally; `anchored stats` shows
  sessions, focused hours, your daily streak, how your return latency has changed, and what the
  learner believes about each style.
- **Focus lock** *(opt-in)*. After 10 s in another app, Anchored brings your focus app back.
- **Shared lock-in sessions** *(opt-in)*. Digital body doubling: join a room with friends and see
  who's focused. Needs a relay server (below).
- **Webcam presence** *(opt-in)*. Notices when you've turned away from the screen even though your
  focus app is in front (the phone-in-hand moment). Uses OpenCV face detection on-device; frames
  are never saved or sent.
- **Works offline.** With no API key, or if the model call fails, alerts use a built-in message
  written from your session context.

## Install

**Desktop app.** Once a release is tagged, download `Anchored-macos.zip` or
`Anchored-windows.zip` from [Releases](https://github.com/devnmoor/anchored/releases).

**With pip** (Python 3.10+):

```sh
pip install "anchored[gaze] @ git+https://github.com/devnmoor/anchored"
anchored            # opens the setup window
anchored --demo     # try it with pretend apps and short timers
```

**From source:**

```sh
git clone https://github.com/devnmoor/anchored.git
cd anchored
pip install -e ".[dev,gaze]"
python main.py
```

Paste your OpenAI API key into the setup window the first time (it's saved to your Anchored data
folder), or put `OPENAI_API_KEY=...` in a `.env` file (see [`.env.example`](.env.example)).
Then run **`anchored doctor`** to check everything is set up.

### Permissions

- **macOS:** System Settings → Privacy & Security → **Screen Recording** (so alerts can see your
  work, not just the wallpaper) and **Automation → System Events** (to read the frontmost app),
  for your terminal or for Anchored.app. Camera only if you turn on webcam presence. If you use
  Homebrew Python, install `python-tk` for the desktop window.
- **Windows:** nothing extra.
- **Linux:** an X11 session with `xprop` (package `x11-utils`), plus `wmctrl` or `xdotool` for
  focus lock. Wayland-only sessions can't report the active window.

## Usage

| Command | What it does |
| --- | --- |
| `anchored` | Start a session in the desktop window |
| `anchored --cli` | Same, in the terminal (commands: `s` status, `b` break, `e` end) |
| `anchored --goal "lit review" --minutes 50 --app Code --priority high` | Skip the setup questions |
| `anchored --demo` | Pretend apps and short timers, nothing real is tracked |
| `anchored stats` | Progress, streak and what's been learned |
| `anchored simulate` | Compare learning policies on simulated users |
| `anchored doctor` | Check permissions, API key and optional features |
| `anchored reset-learning` | Forget learned style preferences (history is kept) |

### Configuration

Every setting has a sensible default. To change one, copy
[`settings.example.toml`](settings.example.toml) to `settings.toml` in your data folder, or set
`ANCHORED_<SETTING>` as an environment variable (for example
`ANCHORED_DISTRACTION_LIMIT_SECONDS=180`). The vision model is the `model` setting.

Data folder: `~/Library/Application Support/Anchored` (macOS), `%APPDATA%\Anchored` (Windows),
`~/.local/share/anchored` (Linux).

### Shared sessions

Run the relay (standard library only, no database) somewhere your friends can reach:

```sh
docker run -p 8765:8765 -e ANCHORED_SERVER_TOKEN=pick-a-long-secret ghcr.io/devnmoor/anchored-server
# or: anchored-server --host 0.0.0.0 --port 8765 --token pick-a-long-secret
```

Each person sets `ANCHORED_SERVER_URL` and `ANCHORED_SERVER_TOKEN`, then enters the same room
code in the setup window ("New room" makes one). Put it behind HTTPS if it's on the internet.
The image is published to GitHub Container Registry by the release workflow; make the package
public once in its GitHub settings so others can pull it.

## Privacy

- **Sent to OpenAI, per alert:** two downscaled screenshots and the session context (goal, app
  names, priority, minutes left). Nothing else, and nothing when there's no API key.
- **Stored locally:** session and alert history (including the generated messages) and the
  learned style estimates, in your data folder. Screenshots are deleted at the end of each session
  unless you set `keep_captures = true`.
- **Shared sessions:** the relay only ever sees your display name and state (focused, away, on a
  break). No goals, apps or screenshots.
- **Webcam:** frames are analysed in memory and discarded.

## Development

```sh
pip install -e ".[dev,gaze]"
pytest            # state machine, bandits, runner end to end, server, terminal UI
ruff check src tests && ruff format --check src tests
```

CI runs the tests on macOS, Windows and Linux (Python 3.10 and 3.13) and builds the relay image.
Pushing a tag like `v1.0.0` builds the macOS and Windows apps (PyInstaller), the Python package and
the relay image, and attaches them to a GitHub release.

| Path | What it does |
| --- | --- |
| `src/anchored/session.py` | The state machine. Pure logic, no clocks or threads, fully unit-tested |
| `src/anchored/runner.py` | Runs a session: polls the OS, captures, calls the model, logs, learns |
| `src/anchored/bandit.py` | Thompson sampling, UCB1, fixed and random policies |
| `src/anchored/learning.py` | Per-user learner: reward from return latency, persistence |
| `src/anchored/simulate.py` | Offline policy simulator |
| `src/anchored/messages.py` | Prompt design, the vision-model call and the offline fallback |
| `src/anchored/platforms/` | Active-app detection and activation for macOS, Windows, Linux |
| `src/anchored/ui/` | Desktop (Tk) and terminal interfaces |
| `src/anchored/server.py`, `social.py` | Shared-session relay server and client |
| `src/anchored/gaze.py` | Webcam presence detection |
| `research/` | Notes on the ADHD research behind the messaging design |
| `packaging/`, `Dockerfile` | Desktop app build and relay image |

## Roadmap

- **Contextual bandit.** Condition the style choice on priority, time of day and session progress
  (e.g. linear Thompson sampling) once there's enough real data to justify the extra parameters.
- **Task queue.** Plan several anchored sessions in a row, ordered by pairwise priority questions.
- **Follow-up questions** at setup, so the model can gauge urgency ("is there a due date?").
- **Wayland support** through compositor-specific APIs.

## Author

Built by [Nora Moor](https://github.com/devnmoor), Electrical & Computer Engineering at Carnegie Mellon University.
