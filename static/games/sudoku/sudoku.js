(() => {
  const cfg = window.SUDOKU;
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const gridEl = document.getElementById("grid");
  const numpadEl = document.getElementById("numpad");
  const timerEl = document.getElementById("timer");
  const penaltyEl = document.getElementById("penalty");
  const pausedEl = document.getElementById("paused");
  const notesBtn = document.getElementById("notes");
  const toastEl = document.getElementById("toast");
  const modal = document.getElementById("result-modal");

  const ROW = (i) => Math.floor(i / 9);
  const COL = (i) => i % 9;
  const BOX = (i) => Math.floor(ROW(i) / 3) * 3 + Math.floor(COL(i) / 3);
  const PEERS = Array.from({ length: 81 }, (_, i) => {
    const s = [];
    for (let j = 0; j < 81; j++) {
      if (j !== i && (ROW(j) === ROW(i) || COL(j) === COL(i) || BOX(j) === BOX(i))) s.push(j);
    }
    return s;
  });

  let puzzle = "", grid = [], notes = {}, status = "in_progress", mode = "random";
  let penalty = 0, hints = 0, checks = 0;
  let baseElapsed = 0, tickStart = null, paused = false;
  let selected = 40, notesMode = false, busy = false;
  let undoStack = [], dirty = false, saveTimer = null, wrongCells = new Set();
  const cells = [];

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

  const isGiven = (i) => puzzle[i] !== "0";
  const finished = () => status !== "in_progress";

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
    syncTimer();
    if (p) save();
  };

  // ---------- Board ----------
  const build = () => {
    for (let i = 0; i < 81; i++) {
      const c = document.createElement("div");
      c.className = `cell r${ROW(i)} c${COL(i)}`;
      c.addEventListener("mousedown", (e) => { e.preventDefault(); select(i); gridEl.focus(); });
      gridEl.appendChild(c);
      cells.push(c);
    }
    for (let d = 1; d <= 9; d++) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "num";
      b.dataset.d = d;
      b.innerHTML = `${d}<small></small>`;
      b.addEventListener("click", () => input(String(d)));
      numpadEl.appendChild(b);
    }
  };

  const conflicts = () => {
    const bad = new Set();
    for (let i = 0; i < 81; i++) {
      if (grid[i] === "0") continue;
      for (const j of PEERS[i]) if (grid[j] === grid[i]) { bad.add(i); break; }
    }
    return bad;
  };

  const render = (placed = -1) => {
    const bad = conflicts();
    const selVal = grid[selected];
    const peers = new Set(PEERS[selected]);
    for (let i = 0; i < 81; i++) {
      const c = cells[i];
      const v = grid[i];
      c.className = `cell r${ROW(i)} c${COL(i)}`;
      if (isGiven(i)) c.classList.add("given");
      if (i === selected) c.classList.add("selected");
      else if (selVal !== "0" && v === selVal) c.classList.add("same");
      else if (peers.has(i)) c.classList.add("peer");
      if (bad.has(i)) c.classList.add("conflict");
      if (wrongCells.has(i)) c.classList.add("wrong");
      if (i === placed) c.classList.add("placed");
      if (v !== "0") {
        c.textContent = v;
      } else if (notes[i]) {
        c.innerHTML = '<div class="notes">' +
          [1, 2, 3, 4, 5, 6, 7, 8, 9].map((d) => {
            const has = notes[i].includes(String(d));
            return `<span class="${has && String(d) === selVal ? "hl" : ""}">${has ? d : ""}</span>`;
          }).join("") + "</div>";
      } else {
        c.textContent = "";
      }
    }
    const counts = {};
    for (const v of grid) counts[v] = (counts[v] || 0) + 1;
    numpadEl.querySelectorAll(".num").forEach((b) => {
      const left = 9 - (counts[b.dataset.d] || 0);
      b.querySelector("small").textContent = left > 0 ? left : "";
      b.classList.toggle("complete", left <= 0);
      b.classList.toggle("notes-mode", notesMode);
    });
    notesBtn.classList.toggle("active", notesMode);
    document.getElementById("notes-state").textContent = notesMode ? "on" : "off";
  };

  const select = (i) => { selected = i; render(); };

  // ---------- Editing ----------
  const snapshot = () => ({ grid: grid.slice(), notes: JSON.parse(JSON.stringify(notes)) });
  const pushUndo = () => { undoStack.push(snapshot()); if (undoStack.length > 300) undoStack.shift(); };

  const changed = (placed = -1) => {
    wrongCells.clear();
    render(placed);
    dirty = true;
    clearTimeout(saveTimer);
    const full = !grid.includes("0");
    saveTimer = setTimeout(save, full ? 0 : 800);
  };

  const input = (d) => {
    if (finished() || paused || busy || isGiven(selected)) return;
    const i = selected;
    if (notesMode) {
      if (grid[i] !== "0") return;
      pushUndo();
      const cur = notes[i] || "";
      const next = cur.includes(d) ? cur.replace(d, "") : [...cur, d].sort().join("");
      if (next) notes[i] = next; else delete notes[i];
      changed();
      return;
    }
    pushUndo();
    if (grid[i] === d) {
      grid[i] = "0";
      changed();
      return;
    }
    grid[i] = d;
    delete notes[i];
    for (const j of PEERS[i]) {
      if (notes[j] && notes[j].includes(d)) {
        notes[j] = notes[j].replace(d, "");
        if (!notes[j]) delete notes[j];
      }
    }
    changed(i);
  };

  const erase = () => {
    if (finished() || paused || busy || isGiven(selected)) return;
    if (grid[selected] === "0" && !notes[selected]) return;
    pushUndo();
    grid[selected] = "0";
    delete notes[selected];
    changed();
  };

  const undo = () => {
    if (finished() || paused || busy || !undoStack.length) return;
    const s = undoStack.pop();
    grid = s.grid;
    notes = s.notes;
    changed();
  };

  const move = (dr, dc) => {
    const r = (ROW(selected) + dr + 9) % 9, c = (COL(selected) + dc + 9) % 9;
    select(r * 9 + c);
  };

  // ---------- Server sync ----------
  const applyServer = (data) => {
    puzzle = data.puzzle;
    grid = data.grid.split("");
    notes = {};
    for (const [k, v] of Object.entries(data.notes || {})) notes[k] = v;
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
      if (data.solution && data.status === "lost") grid = data.solution.split("");
      if (!wasFinished) showResult(data);
    }
    syncTimer();
  };

  const payload = () => ({ grid: grid.join(""), notes, elapsed: Math.floor(elapsed()) });

  async function save() {
    clearTimeout(saveTimer);
    if (finished()) return;
    const wasDirty = dirty;
    dirty = false;
    try {
      const data = await api(cfg.saveUrl, payload());
      if (data.solved) {
        applyServer(data);
        render();
      } else if (wasDirty && data.full) {
        toast("Grid is full, but something isn't right…");
      }
      if (data.status !== "in_progress" && !data.solved) { applyServer(data); render(); }
    } catch (e) {
      dirty = dirty || wasDirty;
      toast(e.message);
    }
  }

  const check = async () => {
    if (finished() || paused || busy) return;
    if (!confirm("Check your entries? This adds 30 seconds to your time.")) return;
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
      const data = await api(cfg.hintUrl, { index: selected, elapsed: Math.floor(elapsed()) });
      pushUndo();
      undoStack = [];
      applyServer(data);
      wrongCells.clear();
      selected = data.hint_index;
      render();
      cells[data.hint_index].classList.add("hinted");
      if (!data.solved) toast("Hint used (+60s)");
    } catch (e) { toast(e.message); }
    busy = false;
  };

  const forfeit = async () => {
    if (finished() || busy) return;
    if (!confirm("Give up and reveal the solution?")) return;
    busy = true;
    try {
      await save();
      applyServer(await api(cfg.forfeitUrl, {}));
      render();
    } catch (e) { toast(e.message); }
    busy = false;
  };

  // ---------- Result ----------
  const showResult = (data) => {
    const won = data.status === "won";
    const total = data.duration != null ? data.duration : data.elapsed + data.penalty;
    document.getElementById("result-title").textContent = won ? "🎉 Solved!" : "Better luck next time";
    const stat = (v, l) => `<div><b>${v}</b><span>${l}</span></div>`;
    document.getElementById("result-stats").innerHTML = won
      ? stat(fmt(total), "Final time") + stat(data.score, "Points") +
        stat(fmt(data.elapsed), "Solving time") + stat(`${data.hints} / ${data.checks}`, "Hints / checks")
      : stat(fmt(data.elapsed), "Time played") + stat(data.hints, "Hints used");
    if (won) {
      cells.forEach((c, i) => { c.style.animationDelay = `${(ROW(i) + COL(i)) * 40}ms`; });
      gridEl.classList.add("done");
    }
    setTimeout(() => modal.classList.remove("hidden"), won ? 900 : 300);
    document.querySelectorAll(".tool, #forfeit").forEach((b) => { b.disabled = true; });
  };
  modal.addEventListener("click", (e) => {
    if (e.target === modal || e.target.classList.contains("modal-close")) modal.classList.add("hidden");
  });

  // ---------- Events ----------
  document.getElementById("undo").addEventListener("click", undo);
  document.getElementById("erase").addEventListener("click", erase);
  notesBtn.addEventListener("click", () => { notesMode = !notesMode; render(); });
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
    const arrows = { ArrowUp: [-1, 0], ArrowDown: [1, 0], ArrowLeft: [0, -1], ArrowRight: [0, 1] };
    if (arrows[k]) { e.preventDefault(); move(...arrows[k]); return; }
    if (/^[1-9]$/.test(k)) { input(k); return; }
    if (k === "Backspace" || k === "Delete" || k === "0") { e.preventDefault(); erase(); return; }
    if (k === "n" || k === "N") { notesMode = !notesMode; render(); return; }
    if (k === "p" || k === "P") { setPaused(!paused); }
  });

  document.addEventListener("visibilitychange", () => {
    syncTimer();
    if (document.hidden) save();
  });
  window.addEventListener("pagehide", () => {
    if (finished()) return;
    fetch(cfg.saveUrl, {
      method: "POST", keepalive: true,
      headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
      body: JSON.stringify(payload()),
    });
  });
  setInterval(() => { if (running()) save(); }, 20000);

  // ---------- Init ----------
  build();
  api(cfg.stateUrl).then((data) => {
    const wasDone = data.status !== "in_progress";
    status = "in_progress";
    applyServer(data);
    if (wasDone && data.solution) grid = data.solution.split("");
    const firstEmpty = grid.indexOf("0");
    if (firstEmpty >= 0) selected = firstEmpty;
    render();
    gridEl.focus();
  }).catch((e) => toast(e.message, 4000));
})();
