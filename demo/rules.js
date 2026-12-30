// The grading rules of the server, for the live demo that has no server. app/scoring.py and
// app/answers.py are the originals: change both together. tests/test_demo.py compares them.
// No lookbehind in the patterns: Safari before 16.4 would not load this file at all.

const FULL_POINTS = 1000;
const SPEED_BONUS = 200;
const NUMBER = /^[+-]?(?:\d[\d.,]*|[.,]\d+)(?:e[+-]?\d{1,3})?$/;
const TYPED = ["short", "number", "open"];

// --- app/answers.py ------------------------------------------------------------

export function simplified(answer) {
  let text = answer.toLowerCase().replaceAll("ß", "ss").normalize("NFKD").replaceAll("ı", "i").replace(/\p{Mn}/gu, "");
  text = text.replace(/(\p{L})[-‐‑–](?=\p{L})/gu, "$1 ").split(/\s+/).filter(Boolean).join(" ");
  text = text.replace(/^[ .;:,"“”«»`]+|[ .;:,"“”«»`]+$/g, "") || text;
  return text.replace(/^(?:the|an?)\s+(?=\S)/, "");
}

// Every number that these digits can stand for: 1,234 is 1234 or 1.234, depending on the country.
function plain(text) {
  if (!NUMBER.test(text)) return [];
  const [digits, exponent = "0"] = text.split("e");
  const marks = digits.replace(/[^.,]/g, "");
  const kinds = new Set(marks).size;
  const last = marks.at(-1);
  const readings = new Set();
  if (!marks) readings.add(digits);
  else if (marks.length === 1) readings.add(digits.replace(",", "."));
  else if (!marks.slice(0, -1).includes(last)) {
    const cut = digits.lastIndexOf(last);
    const whole = digits.slice(0, cut);
    if (/^[+-]?\d{1,3}([.,]\d{3})+$/.test(whole) && new Set(marks.slice(0, -1)).size === 1)
      readings.add(`${whole.replace(/[.,]/g, "")}.${digits.slice(cut + 1)}`);
  }
  if (kinds === 1 && /^[+-]?[1-9]\d{0,2}([.,]\d{3})+$/.test(digits)) readings.add(digits.replace(/[.,]/g, ""));
  return [...readings].map((reading) => Number(`${reading}e${exponent}`));
}

export function readNumber(answer, unit = "") {
  let text = answer.replace(/[−–]/g, "-").replaceAll("$", "").trim().replace(/\s+/g, " ");
  if (unit && text.endsWith(unit)) text = text.slice(0, -unit.length).trim();
  text = text.replace(/(\d)[ '’](?=\d{3}(?!\d))/g, "$1");
  if (/\d \d/.test(text)) return [];
  text = text.replaceAll(" ", "").toLowerCase().replace(/[x×·*]10\^([+-]?\d)/g, "e$1").replace(/^([+-]?)10\^([+-]?\d)/, "$11e$2");
  const slash = text.indexOf("/");
  let values = plain(slash < 0 ? text : text.slice(0, slash));
  if (slash >= 0) {
    const bottoms = plain(text.slice(slash + 1)).filter(Boolean);
    values = values.flatMap((top) => bottoms.map((bottom) => top / bottom));
  }
  return values.filter(Number.isFinite);
}

// --- app/scoring.py ------------------------------------------------------------

export function grade(question, picked, text) {
  const { kind, correct } = question;
  if (kind === "short") return Number(question.accepted.map(simplified).includes(simplified(text)));
  if (kind === "number") {
    const allowed = question.tolerance + Math.abs(question.number) * 1e-9;
    return Number(readNumber(text, question.unit).some((value) => Math.abs(value - question.number) <= allowed));
  }
  if (kind === "matching") return correct.filter((option, index) => picked[index] === option).length / correct.length;
  if (kind === "ordering") {
    // Counts pairs of steps. A random order has half of them right, so half is worth nothing.
    const pairs = picked.flatMap((a, index) => picked.slice(index + 1).map((b) => correct.indexOf(a) < correct.indexOf(b)));
    return Math.max(0, (2 * pairs.filter(Boolean).length) / pairs.length - 1);
  }
  const hits = picked.filter((index) => correct.includes(index)).length;
  if (kind !== "multiple") return Number(hits === 1 && picked.length === 1);
  return Math.max(0, hits - (picked.length - hits)) / correct.length;
}

export function points({ kind, time_limit }, correctness, elapsed) {
  const bonus = !TYPED.includes(kind) && correctness === 1 ? SPEED_BONUS * Math.max(0, 1 - elapsed / time_limit) : 0;
  return Math.round(FULL_POINTS * correctness + bonus);
}
