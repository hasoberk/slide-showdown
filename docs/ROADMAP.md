# Roadmap

Last updated: 30 December 2026

## Done

- [x] Room creation with a link or a six-letter code, for up to 12 players
- [x] Solo mode
- [x] Single choice, multiple choice, true or false, matching, ordering, short answer,
  number and written questions, chosen in any combination when a room is created
- [x] A time limit per question, estimated by the AI and corrected by real answer times
- [x] Scoring: up to 1000 points for being right, up to 200 for speed, none for speed in written answers
- [x] Appeals against the grading of written answers, decided by the other players
- [x] A second AI pass that solves every question and rejects trivia and wrong answers
- [x] A check that every quoted source really is on the PDF page
- [x] Explanations from the original slide after a wrong answer
- [x] Up to 30 PDFs per room (200 MB in total); unreadable files are skipped with a warning
- [x] Questions in English or in the language of the PDFs
- [x] OpenAI, Anthropic and Gemini support, and a demo mode without an AI
- [x] Missed questions as an Anki deck
- [x] Missed questions as study cards in one HTML file that opens without Anki
- [x] After a mistake, steps from the player's answer to the right one and to the slide
- [x] Missed questions as cards to turn over on the last screen
- [x] AI replies that hit the length limit: finished questions are kept, the missing ones are
  written again, and the player gets a clear message if nothing could be saved
- [x] Players return to a running game with the same name and score after closing the tab
- [x] Up to four more attempts when the AI service is overloaded or has a short failure
- [x] A comic look for every screen, with a mascot, a dark theme, and the slide explanation right
  below the result, so that a phone shows it first
- [x] My tests: finished games stay in the browser, to be solved again completely or only the missed questions
- [x] Up to four groups of questions are written and reviewed at the same time, each about its own part
  of the notes, and the log shows how long reading, writing and reviewing took
- [x] A live demo on GitHub Pages: the same page, one player, prepared questions, no server
- [x] A repository page with a recording, screenshots and the engineering highlights
- [x] 199 automated tests, and two games played in Chrome

## First: fixes from the code review

From a review with load tests on 27 December 2026. One pull request per item, in this order.
Each fix needs a test that fails without it. Items 1 to 4 must be done before the app goes online.

1. [x] **Keep one broken character from freezing a room.** A lone surrogate (`"\ud800"` in JSON)
   in a name or a written answer makes every later update of that room fail, without a log line.
   Reject such text in `add_player()` and `answer()` in `app/rooms.py`, and log failed sends in
   `broadcast()`, except for closed connections.
   *Done when* the sender gets an error message and the other players keep playing.
2. [x] **Refuse oversized requests early.** Every POST may be 200 MB, also the one that only sends
   a name, and the passcode is checked after the whole upload. In `app/main.py`, allow a few KB for
   joining, and check the passcode before the body is read, for example from a header that
   `app/static/app.js` sends.
   *Done when* a large join request gets a 413 and a wrong passcode a 403, both before the body is read.
3. [x] **Limit the total time for grading a written answer.** The AI gets up to five attempts of
   180 seconds each while everybody waits. Put one limit of about 45 seconds around the call in
   `_grade_one()` in `app/rooms.py`, then use the existing "Could not be graded. You can appeal."
   *Done when* an AI that never answers delays the reveal by no more than the limit.
4. [x] **Do not delete a room during a game.** Rooms end three hours after they were created, and a
   running question then freezes. Count from the last activity in `app/rooms.py`, and close the
   connections of a removed room so that the page says it is gone. The browser keeps the seat for
   three hours too (`SEAT_LIFETIME` in `app/static/app.js`), so change both together.
   *Done when* an active old room keeps running and an unused one is still removed.
5. [ ] **Send the pages to the AI in a form it can cache.** Up to three writing rounds each send
   about 160,000 characters, chosen again every time. In `app/brain.py`, select the pages once and
   put them before the text that changes. Anthropic may also need a cache marker in `app/llm.py`.
   Do this before the real AI trial, and measure the saving there.
   Since the questions are written in groups, each group gets other pages, so a cache can only help
   from the second round on. Check in the log how often there is one before starting this.
   *Done when* all rounds of one group start with the same text.
6. [ ] **Compress the page.** Its scripts and styles are 329 KB and would be 91 KB with gzip.
   Add `GZipMiddleware` in `app/main.py`.
   *Done when* `katex.min.js` arrives compressed and the game still works in a browser.
7. [ ] **Start grading without waiting for slow connections.** `_grade()` in `app/rooms.py` first
   waits until every player has received the "grading" screen.
   *Done when* one blocked connection no longer delays the reveal for the others.
8. [ ] **Keep games smooth during large uploads.** With 6,000 pages, other rooms waited up to
   1.1 seconds. Run `select_pages()` and the demo mode's `find_definitions()` in a thread. Measure
   again, and move PDF reading to its own process only if that is not enough.
   *Done when* the same upload delays other rooms clearly less, with both numbers in the pull request.
9. [ ] **Keep the answer times after an update.** The database is inside the container and is lost
   with it. Document a permanent disk for `DATABASE_PATH` in the README. Do this together with
   "Put it online" below.
   *Done when* the times are still there after the container is replaced.

## Next: first public release

In this order. The release is ready when all of them are done.

1. [ ] **Try a real AI.** Play with real course material and one provider. Note how many
   questions are good, wrong or trivial, whether the time limits fit, and what one game costs.
   Improve the prompts in `app/brain.py` with these notes. Start with 5 questions, then try 20:
   the log says "cut off" when a reply hits the length limit.
2. [ ] **Play on real phones.** Test Safari on iPhone and Chrome on Android over the same
   Wi-Fi: joining, typing a long answer, locking the phone and coming back, and closing the
   tab during a question and opening the link again.
3. [x] **Run the tests on GitHub.** Add a GitHub Actions workflow that runs `pytest` for
   every pull request.
4. [ ] **Put it online.** Build the Docker image, choose a host that supports WebSockets,
   and set the API key and a long `HOST_PASSCODE` as secrets.
5. [ ] **Play one game with at least three friends** and fix what gets in their way.
6. [ ] **Choose a license.** The description, the screenshots and the live demo are done. The Kodza
   components keep their own license, so it cannot cover them.

## Later

- [ ] Show the picture of the slide in the explanation, not only its text
- [ ] Read scanned PDFs with text recognition
- [ ] Teams
- [ ] Let the host remove a player
- [ ] Limit the number of rooms per day, to cap the AI bill
- [ ] Ask students whether they would pay for it before building accounts or payments

## Not verified yet

- Requests to the real OpenAI, Anthropic and Gemini services: the tests use simulated replies
- How much faster writing in groups is with a real AI. In a simulation with made-up response times,
  8 questions took 58 instead of 133 seconds and 20 questions 101 instead of 288. The groups sent 5 to
  58 % more text to the AI there, because each of them needs the exam pages
- Whether two groups ask the same thing in different words: only questions with mostly the same
  words are noticed
- How often a 20-question game hits the length limit. The estimate is 11,000 to 17,000 tokens
  for the questions alone, and Anthropic replies are limited to 16,000 including thinking
- How well a real AI writes the five newer question types, and whether its list of accepted
  short answers is complete
- The Docker image and public hosting
- The live demo in Safari and Firefox: only tested in Chromium, on a computer and an emulated phone.
  A test keeps out two features that Safari before 17 lacks
- Safari on iPhone. It may delete saved tests of a page that was not opened for a week
- The comic look on real phones: only tested in Chromium with emulated phones
- Opening the downloaded study cards on a real phone: only tested in Chromium
- Returning after closing the tab on a real phone: only tested in Chromium with emulated phones

## Decisions

| Decision | Reason |
|---|---|
| Rooms live in memory, not in a database | They last for hours, and uploaded material should not be stored |
| The database only keeps anonymous answer times | Enough to correct the time limits, nothing personal |
| The browser keeps each player's secret token until three hours after the last activity, and the token is the only way back | A name or room code would let others take over an offline player. A different browser or a closed private window cannot return |
| Finished tests are kept in the player's browser, not on the server | Uploaded material should not be stored, and there are no accounts. The price: another device or browser does not have them |
| Solving a test again needs no passcode, and the player judges written answers | Friends who only joined do not have the passcode, and AI grading would let anybody spend API credit |
| Creating a room needs a passcode with a real AI | Each room costs API credit |
| The host does not see the questions first | The host plays too |
| Written answers need the player's own words as evidence for each point | Blunts answers that try to talk the AI into full marks |
| Short answers and numbers are checked by the server, not by the AI | Free, instant and the same for everybody. Other wordings of a short answer are covered by a list from the AI, and an appeal covers the rest |
| Points for putting in order count pairs of steps, and a random order earns about nothing | One step in the wrong place should not make all the others wrong |
| Matching uses the drop-down list of the browser, and ordering uses buttons instead of dragging | Both work with a finger, a mouse, a keyboard and a screen reader. A drop-down list cannot draw formulas, so formulas go on the left side |
| `1,234` counts as 1234 and as 1.234 | Countries write numbers differently, and a right result must not fail because of it |
| Labelling a picture, drawing, speaking and file uploads are no question types | Only the text of the PDFs is read, and the others do not fit a live quiz |
| At most four groups write at the same time, and little material is not divided | More groups send the exams more often and run into rate limits, and a group with few slides would write trivia |
| Anthropic replies stay at 16,000 tokens | A longer reply without streaming can lose its connection. If cut-off replies are common in the real trial, add streaming and raise the limit |
| Study cards are an HTML file without scripts, not a PDF or a picture | It opens with a double click, hides the answers, and shows formulas and every alphabet without extra fonts or libraries |
| Six Kodza components (file upload, choice cards, annotated text, number stepper, flip card, timeline) are copied into `app/static/vendor/kodza` unchanged, and `style.css` gives them the comic look | They are plain HTML, CSS and JavaScript. Their license allows use inside an app but not passing the parts on by themselves. It does not mention public repositories, so ask Kodza if that must be certain |
| The live demo uses the real page and replaces only the server, in `demo/server.js` | A copy of the page would soon look different from the app. The price: the grading rules exist twice, so a test compares them |
| The live demo has prepared questions, and says so | GitHub Pages cannot run Python, and an API key in a public page would be stolen |
| Plain JavaScript, no framework | Few screens, no build step, easy to read |
