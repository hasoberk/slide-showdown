const REPOSITORY = "https://github.com/hasoberk/slide-showdown";
const screen = document.getElementById("screen");
const roomLabel = document.getElementById("room-label");
const notice = document.getElementById("notice");

let config = { needs_passcode: false, demo: false }; // and sample: true in the live demo, see demo/server.js
let session = null; // { code, token }
let socket = null;
let state = null;
let shown = ""; // which screen is drawn, so that typing survives other players' updates
let deadline = 0;
let clockTimer = 0;
let retries = 0;

// --- helpers -----------------------------------------------------------------

// Lets callers write `condition && node` and pass nested lists.
const present = (children) => children.flat(Infinity).filter((child) => child != null && child !== false);

// All text goes in as text nodes, never as HTML: names, answers and PDFs are untrusted.
function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node && key !== "list") node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...present(children));
  return node;
}

function svg(tag, attributes, ...children) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [key, value] of Object.entries(attributes)) node.setAttribute(key, value);
  node.append(...children);
  return node;
}

// The mascot is a slide with a face. It only decorates, so screen readers skip it.
const MOUTHS = { happy: "M38 50Q50 64 62 50", win: "M36 48Q50 70 64 48Z", oops: "M40 57Q50 47 60 57", think: "M42 54H58" };
const ARMS = { happy: "M12 46 4 34M88 46 96 34", win: "M12 40 4 20M88 40 96 20", oops: "M12 50 4 62M88 50 96 62", think: "M12 50 4 60M88 50 96 60" };
function mascot(mood, className = "") {
  const dot = (cx, cy, name = "") => svg("circle", { cx, cy, r: 5, class: name });
  return svg("svg", { viewBox: "0 0 100 100", class: `mascot ${className}`, "aria-hidden": "true" },
    svg("path", { d: `${ARMS[mood]}M38 78V94M62 78V94` }),
    svg("rect", { x: 12, y: 16, width: 76, height: 62, rx: 12 }),
    dot(37, 41, "open"), dot(63, 41, "open"), dot(27, 51, "cheek"), dot(73, 51, "cheek"),
    svg("path", { d: MOUTHS[mood], class: mood === "win" ? "open" : "" }));
}

// The components in vendor/kodza start and stop on these events.
const kodza = (what, root) => document.dispatchEvent(new CustomEvent(`kodza:${what}`, { detail: { root } }));

const MATH = {
  delimiters: [{ left: "$$", right: "$$", display: true }, { left: "$", right: "$", display: false }],
  throwOnError: false,
};

function show(name, ...children) {
  const changed = shown !== name;
  shown = name;
  screen.classList.toggle("fresh", changed); // stickers land once, not on every update
  // These listen on the whole page until they are told to stop.
  screen.querySelectorAll(".kodza-upload, .kodza-number-stepper").forEach((root) => kodza("destroy", root));
  screen.replaceChildren(...present(children));
  renderMathInElement(screen, MATH);
  kodza("init", screen);
  if (changed) {
    scrollTo(0, 0);
    screen.focus({ preventScroll: true });
  }
}

let noticeTimer = 0;
function tell(message, sticky = false) {
  clearTimeout(noticeTimer);
  notice.textContent = message;
  notice.hidden = !message;
  if (message && !sticky) noticeTimer = setTimeout(() => (notice.hidden = true), 5000);
}

// A seat is { code, token, name, saved }: the secret token that proves who a player is.
// sessionStorage keeps two players in two tabs apart, but it is lost when the tab is closed.
// localStorage survives that, so a player can come back to a running game.
const SEAT_LIFETIME = 3 * 60 * 60 * 1000; // a room lives this long after its last activity, see ROOM_LIFETIME in rooms.py
const store = {
  tabToken(code) {
    try { return sessionStorage.getItem(`room-${code}`); } catch { return null; }
  },
  seats() {
    try {
      return JSON.parse(localStorage.getItem("seats") ?? "[]").filter((seat) => Date.now() - seat.saved < SEAT_LIFETIME);
    } catch { return []; }
  },
  write(seats) {
    try { localStorage.setItem("seats", JSON.stringify(seats)); } catch { /* storage is blocked */ }
  },
  useInTab({ code, token }) {
    try { sessionStorage.setItem(`room-${code}`, token); } catch { /* storage is blocked */ }
  },
  add({ code, token, name }) {
    this.useInTab({ code, token });
    this.write([...this.seats(), { code, token, name, saved: Date.now() }]);
  },
  // Called on every update, so that a seat lives as long as its room.
  keep({ token }) {
    this.write(this.seats().map((seat) => (seat.token === token ? { ...seat, saved: Date.now() } : seat)));
  },
  forget({ code, token }) {
    try { sessionStorage.removeItem(`room-${code}`); } catch { /* storage is blocked */ }
    this.write(this.seats().filter((seat) => seat.token !== token));
  },
};

// Every finished test, so that the player can solve it again. Only this browser has them: the
// server forgets a room after a few hours. `missed` holds the questions without a right answer in
// the last try, and `replay` the try that is running: { code, picks }, the picked questions.
const MAX_TESTS = 50;
const tests = {
  all() {
    try {
      const saved = JSON.parse(localStorage.getItem("tests") ?? "[]");
      return Array.isArray(saved) ? saved.filter((test) => test?.questions?.length && Array.isArray(test.missed)) : [];
    } catch { return []; }
  },
  // Newest first. When the storage is full, the oldest tests go. False if nothing could be saved.
  write(list) {
    for (let kept = list.slice(0, MAX_TESTS); ; kept = kept.slice(0, -1)) {
      try { return localStorage.setItem("tests", JSON.stringify(kept)), kept.length > 0 || !list.length; } catch {
        if (!kept.length) return false;
      }
    }
  },
  change(id, changes) {
    return this.write(this.all().map((test) => (test.id === id ? { ...test, ...changes } : test)));
  },
  remove(id) { this.write(this.all().filter((test) => test.id !== id)); },
};

async function request(path, options) {
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new Error("The server could not be reached.");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(typeof body.detail === "string" ? body.detail : "Please check the form.");
  }
  return response;
}

const send = (message) => {
  if (socket?.readyState === WebSocket.OPEN) return socket.send(JSON.stringify(message)), true;
  tell("Not connected. Trying again…");
  return false;
};

// --- home --------------------------------------------------------------------

function home(tab = "create", code = "") {
  roomLabel.textContent = "";
  if (config.sample && tab === "join") tab = "create"; // the live demo has no rooms to join
  const tabButton = (name, text) =>
    el("button", { type: "button", "aria-pressed": String(tab === name), onclick: () => home(name) }, text);
  const seats = store.seats().filter((seat) => !code || seat.code === code);
  show(`home-${tab}`,
    seats.length > 0 && el("section", { className: "seats" },
      el("h2", {}, "You are already in a game"),
      seats.map((seat) => el("button", { type: "button", className: "main", onclick: () => comeBack(seat) }, `Go back to room ${seat.code} as ${seat.name}`))),
    el("div", { className: "hero" }, el("h1", {}, "Your past exams, played against your friends"), mascot("happy")),
    el("p", {}, config.sample ? "Slide Showdown turns past exams and lecture slides into a live quiz with friends."
      : "Upload past exams and slides, up to 30 PDFs. Everybody gets the same new questions at the same time."),
    config.sample ? el("p", { className: "warning" }, el("strong", {}, "Live demo. "), "It runs in your browser, for one player and with prepared questions. The full app writes new ones from your PDFs with AI, for up to 12 players. ", el("a", { href: REPOSITORY }, "See how it works on GitHub"))
    : config.demo && el("p", { className: "warning" }, el("strong", {}, "Demo mode, no AI. "), "Questions only ask about definitions in your PDFs. For real exam questions, set an AI key as the README explains."),
    el("div", { className: "tabs" }, tabButton("create", config.sample ? "Sample quiz" : "Create a room"), !config.sample && tabButton("join", "Join a room"), tabButton("tests", "My tests")),
    tab === "create" ? (config.sample ? sampleForm() : createForm()) : tab === "join" ? joinForm(code) : testList());
}

// Back to the start page without loading it again, so everything about the old room is dropped.
function leave(tab) {
  clearInterval(clockTimer);
  const old = socket;
  session = socket = state = deck = null;
  old?.close();
  history.replaceState(null, "", location.pathname);
  tell("");
  home(tab);
}

// --- my tests ------------------------------------------------------------------

function testList() {
  const saved = tests.all();
  if (!saved.length) return el("p", { className: "box" }, "No tests yet. When you finish a game, alone or with friends, its questions appear here and you can solve them again.");
  return [
    el("p", {}, "Solve your finished tests again, alone and as often as you like."),
    el("div", { className: "tests" }, saved.map(testCard)),
    el("p", { className: "soft", style: "margin-top:20px" }, `Your last ${MAX_TESTS} tests are kept in this browser only. Clearing the browser data deletes them.`)];
}

function testCard(test) {
  const { questions, missed } = test;
  const files = [...new Set(questions.map((q) => q.source_file).filter(Boolean))];
  const again = (text, picks, className = "") =>
    el("button", { className, onclick: (event) => solveAgain(event.target, test, picks) }, text);
  return el("section", { className: "test box" },
    el("h2", {}, files.length ? `${files[0]}${files.length > 1 ? ` and ${files.length - 1} more` : ""}` : "Test"),
    el("p", { className: "soft" }, [new Date(test.saved).toLocaleDateString("en-GB", { dateStyle: "medium" }),
      test.mode === "race" ? "With friends" : "Alone", test.name].join(" · ")),
    el("p", {}, el("strong", {}, `${questions.length - missed.length} of ${questions.length} right`), " in your last try"),
    el("div", { className: "row" },
      again("Solve again", questions.map((_, index) => index), "main"),
      missed.length > 0 && missed.length < questions.length && again(`Only the ${missed.length} missed`, missed),
      el("button", { onclick: ({ target }) => {
        if (target.dataset.sure) return tests.remove(test.id), home("tests"), screen.focus({ preventScroll: true });
        target.dataset.sure = "yes";
        target.textContent = "Really delete?";
      } }, "Delete")));
}

async function solveAgain(button, test, picks) {
  button.disabled = true;
  try {
    const joined = await (await request("/api/replays", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: test.name, questions: picks.map((index) => test.questions[index]) }),
    })).json();
    tests.change(test.id, { replay: { code: joined.code, picks } });
    store.add({ ...joined, name: test.name });
    history.replaceState(null, "", `#${joined.code}`);
    connect(joined);
  } catch (error) {
    tell(error.message);
    button.disabled = false;
  }
}

// Runs when a game is over, and again after a reload, so the same result may come twice.
let kept = ""; // the seat whose test is already saved
async function keepTest() {
  if (kept === session.token) return;
  kept = session.token;
  const { code, mode, replay, you, players } = state;
  // A finished try has nothing to come back for.
  if (replay) store.write(store.seats().filter((seat) => seat.token !== session.token));
  try {
    const { questions, missed } = await (await requestResult("test.json")).json();
    const old = tests.all().find((test) => (replay ? test.replay?.code === code : test.id === `${code}-${you.id}`));
    if (replay) {
      if (!old) return; // deleted, or solved once more in another tab
      const { picks } = old.replay;
      const wrong = new Set([...old.missed.filter((index) => !picks.includes(index)), ...missed.map((index) => picks[index])]);
      tests.change(old.id, { missed: [...wrong].sort((a, b) => a - b) });
    } else if (!old) {
      const { name } = players.find((player) => player.id === you.id);
      if (!tests.write([{ id: `${code}-${you.id}`, saved: Date.now(), name, mode, questions, missed }, ...tests.all()]))
        tell("This browser does not allow saving, so the test is not in My tests.");
    }
  } catch (error) {
    kept = ""; // the next update tries again
    tell(error.message);
  }
}

function field(id, text, input, hint) {
  input.id = id;
  input.name = id;
  return el("div", {}, el("label", { htmlFor: id }, text), input, hint && el("span", { className: "soft" }, hint));
}

// The compact stepper keeps its own label for screen readers, so the one above it is only for the eye.
function numberField(id, text, range) {
  return el("div", {}, el("label", { htmlFor: id, "aria-hidden": "true" }, text),
    el("div", { className: "kodza-number-stepper kodza-number-stepper--compact" },
      el("label", { className: "kodza-number-stepper__box" },
        el("span", { className: "kodza-number-stepper__label" }, text),
        el("input", { className: "kodza-number-stepper__input", type: "number", id, name: id, ...range, step: 1, required: true, inputMode: "numeric" })),
      el("p", { className: "kodza-number-stepper__note" },
        el("span", { className: "kodza-number-stepper__hint" }, `From ${range.min} to ${range.max}`),
        el("span", { className: "kodza-number-stepper__error", "aria-live": "polite" }))));
}

// The same check as the server: the first bytes, because a name can lie. A folder cannot be read.
const isPdf = (file) => file.slice(0, 4).text().then((start) => start === "%PDF", () => false);

function pdfField(id, text, title, hint) {
  const input = el("input", { className: "kodza-upload__input", type: "file", accept: "application/pdf,.pdf", multiple: true, id, name: id });
  const refused = el("p", { className: "refused", role: "alert" });
  const zone = el("label", { className: "kodza-upload__zone" }, input,
    svg("svg", { class: "kodza-upload__border", "aria-hidden": "true" }, svg("rect", { rx: 10, ry: 10 })),
    el("span", { className: "kodza-upload__icon", "aria-hidden": "true" }, svg("svg", { viewBox: "0 0 24 24" },
      svg("path", { class: "kodza-upload__arrow", d: "M12 15V4M7.5 8.5 12 4l4.5 4.5" }),
      svg("path", { d: "M4 14v3.5A2.5 2.5 0 0 0 6.5 20h11a2.5 2.5 0 0 0 2.5-2.5V14" }))),
    el("span", { className: "kodza-upload__title" }, el("span", { className: "kodza-upload__words" }, el("span", {}, title, el("u", {}, "browse")))),
    el("span", { className: "kodza-upload__hint" }, hint));
  const root = el("div", { className: "kodza-upload", "data-max-mb": 200, "data-text-over": "Drop them here" },
    zone, el("ul", { className: "kodza-upload__list", "aria-live": "polite" }));

  // Kodza lists every file it gets, so only real PDFs are handed to it.
  let kept = [];
  const remember = () => { kept = [...input.files]; };
  root.addEventListener("kodza:files", remember);
  root.addEventListener("click", remember); // a click on a remove button
  const add = async (files) => {
    const checks = await Promise.all(files.map(isPdf));
    const bad = files.filter((_, i) => !checks[i]).map((file) => file.name);
    refused.textContent = bad.length ? `Not added, not a PDF: ${bad.join(", ")}` : "";
    const good = files.filter((_, i) => checks[i]);
    if (good.length) root.kodzaAdd?.(good); // gone if the form was left in the meantime
  };
  input.addEventListener("change", (event) => {
    event.stopImmediatePropagation();
    const picked = [...input.files];
    // The browser replaced the earlier files with the new ones. Put the earlier ones back.
    const earlier = new DataTransfer();
    kept.forEach((file) => earlier.items.add(file));
    input.files = earlier.files;
    add(picked);
  });
  zone.addEventListener("drop", (event) => {
    if (!event.dataTransfer) return; // the empty drop below
    event.preventDefault();
    event.stopImmediatePropagation();
    const files = [...event.dataTransfer.files];
    // A drop without files lets Kodza take its drop colors off.
    zone.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true }));
    add(files);
  }, true);
  return el("div", {}, el("label", { htmlFor: id }, text), root, refused);
}

// "All types" ticks every box, and shows a dash while only some are ticked.
function typesField() {
  const card = (props, title, note) => pickCard({ type: "checkbox", checked: true, ...props }, null, title, note);
  const all = card({}, "All types", "Asks like your past exams");
  const cards = Object.entries(TYPES).map(([kind, { title }]) => {
    const off = config.demo && ["number", "ordering"].includes(kind);
    return card({ name: "kinds", value: kind, checked: !off, disabled: off }, title, off && "Needs an AI key");
  });
  const boxes = cards.map((node) => node.querySelector("input")).filter((box) => !box.disabled);
  const main = all.querySelector("input");
  main.addEventListener("change", () => boxes.forEach((box) => { box.checked = main.checked; }));
  boxes.forEach((box) => box.addEventListener("change", () => {
    const ticked = boxes.filter((other) => other.checked).length;
    main.checked = ticked === boxes.length;
    main.indeterminate = ticked > 0 && ticked < boxes.length;
  }));
  return el("fieldset", { className: "kodza-choice-cards types" },
    el("legend", {}, "Question types"), el("div", { className: "kodza-choice-cards__list" }, all, cards));
}

function createForm() {
  const button = el("button", { className: "main" }, "Create room");
  const option = (value, text) => el("option", { value }, text);
  return el("form", { className: "box", onsubmit: (event) => submit(event, button, async (form) => {
      const data = new FormData(form);
      // Browsers send an empty file for an empty file input.
      for (const key of ["exams", "notes"]) {
        const files = data.getAll(key).filter((file) => file.size);
        data.delete(key);
        files.forEach((file) => data.append(key, file));
      }
      if (!data.has("exams") && !data.has("notes")) throw new Error("Add at least one PDF.");
      if (!data.has("kinds")) throw new Error("Pick at least one question type.");
      // A header, so that the server can refuse a wrong passcode without reading the files.
      const headers = { "X-Host-Passcode": encodeURIComponent(data.get("passcode") ?? "") };
      data.delete("passcode");
      return request("/api/rooms", { method: "POST", headers, body: data });
    }) },
    el("div", { className: "pair" },
      pdfField("exams", "Past exams (PDF)", "Drop exams here, or ", "Set the style and the topics"),
      pdfField("notes", "Slides or notes (PDF)", "Drop slides here, or ", "Used to check the answers")),
    el("div", { className: "pair" },
      field("name", "Your name", el("input", { required: true, maxLength: 20, autocomplete: "nickname" })),
      field("mode", "Play", el("select", {}, option("race", "With friends"), option("solo", "Alone")))),
    el("div", { className: "pair" },
      numberField("count", "Questions", { min: 3, max: 20, value: 8 }),
      field("language", "Question language", el("select", { disabled: config.demo }, option("pdf", "Same as the PDFs"), option("en", "English")), config.demo && "Demo mode cannot translate")),
    typesField(),
    config.needs_passcode && field("passcode", "Host passcode", el("input", { type: "password", required: true, autocomplete: "off" })),
    button);
}

// The live demo has nothing to fill in.
function sampleForm() {
  const button = el("button", { className: "main wide", style: "margin-top:0" }, "Play the sample quiz");
  return el("form", { className: "box", onsubmit: (event) => submit(event, button, () => request("/api/rooms", { method: "POST" }), "Guest") },
    el("p", { style: "margin:0" }, "Eight questions about algorithms, one of each type. It takes about five minutes."),
    button);
}

function joinForm(code) {
  const button = el("button", { className: "main" }, "Join");
  return el("form", { className: "box", onsubmit: (event) => submit(event, button, (form) =>
      request(`/api/rooms/${encodeURIComponent(form.code.value.trim())}/players`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name: form.elements.name.value }),
      })) },
    field("code", "Room code", el("input", { required: true, maxLength: 6, value: code, autocomplete: "off", autocapitalize: "characters" })),
    field("name", "Your name", el("input", { required: true, maxLength: 20, autocomplete: "nickname" })),
    button);
}

async function submit(event, button, action, name = event.target.elements.name?.value.trim()) {
  event.preventDefault();
  const text = button.textContent;
  button.disabled = true;
  button.textContent = "Working, this can take a minute…";
  try {
    const joined = await (await action(event.target)).json();
    store.add({ ...joined, name });
    history.replaceState(null, "", `#${joined.code}`);
    connect(joined);
  } catch (error) {
    tell(error.message);
    button.disabled = false;
    button.textContent = text;
  }
}

// --- connection ----------------------------------------------------------------

function comeBack(seat) {
  store.useInTab(seat);
  history.replaceState(null, "", `#${seat.code}`);
  connect(seat);
}

function connect(next) {
  session = next;
  const ws = new WebSocket(`${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws/${session.code}`);
  socket = ws;
  ws.onopen = () => ws.send(JSON.stringify({ token: session.token }));
  ws.onmessage = ({ data }) => {
    if (socket !== ws) return; // the player has left this room
    const message = JSON.parse(data);
    if (message.type === "error") return tell(message.message);
    if (retries) tell("");
    retries = 0;
    state = message;
    store.keep(session);
    draw();
  };
  ws.onclose = ({ code }) => {
    if (socket !== ws) return;
    if (code === 4004) {
      store.forget(session);
      session = null;
      history.replaceState(null, "", location.pathname);
      home("join");
      return tell("This room is gone.");
    }
    tell("Connection lost. Trying again…", true);
    setTimeout(() => socket === ws && connect(session), Math.min(8000, 500 * 2 ** retries++));
  };
}

// A phone that wakes up should not wait for the next retry.
document.addEventListener("visibilitychange", () => {
  if (!document.hidden && session && socket?.readyState === WebSocket.CLOSED) connect(session);
});

// --- game screens --------------------------------------------------------------

function draw() {
  roomLabel.textContent = state.mode === "race" ? `Room ${state.code}` : "Solo";
  clearInterval(clockTimer);
  ({ preparing: lobby, lobby, failed, question, grading, reveal, finished })[state.state]();
}

const next = (text) =>
  state.you.can_control
    ? el("button", { className: "main wide", onclick: () => send({ type: "next", index: state.index }) }, text)
    : el("p", { className: "soft" }, "Waiting for the host…");

function players(detail) {
  return el("ol", { className: "players" }, state.players.map((player, place) =>
    el("li", { className: `${player.id === state.you.id ? "you" : ""} ${player.online ? "" : "off"}` },
      el("span", { className: "place" }, `${place + 1}`),
      el("span", { className: "name" }, player.name, player.id === state.you.id && " (you)", player.online ? "" : " (offline)"),
      el("span", { className: "detail" }, detail(player)))));
}

function lobby() {
  const ready = state.state === "lobby";
  const link = `${location.origin}/#${state.code}`;
  const warnings = state.warnings.length > 0 && el("div", { className: "warning" }, el("strong", {}, "Good to know"), state.warnings.map((text) => el("div", {}, text)));
  const status = ready ? `${state.total} questions are ready.` : "Reading your PDFs and writing questions…";
  if (state.mode === "solo") return show("lobby",
    el("div", { className: "center" }, mascot(ready ? "happy" : "think"), el("h1", { className: "sticker" }, ready ? "Ready when you are" : "Preparing"), el("p", {}, status)), warnings, ready && next("Start"));
  show("lobby",
    el("div", { className: "hero" }, el("h1", {}, "Invite your friends"), mascot(ready ? "happy" : "think")),
    el("p", {}, "They open the link or type this code:"),
    el("div", { className: "code sticker" }, state.code),
    el("button", { onclick: async () => {
      try { await navigator.clipboard.writeText(link); tell("Link copied."); } catch { tell(link, true); }
    } }, "Copy link"),
    el("h2", {}, "In the room"),
    players((player) => (player.is_host ? "Host" : "")),
    el("p", { style: "margin-top:20px" }, status),
    warnings,
    ready && next("Start the game"));
}

function failed() {
  show("failed", el("div", { className: "center" }, mascot("oops"), el("h1", { className: "sticker" }, "That did not work")), el("p", { className: "box" }, state.error),
    el("button", { className: "main", onclick: () => { store.forget(session); leave(); } }, "Start again"));
}

// The kinds of questions, in the order of the boxes when a room is created.
const TYPES = {
  single: { title: "One right answer", hint: "One answer" },
  multiple: { title: "Several right answers", hint: "Several answers can be right" },
  truefalse: { title: "True or false", hint: "True or false" },
  matching: { title: "Matching", hint: "Match the pairs" },
  ordering: { title: "Put in order", hint: "Put in order" },
  short: { title: "Short answer", hint: "Write a word or a few words" },
  number: { title: "Number", hint: "Write a number" },
  open: { title: "Written answer", hint: "Write your answer" },
};
const typed = (kind) => ["short", "number", "open"].includes(kind);

// A, B, C, but the first letter of the word for true or false, in any language.
const mark = (q, index) => (q.kind === "truefalse" ? [...q.options[index]][0].toUpperCase() : String.fromCharCode(65 + index));
const letter = (q, index) => el("span", { className: "letter", "aria-hidden": "true" }, mark(q, index));

function pickCard(input, sign, title, note) {
  return el("label", { className: "kodza-choice-cards__card" },
    el("input", { className: "kodza-choice-cards__input", ...input }),
    sign,
    el("span", { className: "kodza-choice-cards__title" }, title, note && el("span", { className: "note" }, note)),
    el("span", { className: "kodza-choice-cards__mark", "aria-hidden": "true" },
      svg("svg", { class: "kodza-choice-cards__svg", viewBox: "0 0 20 20", width: 20, height: 20 },
        svg("path", { class: "kodza-choice-cards__check", d: "M6 10.4l2.6 2.6L14 7.4", pathLength: 1 }))));
}

const choiceCard = (q, option, index) => pickCard({ type: q.kind === "multiple" ? "checkbox" : "radio", name: "pick", value: index,
  disabled: Boolean(state.mine), checked: state.mine?.picked.includes(index) ?? false }, letter(q, index), option);

// A short answer or a number. The browser must not correct or suggest words. There is no number
// keypad, because the one on the iPhone has no minus sign.
const lineField = ({ kind, unit }) => el("div", { className: "line" },
  el("input", { id: "text", type: "text", maxLength: 100, autocomplete: "off", autocapitalize: "off", autocorrect: "off", spellcheck: false, enterKeyHint: "send",
    "aria-label": unit ? `${TYPES[kind].hint} in ${unit}` : TYPES[kind].hint, disabled: Boolean(state.mine), value: state.mine?.text ?? "",
    onkeydown: (event) => event.key === "Enter" && !event.isComposing && answer(false) }),
  unit && el("span", { className: "unit" }, unit));

// Each item with a list of the options. -1 stands for an item that is still open.
const matchField = (q) => el("div", { className: "arrange" }, q.items.map((item, index) =>
  el("label", { className: "match box" }, el("span", {}, item),
    el("select", { name: "match", disabled: Boolean(state.mine) },
      [["Choose…", -1], ...q.options.map((option, value) => [option, value])].map(([text, value]) =>
        el("option", { value, selected: value === (state.mine?.picked[index] ?? -1) }, text))))));

// The numbers stay and the steps move. Buttons work with a finger, a mouse and a keyboard.
function orderField(q) {
  const status = el("p", { className: "unseen", role: "status" });
  const list = el("ol", { className: "arrange" });
  const move = (row, by) => {
    const rows = [...list.children];
    const place = rows.indexOf(row) + by;
    if (place < 0 || place >= rows.length) return;
    const focused = document.activeElement;
    by < 0 ? rows[place].before(row) : rows[place].after(row);
    focused.focus(); // moving an element takes the focus away
    list.dataset.moved = "yes";
    number();
    status.textContent = `Now number ${place + 1} of ${rows.length}`;
  };
  const number = () => [...list.children].forEach((row, index) => { row.firstChild.textContent = index + 1; });
  list.append(...(state.mine?.picked ?? q.options.map((_, index) => index)).map((value) => {
    const button = (sign, label, by) => el("button", { type: "button", "aria-label": `${label}: ${q.options[value]}`, onclick: () => move(row, by) }, sign);
    const row = el("li", { className: "step", "data-value": value },
      el("span", { className: "letter" }), el("span", { className: "text" }, q.options[value]),
      !state.mine && [button("↑", "Move up", -1), button("↓", "Move down", 1)]);
    return row;
  }));
  number();
  return el("div", {}, list, status);
}

// One mark per word: a mark is a single stroke, so a quote over several lines needs many.
const marked = (text) => text.split(/\s+/).filter(Boolean).flatMap((word) =>
  [el("span", { className: "kodza-annotate", "data-annotate": "marker" }, word), " "]);

function top(right) {
  return el("div", { className: "meta" },
    el("span", {}, `Question ${state.index + 1} of ${state.total} · ${TYPES[state.question.kind].hint}`), right);
}

function question() {
  const name = `question-${state.index}-${Boolean(state.mine)}`;
  deadline = performance.now() + state.question.seconds_left * 1000;
  if (shown !== name) {
    const q = state.question;
    const { kind, prompt, options } = q;
    const input = kind === "open"
      ? el("textarea", { id: "text", maxLength: 3000, "aria-label": "Your answer", disabled: Boolean(state.mine), value: state.mine?.text ?? "" })
      : typed(kind) ? lineField(q)
      : kind === "matching" ? matchField(q)
      : kind === "ordering" ? orderField(q)
      : el("fieldset", { className: "kodza-choice-cards", "aria-label": TYPES[kind].hint },
          el("div", { className: "kodza-choice-cards__list" }, options.map((option, index) => choiceCard(q, option, index))));
    show(name,
      top(el("span", { id: "clock", role: "timer" })),
      el("div", { className: "bar" }, el("i")),
      el("div", { className: "prompt box" }, prompt),
      mascot("think", "thinking"),
      input,
      state.mine ? el("p", { id: "waiting", style: "margin-top:20px" }) : el("button", { className: "main wide", onclick: () => answer(false) }, "Send answer"));
  }
  const waiting = document.getElementById("waiting");
  if (waiting) {
    const left = state.players.filter((player) => player.online && !player.answered).map((player) => player.name);
    waiting.textContent = left.length ? `Sent. Waiting for ${left.join(", ")}.` : "Sent.";
  }
  tick();
  clockTimer = setInterval(tick, 200);
}

function tick() {
  const seconds = Math.max(0, (deadline - performance.now()) / 1000);
  const clock = document.getElementById("clock");
  clock.textContent = `${Math.floor(Math.ceil(seconds) / 60)}:${String(Math.ceil(seconds) % 60).padStart(2, "0")}`;
  clock.classList.toggle("late", seconds <= 5);
  screen.querySelector(".bar i").style.transform = `scaleX(${seconds / state.question.time_limit})`;
  if (!seconds) {
    clearInterval(clockTimer);
    if (!state.mine) answer(true); // whatever is there still counts
  }
}

function answer(timeUp) {
  const text = document.getElementById("text")?.value ?? "";
  const matches = [...screen.querySelectorAll("[name=match]")].map((select) => Number(select.value));
  const steps = [...screen.querySelectorAll(".step")].map((row) => Number(row.dataset.value));
  // The order at the start is never right, so sending it unchanged is a slip.
  if (steps.length && !screen.querySelector("[data-moved]")) return timeUp || tell("Move at least one step first.");
  if (!timeUp && matches.includes(-1)) return tell("Choose a match for every line first.");
  const picked = steps.length ? steps : matches.some((value) => value >= 0) ? matches
    : [...screen.querySelectorAll("[name=pick]:checked")].map((input) => Number(input.value));
  if (!text.trim() && !picked.length) return timeUp || tell("Choose or write an answer first.");
  send({ type: "answer", index: state.index, picked, text });
}

function grading() {
  show("grading", top(), el("div", { className: "center" }, mascot("think"),
    el("h1", { className: "sticker" }, state.question.kind === "open" ? "Reading the answers…" : "Checking…")));
}

function reveal() {
  const { question: q, reveal: r } = state;
  const mine = r.results.find((result) => result.id === state.you.id);
  const picked = state.mine?.picked ?? [];
  const source = r.source.file ? `${r.source.file}, page ${r.source.page}` : "";
  const gained = Object.fromEntries(r.results.map((result) => [result.id, result.points]));
  show(`reveal-${state.index}`,
    top(),
    verdict(mine),
    mine?.correctness === 1 ? lesson(q, r, source) : mistake(mine, q, r, source), // before the question, so that a phone shows it without scrolling
    el("h2", {}, "The question"),
    el("p", { className: "prompt" }, q.prompt),
    arranged(q.kind) && el("div", { className: "choices" }, arrangement(q, r.correct, picked)),
    !typed(q.kind) && !arranged(q.kind) && el("div", { className: "choices" }, q.options.map((option, index) => {
      const right = r.correct.includes(index);
      const wrong = !right && picked.includes(index);
      // After a mistake, the steps above already hold the notes.
      const note = right && mine?.correctness === 1 && r.option_notes[index];
      return el("div", { className: `choice ${right ? "right" : wrong ? "wrong" : ""}` },
        letter(q, index),
        el("span", { className: "text" }, option, note && el("span", { className: "note" }, note)),
        el("b", { className: "tag" }, right ? (picked.includes(index) ? "Right" : "Correct answer") : wrong ? "Your pick" : ""));
    })),
    typed(q.kind) && r.results.length > 0 && [el("h2", {}, "Answers"), el("div", { className: "answers" }, r.results.map((result) => typedResult(q, result)))],
    state.mode === "race" && [el("h2", {}, "Standings"),
      players((player) => [el("strong", {}, `${player.score}`), `+${gained[player.id] ?? 0}`])],
    el("div", { className: state.you.can_control ? "dock" : "wait" }, next(state.index + 1 === state.total ? "See the result" : "Next question")));
}

// The words carry the result too, because not everybody can tell green from red.
function verdict(mine) {
  const [tone, mood, text] = !mine ? ["wrong", "oops", "No answer"]
    : mine.correctness === null ? ["", "think", "Not graded"]
    : mine.correctness === 1 ? ["right", "win", "Right!"]
    : mine.correctness > 0 ? ["", "happy", "Partly right"] : ["wrong", "oops", "Not this time"];
  return el("div", { className: "verdict" },
    el("h1", { className: `sticker ${tone}` }, text, mine?.points > 0 && el("span", {}, `+${mine.points}`)), mascot(mood));
}

function lesson(q, r, source) {
  return el("section", { className: "lesson box" },
    el("h2", {}, "Why this is right"),
    el("p", {}, el("strong", {}, r.model_answer)),
    expected(q, r).map((line) => el("p", {}, line)),
    r.explanation && el("p", {}, r.explanation),
    rubric(q, r),
    evidence(r, source));
}

const withUnit = (value, unit) => (unit ? `${value} ${unit}` : `${value}`);

// What counted as right when the answer was typed.
function expected(q, r) {
  if (q.kind === "short") return [`Accepted: ${r.accepted.join(", ")}`];
  if (q.kind !== "number") return [];
  return [`Accepted: ${withUnit(r.number, q.unit)}${r.tolerance ? `, up to ${withUnit(r.tolerance, q.unit)} more or less` : ""}`];
}

const arranged = (kind) => kind === "matching" || kind === "ordering";

// A solved matching or ordering question as lines of text. An open match has no option.
const solved = (q, order) => order.map((option, index) =>
  (q.kind === "matching" ? `${q.items[index]} → ${q.options[option] ?? "no match"}` : `${index + 1}. ${q.options[option]}`));

// The right pairs or the right order, and what the player had instead.
const arrangement = (q, correct, picked) => correct.map((option, index) => {
  const matching = q.kind === "matching";
  const place = matching ? index : picked.indexOf(option);
  const right = picked.length > 0 && (matching ? picked[index] === option : place === index);
  return el("div", { className: `choice ${right ? "right" : picked.length ? "wrong" : ""}` },
    el("span", { className: "letter", "aria-hidden": "true" }, `${index + 1}`),
    el("span", { className: "text" }, matching ? solved(q, correct)[index] : q.options[option]),
    el("b", { className: "tag" }, right ? "Right" : !picked.length ? "" : matching ? "Wrong match" : `Your place: ${place + 1}`));
});

const rubric = (q, r, missing = []) => q.kind === "open" && [el("p", {}, "A full answer mentions:"), el("ul", {}, r.rubric.map((point) =>
  el("li", { className: missing.includes(point) ? "gap" : "" }, point, missing.includes(point) && " (missing in your answer)")))];

const evidence = (r, source) => r.basis === "document"
  ? el("blockquote", {}, el("p", { className: "kodza-annotate-text" }, marked(r.source.quote)), el("div", { className: "soft" }, source))
  : el("p", { className: "soft" }, `The PDFs do not contain this answer, the AI wrote it. Check it if it matters.${source ? ` Topic from ${source}.` : ""}`);

// From the player's answer to the right one and to the slide, step by step. The steps are kept while
// the question is on screen: they listen to the page scroll, and stopping them would write the
// question text back with innerHTML.
let steps = { key: "", node: null };
function mistake(mine, q, r, source) {
  const key = `${state.code}-${state.index}-${mine?.correctness}`;
  if (steps.key === key) return steps.node;
  const picked = state.mine?.picked ?? [];
  // A single right answer carries the explanation itself, so that a phone needs less scrolling.
  const single = q.kind === "single" || q.kind === "truefalse";
  const why = r.explanation || r.model_answer;
  const step = (tone, mark, title, ...body) => el("li", { className: `kodza-timeline__item ${tone}`, "data-mark": mark },
    el("div", { className: "kodza-timeline__body" }, el("h3", { className: "kodza-timeline__title" }, title), body));
  const text = (...content) => el("p", { className: "kodza-timeline__text" }, content);
  const option = (index) => {
    const right = r.correct.includes(index);
    const label = !right ? "Your pick." : picked.includes(index) ? "You found this one." : "The right answer.";
    return step(right ? "right" : "wrong", mark(q, index), q.options[index],
      text(el("strong", {}, label), " ", (right && single ? why : r.option_notes[index]) ?? ""));
  };
  const node = el("section", { className: "lesson box" },
    el("h2", {}, "Step by step"),
    el("ol", { className: "kodza-timeline" },
      typed(q.kind)
        ? mine?.text && step("", "", "Your answer", text(mine.text))
        : arranged(q.kind) ? picked.length > 0 && step("", "", "Your answer", solved(q, picked).map((line) => text(line)))
        : [picked.filter((index) => !r.correct.includes(index)), r.correct].flat().map(option),
      !single && step("right", "", typed(q.kind) || arranged(q.kind) ? "The right answer" : "Why",
        arranged(q.kind) ? solved(q, r.correct).map((line) => text(el("strong", {}, line))) : text(el("strong", {}, r.model_answer)),
        expected(q, r).map((line) => text(line)), r.explanation && text(r.explanation), rubric(q, r, mine?.missing)),
      step("slide", "", r.basis === "document" ? "What the slide says" : "Where it comes from", evidence(r, source))));
  steps = { key, node };
  return node;
}

function typedResult(q, result) {
  const own = result.id === state.you.id;
  const share = result.correctness === null ? "not graded"
    : q.kind !== "open" ? (result.correctness === 1 ? "right" : "wrong") : `${Math.round(result.correctness * 100)}%`;
  let action = null;
  if (result.accepted) action = el("p", { className: "soft" }, "Appeal accepted.");
  else if (own && result.appealed) action = el("p", { className: "soft" }, "Appeal sent. The others decide.");
  else if (own && result.correctness !== 1 && q.kind !== "number") // two numbers leave nothing to argue about
    action = el("button", { onclick: () => send({ type: "appeal" }) }, state.mode === "solo" ? "I was right" : "Appeal");
  else if (!own && result.appealed) {
    const vote = (agree, text) => el("button", { "aria-pressed": String(result.my_vote === agree), className: result.my_vote === agree ? "main" : "",
      onclick: () => send({ type: "vote", player: result.id, agree }) }, text);
    action = el("div", { className: "row" }, el("span", {}, `${result.name} thinks this is right. Do you agree?`), vote(true, "Yes"), vote(false, "No"));
  }
  return el("div", { className: "answer box" },
    el("strong", {}, `${result.name}: ${share}, ${result.points} points`),
    el("p", {}, result.text), result.feedback && el("p", { className: "note" }, result.feedback), action);
}

function finished() {
  const [first] = state.players;
  const me = state.players.find((player) => player.id === state.you.id);
  const title = state.mode === "solo" ? `${me.right} of ${state.total} right`
    : !first.score ? "Nobody scored this time" : first.id === me.id ? "You win" : `${first.name} wins`;
  show("finished",
    el("div", { className: "center" },
      mascot(state.mode === "solo" ? (me.right ? "win" : "oops") : first.id === me.id && first.score ? "win" : "happy"),
      el("h1", { className: "sticker" }, title),
      state.mode === "solo" && el("div", { className: "sticker mark" }, `${me.score}`)),
    state.mode === "race" && players((player) => [el("strong", {}, `${player.score}`), `${player.right}/${state.total} right`]),
    state.mode === "race" && el("p", { className: "soft", style: "margin-top:12px" }, "On equal points, more right answers win, then less time."),
    state.missed > 0
      ? [el("h2", {}, "Learn what you missed"),
         el("p", {}, "Answer again in your head, then turn the card over."),
         missedDeck(),
         el("p", {}, `Keep your ${state.missed} missed ${state.missed === 1 ? "question" : "questions"} as a file. It opens in your browser, on a computer or a phone.`),
         el("div", { className: "row" },
           el("button", { className: "main", onclick: downloadCards }, "Download study cards"),
           !config.sample && el("button", { onclick: downloadAnki }, "Download for Anki")),
         !config.sample && el("p", { className: "soft", style: "margin-top:12px" }, "The Anki file (.apkg) only opens if the Anki app is installed.")]
      : el("p", {}, "You missed nothing."),
    el("h2", {}, "Solve it again"),
    el("p", {}, "This test is in My tests on the start page."),
    el("button", { onclick: () => leave("tests") }, "Go to My tests"),
    config.sample && [el("h2", {}, "Behind the demo"), el("p", {}, "The full app plays live with up to 12 people. ", el("a", { href: REPOSITORY }, "Read how it works on GitHub"))]);
  keepTest();
}

const requestResult = (file) => request(`/api/rooms/${state.code}/${file}`, { headers: { "X-Player-Token": session.token } });

// Made once and kept, so that a turned card stays turned when another player leaves.
let deck = null;
function missedDeck() {
  if (deck) return deck;
  deck = el("div", { className: "deck", role: "group", "aria-label": "Your missed questions" });
  requestResult("missed.json").then((response) => response.json()).then((questions) => {
    deck.append(...questions.map((q, index) => flipCard(q, `${index + 1} of ${questions.length}`)));
    renderMathInElement(deck, MATH);
    kodza("init", deck);
  }).catch((error) => { deck = null; tell(error.message); });
  return deck;
}

function flipCard(q, position) {
  const face = (side, turn, ...body) => el("div", { className: `kodza-flip-card__face kodza-flip-card__face--${side}` },
    el("div", { className: "kodza-flip-card__body" }, el("p", { className: "kodza-flip-card__meta" }, position), body),
    el("div", { className: "kodza-flip-card__foot" },
      el("button", { className: "kodza-flip-card__toggle", type: "button" },
        el("span", { className: "kodza-flip-card__label" }, turn),
        el("span", { className: "kodza-flip-card__icon", "aria-hidden": "true" }, svg("svg", { viewBox: "0 0 16 16" },
          svg("path", { d: "M13 8a5 5 0 1 1-1.6-3.7M13 2.5v3h-3", fill: "none", stroke: "currentColor", "stroke-width": 1.5, "stroke-linecap": "round", "stroke-linejoin": "round" }))))));
  const title = (text) => el("h3", { className: "kodza-flip-card__title" }, text);
  const text = (...content) => el("p", { className: "kodza-flip-card__text" }, content);
  const options = (indexes) => indexes.length > 0 && el("ul", { className: "kodza-flip-card__rows" }, indexes.map((index) =>
    el("li", {}, el("span", { className: "kodza-flip-card__key" }, mark(q, index)), el("span", {}, q.options[index]))));
  return el("div", { className: "kodza-flip-card", "data-kodza-flip-card": "" },
    el("div", { className: "kodza-flip-card__inner" },
      face("front", "Show the answer", title(q.prompt), q.items.length > 0 && text(q.items.join("\n")), options(q.options.map((_, index) => index))),
      face("back", "Back to the question", arranged(q.kind) ? solved(q, q.correct).map((line) => text(line)) : options(q.correct), title(q.model_answer),
        q.explanation && text(q.explanation), text(origin(q)))));
}

async function download(type, toBlob) {
  try {
    const response = await requestResult(`missed.${type}`);
    const [blob, extension] = await toBlob(response);
    const url = URL.createObjectURL(blob);
    el("a", { href: url, download: `slide-showdown-${state.code}.${extension}` }).click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  } catch (error) {
    tell(error.message);
  }
}

const downloadCards = () => download("json", async (response) =>
  [new Blob([cardPage(await response.json())], { type: "text/html" }), "html"]);
const downloadAnki = () => download("apkg", async (response) => [await response.blob(), "apkg"]);

// --- study cards ---------------------------------------------------------------

const CARD_STYLE = `
:root { color-scheme: light dark; }
body { max-width: 680px; margin: auto; padding: 24px 16px; font: 17px/1.5 system-ui, sans-serif; background: light-dark(#eef1fb, #101a3d); color: light-dark(#131b3a, #eef1ff); }
article { margin: 20px 0; padding: 20px; border-radius: 6px; background: light-dark(#fff, #18234a); break-inside: avoid; overflow-wrap: anywhere; }
h1 { line-height: 1.1; }
p { white-space: pre-line; }
.prompt { margin-top: 0; font-size: 20px; font-weight: 600; }
summary { padding: 12px 0; font-weight: 700; color: light-dark(#2447c5, #8fa6ff); cursor: pointer; }
.soft { font-size: 15px; color: light-dark(#525c80, #aab4dc); }`;

// One file that opens in any browser, offline and without an app. It has no scripts, because
// file previews on phones may not run them: <details> hides the answer, and the formulas are
// already drawn as MathML, which needs no fonts or styles.
function cardPage(questions) {
  const title = `Slide Showdown ${state.code}: study cards`;
  const page = el("html", {},
    el("head", {},
      el("meta", { charset: "utf-8" }),
      el("meta", { name: "viewport", content: "width=device-width, initial-scale=1" }),
      el("meta", { "http-equiv": "Content-Security-Policy", content: "default-src 'none'; style-src 'unsafe-inline'" }),
      el("title", {}, title),
      el("style", {}, CARD_STYLE)),
    el("body", {},
      el("h1", {}, title),
      el("p", { className: "soft" }, "Answer first, then open the card to check yourself."),
      questions.map(card)));
  renderMathInElement(page.querySelector("body"), { ...MATH, output: "mathml" });
  return `<!DOCTYPE html>\n${page.outerHTML}`;
}

function origin(q) {
  const source = q.source_file && `${q.source_file}, page ${q.source_page}`;
  return q.basis === "document" ? source : `The AI wrote this answer, it is not in the PDFs.${source ? ` Topic from ${source}.` : ""}`;
}

function card(q) {
  return el("article", {},
    el("p", { className: "prompt" }, q.prompt),
    q.items.length > 0 && el("ul", {}, q.items.map((item) => el("li", {}, item))),
    q.options.length > 0 && el("ul", {}, q.options.map((option) => el("li", {}, option))),
    el("details", {},
      el("summary", {}, "Show the answer"),
      arranged(q.kind) ? solved(q, q.correct).map((line) => el("p", {}, el("strong", {}, line)))
        : q.correct.length > 0 && el("ul", {}, q.correct.map((index) => el("li", {}, el("strong", {}, q.options[index])))),
      el("p", {}, q.model_answer),
      q.explanation && el("p", {}, q.explanation),
      el("p", { className: "soft" }, origin(q))));
}

// --- start --------------------------------------------------------------------

async function start() {
  try { config = await (await request("/api/config")).json(); } catch (error) { tell(error.message); }
  const code = location.hash.slice(1).toUpperCase();
  const token = code && store.tabToken(code);
  const seats = store.seats().filter((seat) => seat.code === code);
  if (token) connect({ code, token });
  // Two players can share a browser. Then the page asks who is back instead of guessing.
  else if (seats.length === 1) comeBack(seats[0]);
  else home(code ? "join" : "create", code);
}
addEventListener("hashchange", () => location.reload());
start();
