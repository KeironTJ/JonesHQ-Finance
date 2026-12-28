(() => {
  const cfg = window.MEMORY;
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const boardEl = document.getElementById("board");
  const movesEl = document.getElementById("moves");
  const timerEl = document.getElementById("timer");
  const pairsEl = document.getElementById("pairs");
  const barEl = document.getElementById("bar");
  const themeEl = document.getElementById("theme");
  const toastEl = document.getElementById("m-toast");
  const modal = document.getElementById("result-modal");
  const canvas = document.getElementById("confetti");

  const FLIP_MS = 450;
  const MISMATCH_MS = 800;

  let rows = 4, cols = 4, total = 0, pairs = 0;
  let matched = new Set(), openIdx = null, moves = 0, status = "in_progress", mode = "random";
  let timerBase = null, finalTime = 0;
  let busy = false, locked = false, focusIdx = 0, keyboardUsed = false;
  let cards = [];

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
    const mm = h ? String(m).padStart(2, "0") : m;
    return (h ? h + ":" : "") + mm + ":" + String(s).padStart(2, "0");
  };

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const finished = () => status !== "in_progress";
  const bump = (el) => { el.classList.remove("bump"); void el.offsetWidth; el.classList.add("bump"); };

  // ---------- Timer (server wall clock; client only displays it) ----------
  const elapsed = () => (finished() ? finalTime : timerBase === null ? 0 : (Date.now() - timerBase) / 1000);
  const renderTimer = () => { timerEl.textContent = fmt(elapsed()); };
  setInterval(renderTimer, 250);

  const syncFromServer = (data) => {
    moves = data.moves;
    status = data.status;
    mode = data.mode;
    openIdx = data.open;
    matched = new Set(data.matched);
    if (finished()) finalTime = data.duration || data.elapsed || 0;
    else if (data.started) timerBase = Date.now() - data.elapsed * 1000;
    movesEl.textContent = moves;
    renderPairs();
    renderTimer();
  };

  const renderPairs = () => {
    const found = matched.size / 2;
    pairsEl.textContent = `${found}/${pairs}`;
    barEl.style.width = pairs ? `${(found / pairs) * 100}%` : "0";
  };

  // ---------- Board ----------
  const displayCols = () => (window.innerWidth < 600 && cols > rows ? rows : cols);
  const layout = () => {
    const c = displayCols();
    boardEl.style.setProperty("--cols", c);
    boardEl.style.setProperty("--rows", total / c);
  };
  window.addEventListener("resize", layout);

  const setFace = (i, face) => { cards[i].querySelector(".card-face").textContent = face || ""; };

  const build = (data) => {
    boardEl.innerHTML = "";
    cards = data.faces.map((face, i) => {
      const card = document.createElement("button");
      card.type = "button";
      card.className = "card";
      card.style.setProperty("--i", i);
      card.setAttribute("aria-label", `Card ${i + 1}`);
      card.innerHTML = '<span class="card-inner"><span class="card-back"></span><span class="card-face"></span></span>';
      card.addEventListener("click", (e) => {
        if (e.detail === 0) return; // keyboard activation is handled by the document keydown listener
        focusIdx = i; renderFocus(); flip(i);
      });
      boardEl.appendChild(card);
      return card;
    });
    data.faces.forEach((face, i) => {
      if (face === null) return;
      setFace(i, face);
      cards[i].classList.add("flipped");
      if (data.matched.includes(i)) cards[i].classList.add("matched", "instant");
    });
    layout();
    renderFocus();
  };

  const renderFocus = () => {
    cards.forEach((c, i) => c.classList.toggle("focus", keyboardUsed && i === focusIdx));
  };

  // ---------- Flipping ----------
  const flip = async (i) => {
    if (busy || locked || finished() || matched.has(i) || openIdx === i) return;
    busy = true;
    try {
      const data = await api(cfg.flipUrl, { index: i });
      const f = data.flip;
      setFace(i, f.face);
      cards[i].classList.add("flipped");
      cards[i].setAttribute("aria-label", `Card ${i + 1}: ${f.face}`);
      const prevMoves = moves;
      syncFromServer(data);
      if (moves !== prevMoves) bump(movesEl);

      if (f.result === "match") {
        await sleep(FLIP_MS);
        f.pair.forEach((j) => cards[j].classList.add("matched"));
        bump(pairsEl);
        if (finished()) await win(data);
      } else if (f.result === "mismatch") {
        locked = true;
        boardEl.classList.add("locked");
        f.pair.forEach((j, k) => { setFace(j, f.pair_faces[k]); cards[j].classList.add("flipped", "mismatch"); });
        await sleep(MISMATCH_MS + 300);
        f.pair.forEach((j) => {
          cards[j].classList.remove("flipped", "mismatch");
          cards[j].setAttribute("aria-label", `Card ${j + 1}`);
        });
        await sleep(FLIP_MS);
        f.pair.forEach((j) => { if (!cards[j].classList.contains("flipped")) setFace(j, ""); });
        locked = false;
        boardEl.classList.remove("locked");
      }
    } catch (e) {
      toast(e.message);
      await load();
    } finally {
      busy = false;
    }
  };

  // ---------- Finish ----------
  const showResult = (data) => {
    const won = data.status === "won";
    document.getElementById("result-title").textContent = won ? "🎉 Board cleared!" : "Game over";
    const accuracy = data.moves ? Math.round((data.pairs / data.moves) * 100) : 0;
    const stats = won
      ? [[data.score, "Score"], [data.moves, "Moves"], [fmt(data.duration || 0), "Time"], [`${accuracy}%`, "Accuracy"]]
      : [[`${data.matched.length / 2}/${data.pairs}`, "Pairs found"], [data.moves, "Moves"]];
    document.getElementById("result-stats").innerHTML = stats
      .map(([v, l]) => `<div><b>${v}</b><span>${l}</span></div>`).join("");
    modal.classList.remove("hidden");
  };

  const revealAll = (faces) => {
    faces.forEach((face, i) => {
      setFace(i, face);
      cards[i].classList.add("flipped");
    });
  };

  const win = async (data) => {
    revealAll(data.faces);
    boardEl.classList.add("done");
    confetti();
    await sleep(900);
    showResult(data);
  };

  modal.addEventListener("click", (e) => {
    if (e.target === modal || e.target.classList.contains("m-modal-close")) modal.classList.add("hidden");
  });

  const forfeitBtn = document.getElementById("forfeit");
  if (forfeitBtn) {
    forfeitBtn.addEventListener("click", async () => {
      if (finished() || !confirm("Give up on this board?")) return;
      try {
        const data = await api(cfg.forfeitUrl, {});
        syncFromServer(data);
        revealAll(data.faces);
        forfeitBtn.remove();
        showResult(data);
      } catch (e) { toast(e.message); }
    });
  }

  // ---------- Confetti ----------
  const confetti = () => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const ctx = canvas.getContext("2d");
    const dpr = window.devicePixelRatio || 1;
    canvas.width = innerWidth * dpr;
    canvas.height = innerHeight * dpr;
    ctx.scale(dpr, dpr);
    const colors = ["#ff7b54", "#ffd166", "#06d6a0", "#4a90d9", "#ef476f", "#ffffff"];
    const parts = Array.from({ length: 160 }, () => ({
      x: innerWidth / 2 + (Math.random() - 0.5) * 200,
      y: innerHeight * 0.35,
      vx: (Math.random() - 0.5) * 14,
      vy: -Math.random() * 14 - 4,
      w: 6 + Math.random() * 6,
      h: 4 + Math.random() * 4,
      r: Math.random() * Math.PI,
      vr: (Math.random() - 0.5) * 0.3,
      c: colors[Math.floor(Math.random() * colors.length)],
    }));
    const start = performance.now();
    const step = (now) => {
      const t = now - start;
      ctx.clearRect(0, 0, innerWidth, innerHeight);
      ctx.globalAlpha = Math.max(0, 1 - Math.max(0, t - 2200) / 800);
      parts.forEach((p) => {
        p.vy += 0.35; p.vx *= 0.99; p.x += p.vx; p.y += p.vy; p.r += p.vr;
        ctx.save();
        ctx.translate(p.x, p.y);
        ctx.rotate(p.r);
        ctx.fillStyle = p.c;
        ctx.fillRect(-p.w / 2, -p.h / 2, p.w, p.h);
        ctx.restore();
      });
      if (t < 3000) requestAnimationFrame(step);
      else ctx.clearRect(0, 0, innerWidth, innerHeight);
    };
    requestAnimationFrame(step);
  };

  // ---------- Keyboard ----------
  document.addEventListener("keydown", (e) => {
    if (!modal.classList.contains("hidden")) {
      if (e.key === "Escape") modal.classList.add("hidden");
      return;
    }
    if (e.ctrlKey || e.metaKey || e.altKey || e.target.closest("input, textarea, a, form, button:not(.card)")) return;
    if (!cards.length) return;
    const c = displayCols();
    const moveBy = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -c, ArrowDown: c }[e.key];
    if (moveBy !== undefined) {
      e.preventDefault();
      keyboardUsed = true;
      const next = focusIdx + moveBy;
      if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
        focusIdx = (focusIdx + moveBy + total) % total;
      } else if (next >= 0 && next < total) {
        focusIdx = next;
      }
      renderFocus();
    } else if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      keyboardUsed = true;
      renderFocus();
      flip(focusIdx);
    }
  });
  boardEl.addEventListener("pointerdown", () => { keyboardUsed = false; renderFocus(); });

  // ---------- Init ----------
  const load = async () => {
    const data = await api(cfg.stateUrl);
    rows = data.rows; cols = data.cols; total = data.faces.length; pairs = data.pairs;
    themeEl.textContent = `· ${data.theme}`;
    build(data);
    syncFromServer(data);
    if (finished()) {
      if (forfeitBtn) forfeitBtn.remove();
      showResult(data);
    }
  };

  load().catch((e) => toast(e.message, 4000));
})();
