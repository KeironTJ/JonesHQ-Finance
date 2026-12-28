(() => {
  "use strict";
  const cfg = window.TETRIS;
  const csrf = document.querySelector('meta[name="csrf-token"]').content;

  // ---------- Rules ----------
  const COLS = 10, ROWS = 22, HIDDEN = 2;
  const DAS = 150, ARR = 40, SOFT_MS = 35;
  const LOCK_DELAY = 500, MAX_RESETS = 15;
  const CLEAR_MS = 300, TRAIL_MS = 220, OVER_MS = 700;
  const LINE_POINTS = [0, 100, 300, 500, 800];
  const CLEAR_NAMES = ["", "Single", "Double", "Triple", "TETRIS!"];
  const COLORS = { I: "#00d8f0", O: "#ffd23f", T: "#a259ff", S: "#3ddc84", Z: "#ff4d6d", J: "#3d7bff", L: "#ff9a3c", X: "#4a4a58" };
  const SHAPES = {
    I: ["....", "IIII", "....", "...."],
    J: ["J..", "JJJ", "..."],
    L: ["..L", "LLL", "..."],
    O: [".OO", ".OO", "..."],
    S: [".SS", "SS.", "..."],
    T: [".T.", "TTT", "..."],
    Z: ["ZZ.", ".ZZ", "..."],
  };
  // SRS wall kicks as (dx, dy) with y pointing up, keyed "from>to" (0=spawn, 1=R, 2=180, 3=L)
  const KICKS = {
    "0>1": [[0, 0], [-1, 0], [-1, 1], [0, -2], [-1, -2]],
    "1>0": [[0, 0], [1, 0], [1, -1], [0, 2], [1, 2]],
    "1>2": [[0, 0], [1, 0], [1, -1], [0, 2], [1, 2]],
    "2>1": [[0, 0], [-1, 0], [-1, 1], [0, -2], [-1, -2]],
    "2>3": [[0, 0], [1, 0], [1, 1], [0, -2], [1, -2]],
    "3>2": [[0, 0], [-1, 0], [-1, -1], [0, 2], [-1, 2]],
    "3>0": [[0, 0], [-1, 0], [-1, -1], [0, 2], [-1, 2]],
    "0>3": [[0, 0], [1, 0], [1, 1], [0, -2], [1, -2]],
  };
  const KICKS_I = {
    "0>1": [[0, 0], [-2, 0], [1, 0], [-2, -1], [1, 2]],
    "1>0": [[0, 0], [2, 0], [-1, 0], [2, 1], [-1, -2]],
    "1>2": [[0, 0], [-1, 0], [2, 0], [-1, 2], [2, -1]],
    "2>1": [[0, 0], [1, 0], [-2, 0], [1, -2], [-2, 1]],
    "2>3": [[0, 0], [2, 0], [-1, 0], [2, 1], [-1, -2]],
    "3>2": [[0, 0], [-2, 0], [1, 0], [-2, -1], [1, 2]],
    "3>0": [[0, 0], [1, 0], [-2, 0], [1, -2], [-2, 1]],
    "0>3": [[0, 0], [-1, 0], [2, 0], [-1, 2], [2, -1]],
  };

  const ROTATIONS = {};
  for (const [type, rows] of Object.entries(SHAPES)) {
    const n = rows.length;
    let cells = [];
    rows.forEach((row, y) => [...row].forEach((ch, x) => { if (ch !== ".") cells.push([x, y]); }));
    const states = [cells];
    for (let i = 1; i < 4; i++) {
      cells = type === "O" ? cells : cells.map(([x, y]) => [n - 1 - y, x]);
      states.push(cells);
    }
    ROTATIONS[type] = states;
  }

  // Must match engine.mulberry32 / engine.piece_sequence on the server
  function mulberry32(a) {
    return () => {
      a = (a + 0x6D2B79F5) | 0;
      let t = Math.imul(a ^ (a >>> 15), a | 1);
      t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  function bagGenerator(seed) {
    const rng = mulberry32(seed);
    let bag = [];
    return () => {
      if (!bag.length) {
        bag = [..."IJLOSTZ"];
        for (let i = bag.length - 1; i > 0; i--) {
          const j = Math.floor(rng() * (i + 1));
          [bag[i], bag[j]] = [bag[j], bag[i]];
        }
      }
      return bag.shift();
    };
  }

  function gravityMs(lv) {
    const l = Math.min(lv, 20);
    return Math.max(Math.pow(0.8 - (l - 1) * 0.007, l - 1) * 1000, 0.5);
  }

  // ---------- DOM ----------
  const $ = id => document.getElementById(id);
  const boardEl = $("board"), field = $("field"), fctx = field.getContext("2d");
  const holdCv = $("hold"), hctx = holdCv.getContext("2d");
  const nextCv = $("next"), nctx = nextCv.getContext("2d");
  const overlay = $("overlay"), overlayTitle = $("overlay-title"), overlayText = $("overlay-text"), overlayActions = $("overlay-actions");
  const hud = { score: $("score"), best: $("best"), level: $("level"), lines: $("lines"), time: $("time") };
  const actionEl = $("action"), toastEl = $("toast"), resultEl = $("result");

  // ---------- State ----------
  let phase = "idle"; // idle | loading | countdown | playing | clearing | paused | over
  let pausedFrom = null;
  let board, nextPiece, queue, cur, hold, holdUsed;
  let score, lines, level, pieces, b2b, activeMs;
  let gravityAcc, lockTimer, lockResets, lowestY;
  let clearing = null, trails = [], overT = 0;
  let softHeld = false, dasDir = 0, dasTimer = 0, arrTimer = 0;
  const dirsHeld = { "-1": false, "1": false };

  // ---------- Server sync ----------
  // The server replays every input (engine.apply_actions) and owns the score; see engine.py for codes.
  const FLUSH_MS = 1000;
  let pending = "", batchSeq = 0, chain = Promise.resolve(), syncError = null, serverResult = null, flushTimer = null;

  function record(action) {
    if (board) pending += action;
  }

  function flush() {
    if (!pending) return chain;
    const actions = pending, seq = batchSeq++;
    const expected = { score, lines, pieces };
    pending = "";
    chain = chain.then(() => sendMoves(seq, actions, expected));
    return chain;
  }

  async function sendMoves(seq, actions, expected) {
    if (syncError) return;
    try {
      const res = await fetch(cfg.movesUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
        body: JSON.stringify({ seq, actions }),
      });
      const data = await res.json();
      if (!res.ok) {
        syncError = data.error || "The server rejected this game.";
      } else {
        serverResult = data;
        if (data.score !== expected.score || data.lines !== expected.lines || data.pieces !== expected.pieces) {
          syncError = "This game went out of sync with the server.";
        }
      }
    } catch (err) {
      syncError = "Network error – this game could not be saved.";
    }
    if (syncError && phase !== "over" && phase !== "idle") gameOver();
  }

  function resetGame(seed) {
    board = Array.from({ length: ROWS }, () => Array(COLS).fill(null));
    nextPiece = bagGenerator(seed);
    queue = Array.from({ length: 5 }, () => nextPiece());
    cur = null; hold = null; holdUsed = false;
    score = 0; lines = 0; level = cfg.startLevel; pieces = 0; b2b = false; activeMs = 0;
    clearing = null; trails = []; overT = 0;
  }

  const cellsOf = (type, rot, x, y) => ROTATIONS[type][rot].map(([cx, cy]) => [x + cx, y + cy]);

  function collides(type, rot, x, y) {
    return cellsOf(type, rot, x, y).some(([cx, cy]) =>
      cx < 0 || cx >= COLS || cy >= ROWS || (cy >= 0 && board[cy][cx]));
  }

  const onGround = () => collides(cur.type, cur.rot, cur.x, cur.y + 1);

  function reachedRow(y) {
    if (y > lowestY) {
      lowestY = y;
      lockTimer = 0;
      lockResets = 0;
    }
  }

  function spawn(type) {
    cur = { type, rot: 0, x: 3, y: 0 };
    gravityAcc = 0; lockTimer = 0; lockResets = 0;
    if (collides(type, 0, 3, 0)) { cur = null; gameOver(); return false; }
    if (!collides(type, 0, 3, 1)) cur.y = 1;
    lowestY = cur.y;
    return true;
  }

  function spawnNext() {
    holdUsed = false;
    const type = queue.shift();
    queue.push(nextPiece());
    return spawn(type);
  }

  // A successful move/rotate on the ground resets the lock timer, at most MAX_RESETS times
  function manipulated() {
    if (onGround() && lockResets < MAX_RESETS) {
      lockTimer = 0;
      lockResets++;
    }
  }

  function shift(dir) {
    if (!cur || collides(cur.type, cur.rot, cur.x + dir, cur.y)) return false;
    cur.x += dir;
    record(dir < 0 ? "L" : "R");
    manipulated();
    return true;
  }

  function stepDown(soft) {
    if (collides(cur.type, cur.rot, cur.x, cur.y + 1)) return false;
    cur.y++;
    record(soft ? "S" : "G");
    // Drop points only count for rows the piece hasn't been below before
    if (soft && cur.y > lowestY) score += 1;
    reachedRow(cur.y);
    return true;
  }

  function rotate(dir) {
    if (!cur || cur.type === "O") return;
    const from = cur.rot, to = (from + dir + 4) % 4;
    const kicks = (cur.type === "I" ? KICKS_I : KICKS)[`${from}>${to}`];
    for (const [kx, ky] of kicks) {
      const x = cur.x + kx, y = cur.y - ky;
      if (!collides(cur.type, to, x, y)) {
        cur.x = x; cur.y = y; cur.rot = to;
        record(dir > 0 ? "C" : "W");
        reachedRow(y);
        manipulated();
        return;
      }
    }
  }

  function hardDrop() {
    if (!cur) return;
    record("D");
    const startCells = cellsOf(cur.type, cur.rot, cur.x, cur.y);
    const startY = cur.y;
    while (!collides(cur.type, cur.rot, cur.x, cur.y + 1)) cur.y++;
    score += 2 * Math.max(0, cur.y - lowestY);
    const dist = cur.y - startY;
    if (dist > 0) {
      const tops = {};
      for (const [x, y] of startCells) tops[x] = Math.min(tops[x] ?? y, y);
      trails.push({ cols: Object.entries(tops).map(([x, y]) => [Number(x), y, y + dist]), color: COLORS[cur.type], t: 0 });
    }
    lockPiece();
  }

  function holdPiece() {
    if (!cur || holdUsed) return;
    record("H");
    const type = cur.type;
    let ok;
    if (hold) {
      ok = spawn(hold);
    } else {
      ok = spawnNext();
    }
    hold = type;
    if (ok) holdUsed = true;
  }

  function lockPiece() {
    const cells = cellsOf(cur.type, cur.rot, cur.x, cur.y);
    // Lock out: the piece came to rest entirely above the visible field
    if (cells.some(([, y]) => y < 0) || cells.every(([, y]) => y < HIDDEN)) {
      cur = null;
      gameOver();
      return;
    }
    for (const [x, y] of cells) board[y][x] = cur.type;
    pieces++;
    cur = null;
    const full = [];
    board.forEach((row, y) => { if (row.every(Boolean)) full.push(y); });
    if (full.length) {
      scoreClear(full.length);
      clearing = { rows: full, t: 0 };
      phase = "clearing";
    } else {
      spawnNext();
    }
  }

  function scoreClear(n) {
    let points = LINE_POINTS[n] * level;
    let label = CLEAR_NAMES[n];
    if (n === 4) {
      if (b2b) {
        points = points * 3 / 2;
        label = "Back-to-Back TETRIS!";
      }
      b2b = true;
      boardEl.classList.remove("shake");
      void boardEl.offsetWidth;
      boardEl.classList.add("shake");
    } else {
      b2b = false;
    }
    score += points;
    lines += n;
    const newLevel = cfg.startLevel + Math.floor(lines / 10);
    if (newLevel !== level) {
      level = newLevel;
      label += `<br>Level ${level}!`;
    }
    showAction(`${label}<br><small>+${points}</small>`);
  }

  function finishClear() {
    const keep = board.filter((_, y) => !clearing.rows.includes(y));
    while (keep.length < ROWS) keep.unshift(Array(COLS).fill(null));
    board = keep;
    clearing = null;
    phase = "playing";
    spawnNext();
  }

  // ---------- Loop ----------
  function update(dt) {
    trails.forEach(t => { t.t += dt; });
    trails = trails.filter(t => t.t < TRAIL_MS);
    if (phase === "over") { overT += dt; return; }
    if (phase === "clearing") {
      activeMs += dt;
      clearing.t += dt;
      if (clearing.t >= CLEAR_MS) finishClear();
      return;
    }
    if (phase !== "playing" || !cur) return;
    activeMs += dt;

    if (dasDir) {
      const before = dasTimer;
      dasTimer += dt;
      if (dasTimer >= DAS) {
        arrTimer += before < DAS ? ARR + (dasTimer - DAS) : dt;
        while (arrTimer >= ARR) {
          arrTimer -= ARR;
          if (!shift(dasDir)) { arrTimer = 0; break; }
        }
      }
    }

    const g = gravityMs(level);
    const interval = softHeld ? Math.min(g, SOFT_MS) : g;
    gravityAcc += dt;
    while (gravityAcc >= interval) {
      gravityAcc -= interval;
      if (!stepDown(softHeld)) { gravityAcc = 0; break; }
    }

    if (onGround()) {
      lockTimer += dt;
      if (lockTimer >= LOCK_DELAY) {
        record("K");
        lockPiece();
      }
    }
  }

  let last = performance.now();
  function frame(now) {
    const dt = Math.min(now - last, 100);
    last = now;
    update(dt);
    render();
    requestAnimationFrame(frame);
  }

  // ---------- Rendering ----------
  let cell = 30, sprites = {}, dpr = 1;

  function makeSprite(color, size) {
    const c = document.createElement("canvas");
    c.width = c.height = size;
    const x = c.getContext("2d");
    const inset = Math.max(1, Math.round(size * 0.04));
    const s = size - inset * 2;
    const b = Math.max(2, Math.round(size * 0.13));
    x.fillStyle = color;
    x.fillRect(inset, inset, s, s);
    const g = x.createLinearGradient(inset, inset, inset + s, inset + s);
    g.addColorStop(0, "rgba(255,255,255,0.30)");
    g.addColorStop(0.5, "rgba(255,255,255,0.04)");
    g.addColorStop(1, "rgba(0,0,0,0.22)");
    x.fillStyle = g;
    x.fillRect(inset, inset, s, s);
    // Bevel: light top/left, dark bottom/right
    x.fillStyle = "rgba(255,255,255,0.45)";
    x.beginPath();
    x.moveTo(inset, inset); x.lineTo(inset + s, inset); x.lineTo(inset + s - b, inset + b);
    x.lineTo(inset + b, inset + b); x.lineTo(inset + b, inset + s - b); x.lineTo(inset, inset + s);
    x.fill();
    x.fillStyle = "rgba(0,0,0,0.35)";
    x.beginPath();
    x.moveTo(inset + s, inset + s); x.lineTo(inset, inset + s); x.lineTo(inset + b, inset + s - b);
    x.lineTo(inset + s - b, inset + s - b); x.lineTo(inset + s - b, inset + b); x.lineTo(inset + s, inset);
    x.fill();
    return c;
  }

  function resize() {
    dpr = window.devicePixelRatio || 1;
    const rect = boardEl.getBoundingClientRect();
    cell = Math.max(8, Math.floor((rect.width * dpr) / COLS));
    field.width = cell * COLS;
    field.height = cell * (ROWS - HIDDEN);
    sprites = {};
    for (const [k, color] of Object.entries(COLORS)) sprites[k] = makeSprite(color, cell);
    for (const cv of [holdCv, nextCv]) {
      const w = Number(cv.dataset.w || cv.width), h = Number(cv.dataset.h || cv.height);
      cv.dataset.w = w; cv.dataset.h = h;
      cv.width = Math.round(w * dpr);
      cv.height = Math.round(h * dpr);
    }
    render();
  }

  const screenY = y => (y - HIDDEN) * cell;

  function drawGrid() {
    fctx.fillStyle = "#0b0b12";
    fctx.fillRect(0, 0, field.width, field.height);
    fctx.strokeStyle = "rgba(255,255,255,0.045)";
    fctx.lineWidth = 1;
    fctx.beginPath();
    for (let x = 1; x < COLS; x++) { fctx.moveTo(x * cell + 0.5, 0); fctx.lineTo(x * cell + 0.5, field.height); }
    for (let y = 1; y < ROWS - HIDDEN; y++) { fctx.moveTo(0, y * cell + 0.5); fctx.lineTo(field.width, y * cell + 0.5); }
    fctx.stroke();
  }

  function render() {
    if (!board) { drawGrid(); drawPreviews(); return; }
    drawGrid();

    const greyFrom = phase === "over" ? ROWS - Math.floor((ROWS - HIDDEN) * Math.min(1, overT / OVER_MS)) : ROWS;
    for (let y = HIDDEN; y < ROWS; y++) {
      for (let x = 0; x < COLS; x++) {
        const t = board[y][x];
        if (t) fctx.drawImage(sprites[y >= greyFrom ? "X" : t], x * cell, screenY(y));
      }
    }

    for (const tr of trails) {
      const a = 1 - tr.t / TRAIL_MS;
      for (const [x, y0, y1] of tr.cols) {
        const top = screenY(Math.max(y0, HIDDEN)), bottom = screenY(y1);
        if (bottom <= top) continue;
        const g = fctx.createLinearGradient(0, top, 0, bottom);
        g.addColorStop(0, "rgba(255,255,255,0)");
        g.addColorStop(1, hexAlpha(tr.color, 0.45 * a));
        fctx.fillStyle = g;
        fctx.fillRect(x * cell + cell * 0.1, top, cell * 0.8, bottom - top);
      }
    }

    if (clearing) {
      const p = Math.min(1, clearing.t / CLEAR_MS);
      for (const y of clearing.rows) {
        const top = screenY(y);
        fctx.fillStyle = `rgba(255,255,255,${0.85 * (1 - p)})`;
        fctx.fillRect(0, top, field.width, cell);
        const w = field.width * p;
        fctx.fillStyle = "#0b0b12";
        fctx.fillRect((field.width - w) / 2, top, w, cell);
      }
    }

    if (cur && (phase === "playing" || phase === "paused")) {
      let gy = cur.y;
      while (!collides(cur.type, cur.rot, cur.x, gy + 1)) gy++;
      const color = COLORS[cur.type];
      for (const [x, y] of cellsOf(cur.type, cur.rot, cur.x, gy)) {
        if (y < HIDDEN) continue;
        const inset = Math.max(1, cell * 0.06);
        fctx.fillStyle = hexAlpha(color, 0.14);
        fctx.fillRect(x * cell + inset, screenY(y) + inset, cell - inset * 2, cell - inset * 2);
        fctx.strokeStyle = hexAlpha(color, 0.7);
        fctx.lineWidth = Math.max(1, cell * 0.06);
        fctx.strokeRect(x * cell + inset, screenY(y) + inset, cell - inset * 2, cell - inset * 2);
      }
      // Fade the piece slightly while its lock timer runs out
      fctx.save();
      fctx.shadowColor = color;
      fctx.shadowBlur = cell * 0.5;
      fctx.globalAlpha = 1 - 0.35 * Math.min(1, lockTimer / LOCK_DELAY);
      for (const [x, y] of cellsOf(cur.type, cur.rot, cur.x, cur.y)) {
        if (y >= HIDDEN) fctx.drawImage(sprites[cur.type], x * cell, screenY(y));
      }
      fctx.restore();
    }

    drawPreviews();
    updateHud();
  }

  function drawMini(ctx, type, cx, cy, size, dim) {
    const cells = ROTATIONS[type][0];
    const xs = cells.map(c => c[0]), ys = cells.map(c => c[1]);
    const w = (Math.max(...xs) - Math.min(...xs) + 1) * size, h = (Math.max(...ys) - Math.min(...ys) + 1) * size;
    const ox = cx - w / 2 - Math.min(...xs) * size, oy = cy - h / 2 - Math.min(...ys) * size;
    const sprite = miniSprite(dim ? "X" : type, size);
    for (const [x, y] of cells) ctx.drawImage(sprite, Math.round(ox + x * size), Math.round(oy + y * size));
  }

  const miniCache = {};
  function miniSprite(type, size) {
    const key = `${type}:${size}`;
    return miniCache[key] || (miniCache[key] = makeSprite(COLORS[type], size));
  }

  function drawPreviews() {
    const size = Math.round(22 * dpr);
    hctx.clearRect(0, 0, holdCv.width, holdCv.height);
    if (hold) drawMini(hctx, hold, holdCv.width / 2, holdCv.height / 2, size, holdUsed);
    nctx.clearRect(0, 0, nextCv.width, nextCv.height);
    if (queue) {
      const slot = nextCv.height / 5;
      queue.slice(0, 5).forEach((t, i) => drawMini(nctx, t, nextCv.width / 2, slot * i + slot / 2, i === 0 ? size : Math.round(size * 0.8), false));
    }
  }

  function hexAlpha(hex, a) {
    const n = parseInt(hex.slice(1), 16);
    return `rgba(${n >> 16},${(n >> 8) & 255},${n & 255},${a.toFixed(3)})`;
  }

  const fmtTime = ms => {
    const s = Math.floor(ms / 1000);
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  };

  const shown = {};
  function setHud(key, value) {
    if (shown[key] !== value) { shown[key] = value; hud[key].textContent = value; }
  }
  function updateHud() {
    setHud("score", String(score));
    setHud("level", String(level));
    setHud("lines", String(lines));
    setHud("time", fmtTime(activeMs));
    if (score > Number(hud.best.textContent)) setHud("best", String(score));
  }

  function showAction(html) {
    actionEl.innerHTML = html;
    actionEl.classList.remove("show");
    void actionEl.offsetWidth;
    actionEl.classList.add("show");
  }

  let toastTimer;
  function toast(msg, ms = 2500) {
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("show"), ms);
  }

  // ---------- Flow ----------
  function showOverlay(title, text, buttons, titleClass) {
    overlayTitle.textContent = title;
    overlayTitle.className = titleClass || "";
    overlayText.textContent = text || "";
    overlayActions.innerHTML = "";
    (buttons || []).forEach(([label, fn, cls]) => {
      const b = document.createElement("button");
      b.type = "button";
      b.className = `btn ${cls || ""}`;
      b.textContent = label;
      b.addEventListener("click", fn);
      overlayActions.appendChild(b);
    });
    // Hide the stack while paused so pausing can't be used to plan moves
    overlay.classList.toggle("solid", phase === "paused");
    overlay.classList.remove("hidden");
  }
  const hideOverlay = () => overlay.classList.add("hidden");

  function countdown(then) {
    phase = "countdown";
    let n = 3;
    const tick = () => {
      if (n === 0) {
        hideOverlay();
        then();
        last = performance.now();
        if (document.hidden) pause();
        return;
      }
      showOverlay(String(n), "", null, "count");
      n--;
      setTimeout(tick, 650);
    };
    tick();
  }

  async function startGame() {
    if (phase !== "idle") return;
    phase = "loading";
    showOverlay("Get ready…", "", null);
    try {
      const res = await fetch(cfg.beginUrl, { method: "POST", headers: { "X-CSRFToken": csrf } });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || "Could not start the game.");
      pending = ""; batchSeq = 0; chain = Promise.resolve(); syncError = null; serverResult = null;
      resetGame(data.seed);
      clearInterval(flushTimer);
      flushTimer = setInterval(flush, FLUSH_MS);
      countdown(() => { phase = "playing"; spawnNext(); });
    } catch (err) {
      phase = "idle";
      showOverlay("Oops", err.message || "Network error", [["Try again", startGame]]);
    }
  }

  function pause() {
    if (phase !== "playing" && phase !== "clearing") return;
    pausedFrom = phase;
    phase = "paused";
    releaseAll();
    showOverlay("Paused", "Press P or Esc to resume", [["Resume", resume]]);
  }

  function resume() {
    if (phase !== "paused") return;
    const back = pausedFrom;
    countdown(() => { phase = back; });
  }

  function togglePause() {
    if (phase === "paused") resume();
    else pause();
  }

  async function gameOver() {
    phase = "over";
    overT = 0;
    releaseAll();
    clearInterval(flushTimer);
    await flush();
    let saved = null, error = syncError;
    if (!error && serverResult && serverResult.over) {
      saved = serverResult;
    } else if (!error) {
      // The server didn't see the run end (e.g. nothing was sent yet), so close it there
      try {
        const res = await fetch(cfg.finishUrl, { method: "POST", headers: { "X-CSRFToken": csrf } });
        const data = await res.json();
        if (res.ok) saved = data;
        else error = data.error || "Could not save your result.";
      } catch (err) {
        error = "Network error – your result was not saved.";
      }
    }
    const src = saved || { score: 0, lines, level, pieces };
    const result = { score: src.score, lines: src.lines, level: src.level, pieces: src.pieces, duration_ms: Math.round(activeMs) };
    setTimeout(() => showResult(result, saved, error), Math.max(0, OVER_MS - overT) + 200);
  }

  function showResult(r, saved, error) {
    $("r-score").textContent = r.score;
    $("r-lines").textContent = r.lines;
    $("r-level").textContent = r.level;
    $("r-time").textContent = fmtTime(r.duration_ms);
    $("r-pieces").textContent = r.pieces;
    $("r-pps").textContent = r.duration_ms ? (r.pieces / (r.duration_ms / 1000)).toFixed(2) : "0.00";
    const msg = $("result-msg");
    if (error) {
      msg.className = "error";
      msg.textContent = error;
    } else if (saved && saved.new_best && r.score > 0) {
      msg.className = "new-best";
      msg.textContent = "🎉 New personal best!";
      hud.best.textContent = saved.best;
    } else {
      msg.className = "muted";
      msg.textContent = saved ? `Personal best: ${saved.best}` : "";
    }
    $("result-title").textContent = r.lines >= 40 ? "Great run!" : "Game over";
    showOverlay("Game over", `${r.score} points`, [["Results", () => resultEl.classList.remove("hidden")]]);
    resultEl.classList.remove("hidden");
    $("again-btn").focus();
  }

  // ---------- Input ----------
  function pressDir(dir) {
    dirsHeld[dir] = true;
    dasDir = dir; dasTimer = 0; arrTimer = 0;
    if (phase === "playing") shift(dir);
  }

  function releaseDir(dir) {
    dirsHeld[dir] = false;
    if (dasDir === dir) {
      dasDir = dirsHeld[-dir] ? -dir : 0;
      dasTimer = 0; arrTimer = 0;
    }
  }

  function releaseAll() {
    dirsHeld[-1] = dirsHeld[1] = false;
    dasDir = 0; softHeld = false;
    document.querySelectorAll(".t-touch button.down").forEach(b => b.classList.remove("down"));
  }

  const ACTIONS = {
    cw: () => rotate(1),
    ccw: () => rotate(-1),
    hard: hardDrop,
    hold: holdPiece,
  };
  const KEYMAP = {
    ArrowUp: "cw", KeyX: "cw", KeyZ: "ccw", ControlLeft: "ccw", ControlRight: "ccw",
    Space: "hard", KeyC: "hold", ShiftLeft: "hold", ShiftRight: "hold",
  };
  const GAME_KEYS = new Set(["ArrowLeft", "ArrowRight", "ArrowDown", "ArrowUp", "Space"]);

  document.addEventListener("keydown", e => {
    if (e.target.closest && e.target.closest("input, textarea")) return;
    if (GAME_KEYS.has(e.code) && phase !== "over") e.preventDefault();
    if (e.code === "KeyP" || e.code === "Escape") {
      if (!e.repeat) togglePause();
      return;
    }
    if (phase === "idle" && (e.code === "Enter" || e.code === "Space")) {
      startGame();
      return;
    }
    if (e.repeat) return;
    if (e.code === "ArrowLeft") return pressDir(-1);
    if (e.code === "ArrowRight") return pressDir(1);
    if (e.code === "ArrowDown") { softHeld = true; return; }
    const act = KEYMAP[e.code];
    if (act && phase === "playing") ACTIONS[act]();
  });

  document.addEventListener("keyup", e => {
    if (e.code === "ArrowLeft") releaseDir(-1);
    else if (e.code === "ArrowRight") releaseDir(1);
    else if (e.code === "ArrowDown") softHeld = false;
  });

  document.querySelectorAll(".t-touch button").forEach(btn => {
    const act = btn.dataset.act;
    const down = e => {
      e.preventDefault();
      btn.classList.add("down");
      if (act === "left") pressDir(-1);
      else if (act === "right") pressDir(1);
      else if (act === "soft") softHeld = true;
      else if (act === "pause") togglePause();
      else if (phase === "idle") startGame();
      else if (phase === "playing") ACTIONS[act]();
    };
    const up = () => {
      btn.classList.remove("down");
      if (act === "left") releaseDir(-1);
      else if (act === "right") releaseDir(1);
      else if (act === "soft") softHeld = false;
    };
    btn.addEventListener("pointerdown", down);
    btn.addEventListener("pointerup", up);
    btn.addEventListener("pointercancel", up);
    btn.addEventListener("pointerleave", up);
    btn.addEventListener("contextmenu", e => e.preventDefault());
  });

  $("pause-btn").addEventListener("click", e => { e.currentTarget.blur(); togglePause(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) pause(); });
  window.addEventListener("blur", pause);
  window.addEventListener("resize", resize);

  // ---------- Boot ----------
  resize();
  if (cfg.finished) {
    const r = cfg.result;
    phase = "over";
    showOverlay("Game over", r.rejected ? "Result rejected" : `${r.score} points`, [["Results", () => resultEl.classList.remove("hidden")]]);
    if (r.rejected) {
      showResult({ score: 0, lines: 0, level: cfg.startLevel, pieces: 0, duration_ms: 0 }, null, `Result rejected: ${r.rejected}.`);
    } else {
      showResult({ score: r.score, lines: r.lines, level: r.level, pieces: r.pieces, duration_ms: r.duration_ms }, null, null);
      $("result-msg").textContent = "";
    }
  } else {
    showOverlay("Ready?", `Starting at level ${cfg.startLevel}`, [["Start", startGame]]);
  }
  requestAnimationFrame(frame);
})();
