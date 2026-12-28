(() => {
  const cfg = window.G2048;
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const tilesEl = document.getElementById("tiles");
  const boardEl = document.getElementById("board");
  const overlay = document.getElementById("overlay");
  const scoreEl = document.getElementById("score");
  const bestEl = document.getElementById("best");
  const gainEl = document.getElementById("gain");
  const movesEl = document.getElementById("moves");
  const restartForm = document.getElementById("restart-form");

  const SLIDE_MS = 110;
  const KEYS = {
    ArrowUp: "up", ArrowDown: "down", ArrowLeft: "left", ArrowRight: "right",
    w: "up", s: "down", a: "left", d: "right", W: "up", S: "down", A: "left", D: "right",
  };

  const els = new Map();
  let state = null;
  let busy = false;
  let queued = null;

  function makeTile(t, extraClass) {
    const el = document.createElement("div");
    const digits = String(t.v).length;
    el.className = `tile t${t.v <= 2048 ? t.v : "super"} d${Math.max(2, digits)} ${extraClass || ""}`;
    el.innerHTML = `<div class="inner">${t.v}</div>`;
    place(el, t);
    tilesEl.appendChild(el);
    els.set(t.id, el);
    return el;
  }

  function place(el, t) {
    el.style.setProperty("--r", t.r);
    el.style.setProperty("--c", t.c);
  }

  function renderStatic() {
    tilesEl.innerHTML = "";
    els.clear();
    state.tiles.forEach(t => makeTile(t));
  }

  function updateHud(gained) {
    scoreEl.textContent = state.score;
    movesEl.textContent = `${state.moves} move${state.moves === 1 ? "" : "s"}`;
    if (state.score > Number(bestEl.textContent)) bestEl.textContent = state.score;
    if (gained) {
      gainEl.textContent = `+${gained}`;
      gainEl.classList.remove("show");
      void gainEl.offsetWidth;
      gainEl.classList.add("show");
    }
  }

  function animate(next) {
    const keep = new Set();
    for (const t of next.tiles) {
      if (t.merged_from) {
        // Slide both source tiles onto the target, then swap in the merged tile
        for (const id of t.merged_from) {
          const el = els.get(id);
          if (el) { place(el, t); keep.add(id); }
        }
        setTimeout(() => {
          t.merged_from.forEach(id => { els.get(id)?.remove(); els.delete(id); });
          makeTile(t, "merged");
        }, SLIDE_MS);
      } else if (t.new) {
        setTimeout(() => makeTile(t, "new"), SLIDE_MS);
      } else {
        const el = els.get(t.id);
        if (el) { place(el, t); keep.add(t.id); } else makeTile(t);
      }
    }
    // Anything not accounted for (shouldn't happen) is removed after the slide
    for (const [id, el] of els) {
      if (!keep.has(id)) setTimeout(() => { if (els.get(id) === el) { el.remove(); els.delete(id); } }, SLIDE_MS);
    }
    return new Promise(r => setTimeout(r, SLIDE_MS + 20));
  }

  function showOverlay(kind) {
    overlay.classList.remove("hidden", "win");
    document.getElementById("keep-going").style.display = kind === "win" ? "" : "none";
    document.getElementById("play-again").style.display = kind === "win" ? "none" : "";
    if (kind === "win") {
      overlay.classList.add("win");
      document.getElementById("overlay-title").textContent = "You made 2048! 🎉";
      document.getElementById("overlay-text").textContent = "Keep going for a higher score.";
    } else {
      document.getElementById("overlay-title").textContent = "Game over";
      document.getElementById("overlay-text").textContent =
        `Score ${state.score} · best tile ${state.best_tile}`;
    }
  }

  async function doMove(direction) {
    if (!state || state.status !== "in_progress" || !overlay.classList.contains("hidden")) return;
    if (busy) { queued = direction; return; }
    busy = true;
    try {
      const resp = await fetch(cfg.moveUrl, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-CSRFToken": csrf },
        body: JSON.stringify({ direction }),
      });
      const next = await resp.json();
      if (!resp.ok) throw new Error(next.error);
      if (next.moved) {
        await animate(next);
        state = next;
        updateHud(next.gained);
        if (next.just_reached) showOverlay("win");
        if (state.status !== "in_progress") setTimeout(() => showOverlay("over"), 300);
      }
    } catch (err) {
      console.error(err);
    } finally {
      busy = false;
      if (queued) { const d = queued; queued = null; doMove(d); }
    }
  }

  document.addEventListener("keydown", e => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    const dir = KEYS[e.key];
    if (dir) { e.preventDefault(); doMove(dir); }
  });

  // Swipe support
  let touchStart = null;
  boardEl.addEventListener("touchstart", e => {
    touchStart = { x: e.touches[0].clientX, y: e.touches[0].clientY };
  }, { passive: true });
  boardEl.addEventListener("touchend", e => {
    if (!touchStart) return;
    const dx = e.changedTouches[0].clientX - touchStart.x;
    const dy = e.changedTouches[0].clientY - touchStart.y;
    touchStart = null;
    if (Math.max(Math.abs(dx), Math.abs(dy)) < 25) return;
    doMove(Math.abs(dx) > Math.abs(dy) ? (dx > 0 ? "right" : "left") : (dy > 0 ? "down" : "up"));
  });

  document.getElementById("keep-going").addEventListener("click", () => overlay.classList.add("hidden"));
  document.getElementById("play-again").addEventListener("click", () => restartForm.submit());
  restartForm.addEventListener("submit", e => {
    if (state && state.status === "in_progress" && state.moves > 0 &&
        !confirm(`End this game with a score of ${state.score} and start a new one?`)) {
      e.preventDefault();
    }
  });

  fetch(cfg.stateUrl).then(r => r.json()).then(data => {
    state = data;
    renderStatic();
    updateHud();
    if (state.status !== "in_progress") showOverlay("over");
  });
})();
