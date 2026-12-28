(() => {
  const cfg = window.NONOGRAM;
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const boardEl = document.getElementById("board");
  const holderEl = document.getElementById("board-holder");
  const timerEl = document.getElementById("timer");
  const penaltyEl = document.getElementById("penalty");
  const pausedEl = document.getElementById("paused");
  const fillBtn = document.getElementById("mode-fill");
  const crossBtn = document.getElementById("mode-cross");
  const toastEl = document.getElementById("toast");
  const modal = document.getElementById("result-modal");

  let n = 0, rows = [], cols = [], grid = [], locked = {}, solution = null;
  let status = "in_progress", mode = "random";
  let penalty = 0, hints = 0, checks = 0;
  let baseElapsed = 0, tickStart = null, paused = false, busy = false;
  let tool = "1", stroke = null, hoverR = -1, hoverC = -1;
  let undoStack = [], dirty = false, saveTimer = null, wrongCells = new Set();
  let cells = [], rowClueEls = [], colClueEls = [];

  // ---------- Helpers ----------
  const api = async (url, body, opts = {}) => {
    const res = await fetch(url, {
      method: body === undefined ? "GET" : "POST",
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
      body: body === undefined ? undefined : JSON.stringify(body),
      ...opts,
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
    const mm = h ? String(m).padStart(2, "0") : m;
    return (h ? h + ":" : "") + mm + ":" + String(s).padStart(2, "0");
  };

  const finished = () => status !== "in_progress";
  const ROW = (i) => Math.floor(i / n);
  const COL = (i) => i % n;
  const isLocked = (i) => Object.prototype.hasOwnProperty.call(locked, String(i));

  const runs = (vals) => {
    const out = [];
    let count = 0;
    for (const v of vals) {
      if (v === "1") count++;
      else if (count) { out.push(count); count = 0; }
    }
    if (count) out.push(count);
    return out.length ? out : [0];
  };
  const rowVals = (r) => grid.slice(r * n, (r + 1) * n);
  const colVals = (c) => Array.from({ length: n }, (_, r) => grid[r * n + c]);
  const same = (a, b) => a.length === b.length && a.every((v, i) => v === b[i]);
  const rowDone = (r) => same(runs(rowVals(r)), rows[r]);
  const colDone = (c) => same(runs(colVals(c)), cols[c]);

  // ---------- Timer ----------
  const elapsed = () => baseElapsed + (tickStart ? (Date.now() - tickStart) / 1000 : 0);
  const running = () => !finished() && !paused && !document.hidden;
  const syncTimer = () => {
    if (running() && !tickStart) tickStart = Date.now();
    if (!running() && tickStart) { baseElapsed = elapsed(); tickStart = null; }
  };
  const renderTimer = () => {
    timerEl.textContent = fmt(finished() ? baseElapsed + penalty : elapsed());
    penaltyEl.textContent = penalty ? `+${fmt(penalty)} penalty (${checks} checks, ${hints} hints)` : "";
  };
  setInterval(renderTimer, 250);

  const setPaused = (p) => {
    if (finished()) return;
    paused = p;
    pausedEl.classList.toggle("hidden", !p);
    holderEl.classList.toggle("is-paused", p);
    syncTimer();
    if (p) save();
  };

  // ---------- Board ----------
  const sizeBoard = () => {
    const maxRow = Math.max(...rows.map((c) => c.length));
    const maxCol = Math.max(...cols.map((c) => c.length));
    const avail = Math.min(document.querySelector(".n-wrap").clientWidth, 760) - 8;
    const availH = Math.max(window.innerHeight - 190, 320);
    let cell = Math.floor(Math.min(avail / (n + maxRow * 0.62 + 0.6), availH / (n + maxCol * 0.62 + 0.6)));
    cell = Math.max(16, Math.min(n <= 5 ? 56 : 40, cell));
    boardEl.style.setProperty("--cell", cell + "px");
    boardEl.style.setProperty("--rc", Math.ceil(maxRow * cell * 0.62 + cell * 0.3) + "px");
    boardEl.style.setProperty("--cc", Math.ceil(maxCol * cell * 0.62 + cell * 0.3) + "px");
  };

  const lineClass = (r, c) => {
    let cls = "";
    if (c % 5 === 4 && c !== n - 1) cls += " thick-r";
    if (r % 5 === 4 && r !== n - 1) cls += " thick-b";
    return cls;
  };

  const build = () => {
    boardEl.innerHTML = "";
    boardEl.style.gridTemplateColumns = `var(--rc) repeat(${n}, var(--cell))`;
    boardEl.style.gridTemplateRows = `var(--cc) repeat(${n}, var(--cell))`;
    boardEl.classList.add(`n${n}`);
    const corner = document.createElement("div");
    corner.className = "corner";
    boardEl.appendChild(corner);
    colClueEls = cols.map((clue, c) => {
      const el = document.createElement("div");
      el.className = "clue col-clue" + lineClass(-1, c);
      el.innerHTML = clue.map((v) => `<span>${v}</span>`).join("");
      boardEl.appendChild(el);
      return el;
    });
    cells = [];
    rowClueEls = [];
    for (let r = 0; r < n; r++) {
      const rc = document.createElement("div");
      rc.className = "clue row-clue" + lineClass(r, -1);
      rc.innerHTML = rows[r].map((v) => `<span>${v}</span>`).join("");
      boardEl.appendChild(rc);
      rowClueEls.push(rc);
      for (let c = 0; c < n; c++) {
        const el = document.createElement("div");
        el.dataset.i = r * n + c;
        boardEl.appendChild(el);
        cells.push(el);
      }
    }
    sizeBoard();
  };

  const render = () => {
    const showSolution = finished() && solution;
    for (let i = 0; i < n * n; i++) {
      const r = ROW(i), c = COL(i);
      const v = showSolution ? solution[i] : grid[i];
      let cls = "cell" + lineClass(r, c);
      if (v === "1") cls += " filled";
      else if (v === "x") cls += " crossed";
      if (isLocked(i) && !showSolution) cls += " locked";
      if (wrongCells.has(i)) cls += " wrong";
      if (r === hoverR || c === hoverC) cls += " hl";
      if (r === hoverR && c === hoverC) cls += " hover";
      if (cells[i].classList.contains("hinted")) cls += " hinted";
      cells[i].className = cls;
    }
    for (let r = 0; r < n; r++) {
      rowClueEls[r].classList.toggle("done", finished() || rowDone(r));
      rowClueEls[r].classList.toggle("hl", r === hoverR);
    }
    for (let c = 0; c < n; c++) {
      colClueEls[c].classList.toggle("done", finished() || colDone(c));
      colClueEls[c].classList.toggle("hl", c === hoverC);
    }
    fillBtn.classList.toggle("active", tool === "1");
    crossBtn.classList.toggle("active", tool === "x");
  };

  const allDone = () => {
    for (let r = 0; r < n; r++) if (!rowDone(r)) return false;
    for (let c = 0; c < n; c++) if (!colDone(c)) return false;
    return true;
  };

  // ---------- Editing ----------
  const pushUndo = () => { undoStack.push(grid.slice()); if (undoStack.length > 300) undoStack.shift(); };

  const changed = () => {
    wrongCells.clear();
    render();
    dirty = true;
    clearTimeout(saveTimer);
    saveTimer = setTimeout(save, allDone() ? 0 : 800);
  };

  const undo = () => {
    if (finished() || paused || busy || !undoStack.length) return;
    grid = undoStack.pop();
    changed();
  };

  const cellAt = (x, y) => {
    const el = document.elementFromPoint(x, y);
    const cell = el && el.closest(".cell");
    return cell && boardEl.contains(cell) ? Number(cell.dataset.i) : -1;
  };

  const paintStroke = (target) => {
    const r0 = ROW(stroke.start), c0 = COL(stroke.start);
    let r = ROW(target), c = COL(target);
    if (!stroke.axis && target !== stroke.start) {
      stroke.axis = Math.abs(r - r0) > Math.abs(c - c0) ? "col" : "row";
    }
    if (stroke.axis === "row") r = r0;
    else if (stroke.axis === "col") c = c0;
    else { r = r0; c = c0; }
    const next = stroke.base.slice();
    const [lo, hi] = stroke.axis === "col" ? [Math.min(r, r0), Math.max(r, r0)] : [Math.min(c, c0), Math.max(c, c0)];
    for (let k = lo; k <= hi; k++) {
      const i = stroke.axis === "col" ? k * n + c0 : r0 * n + k;
      if (!isLocked(i) && stroke.base[i] === stroke.from) next[i] = stroke.to;
    }
    grid = next;
    hoverR = r; hoverC = c;
    render();
  };

  boardEl.addEventListener("pointerdown", (e) => {
    const cell = e.target.closest(".cell");
    if (!cell || finished() || paused || busy || stroke) return;
    if (e.button !== 0 && e.button !== 2) return;
    e.preventDefault();
    const i = Number(cell.dataset.i);
    if (isLocked(i)) { toast("That cell was revealed by a hint"); return; }
    const action = e.button === 2 ? (tool === "x" ? "1" : "x") : tool;
    const from = grid[i];
    stroke = { start: i, from, to: from === action ? "0" : action, axis: null, base: grid.slice(), pointer: e.pointerId };
    try { boardEl.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
    paintStroke(i);
  });

  boardEl.addEventListener("pointermove", (e) => {
    const i = cellAt(e.clientX, e.clientY);
    if (stroke && e.pointerId === stroke.pointer) {
      if (i >= 0) paintStroke(i);
      return;
    }
    if (e.pointerType === "mouse") {
      const r = i >= 0 ? ROW(i) : -1, c = i >= 0 ? COL(i) : -1;
      if (r !== hoverR || c !== hoverC) { hoverR = r; hoverC = c; render(); }
    }
  });

  const endStroke = (e) => {
    if (!stroke || (e && e.pointerId !== stroke.pointer)) return;
    const base = stroke.base;
    stroke = null;
    if (grid.some((v, i) => v !== base[i])) {
      undoStack.push(base);
      if (undoStack.length > 300) undoStack.shift();
      changed();
    }
  };
  boardEl.addEventListener("pointerup", endStroke);
  boardEl.addEventListener("pointercancel", endStroke);
  boardEl.addEventListener("pointerleave", (e) => {
    if (!stroke && e.pointerType === "mouse" && (hoverR !== -1 || hoverC !== -1)) { hoverR = hoverC = -1; render(); }
  });
  boardEl.addEventListener("contextmenu", (e) => e.preventDefault());

  const setTool = (t) => { tool = t; render(); };

  // ---------- Server sync ----------
  const applyServer = (data) => {
    if (!n) {
      n = data.size;
      rows = data.rows;
      cols = data.cols;
      build();
    }
    grid = data.grid.split("");
    locked = data.locked || {};
    penalty = data.penalty;
    hints = data.hints;
    checks = data.checks;
    mode = data.mode;
    if (data.elapsed > elapsed()) { baseElapsed = data.elapsed; if (tickStart) tickStart = Date.now(); }
    const wasFinished = finished();
    status = data.status;
    if (finished()) {
      baseElapsed = data.duration != null ? data.duration - penalty : data.elapsed;
      tickStart = null;
      if (data.solution) solution = data.solution;
      if (!wasFinished) showResult(data);
    }
    syncTimer();
  };

  const payload = () => ({ grid: grid.join(""), elapsed: Math.floor(elapsed()) });

  async function save() {
    clearTimeout(saveTimer);
    if (finished()) return;
    const wasDirty = dirty;
    dirty = false;
    try {
      const data = await api(cfg.saveUrl, payload());
      if (data.status !== "in_progress") {
        applyServer(data);
        render();
      }
    } catch (e) {
      dirty = dirty || wasDirty;
      toast(e.message);
    }
  }

  const check = async () => {
    if (finished() || paused || busy) return;
    if (!confirm("Check your grid for mistakes? This adds 30 seconds to your time.")) return;
    busy = true;
    try {
      await save();
      const data = await api(cfg.checkUrl, { elapsed: Math.floor(elapsed()) });
      applyServer(data);
      wrongCells = new Set(data.wrong);
      render();
      toast(data.wrong.length ? `${data.wrong.length} mistake${data.wrong.length > 1 ? "s" : ""} found (+30s)` : "No mistakes so far! (+30s)");
    } catch (e) { toast(e.message); }
    busy = false;
  };

  const hint = async () => {
    if (finished() || paused || busy) return;
    busy = true;
    try {
      await save();
      const index = hoverR >= 0 && hoverC >= 0 ? hoverR * n + hoverC : null;
      const data = await api(cfg.hintUrl, { index, elapsed: Math.floor(elapsed()) });
      undoStack = [];
      applyServer(data);
      wrongCells.clear();
      cells[data.hint_index].classList.add("hinted");
      render();
      setTimeout(() => { cells[data.hint_index].classList.remove("hinted"); }, 1300);
      if (!data.solved) toast("Hint used (+60s)");
    } catch (e) { toast(e.message); }
    busy = false;
  };

  const forfeit = async () => {
    if (finished() || busy) return;
    if (!confirm("Give up and reveal the picture?")) return;
    busy = true;
    try {
      await save();
      applyServer(await api(cfg.forfeitUrl, {}));
      render();
    } catch (e) { toast(e.message); }
    busy = false;
  };

  // ---------- Result ----------
  const drawPicture = () => {
    const pic = document.getElementById("picture");
    if (!solution) { pic.innerHTML = ""; return; }
    pic.style.gridTemplateColumns = `repeat(${n}, 1fr)`;
    pic.innerHTML = Array.from(solution, (v) => `<span class="${v === "1" ? "on" : ""}"></span>`).join("");
  };

  const showResult = (data) => {
    const won = data.status === "won";
    const total = data.duration != null ? data.duration : data.elapsed + data.penalty;
    document.getElementById("result-title").textContent = won ? "🎉 Solved!" : "Here's the picture";
    const stat = (v, l) => `<div><b>${v}</b><span>${l}</span></div>`;
    document.getElementById("result-stats").innerHTML = won
      ? stat(fmt(total), "Final time") + stat(data.score, "Points") +
        stat(fmt(data.elapsed), "Solving time") + stat(`${data.hints} / ${data.checks}`, "Hints / checks")
      : stat(fmt(data.elapsed), "Time played") + stat(data.hints, "Hints used");
    pausedEl.classList.add("hidden");
    holderEl.classList.remove("is-paused");
    hoverR = hoverC = -1;
    setTimeout(drawPicture, 0);
    if (won) {
      cells.forEach((c, i) => { c.style.animationDelay = `${(ROW(i) + COL(i)) * (300 / n)}ms`; });
      boardEl.classList.add("done");
    } else {
      boardEl.classList.add("revealed");
    }
    setTimeout(() => modal.classList.remove("hidden"), won ? 1100 : 300);
    document.querySelectorAll(".tool, .mode-btn, #forfeit").forEach((b) => { b.disabled = true; });
  };
  modal.addEventListener("click", (e) => {
    if (e.target === modal || e.target.classList.contains("modal-close")) modal.classList.add("hidden");
  });

  // ---------- Events ----------
  document.getElementById("undo").addEventListener("click", undo);
  fillBtn.addEventListener("click", () => setTool("1"));
  crossBtn.addEventListener("click", () => setTool("x"));
  document.getElementById("check").addEventListener("click", check);
  document.getElementById("hint").addEventListener("click", hint);
  document.getElementById("pause").addEventListener("click", () => setPaused(!paused));
  document.getElementById("resume").addEventListener("click", () => setPaused(false));
  const forfeitBtn = document.getElementById("forfeit");
  if (forfeitBtn) forfeitBtn.addEventListener("click", forfeit);

  document.addEventListener("keydown", (e) => {
    if (e.target.closest("input, textarea") || !modal.classList.contains("hidden")) return;
    const k = e.key;
    if ((e.ctrlKey || e.metaKey) && k.toLowerCase() === "z") { e.preventDefault(); undo(); return; }
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (k === "f" || k === "F") setTool("1");
    else if (k === "x" || k === "X") setTool("x");
    else if (k === "p" || k === "P") setPaused(!paused);
  });

  let resizeTimer;
  window.addEventListener("resize", () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (n) sizeBoard(); }, 100);
  });

  document.addEventListener("visibilitychange", () => {
    syncTimer();
    if (document.hidden) save();
  });
  window.addEventListener("pagehide", () => {
    if (finished() || !n) return;
    fetch(cfg.saveUrl, {
      method: "POST", keepalive: true,
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
      body: JSON.stringify(payload()),
    });
  });
  setInterval(() => { if (running()) save(); }, 20000);

  // ---------- Init ----------
  api(cfg.stateUrl).then((data) => {
    applyServer(data);
    render();
  }).catch((e) => toast(e.message, 4000));
})();