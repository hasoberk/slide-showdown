<div align="center">

# Slide Showdown

**Past exams and lecture slides, turned into a live multiplayer quiz.**

[![Tests](https://github.com/hasoberk/slide-showdown/actions/workflows/tests.yml/badge.svg)](https://github.com/hasoberk/slide-showdown/actions/workflows/tests.yml)
![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-WebSockets-009688?logo=fastapi&logoColor=white)
![JavaScript](https://img.shields.io/badge/JavaScript-no%20framework-F7DF1E?logo=javascript&logoColor=black)

### [▶ Play the live demo](https://hasoberk.github.io/slide-showdown/)

No account and no installation. Eight questions, about five minutes.

<img src="docs/images/gameplay.gif" width="720" alt="Two phones side by side: one player uploads slides, the other joins with a code, both answer the same question and see the standings">

</div>

Upload your PDFs, share a room link, and compete with your friends on new questions written in
the style of your own exam. After a mistake, the page shows the way from your answer to the right
one, with the sentence on the slide that proves it.

<sub>The recording shows the real app with two players, in demo mode without an AI. The live demo runs
completely in the browser, for one player and with prepared questions.</sub>

| Eight question types | Mistakes become lessons | Missed questions become cards |
|:---:|:---:|:---:|
| <img src="docs/images/question.png" width="240" alt="A matching question with a countdown"> | <img src="docs/images/explanation.png" width="240" alt="Steps from the wrong answer to the right one and to the slide"> | <img src="docs/images/result.png" width="240" alt="The result with the score and the missed questions as cards"> |

## What it does

- **Questions from your own material:** up to 30 PDFs, in English or in the language of the PDFs
- **Live rooms** for up to 12 players, or solo. A closed tab can return to the running game
- **Eight question types:** one answer, several answers, true or false, matching, putting in order, short answers, numbers, and written answers
- **Fair points:** being right gives up to 1000 points, speed at most 200 more, and typed answers get no speed bonus
- **A time limit per question:** the AI estimates it, real games correct it
- **Appeals:** if a written or short answer was graded wrongly, the other players can overrule the result
- **Study afterwards:** solve finished tests again, or take the missed questions along as an HTML file or an Anki deck

## Engineering highlights

- **AI output is not trusted.** Every question has to fit a Pydantic model, every quoted source is
  looked up on its PDF page, and a second AI pass solves each question and drops trivia and wrong answers.
- **Real-time state without locks.** Each room is a small state machine on one asyncio event loop, and
  its state only changes between awaits. Late answers, double taps, lost connections and a host who
  disappears all have a defined result.
- **The developer tools do not reveal the answer.** The server builds a separate view for every player, and
  the correct answer is not in it before the reveal.
- **Three AI providers behind one function.** OpenAI, Anthropic and Gemini are called over plain HTTP, with
  retries, and with recovery when a reply is cut off half way.
- **Built for untrusted input.** All text reaches the page as text nodes, never as HTML. A content security
  policy, size limits checked before a body is read, and a passcode for anything that costs API credit do the rest.
- **199 automated tests** run on two Python versions for every pull request, without calling a real AI.
- **One interface, two backends.** The live demo is the same page with a small stand-in for the server
  in the browser. A test compares its grading with the Python original.

The reasons behind the larger choices are in the [decision table](docs/ROADMAP.md#decisions).

## How it works

```mermaid
flowchart LR
    PDF[PDFs] --> Read["Read<br/>text per page"]
    Read --> Write["Write<br/>AI, up to four groups at once"]
    Write --> Check["Check<br/>is the quote on that page?"]
    Check --> Review["Review<br/>AI solves every question"]
    Review --> Room["Room<br/>question → grading → reveal"]
    Room <-->|WebSocket| Players[Players]
```

| File | Job |
|---|---|
| [`app/rooms.py`](app/rooms.py) | Game state, timers, appeals, and what each player may see |
| [`app/brain.py`](app/brain.py) | Prompts, page selection, checks on what the AI returns |
| [`app/grounding.py`](app/grounding.py) | Checks that a quoted source really is on the PDF page |
| [`app/answers.py`](app/answers.py) | Compares short answers and numbers with the right one, without an AI |
| [`app/llm.py`](app/llm.py) | OpenAI, Anthropic and Gemini behind one function |
| [`app/scoring.py`](app/scoring.py), [`app/timing.py`](app/timing.py) | Points and time limits |
| [`app/demo.py`](app/demo.py) | Questions without an AI |
| [`app/static/`](app/static) | The page, in plain JavaScript without a build step |
| [`demo/`](demo) | The live demo on GitHub Pages |

## Run it yourself

Needs Python 3.11 or newer. Demo mode needs no API key, but it has no AI: it only
asks about definitions it finds in the PDFs.

```sh
git clone https://github.com/hasoberk/slide-showdown
cd slide-showdown
python -m venv .venv
source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:create_app --factory
```

Open http://localhost:8000.

### Use a real AI

Copy `.env.example` to `.env`, fill it in, and start with `--env-file .env`.
`LLM_PROVIDER` can be `openai`, `anthropic` or `gemini`. Never commit `.env`.

`HOST_PASSCODE` is required then, because every new room costs API credit. Use a long one.

### Put it online

The `Dockerfile` runs on any host that supports WebSockets. Set the variables from
`.env.example` in the host's settings. Run **one** instance: rooms live in memory,
so a restart ends running games.

## Privacy

On the server, questions and rooms are kept in memory only and removed three hours after the last activity.
Large uploads pass through a temporary file that is deleted when the request ends. Their text
goes to the AI provider you choose. The database stores question type, estimated time and
actual time, without names or questions. The browser remembers the player's name and a secret
key for each room, also until three hours after its last activity, so that a closed tab can return to the game.
It also keeps the questions of the last 50 finished tests, with the player's name and which questions
were missed, until they are deleted under My tests or the browser data is cleared. Solving a test
again sends its questions back to the server, which again keeps them in memory only. Only upload files that you are allowed to share.

## Known limits

- Scanned PDFs (pictures of pages) and figures are not read
- How many of the AI's questions are good, wrong or trivial has not been measured yet
- The source check proves that a quote exists, not that the answer is right
- If the PDFs do not fit into one prompt, the pages closest to the past exams are used

## Tests

```sh
pip install -r requirements-dev.txt
python -m pytest
```

To see the live demo on your own computer, run `python demo/build.py` and then
`python -m http.server -d _site`.

## What comes next

See the [roadmap](docs/ROADMAP.md).
