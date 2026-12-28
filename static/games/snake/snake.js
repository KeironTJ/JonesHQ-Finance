(() => {
  const cfg = window.SNAKE;
  const E = window.SnakeEngine;
  const csrf = document.querySelector('meta[name="csrf-token"]').content;

  const canvas = document.getElementById("board");
  const ctx = canvas.getContext("2d");
  const boardWrap = document.getElementById("board-wrap");
  const overlay = document.getElementById("overlay");
  const panel = document.getElementById("panel");
  const countdownEl = document.getElementById("countdown");
  const titleEl = document.getElementById("ov-title");
  const textEl = document.getElementById("ov-text");
  const resultEl = document.getElementById("result");
  const startBtn = document.getElementById("start-btn");
  const resumeBtn = document.getElementById("resume-btn");
  const againForm = document.getElementById("again-form");
  const lbLink = document.getElementById("lb-link");
  const pauseBtn = document.getElementById("pause-btn");
  const scoreEl = document.getElementById("score");
  const bestEl = document.getElementById("best");
  const applesEl = document.getElementById("apples");
  const toastEl = document.getElementById("sn-toast");

  const N = E.WIDTH;
  const TICK = cfg.tickMs;
  const MAX_QUEUE = 2;
  const KEYS = {
    ArrowUp: E.UP, ArrowRight: E.RIGHT, ArrowDown: E.DOWN, ArrowLeft: E.LEFT,
    w: E.UP, d: E.RIGHT, s: E.DOWN, a: E.LEFT, W: E.UP, D: E.RIGHT, S: E.DOWN, A: E.LEFT,
  };

  const game = new E.Game(cfg.seed);
  let prevSnake = game.snake.map(p => p.slice());
  let deadSnake = null;
  const queue = [];
  const inputs = [];
  // ready -> countdown -> playing <-> paused ; playing -> over
  let phase = cfg.finished ? "over" : "ready";
  let lastTick = 0;
  let pausedAlpha = 1;
  let countdownTimer = null;
  let appleBornAt = 0;
  let deathAt = 0;
  let particles = [];
  let size = 0, cell = 0, bg = null;

  // ---------- helpers ----------
  const lerp = (a, b, t) => a + (b - a) * t;
  const center = ([x, y]) => [(x + 0.5) * cell, (y + 0.5) * cell];

  function toast(msg, isError) {
    toastEl.textContent = msg;
    toastEl.classList.toggle("error", !!isError);
    toastEl.classList.add("show");
    clearTimeout(toast.t);
    toast.t = setTimeout(() => toastEl.classList.remove("show"), 2500);
  }

  function fmtTime(seconds) {
    seconds = Math.round(seconds);
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
  }

  function updateHud(bump) {
    const score = game.apples * 10 * cfg.multiplier;
    scoreEl.textContent = score;
    applesEl.textContent = `${game.apples} apple${game.apples === 1 ? "" : "s"}`;
    if (bump) {
      const box = scoreEl.parentElement;
      box.classList.remove("bump");
      void box.offsetWidth;
      box.classList.add("bump");
    }
  }

  // ---------- overlay ----------
  function showPanel(title, text, buttons) {
    overlay.classList.remove("hidden", "clear");
    countdownEl.classList.add("hidden");
    panel.classList.remove("hidden");
    titleEl.textContent = title;
    textEl.innerHTML = text;
    resultEl.classList.toggle("hidden", !buttons.result);
    startBtn.classList.toggle("hidden", !buttons.start);
    resumeBtn.classList.toggle("hidden", !buttons.resume);
    againForm.classList.toggle("hidden", !buttons.again);
    lbLink.classList.toggle("hidden", !buttons.again);
  }

  function hideOverlay() {
    overlay.classList.add("hidden");
  }

  function showResult(score, apples, seconds) {
    document.getElementById("res-score").textContent = score;
    document.getElementById("res-apples").textContent = apples;
    document.getElementById("res-time").textContent = fmtTime(seconds);
  }

  // ---------- flow ----------
  function runCountdown() {
    if (phase !== "ready" && phase !== "paused") return;
    const resuming = phase === "paused";
    phase = "countdown";
    pauseBtn.disabled = false;
    overlay.classList.remove("hidden");
    overlay.classList.add("clear");
    panel.classList.add("hidden");
    countdownEl.classList.remove("hidden");
    let n = 3;
    const show = () => {
      countdownEl.textContent = n;
      countdownEl.classList.remove("tick");
      void countdownEl.offsetWidth;
      countdownEl.classList.add("tick");
    };
    show();
    countdownTimer = setInterval(() => {
      n--;
      if (n > 0) return show();
      clearInterval(countdownTimer);
      countdownTimer = null;
      hideOverlay();
      phase = "playing";
      // Continue mid-step after a pause so the animation doesn't jump
      lastTick = performance.now() - (resuming ? pausedAlpha * TICK : 0);
    }, 600);
  }

  function pause() {
    if (phase === "countdown") {
      clearInterval(countdownTimer);
      countdownTimer = null;
    } else if (phase === "playing") {
      pausedAlpha = Math.min(1, (performance.now() - lastTick) / TICK);
    } else {
      return;
    }
    phase = "paused";
    pauseBtn.textContent = "▶ Resume";
    showPanel("Paused", "Press <kbd>Space</kbd> or <kbd>P</kbd> to resume.", { resume: true });
  }

  function resume() {
    if (phase !== "paused") return;
    pauseBtn.textContent = "⏸ Pause";
    runCountdown();
  }

  function togglePause() {
    if (phase === "paused") resume();
    else if (phase === "ready") runCountdown();
    else pause();
  }

  function press(dir) {
    if (phase === "ready") runCountdown();
    if (phase !== "playing" && phase !== "countdown") return;
    const last = queue.length ? queue[queue.length - 1] : game.direction;
    if (queue.length < MAX_QUEUE && game.canTurn(last, dir)) queue.push(dir);
  }

  function tick() {
    // Apply at most one queued turn per step; the server replays exactly this rule
    let applied = null;
    while (queue.length && applied === null) {
      const d = queue.shift();
      if (game.canTurn(game.direction, d)) applied = d;
    }
    if (applied !== null) inputs.push([game.tick, applied]);
    prevSnake = game.snake.map(p => p.slice());
    const apples = game.apples;
    const food = game.food;
    game.step(applied);
    if (game.apples > apples) {
      burst(food);
      appleBornAt = performance.now();
      updateHud(true);
    }
    if (!game.alive) die();
  }

  function die() {
    phase = "over";
    deadSnake = game.full ? game.snake.map(p => p.slice()) : prevSnake;
    deathAt = performance.now();
    pauseBtn.disabled = true;
    boardWrap.classList.remove("shake");
    void boardWrap.offsetWidth;
    if (!game.full) boardWrap.classList.add("shake");
    submit();
  }

  async function submit() {
    const ticks = game.tick;
    const local = game.apples * 10 * cfg.multiplier;
    let data = null, error = null;
    try {
      const resp = await fetch(cfg.finishUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
        body: JSON.stringify({ inputs, ticks }),
      });
      data = await resp.json().catch(() => ({}));
      if (!resp.ok) error = data.error || "Couldn't save your score.";
    } catch (e) {
      error = "Network error – your score wasn't saved.";
    }
    const wait = Math.max(0, 700 - (performance.now() - deathAt));
    setTimeout(() => {
      showResult(error ? 0 : data.score, game.apples, ticks * TICK / 1000);
      if (error) {
        toast(error, true);
        showPanel("Not scored", error, { result: true, again: true });
        return;
      }
      bestEl.textContent = data.best;
      const title = data.status === "won" ? "Perfect! 🏆" : "Game over";
      const text = data.new_best && data.score > 0
        ? '<span class="sn-new-best">★ New personal best! ★</span>'
        : `Your best at this speed: <strong>${data.best}</strong>`;
      showPanel(title, text, { result: true, again: true });
      if (data.score !== local) toast("Score adjusted by the server.", true);
    }, wait);
  }

  // ---------- input ----------
  document.addEventListener("keydown", e => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key in KEYS) {
      e.preventDefault();
      press(KEYS[e.key]);
    } else if (e.key === " " || e.key === "p" || e.key === "P") {
      if (phase === "over") return;
      e.preventDefault();
      togglePause();
    } else if (e.key === "Escape" && (phase === "playing" || phase === "countdown")) {
      pause();
    }
  });

  let touchStart = null;
  boardWrap.addEventListener("touchstart", e => {
    const t = e.touches[0];
    touchStart = { x: t.clientX, y: t.clientY };
  }, { passive: true });
  boardWrap.addEventListener("touchmove", e => {
    if (!touchStart) return;
    e.preventDefault();
    const t = e.touches[0];
    const dx = t.clientX - touchStart.x, dy = t.clientY - touchStart.y;
    if (Math.max(Math.abs(dx), Math.abs(dy)) < 24) return;
    press(Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? E.RIGHT : E.LEFT) : (dy > 0 ? E.DOWN : E.UP));
    // Re-anchor so one continuous gesture can steer several times
    touchStart = { x: t.clientX, y: t.clientY };
  }, { passive: false });
  boardWrap.addEventListener("touchend", () => { touchStart = null; });

  document.querySelectorAll("#dpad button").forEach(btn => {
    btn.addEventListener("pointerdown", e => {
      e.preventDefault();
      press(Number(btn.dataset.dir));
    });
  });

  startBtn.addEventListener("click", () => { startBtn.blur(); runCountdown(); });
  resumeBtn.addEventListener("click", () => { resumeBtn.blur(); resume(); });
  pauseBtn.addEventListener("click", () => { pauseBtn.blur(); togglePause(); });
  document.addEventListener("visibilitychange", () => { if (document.hidden) pause(); });
  window.addEventListener("blur", () => pause());

  // ---------- rendering ----------
  function resize() {
    const dpr = window.devicePixelRatio || 1;
    size = Math.round(canvas.clientWidth * dpr);
    canvas.width = canvas.height = size;
    cell = size / N;
    bg = document.createElement("canvas");
    bg.width = bg.height = size;
    const b = bg.getContext("2d");
    b.fillStyle = "#14241a";
    b.fillRect(0, 0, size, size);
    b.fillStyle = "#182c1f";
    for (let y = 0; y < N; y++) {
      for (let x = (y % 2); x < N; x += 2) b.fillRect(x * cell, y * cell, cell, cell);
    }
    const vignette = b.createRadialGradient(size / 2, size / 2, size * 0.3, size / 2, size / 2, size * 0.75);
    vignette.addColorStop(0, "rgba(0,0,0,0)");
    vignette.addColorStop(1, "rgba(0,0,0,0.35)");
    b.fillStyle = vignette;
    b.fillRect(0, 0, size, size);
  }

  function burst(pos) {
    if (!pos) return;
    const [cx, cy] = center(pos);
    for (let i = 0; i < 14; i++) {
      const a = Math.random() * Math.PI * 2, v = (0.04 + Math.random() * 0.08) * cell;
      particles.push({ x: cx, y: cy, vx: Math.cos(a) * v, vy: Math.sin(a) * v, life: 1 });
    }
  }

  function drawApple(now) {
    if (!game.food || (phase === "over" && !game.alive && game.full)) return;
    const [cx, cy] = center(game.food);
    const born = Math.min(1, (now - appleBornAt) / 250);
    const pulse = 1 + Math.sin(now / 180) * 0.07;
    const r = cell * 0.38 * pulse * (born < 1 ? 1 - Math.pow(1 - born, 3) : 1);
    if (r <= 0) return;
    ctx.save();
    ctx.shadowColor = "rgba(255, 82, 82, 0.6)";
    ctx.shadowBlur = cell * 0.5;
    const g = ctx.createRadialGradient(cx - r * 0.35, cy - r * 0.35, r * 0.1, cx, cy, r);
    g.addColorStop(0, "#ff8a80");
    g.addColorStop(0.6, "#e53935");
    g.addColorStop(1, "#b71c1c");
    ctx.fillStyle = g;
    ctx.beginPath();
    ctx.arc(cx, cy + r * 0.05, r, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
    ctx.strokeStyle = "#5d4037";
    ctx.lineWidth = Math.max(1, cell * 0.07);
    ctx.lineCap = "round";
    ctx.beginPath();
    ctx.moveTo(cx, cy - r * 0.8);
    ctx.lineTo(cx + r * 0.15, cy - r * 1.15);
    ctx.stroke();
    ctx.fillStyle = "#66bb6a";
    ctx.beginPath();
    ctx.ellipse(cx + r * 0.42, cy - r * 1.0, r * 0.32, r * 0.15, -0.5, 0, Math.PI * 2);
    ctx.fill();
  }

  function snakePath(alpha) {
    const cur = deadSnake || game.snake;
    const prev = deadSnake || prevSnake;
    const n = cur.length;
    const pts = [];
    const head = center(cur[0]), prevHead = center(prev[0]);
    pts.push([lerp(prevHead[0], head[0], alpha), lerp(prevHead[1], head[1], alpha)]);
    for (let i = 1; i < n; i++) pts.push(center(cur[i]));
    const tail = center(cur[n - 1]), prevTail = center(prev[Math.min(n - 1, prev.length - 1)]);
    pts.push([lerp(prevTail[0], tail[0], alpha), lerp(prevTail[1], tail[1], alpha)]);
    return pts;
  }

  function drawSnake(now, alpha) {
    const pts = snakePath(alpha);
    const dead = phase === "over" && deadSnake && !game.full;
    const flash = dead ? Math.max(0, 1 - (now - deathAt) / 600) : 0;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    const segs = pts.length - 1;
    // Shadow pass, then the body from tail to head so the head is on top
    ctx.strokeStyle = "rgba(0,0,0,0.3)";
    ctx.lineWidth = cell * 0.8;
    ctx.beginPath();
    ctx.moveTo(pts[0][0] + cell * 0.06, pts[0][1] + cell * 0.1);
    for (let i = 1; i < pts.length; i++) ctx.lineTo(pts[i][0] + cell * 0.06, pts[i][1] + cell * 0.1);
    ctx.stroke();
    for (let i = segs - 1; i >= 0; i--) {
      const f = segs > 1 ? i / (segs - 1) : 0;
      const light = lerp(58, 30, f);
      ctx.strokeStyle = dead
        ? `hsl(10, ${lerp(20, 70, flash)}%, ${light}%)`
        : `hsl(${lerp(122, 140, f)}, 60%, ${light}%)`;
      ctx.lineWidth = cell * lerp(0.8, 0.55, f);
      ctx.beginPath();
      ctx.moveTo(pts[i + 1][0], pts[i + 1][1]);
      ctx.lineTo(pts[i][0], pts[i][1]);
      ctx.stroke();
    }
    // Head
    const [hx, hy] = pts[0];
    const dir = E.DELTAS[game.direction];
    ctx.fillStyle = dead ? `hsl(10, ${lerp(25, 75, flash)}%, 50%)` : "hsl(122, 62%, 60%)";
    ctx.beginPath();
    ctx.arc(hx, hy, cell * 0.46, 0, Math.PI * 2);
    ctx.fill();
    const px = -dir[1], py = dir[0];
    for (const side of [-1, 1]) {
      const ex = hx + dir[0] * cell * 0.15 + px * side * cell * 0.2;
      const ey = hy + dir[1] * cell * 0.15 + py * side * cell * 0.2;
      ctx.fillStyle = "#fff";
      ctx.beginPath();
      ctx.arc(ex, ey, cell * 0.13, 0, Math.PI * 2);
      ctx.fill();
      ctx.fillStyle = "#111";
      ctx.beginPath();
      if (dead) {
        ctx.strokeStyle = "#111";
        ctx.lineWidth = cell * 0.05;
        const s = cell * 0.07;
        ctx.moveTo(ex - s, ey - s); ctx.lineTo(ex + s, ey + s);
        ctx.moveTo(ex + s, ey - s); ctx.lineTo(ex - s, ey + s);
        ctx.stroke();
      } else {
        ctx.arc(ex + dir[0] * cell * 0.05, ey + dir[1] * cell * 0.05, cell * 0.065, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  }

  function drawParticles() {
    particles = particles.filter(p => p.life > 0);
    for (const p of particles) {
      p.x += p.vx; p.y += p.vy; p.vx *= 0.94; p.vy *= 0.94; p.life -= 0.035;
      ctx.fillStyle = `rgba(255, ${Math.round(120 + 100 * p.life)}, 90, ${p.life})`;
      ctx.beginPath();
      ctx.arc(p.x, p.y, cell * 0.09 * p.life + 0.5, 0, Math.PI * 2);
      ctx.fill();
    }
  }

  function frame(now) {
    if (phase === "playing") {
      let steps = 0;
      while (phase === "playing" && now - lastTick >= TICK) {
        lastTick += TICK;
        tick();
        if (++steps >= 4) { lastTick = now; break; }
      }
    }
    let alpha = 1;
    if (phase === "playing") alpha = Math.min(1, (now - lastTick) / TICK);
    else if (phase === "paused" || phase === "countdown") alpha = pausedAlpha;

    if (canvas.clientWidth && Math.round(canvas.clientWidth * (window.devicePixelRatio || 1)) !== size) resize();
    ctx.drawImage(bg, 0, 0);
    drawApple(now);
    drawSnake(now, alpha);
    drawParticles();
    requestAnimationFrame(frame);
  }

  // ---------- init ----------
  resize();
  window.addEventListener("resize", resize);
  updateHud(false);
  if (cfg.finished) {
    pauseBtn.disabled = true;
    scoreEl.textContent = cfg.score;
    applesEl.textContent = `${cfg.apples} apple${cfg.apples === 1 ? "" : "s"}`;
    showResult(cfg.score, cfg.apples, cfg.duration);
    const title = cfg.rejected ? "Not scored" : (cfg.status === "won" ? "Perfect! 🏆" : "Game over");
    showPanel(title, "This run has finished.", { result: true, again: true });
  } else {
    pauseBtn.disabled = true;
    showPanel("Ready?", "Press <kbd>Space</kbd>, an arrow key or tap Start.", { start: true });
  }
  requestAnimationFrame(frame);
})();
