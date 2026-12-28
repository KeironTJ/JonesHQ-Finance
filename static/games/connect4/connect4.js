(() => {
  const cfg = window.CONNECT4;
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const COLS = 7, ROWS = 6;
  const boardEl = document.getElementById("board");
  const discsEl = document.getElementById("discs");
  const holesEl = document.getElementById("holes");
  const colsEl = document.getElementById("cols");
  const previewEl = document.getElementById("preview");
  const previewDisc = previewEl.querySelector(".disc");
  const statusEl = document.getElementById("status");
  const toastEl = document.getElementById("toast");
  const modal = document.getElementById("result-modal");
  const youEl = document.querySelector(".c4-player.you");
  const cpuEl = document.querySelector(".c4-player.cpu");
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  let grid = [], status = "in_progress", busy = true, aim = 3, discEls = {};
  let toastTimer = null;
  const colButtons = [];

  // ---------- Helpers ----------
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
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
  const toast = (msg) => {
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("show"), 1800);
  };
  const fmtTime = (s) => {
    if (s == null) return "–";
    const m = Math.floor(s / 60);
    return `${m}:${String(s % 60).padStart(2, "0")}`;
  };
  const freeRow = (col) => {
    for (let r = ROWS - 1; r >= 0; r--) if (!grid[r][col]) return r;
    return -1;
  };
  const cellSize = () => holesEl.firstElementChild.getBoundingClientRect().height;
  const connectsFour = (row, col, piece) => [[0, 1], [1, 0], [1, 1], [1, -1]].some(([dr, dc]) => {
    let n = 1;
    for (const s of [1, -1]) {
      let r = row + dr * s, c = col + dc * s;
      while (r >= 0 && r < ROWS && c >= 0 && c < COLS && grid[r][c] === piece) {
        n++;
        r += dr * s;
        c += dc * s;
      }
    }
    return n >= 4;
  });

  // ---------- Rendering ----------
  const build = () => {
    for (let i = 0; i < COLS * ROWS; i++) holesEl.appendChild(document.createElement("span"));
    for (let c = 0; c < COLS; c++) {
      const b = document.createElement("button");
      b.type = "button";
      b.setAttribute("aria-label", `Drop in column ${c + 1}`);
      b.addEventListener("pointerenter", () => setAim(c));
      b.addEventListener("click", () => { setAim(c); play(c); });
      colsEl.appendChild(b);
      colButtons.push(b);
    }
  };

  const setAim = (c) => {
    aim = Math.max(0, Math.min(COLS - 1, c));
    previewEl.style.setProperty("--col", aim);
    colButtons.forEach((b, i) => b.classList.toggle("aim", i === aim));
  };

  const placeDisc = (row, col, piece) => {
    const d = document.createElement("div");
    d.className = `disc ${piece === "R" ? "r" : "y"}`;
    d.style.setProperty("--row", row);
    d.style.setProperty("--col", col);
    discsEl.appendChild(d);
    discEls[`${row},${col}`] = d;
    return d;
  };

  const markLast = (d) => {
    discsEl.querySelectorAll(".disc.last").forEach((el) => el.classList.remove("last"));
    if (d) d.classList.add("last");
  };

  const dropDisc = async (row, col, piece) => {
    grid[row][col] = piece;
    const d = placeDisc(row, col, piece);
    markLast(d);
    if (reducedMotion) return d;
    const size = cellSize();
    const dist = (row + 1) * size;
    const duration = 220 + Math.sqrt(row + 1) * 140;
    const anim = d.animate(
      [
        { transform: `translateY(${-dist}px)`, easing: "cubic-bezier(.55,0,1,.45)" },
        { transform: "translateY(0)", offset: 0.72, easing: "ease-out" },
        { transform: `translateY(${-Math.min(dist * 0.12, size * 0.3)}px)`, offset: 0.86, easing: "ease-in" },
        { transform: "translateY(0)" },
      ],
      { duration },
    );
    await anim.finished.catch(() => {});
    return d;
  };

  const renderAll = (data) => {
    grid = data.grid.map((r) => r.slice());
    discsEl.innerHTML = "";
    discEls = {};
    grid.forEach((r, ri) => r.forEach((p, ci) => { if (p) placeDisc(ri, ci, p); }));
    const last = data.history[data.history.length - 1];
    if (last) markLast(discEls[`${last.row},${last.col}`]);
  };

  const updateRecord = (rec) => {
    if (!rec) return;
    for (const k of ["win", "draw", "loss", "points"]) document.getElementById(`rec-${k}`).textContent = rec[k];
  };

  const setTurn = (who, text) => {
    youEl.classList.toggle("active", who === "you");
    cpuEl.classList.toggle("active", who === "cpu");
    statusEl.className = "c4-status" + (who === "cpu" ? " thinking" : "");
    statusEl.textContent = text;
    previewEl.classList.toggle("hidden", who !== "you");
    boardEl.classList.toggle("locked", who !== "you");
  };

  const resultInfo = (result) => ({
    win: ["You win! 🎉", "win", "Four in a row — nicely played."],
    loss: ["Computer wins", "loss", "The computer connected four."],
    draw: ["It's a draw", "draw", "The board is full with no winner."],
  }[result] || ["Game over", "", ""]);

  const showResult = (data, openModal) => {
    status = data.status;
    const [title, cls, text] = resultInfo(data.result);
    setTurn(null, title);
    statusEl.classList.add(cls);
    boardEl.classList.add("over");
    (data.winner_cells || []).forEach(([r, c]) => {
      const d = discEls[`${r},${c}`];
      if (d) d.classList.add("win");
    });
    markLast(null);
    if (!openModal) return;
    const t = document.getElementById("result-title");
    t.textContent = title;
    t.className = cls;
    document.getElementById("result-text").textContent = text;
    document.getElementById("result-stats").innerHTML = `
      <div><b>${data.score}</b><span>points</span></div>
      <div><b>${data.moves}</b><span>your moves</span></div>
      <div><b>${fmtTime(data.duration)}</b><span>time</span></div>
      <div><b class="w">${data.record.win}</b><span>wins</span></div>
      <div><b>${data.record.draw}</b><span>draws</span></div>
      <div><b class="l">${data.record.loss}</b><span>losses</span></div>`;
    modal.classList.remove("hidden");
    modal.querySelector(".modal-actions .btn").focus();
  };

  // ---------- Playing ----------
  const play = async (col) => {
    if (busy || status !== "in_progress") return;
    const row = freeRow(col);
    if (row < 0) {
      toast("That column is full");
      return;
    }
    busy = true;
    setTurn("you", "");
    previewEl.classList.add("hidden");
    boardEl.classList.add("locked");

    const request = api(cfg.moveUrl, { column: col });
    request.catch(() => {});
    await dropDisc(row, col, "R");
    const gameEnds = connectsFour(row, col, "R") || grid.every((r) => r.every(Boolean));

    let data;
    try {
      if (!gameEnds) setTurn("cpu", "Computer is thinking");
      // A short minimum pause so the computer's reply doesn't feel instant
      const pause = gameEnds ? 0 : 450 + Math.random() * 350;
      const [res] = await Promise.all([request, sleep(pause)]);
      data = res;
    } catch (err) {
      toast(err.message);
      await load();
      return;
    }

    if (data.ai_move) {
      await dropDisc(data.ai_move.row, data.ai_move.col, data.ai_move.piece);
    }
    updateRecord(data.record);
    if (data.status !== "in_progress") {
      await sleep(250);
      showResult(data, true);
      busy = false;
      return;
    }
    busy = false;
    setTurn("you", "Your turn");
  };

  const load = async () => {
    busy = true;
    let data;
    try {
      data = await api(cfg.stateUrl);
    } catch (err) {
      statusEl.textContent = err.message;
      return;
    }
    status = data.status;
    updateRecord(data.record);
    // Animate the computer's opening disc when it moved first
    const opening = data.status === "in_progress" && data.history.length === 1 && data.history[0].piece === "Y";
    if (opening) {
      renderAll({ ...data, grid: data.grid.map(() => Array(COLS).fill("")), history: [] });
      setTurn("cpu", "Computer is thinking");
      await sleep(500);
      const m = data.history[0];
      await dropDisc(m.row, m.col, m.piece);
    } else {
      renderAll(data);
    }
    if (status !== "in_progress") {
      showResult(data, false);
    } else {
      setTurn("you", data.history.length ? "Your turn" : "Your move — you go first");
    }
    busy = false;
  };

  // ---------- Input ----------
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (!modal.classList.contains("hidden")) {
      if (e.key === "Escape") modal.classList.add("hidden");
      return;
    }
    if (/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) return;
    if (e.key >= "1" && e.key <= "7") {
      const c = Number(e.key) - 1;
      setAim(c);
      play(c);
    } else if (e.key === "ArrowLeft") {
      setAim(aim - 1);
    } else if (e.key === "ArrowRight") {
      setAim(aim + 1);
    } else if (e.key === "Enter" || e.key === " " || e.key === "ArrowDown") {
      if (document.activeElement.closest && document.activeElement.closest("form, a")) return;
      play(aim);
    } else {
      return;
    }
    e.preventDefault();
  });

  modal.querySelector(".modal-close").addEventListener("click", () => modal.classList.add("hidden"));
  modal.addEventListener("click", (e) => { if (e.target === modal) modal.classList.add("hidden"); });

  document.getElementById("restart-form").addEventListener("submit", (e) => {
    if (status === "in_progress" && !confirm("Abandon this game? It will count as a loss unless you haven't moved yet.")) {
      e.preventDefault();
    }
  });

  build();
  setAim(3);
  load();
})();
