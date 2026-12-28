# Slide Showdown

Slide Showdown turns past exams and lecture slides into a live multiplayer quiz. Upload
your PDFs, share a room link, and compete with your friends on new questions written in
the style of your own exam.

- **Eight question types:** one answer, several answers, true or false, matching, putting in order, short answers, numbers, and written answers. Pick one, several or all of them for each room
- **A time limit per question:** the AI estimates it, real games correct it
- **Fair points:** being right gives up to 1000 points, speed at most 200 more, and typed answers get no speed bonus
- **Questions worth asking:** a second AI pass solves each question and drops trivia and wrong answers
- **Learning from mistakes:** after a wrong answer, the page explains the right one from the slide it comes from
- **Sources:** every answer shows the PDF page it comes from, or says that the AI wrote it
- **Up to 30 PDFs**, with questions in English or in the language of the PDFs
- **Appeals:** if a written or short answer was graded wrongly, the other players can overrule the result
- **My tests:** every finished game stays in your browser, so you can solve its questions again, all of them or only the missed ones
- **Solo mode**, and your missed questions as study cards: one file that opens in any browser, or an Anki deck

## Try it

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

## Use a real AI

Copy `.env.example` to `.env`, fill it in, and start with `--env-file .env`.
`LLM_PROVIDER` can be `openai`, `anthropic` or `gemini`. Never commit `.env`.

`HOST_PASSCODE` is required then, because every new room costs API credit. Use a long one.

## Put it online

The `Dockerfile` runs on any host that supports WebSockets. Set the variables from
`.env.example` in the host's settings. Run **one** instance: rooms live in memory,
so a restart ends running games.

## How it works

```
PDF → pdf.py (text per page) → brain.py (LLM writes questions, up to four groups at once)
    → grounding.py (is the quoted source really on that page?)
    → brain.py (LLM reviews: worth asking? answer right?)
    → rooms.py (question → grading → reveal, over WebSocket)
```

| File | Job |
|---|---|
| `app/rooms.py` | Game state, timers, appeals, and what each player may see |
| `app/brain.py` | Prompts, page selection, checks on what the LLM returns |
| `app/answers.py` | Compares short answers and numbers with the right one, without an AI |
| `app/demo.py` | Questions without an AI |
| `app/llm.py` | OpenAI, Anthropic and Gemini behind one function |
| `app/scoring.py`, `app/timing.py` | Points and time limits |
| `app/static/` | The page, in plain JavaScript |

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
- The source check proves that a quote exists, not that the answer is right
- If the PDFs do not fit into one prompt, the pages closest to the past exams are used

## Tests

```sh
pip install -r requirements-dev.txt
python -m pytest
```

## What comes next

See the [roadmap](docs/ROADMAP.md).
