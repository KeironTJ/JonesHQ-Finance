(() => {
  const cfg = window.WORDLE;
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const boardEl = document.getElementById("board");
  const keyboardEl = document.getElementById("keyboard");
  const toastEl = document.getElementById("toast");
  const modalEl = document.getElementById("result-modal");

  const FLIP_DELAY = 300;
  const RANK = { absent: 1, present: 2, correct: 3 };
  const EMOJI = { correct: "🟩", present: "🟨", absent: "⬛" };
  const PRAISE = ["Genius!", "Magnificent!", "Impressive!", "Splendid!", "Great!", "Phew!"];

  let state = null;
  let current = "";
  let busy = false;

  async function api(url, options = {}) {
    const resp = await fetch(url, {
      ...options,
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf, ...(options.headers || {}) },
    });
    const data = await resp.json().catch(() => ({ error: "Something went wrong" }));
    if (!resp.ok) throw new Error(data.error || "Something went wrong");
    return data;
  }

  function toast(text, duration = 1500) {
    toastEl.textContent = text;
    toastEl.classList.add("show");
    clearTimeout(toast.timer);
    if (duration) toast.timer = setTimeout(() => toastEl.classList.remove("show"), duration);
  }

  function rowEl(r) { return boardEl.children[r]; }
  function tileAt(r, c) { return rowEl(r).children[c]; }
  function activeRow() { return state.guesses.length; }
  function isOver() { return state.status !== "in_progress"; }

  function buildBoard() {
    boardEl.innerHTML = "";
    for (let r = 0; r < state.max_guesses; r++) {
      const row = document.createElement("div");
      row.className = "row";
      for (let c = 0; c < state.length; c++) {
        const tile = document.createElement("div");
        tile.className = "tile";
        row.appendChild(tile);
      }
      boardEl.appendChild(row);
    }
  }

  function buildKeyboard() {
    keyboardEl.innerHTML = "";
    for (const line of ["qwertyuiop", "asdfghjkl", "+zxcvbnm-"]) {
      const row = document.createElement("div");
      row.className = "key-row";
      for (const ch of line) {
        const key = document.createElement("button");
        key.type = "button";
        key.className = "key";
        if (ch === "+") { key.textContent = "Enter"; key.dataset.key = "Enter"; key.classList.add("wide"); }
        else if (ch === "-") { key.textContent = "⌫"; key.dataset.key = "Backspace"; key.classList.add("wide"); key.setAttribute("aria-label", "Backspace"); }
        else { key.textContent = ch; key.dataset.key = ch; }
        row.appendChild(key);
      }
      keyboardEl.appendChild(row);
    }
  }

  function updateKey(letter, colour) {
    const key = keyboardEl.querySelector(`[data-key="${letter}"]`);
    if (!key) return;
    const existing = Object.keys(RANK).find(c => key.classList.contains(c));
    if (!existing || RANK[colour] > RANK[existing]) {
      key.classList.remove(...Object.keys(RANK));
      key.classList.add(colour);
    }
  }

  function paintRow(r, guess, instant) {
    return new Promise(resolve => {
      [...guess.word].forEach((letter, i) => {
        const tile = tileAt(r, i);
        const colour = guess.result[i];
        tile.textContent = letter;
        if (instant) {
          tile.classList.add(colour);
          updateKey(letter, colour);
          return;
        }
        setTimeout(() => {
          tile.classList.add("flip");
          // Swap colour at the midpoint of the flip so it looks like the tile turns over
          setTimeout(() => { tile.classList.add(colour); updateKey(letter, colour); }, 250);
        }, i * FLIP_DELAY);
      });
      setTimeout(resolve, instant ? 0 : state.length * FLIP_DELAY + 300);
    });
  }

  function renderCurrent() {
    if (isOver()) return;
    const r = activeRow();
    for (let c = 0; c < state.length; c++) {
      const tile = tileAt(r, c);
      tile.textContent = current[c] || "";
      tile.classList.toggle("filled", c < current.length);
    }
  }

  function shake() {
    const row = rowEl(activeRow());
    row.classList.remove("shake");
    void row.offsetWidth;
    row.classList.add("shake");
  }

  function showResult() {
    const won = state.status === "won";
    const forfeited = !won && state.guesses.length < state.max_guesses;
    document.getElementById("result-title").textContent =
      won ? "🎉 You got it!" : forfeited ? "🏳️ You gave up" : "😢 Out of guesses";
    document.getElementById("result-text").textContent = won
      ? `Solved in ${state.guesses.length}/${state.max_guesses} · +${state.score} points`
      : "The word was:";

    const answerEl = document.getElementById("result-answer");
    answerEl.innerHTML = "";
    for (const ch of state.answer) {
      const t = document.createElement("span");
      t.className = `mini-tile ${won ? "correct" : "absent"}`;
      t.textContent = ch.toUpperCase();
      answerEl.appendChild(t);
    }
    modalEl.classList.remove("hidden");
    const forfeitBtn = document.getElementById("forfeit");
    if (forfeitBtn) forfeitBtn.disabled = true;
  }

  function shareText() {
    const label = state.mode === "daily" ? `Daily ${state.puzzle_key}` : "Unlimited";
    const score = state.status === "won" ? state.guesses.length : "X";
    const grid = state.guesses.map(g => g.result.map(r => EMOJI[r]).join("")).join("\n");
    return `Wordle ${state.length} letters · ${label} · ${score}/${state.max_guesses}\n\n${grid}`;
  }

  async function submit() {
    if (current.length < state.length) {
      toast("Not enough letters");
      shake();
      return;
    }
    busy = true;
    try {
      const prevCount = state.guesses.length;
      state = await api(cfg.guessUrl, { method: "POST", body: JSON.stringify({ guess: current }) });
      current = "";
      await paintRow(prevCount, state.guesses[prevCount], false);
      if (state.status === "won") {
        rowEl(prevCount).classList.add("win");
        toast(PRAISE[Math.min(prevCount, PRAISE.length - 1)]);
        setTimeout(showResult, 1200);
      } else if (state.status === "lost") {
        toast(state.answer.toUpperCase(), 2500);
        setTimeout(showResult, 1500);
      }
    } catch (err) {
      toast(err.message);
      shake();
    } finally {
      busy = false;
    }
  }

  function handleKey(key) {
    if (!state || busy || isOver()) return;
    if (key === "Enter") submit();
    else if (key === "Backspace") { current = current.slice(0, -1); renderCurrent(); }
    else if (/^[a-z]$/i.test(key) && current.length < state.length) { current += key.toLowerCase(); renderCurrent(); }
  }

  document.addEventListener("keydown", e => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (!modalEl.classList.contains("hidden")) {
      if (e.key === "Escape") modalEl.classList.add("hidden");
      return;
    }
    handleKey(e.key);
  });

  keyboardEl.addEventListener("click", e => {
    const key = e.target.closest(".key");
    if (key) { handleKey(key.dataset.key); key.blur(); }
  });

  modalEl.addEventListener("click", e => {
    if (e.target === modalEl || e.target.closest(".modal-close")) modalEl.classList.add("hidden");
  });

  document.getElementById("share").addEventListener("click", async e => {
    try {
      await navigator.clipboard.writeText(shareText());
      e.target.textContent = "✅ Copied!";
    } catch {
      e.target.textContent = "Copy failed";
    }
  });

  const forfeitBtn = document.getElementById("forfeit");
  if (forfeitBtn) {
    forfeitBtn.addEventListener("click", async () => {
      if (busy || isOver() || !confirm("Give up and reveal the word? This counts as a loss.")) return;
      try {
        state = await api(cfg.forfeitUrl, { method: "POST" });
        showResult();
      } catch (err) {
        toast(err.message);
      }
    });
  }

  async function init() {
    state = await api(cfg.stateUrl);
    buildBoard();
    buildKeyboard();
    state.guesses.forEach((g, r) => paintRow(r, g, true));
    if (isOver()) {
      if (forfeitBtn) forfeitBtn.disabled = true;
      setTimeout(showResult, 400);
    }
  }

  init().catch(err => toast(err.message, 0));
})();
