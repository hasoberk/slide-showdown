# Slide Showdown

A live multiplayer quiz built from past exams and lecture slides. FastAPI and WebSockets
on the server, plain JavaScript in the browser, no build step.

Read `docs/ROADMAP.md` first: it holds what is done, what comes next and why things are
the way they are. Work on the first open item unless asked for something else, one item
per branch. Update the roadmap in the same pull request.

## Commands

Use the Python of the virtual environment (`.venv/bin/python`, on Windows
`.venv\Scripts\python`).

```sh
python -m pip install -r requirements-dev.txt
python -m pytest                                          # run before every commit
python -m uvicorn app.main:create_app --factory --reload  # demo mode, no key needed
python -m uvicorn app.main:create_app --factory --env-file .env   # with a real AI
node --check app/static/app.js                            # syntax check, if Node is installed
```

## Where things are

- `app/rooms.py`: game state and the question → grading → reveal loop
- `app/brain.py`: prompts, page selection, checks on LLM output
- `app/demo.py`: questions without an AI
- `app/llm.py`: OpenAI, Anthropic and Gemini requests
- `app/grounding.py`: checks that a quoted source is on the PDF page
- `app/answers.py`: compares short answers and numbers without an AI
- `app/scoring.py`, `app/timing.py`: points and time limits
- `app/static/`: the page
- `demo/`: the live demo on GitHub Pages. `rules.js` repeats `scoring.py` and `answers.py`, change them together

## Rules that must not break

- `Room.view()` never sends the correct answer before the reveal.
- LLM output, PDF text, player names and answers are untrusted. Validate them with the
  Pydantic models, and put text on the page with `el()`, never with `innerHTML`.
- State in `rooms.py` changes only between awaits. After every `await`, assume that another
  player's message has arrived.
- Rooms live in memory, so the server runs as a single process.
- Being right matters more than being fast. Written answers get no speed bonus.
- Tests never call a real AI service.

## Git

- Branch from `main` and open a pull request. Never push to `main` directly.
- Commits belong to the maintainer: use the git name and email configured on the machine
  and add no co-author or "generated with" lines.
- Commit messages, pull requests, code and documentation are in clear, professional English.
- This repository is public. Never commit `.env`, API keys, personal data, lecture slides
  or real exams. Tests use text written for the tests.

## Working with the maintainer

The maintainer is learning from this project. Answer in the language they write in, propose
a short plan before larger changes, explain why and not only what, and say plainly what
has not been tested.
