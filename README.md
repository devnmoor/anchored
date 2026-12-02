# Anchored

**A focus tool for ADHD that notices when you've drifted, then uses a vision model to tell you exactly where you left off.**

Most focus apps either block websites or count how long you were "off task." Anchored works on
the moment that actually costs the most: getting back. When you've been away from your work
for too long, it looks at what you were doing and what you're doing now, and writes a short,
specific message that hands your working memory back to you, so you don't have to rebuild it.

> **Status:** working command-line prototype on macOS and Windows. A desktop UI and adaptive
> message selection are in progress (see [Roadmap](#roadmap)).

## Why it's built this way

The messaging design comes from two well-documented parts of ADHD
(notes in [`research/`](research/)):

- **Time blindness.** Once a distraction becomes "now," the original task stops feeling real.
  The message makes the task and the time left concrete again.
- **Switching costs.** Getting back into a task takes effort. Anchored lowers that cost by naming
  exactly where you were, so the next step is obvious.

Messages never use guilt. Distraction is treated as something that happens, not a failure.

## How it works

```mermaid
stateDiagram-v2
    [*] --> FOCUSED: session starts
    FOCUSED --> DISTRACTED: you leave the target app
    DISTRACTED --> FOCUSED: you come back in time
    DISTRACTED --> ALERT: away too long
    ALERT --> BREAK: take a break
    ALERT --> FOCUSED: continue
    BREAK --> FOCUSED
```

1. **Session setup.** You enter what you're working on, how long to stay anchored (25 minutes or
   more), the app you should be in (checked against the apps that are open), how urgent it is, and
   what it's for.
2. **Two threads run side by side.** A window monitor checks the frontmost app every 0.5 s
   (AppleScript on macOS, `pygetwindow` on Windows), and a timer drives the state machine above.
3. **Screenshots on transitions.** Anchored grabs the screen when you switch away from your work and
   again each time you return to it, so it always has a recent picture of both.
4. **The alert.** After a set time away, both screenshots and the session context go to an OpenAI
   vision model, which writes a four-sentence message:
   1. what you were doing, with specifics from the screen (file, section, line), not just the app name
   2. a concrete next action
   3. your goal and how urgent it is
   4. what pulled you away, then a closing line in one of four **prompt styles**
5. **Continue or break.** You choose to go straight back or take a short break.
6. **Logging.** Each alert is written to `log.json`: the prompt style, the message, the time
   remaining, and whether you took a break.

### Prompt styles

| Style         | How the message closes                                    |
| ------------- | --------------------------------------------------------- |
| `urgency`     | Makes the time remaining feel immediate                   |
| `specificity` | Names exactly where you left off                          |
| `momentum`    | Frames going back as finishing something you'd nearly done |
| `social`      | Points out that others in your session are still focused  |

## Roadmap

- **Adaptive message selection.** Treat the four prompt styles as arms of a multi-armed bandit.
  The reward is *return latency*: the seconds between the alert and being back in the target app.
  Start new users on a sensible default, then shift toward the style that brings each person back
  fastest (UCB1 or Thompson sampling), so it's useful from the first session.
- **Return-latency measurement** for every alert, plus a session history log.
- **Desktop UI** with a full-screen alert, replacing the terminal prompts.
- **Focus lock** that blocks switching away entirely, if you choose it.
- **Earned breaks and progress tracking**, so the tool feels like a training partner.
- **Shared lock-in sessions** with a friend (a digital form of body doubling).
- **Webcam gaze detection** as a second distraction signal.

## Getting started

You need Python 3.10+, macOS or Windows, and an OpenAI API key.

```sh
git clone https://github.com/devnmoor/anchored.git
cd anchored
pip install openai python-dotenv mss pillow
pip install pygetwindow          # Windows only
echo "OPENAI_API_KEY=your-key" > .env
python main.py
```

On macOS, give your terminal **Screen Recording** permission (for screenshots) and allow it to
control **System Events** (to read the frontmost app) in System Settings → Privacy & Security.

Settings such as how long you can be away before an alert (`distraction_time_limit`) and the
default prompt style are in [`config.py`](config.py). The model is set in [`llm.py`](llm.py).

## Project structure

| File / folder    | What it does                                                     |
| ---------------- | ---------------------------------------------------------------- |
| `main.py`        | Session setup; starts the monitor and timer threads              |
| `tracker.py`     | Active-window detection (macOS / Windows), monitor loop, timer and state machine |
| `alerts.py`      | Alert flow, break handling, logging                              |
| `llm.py`         | Prompt design and the vision-model call                          |
| `screenshot.py`  | Screen capture with `mss`                                        |
| `config.py`      | Shared session state and settings                                |
| `research/`      | Notes on the ADHD research behind the messaging design           |
| `tests/`         | Scripts for testing the timer, screenshots and LLM call          |

## Author

Built by [Nora Moor](https://github.com/devnmoor), Electrical & Computer Engineering at Carnegie Mellon University.
