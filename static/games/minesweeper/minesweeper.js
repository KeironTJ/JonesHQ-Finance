(() => {
  const cfg = window.MINESWEEPER;
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const boardEl = document.getElementById("board");
  const windowEl = document.getElementById("window");
  const minesEl = document.getElementById("mines-left");
  const timerEl = document.getElementById("timer");
  const smiley = document.getElementById("smiley");
  const flagModeBtn = document.getElementById("flag-mode");
  const restartForm = document.getElementById("restart-form");
  const toastEl = document.getElementById("toast");
  const modal = document.getElementById("result-modal");

  const FACE = { idle: "🙂", press: "😮", won: "😎", lost: "😵" };
  const LONG_PRESS_MS = 420;

  let rows = 0, cols = 0, mineCount = 0, mode = "random";
  let status = "in_progress", started = false;
  const numbers = new Map(); // revealed index -> number
  let flags = new Set();
  let elapsedBase = 0, elapsedAt = 0;
  let cursor = 0, flagMode = false;
  let queue = Promise.resolve();
  const cells = [];

  // ---------- Helpers ----------
  const api = async (url, body) => {
    const res = await fetch(url, {
      method: body === undefined ? "GET" : "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || "Something went wrong");
    return data;
  };

  let toastTimer;
  const toast = (msg, ms = 1800) => {
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("show"), ms);
  };

  const fmt = (secs) => {
    secs = Math.max(0, Math.floor(secs));
    const h = Math.floor(secs / 3600), m = Math.floor((secs % 3600) / 60), s = secs % 60;
    return (h ? h + ":" + String(m).padStart(2, "0") : m) + ":" + String(s).padStart(2, "0");
  };
  const lcd = (n) => (n < 0 ? "-" + String(-n).padStart(2, "0") : String(n).padStart(3, "0"));

  const finished = () => status !== "in_progress";
  const neighbours = (i) => {
    const r = Math.floor(i / cols), c = i % cols, out = [];
    for (let dr = -1; dr <= 1; dr++) {
      for (let dc = -1; dc <= 1; dc++) {
        const rr = r + dr, cc = c + dc;
        if ((dr || dc) && rr >= 0 && rr < rows && cc >= 0 && cc < cols) out.push(rr * cols + cc);
      }
    }
    return out;
  };
  const distance = (a, b) => Math.max(
    Math.abs(Math.floor(a / cols) - Math.floor(b / cols)), Math.abs((a % cols) - (b % cols)),
  );

  // ---------- Timer & counters ----------
  // The server measures time from the first reveal; we only extrapolate between responses.
  const elapsed = () => (started && !finished() ? elapsedBase + (Date.now() - elapsedAt) / 1000 : elapsedBase);
  const renderTimer = () => { timerEl.textContent = lcd(Math.min(999, Math.floor(elapsed()))); };
  setInterval(renderTimer, 250);
  const renderCounter = () => { minesEl.textContent = lcd(mineCount - flags.size); };
  const setFace = (f) => { smiley.textContent = FACE[f]; };

  const applyMeta = (data) => {
    status = data.status;
    started = data.started;
    elapsedBase = data.elapsed || 0;
    elapsedAt = Date.now();
    flags = new Set(data.flags);
    renderCounter();
    renderTimer();
  };

  // ---------- Board ----------
  const sizeBoard = () => {
    const ideal = { 9: 34, 16: 30, 30: 28 }[cols] || 30;
    const avail = Math.floor((window.innerWidth - 60) / cols);
    const size = Math.max(24, Math.min(ideal, avail));
    boardEl.style.setProperty("--cell", size + "px");
  };

  const build = () => {
    boardEl.style.gridTemplateColumns = `repeat(${cols}, var(--cell))`;
    boardEl.innerHTML = "";
    cells.length = 0;
    for (let i = 0; i < rows * cols; i++) {
      const el = document.createElement("div");
      el.className = "cell";
      el.dataset.i = i;
      el.setAttribute("role", "gridcell");
      boardEl.appendChild(el);
      cells.push(el);
    }
    cursor = Math.floor(rows / 2) * cols + Math.floor(cols / 2);
    sizeBoard();
  };

  const paintCell = (i, anim = false, delay = 0) => {
    const el = cells[i];
    el.className = "cell";
    el.textContent = "";
    el.style.animationDelay = "";
    if (numbers.has(i)) {
      const n = numbers.get(i);
      el.classList.add("open");
      if (n) {
        el.classList.add("n" + n);
        el.textContent = n;
        if (!finished()) el.classList.add("chordable");
      }
      if (anim) {
        el.classList.add("anim");
        el.style.animationDelay = delay + "ms";
      }
    } else if (flags.has(i)) {
      el.classList.add("flag");
    }
    if (i === cursor) el.classList.add("cursor");
  };
  const paintAll = () => cells.forEach((_, i) => paintCell(i));

  const showNewly = (newly, origin) => {
    for (const [i, n] of newly) numbers.set(i, n);
    for (const [i] of newly) {
      paintCell(i, true, newly.length > 1 ? Math.min(distance(i, origin) * 28, 700) : 0);
    }
  };

  // ---------- Endings ----------
  const showLoss = (data) => {
    const exploded = data.exploded;
    windowEl.classList.add("shake");
    for (const m of data.mines) {
      if (flags.has(m)) continue;
      const el = cells[m];
      el.textContent = "";
      if (m === exploded) {
        el.className = "cell mine exploded";
      } else {
        const d = 150 + Math.min(distance(m, exploded ?? m) * 45, 1200);
        setTimeout(() => { el.className = "cell mine"; }, d);
      }
    }
    for (const w of data.wrong_flags || []) {
      setTimeout(() => { cells[w].className = "cell wrong"; }, 400);
    }
    setFace("lost");
    return 1400;
  };

  const showWin = (data) => {
    // Flag every remaining mine, the way the classic game does
    data.mines.forEach((m, k) => {
      flags.add(m);
      paintCell(m);
      cells[m].classList.add("won-flag");
      cells[m].style.animationDelay = Math.min(k * 20, 600) + "ms";
    });
    renderCounter();
    setFace("won");
    return 900;
  };

  const stat = (value, label) => `<div><b>${value}</b><span>${label}</span></div>`;
  const showModal = (data) => {
    const won = data.status === "won";
    const safe = rows * cols - mineCount;
    document.getElementById("result-title").textContent = won ? "Cleared! 😎" : "Boom! 💥";
    document.getElementById("result-stats").innerHTML = won
      ? stat(fmt(data.duration), "Time") + stat(data.score, "Points") + stat(data.moves, "Clicks") + stat(mineCount, "Mines")
      : stat(fmt(data.duration || 0), "Time") + stat(Math.floor((100 * numbers.size) / safe) + "%", "Cleared")
        + stat(data.moves, "Clicks") + stat(mineCount - (data.mines || []).filter((m) => flags.has(m)).length, "Mines missed");
    modal.classList.remove("hidden");
  };

  const finish = (data, animate = true) => {
    status = data.status;
    boardEl.classList.add("over");
    cells.forEach((el) => el.classList.remove("chordable"));
    const wait = data.status === "won" ? showWin(data) : showLoss(data);
    if (!animate) windowEl.classList.remove("shake");
    renderTimer();
    if (animate) setTimeout(() => showModal(data), wait);
  };

  // ---------- Actions ----------
  // Requests run one at a time so rapid clicks are applied in order.
  const enqueue = (fn) => { queue = queue.then(fn).catch((e) => toast(e.message)); return queue; };

  const reveal = (i) => enqueue(async () => {
    if (finished() || flags.has(i) || numbers.has(i)) return;
    const data = await api(cfg.revealUrl, { index: i });
    applyMeta(data);
    showNewly(data.newly, i);
    if (finished()) finish(data);
  });

  const chord = (i) => enqueue(async () => {
    if (finished() || !numbers.get(i)) return;
    const around = neighbours(i);
    const flagged = around.filter((n) => flags.has(n)).length;
    if (flagged !== numbers.get(i) || !around.some((n) => !flags.has(n) && !numbers.has(n))) {
      around.filter((n) => !flags.has(n) && !numbers.has(n)).forEach((n) => {
        cells[n].classList.add("pressed");
        setTimeout(() => cells[n].classList.remove("pressed"), 140);
      });
      return;
    }
    const data = await api(cfg.chordUrl, { index: i });
    applyMeta(data);
    showNewly(data.newly, i);
    if (finished()) finish(data);
  });

  const toggleFlag = (i) => enqueue(async () => {
    if (finished() || numbers.has(i)) return;
    const data = await api(cfg.flagUrl, { index: i });
    applyMeta(data);
    paintCell(i);
    if (data.flagged) cells[i].classList.add("pop");
  });

  const primary = (i) => {
    if (numbers.has(i)) chord(i);
    else if (flagMode) toggleFlag(i);
    else reveal(i);
  };

  // ---------- Mouse & touch ----------
  const cellIndex = (e) => {
    const el = e.target.closest(".cell");
    return el ? Number(el.dataset.i) : null;
  };

  let lastTouch = 0, pressTimer = null, longPressed = false, touchStart = null;

  boardEl.addEventListener("mousedown", (e) => {
    if (e.button === 0 && !finished() && cellIndex(e) !== null) setFace("press");
  });
  document.addEventListener("mouseup", () => { if (!finished()) setFace("idle"); });

  boardEl.addEventListener("click", (e) => {
    const i = cellIndex(e);
    if (i === null || finished()) return;
    if (longPressed) { longPressed = false; return; }
    boardEl.classList.remove("kb");
    setCursor(i);
    primary(i);
  });

  boardEl.addEventListener("contextmenu", (e) => {
    e.preventDefault();
    const i = cellIndex(e);
    // Long-press on touch screens is handled by the timer below; don't toggle twice
    if (i === null || finished() || Date.now() - lastTouch < 1000) return;
    if (numbers.has(i)) chord(i);
    else toggleFlag(i);
  });

  boardEl.addEventListener("touchstart", (e) => {
    lastTouch = Date.now();
    longPressed = false;
    const i = cellIndex(e);
    if (i === null || finished() || e.touches.length > 1) return;
    touchStart = { x: e.touches[0].clientX, y: e.touches[0].clientY };
    clearTimeout(pressTimer);
    pressTimer = setTimeout(() => {
      longPressed = true;
      if (navigator.vibrate) navigator.vibrate(30);
      if (numbers.has(i)) chord(i);
      else if (flagMode) reveal(i);
      else toggleFlag(i);
    }, LONG_PRESS_MS);
  }, { passive: true });
  boardEl.addEventListener("touchmove", (e) => {
    if (!touchStart) return;
    const t = e.touches[0];
    if (Math.abs(t.clientX - touchStart.x) > 10 || Math.abs(t.clientY - touchStart.y) > 10) clearTimeout(pressTimer);
  }, { passive: true });
  const endTouch = () => { lastTouch = Date.now(); clearTimeout(pressTimer); touchStart = null; };
  boardEl.addEventListener("touchend", endTouch);
  boardEl.addEventListener("touchcancel", endTouch);

  flagModeBtn.addEventListener("click", () => {
    flagMode = !flagMode;
    flagModeBtn.setAttribute("aria-pressed", String(flagMode));
    toast(flagMode ? "Flag mode on: taps place flags" : "Flag mode off: taps reveal", 1200);
  });

  if (restartForm) {
    restartForm.addEventListener("submit", (e) => {
      if (started && !finished() && !confirm("Abandon this board? It will count as a loss.")) e.preventDefault();
    });
  }

  // ---------- Keyboard ----------
  const setCursor = (i) => {
    const old = cursor;
    cursor = i;
    if (cells[old]) cells[old].classList.remove("cursor");
    if (cells[i]) {
      cells[i].classList.add("cursor");
      if (boardEl.classList.contains("kb")) cells[i].scrollIntoView({ block: "nearest", inline: "nearest" });
    }
  };

  document.addEventListener("keydown", (e) => {
    if (e.target.closest("input, textarea, select, button, a") || !modal.classList.contains("hidden")) return;
    if (e.ctrlKey || e.metaKey || e.altKey || !rows) return;
    const r = Math.floor(cursor / cols), c = cursor % cols;
    const moves = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
    if (moves[e.key]) {
      e.preventDefault();
      boardEl.classList.add("kb");
      const [dr, dc] = moves[e.key];
      setCursor(((r + dr + rows) % rows) * cols + ((c + dc + cols) % cols));
    } else if (e.key === " " || e.key === "Enter") {
      e.preventDefault();
      boardEl.classList.add("kb");
      if (numbers.has(cursor)) chord(cursor);
      else reveal(cursor);
    } else if (e.key === "f" || e.key === "F") {
      boardEl.classList.add("kb");
      toggleFlag(cursor);
    }
  });

  modal.addEventListener("click", (e) => {
    if (e.target === modal || e.target.classList.contains("modal-close")) modal.classList.add("hidden");
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") modal.classList.add("hidden");
  });
  window.addEventListener("resize", () => { if (cols) sizeBoard(); });

  // ---------- Init ----------
  api(cfg.stateUrl).then((data) => {
    rows = data.rows; cols = data.cols; mineCount = data.mine_count; mode = data.mode;
    build();
    applyMeta(data);
    for (const [i, n] of data.revealed) numbers.set(i, n);
    paintAll();
    if (finished()) finish(data, false);
    boardEl.focus({ preventScroll: true });
  }).catch((e) => toast(e.message, 4000));
})();
