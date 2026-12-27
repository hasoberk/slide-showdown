# Roadmap

Last updated: 26 December 2026

## Done

- [x] Room creation with a link or a six-letter code, for up to 12 players
- [x] Solo mode
- [x] Single choice, multiple choice and written questions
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
- [x] AI replies that hit the length limit: finished questions are kept, the missing ones are
  written again, and the player gets a clear message if nothing could be saved
- [x] Players return to a running game with the same name and score after closing the tab
- [x] Up to four more attempts when the AI service is overloaded or has a short failure
- [x] 79 automated tests, and two games played in Chrome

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
6. [ ] **Finish the repository page.** Add the description, two screenshots and a license.

## Later

- [ ] Show the picture of the slide in the explanation, not only its text
- [ ] Read scanned PDFs with text recognition
- [ ] Teams
- [ ] Let the host remove a player
- [ ] Limit the number of rooms per day, to cap the AI bill
- [ ] Ask students whether they would pay for it before building accounts or payments

## Not verified yet

- Requests to the real OpenAI, Anthropic and Gemini services: the tests use simulated replies
- How often a 20-question game hits the length limit. The estimate is 11,000 to 17,000 tokens
  for the questions alone, and Anthropic replies are limited to 16,000 including thinking
- The Docker image and public hosting
- Safari on iPhone
- Opening the downloaded study cards on a real phone: only tested in Chromium
- Returning after closing the tab on a real phone: only tested in Chromium with emulated phones

## Decisions

| Decision | Reason |
|---|---|
| Rooms live in memory, not in a database | They last for hours, and uploaded material should not be stored |
| The database only keeps anonymous answer times | Enough to correct the time limits, nothing personal |
| The browser keeps each player's secret token for three hours, and the token is the only way back | A name or room code would let others take over an offline player. A different browser or a closed private window cannot return |
| Creating a room needs a passcode with a real AI | Each room costs API credit |
| The host does not see the questions first | The host plays too |
| Written answers need the player's own words as evidence for each point | Blunts answers that try to talk the AI into full marks |
| Anthropic replies stay at 16,000 tokens | A longer reply without streaming can lose its connection. If cut-off replies are common in the real trial, add streaming and raise the limit |
| Study cards are an HTML file without scripts, not a PDF or a picture | It opens with a double click, hides the answers, and shows formulas and every alphabet without extra fonts or libraries |
| Plain JavaScript, no framework | Few screens, no build step, easy to read |
