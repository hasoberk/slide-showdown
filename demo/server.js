// Stands in for the server in the live demo. GitHub Pages only serves files, so this answers the
// requests of app/static/app.js inside the browser, for one player and with prepared questions.
// The page itself is the same as in the real app. app/rooms.py is the original of the game loop.
import { grade, points, readNumber } from "./rules.js";

const LETTERS = "ABCDEFGHJKMNPQRSTUVWXYZ23456789";
const GRACE = 1; // seconds, like NETWORK_GRACE
const YOU = "you";
const quiz = new URL("quiz.json", import.meta.url);
const loadFile = window.fetch.bind(window);

const text = (length) => Array.from(crypto.getRandomValues(new Uint8Array(length)), (byte) => LETTERS[byte % LETTERS.length]).join("");
const now = () => Date.now() / 1000;

// --- the room --------------------------------------------------------------------

// One room at a time. It is kept in the browser, so that a reload does not end the game.
const saved = {
  read() { try { return JSON.parse(localStorage.getItem("demo-room")); } catch { return null; } },
  write(value) { try { localStorage.setItem("demo-room", JSON.stringify(value)); } catch { /* storage is blocked */ } },
};
let room = saved.read();
let timer = 0;
let socket = null;

// Like shuffled() in app/brain.py.
function shuffled(question) {
  if (!question.options.length || question.kind === "truefalse") return question;
  const order = question.options.map((_, index) => index);
  for (let i = order.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [order[i], order[j]] = [order[j], order[i]];
  }
  if (question.kind === "ordering" && order.every((value, index) => value === index)) order.reverse();
  const correct = question.correct.map((index) => order.indexOf(index));
  return {
    ...question,
    options: order.map((index) => question.options[index]),
    option_notes: question.option_notes.length ? order.map((index) => question.option_notes[index]) : [],
    correct: ["matching", "ordering"].includes(question.kind) ? correct : correct.sort((a, b) => a - b),
  };
}

function open(questions, replay) {
  clearTimeout(timer);
  room = { code: text(6), token: text(24), replay, state: "lobby", index: -1, startedAt: 0, answers: {},
    solved: questions, questions: questions.map(shuffled) };
  if (!replay) next(-1); // the button on the start page already said "Play"
  saved.write(room);
  return { code: room.code, token: room.token };
}

const question = () => room.questions[room.index];
const missed = () => room.questions.map((_, index) => index).filter((index) => room.answers[index]?.correctness !== 1);

function next(seen) {
  if (!["lobby", "reveal"].includes(room.state) || seen !== room.index) return;
  if (room.index + 1 === room.questions.length) room.state = "finished";
  else {
    room.index++;
    room.state = "question";
    room.startedAt = now();
    watch();
  }
}

function watch() {
  clearTimeout(timer);
  if (room?.state !== "question") return;
  const left = room.startedAt + question().time_limit + GRACE - now();
  timer = setTimeout(() => { room.state = "reveal"; update(); }, Math.max(0, left * 1000));
}

// Returns a message when the answer cannot be used.
function answer({ index, picked, text: written }) {
  if (room.state !== "question" || index !== room.index) return "";
  const q = question();
  const typed = ["short", "number", "open"].includes(q.kind);
  const given = { picked: typed ? [] : picked, text: typed ? written.trim() : "",
    elapsed: Math.min(now() - room.startedAt, q.time_limit), feedback: "", appealed: false, accepted: false };
  if (!given.picked.length && !given.text) return "Your answer is empty.";
  if (q.kind === "number" && !readNumber(given.text, q.unit).length) return "Write one number, for example 12.5 or 3/4.";
  if (q.kind === "open") {
    given.correctness = null;
    given.feedback = "In the full app, an AI grades this. Here you compare your answer with the right one. Did you have it?";
  } else given.correctness = grade(q, given.picked, given.text);
  given.points = points(q, given.correctness ?? 0, given.elapsed);
  clearTimeout(timer);
  room.answers[index] = given;
  room.state = "reveal";
  return "";
}

function appeal() {
  const mine = room.answers[room.index];
  if (room.state !== "reveal" || !mine || mine.correctness === 1 || !["open", "short"].includes(question().kind)) return;
  Object.assign(mine, { appealed: true, accepted: true, correctness: 1, points: points(question(), 1, mine.elapsed) });
}

// The same message as Room.view(). It hides the answer until the reveal too.
function view() {
  const given = Object.values(room.answers);
  const right = given.filter((one) => one.correctness === 1);
  const message = {
    type: "state", state: room.state, code: room.code, mode: "solo", replay: room.replay, error: "", warnings: [],
    index: room.index, total: room.questions.length, you: { id: YOU, is_host: true, can_control: true },
    players: [{ id: YOU, name: "Guest", score: given.reduce((sum, one) => sum + one.points, 0), right: right.length,
      right_time: right.reduce((sum, one) => sum + one.elapsed, 0), online: true, is_host: true, answered: room.index in room.answers }],
  };
  if (room.state === "finished") return { ...message, missed: missed().length };
  if (room.state === "lobby") return message;
  const q = question();
  const mine = room.answers[room.index];
  message.question = { kind: q.kind, prompt: q.prompt, options: q.options, items: q.items, unit: q.unit, time_limit: q.time_limit,
    seconds_left: Math.max(0, q.time_limit - (now() - room.startedAt)) };
  message.mine = mine ? { picked: mine.picked, text: mine.text } : null;
  if (room.state === "reveal") message.reveal = {
    correct: q.correct, model_answer: q.model_answer, explanation: q.explanation, option_notes: q.option_notes, rubric: q.rubric,
    accepted: q.accepted, number: q.number, tolerance: q.tolerance, basis: q.basis,
    source: { file: q.source_file, page: q.source_page, quote: q.source_quote },
    results: mine ? [{ id: YOU, name: "Guest", ...mine, missing: [], my_vote: null }] : [],
  };
  return message;
}

function update() {
  saved.write(room);
  socket?.receive(view());
}

// --- what app.js talks to ----------------------------------------------------------

async function respond(path, options) {
  if (path === "/api/config") return { needs_passcode: false, demo: true, sample: true };
  if (path === "/api/rooms") return open(await (await loadFile(quiz)).json(), false);
  if (path === "/api/replays") return open(JSON.parse(options.body).questions, true);
  if (path.endsWith("/test.json")) return { questions: room.solved, missed: missed() };
  if (path.endsWith("/missed.json")) return missed().map((index) => room.questions[index]);
  throw new Error("The live demo cannot do this.");
}

window.fetch = async (path, options) => {
  try {
    return Response.json(await respond(path, options));
  } catch (error) {
    return Response.json({ detail: error.message }, { status: 400 });
  }
};

window.WebSocket = class {
  static OPEN = 1;
  static CLOSED = 3;
  readyState = 0;

  constructor(url) {
    this.code = url.split("/").at(-1);
    setTimeout(() => {
      this.readyState = 1;
      this.onopen();
    });
  }

  send(data) {
    const message = JSON.parse(data);
    if (message.token) {
      if (room?.token !== message.token || room.code !== this.code) return this.hangUp(4004); // "This room is gone."
      socket = this;
      watch();
    } else if (message.type === "next") next(message.index);
    else if (message.type === "appeal") appeal();
    else if (message.type === "answer") {
      const problem = answer(message);
      if (problem) return this.receive({ type: "error", message: problem });
    }
    update();
  }

  // Later, like a real connection, so that app.js is never called from inside its own click.
  receive(message) {
    const data = JSON.stringify(message);
    setTimeout(() => this.readyState === 1 && this.onmessage({ data }));
  }

  hangUp(code) {
    this.readyState = 3;
    setTimeout(() => this.onclose({ code }));
  }

  close() {
    if (socket === this) socket = null;
    this.hangUp(1000);
  }
};
