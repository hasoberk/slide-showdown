# Slide Showdown

Upload past exams and slides, share a room link, and race your friends through new
questions in the style of your own exam.

- **Three question types:** one answer, several answers, and written answers
- **A time limit per question:** the AI estimates it, real games correct it
- **Fair points:** being right gives up to 1000 points, speed at most 200 more, and written answers get no speed bonus
- **Sources:** every answer shows the PDF page it comes from, or says that the AI wrote it
- **Appeals:** if a written answer was graded wrongly, the other players can overrule the AI
- **Solo mode**, and your missed questions as an Anki deck

## Try it

Needs Python 3.11 or newer. Demo mode needs no API key.

```sh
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
PDF → pdf.py (text per page) → brain.py (LLM writes questions)
    → grounding.py (is the quoted source really on that page?)
    → rooms.py (question → grading → reveal, over WebSocket)
```

| File | Job |
|---|---|
| `app/rooms.py` | Game state, timers, appeals, and what each player may see |
| `app/brain.py` | Prompts, checks on what the LLM returns, demo mode |
| `app/llm.py` | OpenAI, Anthropic and Gemini behind one function |
| `app/scoring.py`, `app/timing.py` | Points and time limits |
| `app/static/` | The page, in plain JavaScript |

## Privacy

PDFs and rooms are kept in memory only and removed after three hours at most. Their text
goes to the AI provider you choose. The database stores question type, estimated time and
actual time, without names or questions. Only upload files that you are allowed to share.

## Known limits

- Scanned PDFs (pictures of pages) and figures are not read
- The source check proves that a quote exists, not that the answer is right
- Very long PDFs are shortened before they go to the AI

## Tests

```sh
pip install -r requirements-dev.txt
python -m pytest
```
