(() => {
  const cfg = window.BOGGLE;
  const csrf = document.querySelector('meta[name="csrf-token"]').content;
  const boardEl = document.getElementById("board");
  const holderEl = document.getElementById("board-holder");
  const lineEl = document.getElementById("line");
  const currentEl = document.getElementById("current");
  const currentWordEl = document.getElementById("current-word");
  const clockEl = document.getElementById("clock");
  const timerFill = document.getElementById("timer-fill");
  const scoreEl = document.getElementById("score");
  const countEl = document.getElementById("word-count");
  const targetText = document.getElementById("target-text");
  const targetFill = document.getElementById("target-fill");
  const foundEl = document.getElementById("found");
  const endBtn = document.getElementById("end");
  const toastEl = document.getElementById("toast");
  const modal = document.getElementById("result-modal");

  let board = [], size = 4, minLen = 3, found = [], score = 0, target = 0, totalWords = 0;
  let totalSeconds = 180, deadline = null, status = "in_progress", lastState = null;
  let path = [], typed = "", source = null; // source: "drag" | "tap" | "type"
  let dragging = false, moved = false, ending = false;
  let pending = Promise.resolve();
  const dice = [];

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
  const toast = (msg, ms = 1500) => {
    toastEl.textContent = msg;
    toastEl.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove("show"), ms);
  };

  const fmt = (secs) => {
    secs = Math.max(0, Math.ceil(secs));
    return Math.floor(secs / 60) + ":" + String(secs % 60).padStart(2, "0");
  };

  const points = (w) => (w.length < 3 ? 0 : ({ 3: 1, 4: 1, 5: 2, 6: 3, 7: 5 })[w.length] || 11);
  const finished = () => status !== "in_progress";
  const faceLabel = (f) => (f === "qu" ? "Qu" : f.toUpperCase());
  const adjacent = (a, b) => {
    const ra = Math.floor(a / size), ca = a % size, rb = Math.floor(b / size), cb = b % size;
    return a !== b && Math.abs(ra - rb) <= 1 && Math.abs(ca - cb) <= 1;
  };
  const restart = (el, cls) => {
    el.classList.remove(cls);
    void el.offsetWidth;
    el.classList.add(cls);
  };

  // Cells spelling `word`; with `partial`, the last die may only start with the remaining text ("q" → Qu).
  const findPath = (word, partial) => {
    if (!word) return [];
    const dfs = (i, pos, used) => {
      const face = board[i], rest = word.slice(pos);
      const full = rest.startsWith(face);
      if (!full && !(partial && face.startsWith(rest))) return null;
      used.push(i);
      const next = pos + face.length;
      if (next >= word.length) return used.slice();
      for (let j = 0; j < board.length; j++) {
        if (adjacent(i, j) && !used.includes(j)) {
          const r = dfs(j, next, used);
          if (r) return r;
        }
      }
      used.pop();
      return null;
    };
    for (let i = 0; i < board.length; i++) {
      const r = dfs(i, 0, []);
      if (r) return r;
    }
    return null;
  };

  // ---------- Rendering ----------
  const buildBoard = () => {
    boardEl.innerHTML = "";
    boardEl.style.setProperty("--n", size);
    board.forEach((face, i) => {
      const die = document.createElement("div");
      die.className = "die";
      die.dataset.i = i;
      const span = document.createElement("span");
      span.textContent = faceLabel(face);
      if (face === "qu") span.className = "qu";
      // Slight, stable tilt so the board looks like real dice
      const rot = ((i * 37 + face.charCodeAt(0) * 11) % 15) - 7;
      span.style.setProperty("--rot", rot + "deg");
      die.appendChild(span);
      boardEl.appendChild(die);
      dice.push(die);
    });
  };

  const drawSelection = () => {
    dice.forEach((d, i) => {
      d.classList.toggle("sel", path.includes(i));
      d.classList.toggle("head", path.length > 0 && path[path.length - 1] === i);
    });
    lineEl.setAttribute("points", path.length > 1 ? path.map((i) => {
      const d = dice[i];
      return `${d.offsetLeft + d.offsetWidth / 2},${d.offsetTop + d.offsetHeight / 2}`;
    }).join(" ") : "");
    const word = source === "type" ? typed : path.map((i) => board[i]).join("");
    currentWordEl.textContent = word ? word.toUpperCase() : "\u00a0";
    currentEl.classList.remove("good", "dup", "shake");
    currentEl.classList.toggle("nomatch", source === "type" && !!typed && path.length === 0);
  };

  const clearSelection = () => {
    path = [];
    typed = "";
    source = null;
    drawSelection();
  };

  const renderFound = (newWord) => {
    if (!found.length) {
      foundEl.innerHTML = '<p class="muted empty">No words yet – get going!</p>';
    } else {
      foundEl.innerHTML = "";
      const groups = {};
      found.forEach((w) => (groups[w.length] = groups[w.length] || []).push(w));
      Object.keys(groups).map(Number).sort((a, b) => b - a).forEach((len) => {
        const g = document.createElement("div");
        g.className = "len-group";
        const words = groups[len].sort();
        g.innerHTML = `<h4>${len} letters · ${points(words[0])} pt${points(words[0]) === 1 ? "" : "s"} each</h4>`;
        const list = document.createElement("div");
        list.className = "words";
        words.forEach((w) => {
          const el = document.createElement("span");
          el.className = "word" + (w === newWord ? " new" : "");
          el.dataset.word = w;
          el.textContent = w;
          list.appendChild(el);
        });
        g.appendChild(list);
        foundEl.appendChild(g);
      });
    }
    scoreEl.textContent = score;
    countEl.textContent = `${found.length}/${totalWords}`;
    targetText.textContent = `${Math.min(score, target)} / ${target} pts`;
    targetFill.style.width = Math.min(100, (100 * score) / Math.max(1, target)) + "%";
    targetFill.classList.toggle("hit", score >= target);
  };

  const flashDice = (cells, cls, ms = 450) => {
    cells.forEach((i) => restart(dice[i], cls));
    setTimeout(() => cells.forEach((i) => dice[i].classList.remove(cls)), ms);
  };

  const floatPoints = (n) => {
    const el = document.createElement("span");
    el.className = "float-points";
    el.textContent = "+" + n;
    currentEl.appendChild(el);
    setTimeout(() => el.remove(), 900);
  };

  // ---------- Timer ----------
  const tick = () => {
    if (finished() || deadline === null) return;
    const left = (deadline - performance.now()) / 1000;
    clockEl.textContent = fmt(left);
    timerFill.style.width = Math.max(0, (100 * left) / totalSeconds) + "%";
    const low = left <= 20;
    clockEl.classList.toggle("low", low);
    timerFill.classList.toggle("low", low);
    if (left <= 0) endGame();
  };

  // ---------- Submitting ----------
  const submit = () => {
    if (finished() || ending) return;
    const word = source === "type" ? typed : path.map((i) => board[i]).join("");
    const cells = source === "type" ? findPath(word, false) || [] : path.slice();
    clearSelection();
    if (!word) return;
    currentWordEl.textContent = word.toUpperCase();

    const reject = (reason, cls = "shake") => {
      restart(currentEl, cls);
      if (cells.length) flashDice(cells, cls === "dup" ? "dup" : "bad");
      if (cls === "dup") {
        const el = foundEl.querySelector(`[data-word="${word}"]`);
        if (el) restart(el, "flash");
      }
      toast(reason);
    };
    if (word.length < minLen) return reject(`Too short – at least ${minLen} letters.`);
    if (found.includes(word)) return reject("Already found!", "dup");
    if (!cells.length) return reject("Not on the board.");

    pending = pending.then(async () => {
      let data;
      try {
        data = await api(cfg.wordUrl, { word });
      } catch (e) {
        return reject(e.message);
      }
      if (data.ok) {
        found = data.found;
        score = data.score;
        restart(currentEl, "good");
        flashDice(data.path || cells, "good");
        floatPoints(data.points);
        restart(scoreEl, "bump");
        renderFound(word);
      } else if (data.code === "dup") {
        found = data.found;
        reject(data.reason, "dup");
      } else {
        reject(data.reason);
        if (data.game) showResult(data.game);
      }
    });
  };

  const endGame = async () => {
    if (finished() || ending) return;
    ending = true;
    clearSelection();
    clockEl.textContent = "0:00";
    timerFill.style.width = "0%";
    await pending.catch(() => {});
    try {
      showResult(await api(cfg.finishUrl, {}));
    } catch (e) {
      toast(e.message);
      ending = false;
    }
  };

  // ---------- Result ----------
  const showResult = (data) => {
    status = data.status;
    found = data.found;
    score = data.score;
    lastState = data;
    renderFound();
    boardEl.classList.add("over");
    clockEl.classList.remove("low");
    timerFill.classList.remove("low");
    clockEl.textContent = "0:00";
    timerFill.style.width = "0%";
    endBtn.textContent = "Results";

    const won = data.status === "won";
    document.getElementById("result-title").textContent = won ? "🎯 Target hit!" : "⏰ Time's up!";
    const best = found.slice().sort((a, b) => b.length - a.length || a.localeCompare(b))[0];
    const stats = [
      [data.score, "points"],
      [`${found.length}/${data.all_words.length}`, "words found"],
      [`${data.target}`, "target"],
      [best ? best.toUpperCase() : "–", "best word"],
    ];
    document.getElementById("result-stats").innerHTML = stats
      .map(([v, l]) => `<div><b>${v}</b><span>${l}</span></div>`).join("");

    const allEl = document.getElementById("all-words");
    allEl.innerHTML = "";
    const longest = data.all_words.reduce((m, w) => Math.max(m, w.length), 0);
    const groups = {};
    data.all_words.forEach((w) => (groups[w.length] = groups[w.length] || []).push(w));
    Object.keys(groups).map(Number).sort((a, b) => b - a).forEach((len) => {
      const g = document.createElement("div");
      g.className = "len-group";
      const got = groups[len].filter((w) => found.includes(w)).length;
      g.innerHTML = `<h4>${len} letters · ${got}/${groups[len].length}</h4>`;
      const list = document.createElement("div");
      list.className = "words";
      groups[len].sort().forEach((w) => {
        const el = document.createElement("span");
        el.className = "word " + (found.includes(w) ? "got" : "missed") + (len === longest ? " longest" : "");
        el.textContent = w;
        const sup = document.createElement("sup");
        sup.textContent = points(w);
        el.appendChild(sup);
        list.appendChild(el);
      });
      g.appendChild(list);
      allEl.appendChild(g);
    });
    modal.classList.remove("hidden");
  };

  // ---------- Pointer input (drag or tap) ----------
  const dieAt = (x, y) => {
    for (let i = 0; i < dice.length; i++) {
      const r = dice[i].getBoundingClientRect();
      const cx = r.left + r.width / 2, cy = r.top + r.height / 2;
      // Only the inner part of a die counts so diagonal drags don't clip neighbours
      if (Math.abs(x - cx) < r.width * 0.42 && Math.abs(y - cy) < r.height * 0.42) return i;
    }
    return null;
  };

  holderEl.addEventListener("pointerdown", (e) => {
    if (finished() || ending || e.button > 0) return;
    const i = dieAt(e.clientX, e.clientY);
    if (i === null) return;
    e.preventDefault();
    holderEl.setPointerCapture(e.pointerId);
    const last = path[path.length - 1];
    if (source === "tap" && i === last) {
      submit();
      return;
    }
    if (source === "tap" && adjacent(last, i) && !path.includes(i)) {
      path.push(i);
    } else if (source === "tap" && path.includes(i)) {
      path = path.slice(0, path.indexOf(i) + 1);
    } else {
      path = [i];
      typed = "";
    }
    source = "tap";
    dragging = true;
    moved = false;
    drawSelection();
  });

  holderEl.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const i = dieAt(e.clientX, e.clientY);
    if (i === null) return;
    const last = path[path.length - 1];
    if (i === last) return;
    if (path.length > 1 && i === path[path.length - 2]) {
      path.pop();
    } else if (adjacent(last, i) && !path.includes(i)) {
      path.push(i);
    } else {
      return;
    }
    moved = true;
    drawSelection();
  });

  const pointerEnd = () => {
    if (!dragging) return;
    dragging = false;
    if (moved && path.length > 1) submit();
  };
  holderEl.addEventListener("pointerup", pointerEnd);
  holderEl.addEventListener("pointercancel", pointerEnd);

  // ---------- Keyboard input ----------
  document.addEventListener("keydown", (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (!modal.classList.contains("hidden")) {
      if (e.key === "Escape") modal.classList.add("hidden");
      return;
    }
    if (finished() || ending) return;
    if (/^[a-zA-Z]$/.test(e.key)) {
      if (source !== "type") typed = "";
      if (typed.length < 16) typed += e.key.toLowerCase();
    } else if (e.key === "Backspace") {
      if (source !== "type") typed = "";
      typed = typed.slice(0, -1);
    } else if (e.key === "Enter") {
      e.preventDefault();
      submit();
      return;
    } else if (e.key === "Escape") {
      clearSelection();
      return;
    } else {
      return;
    }
    e.preventDefault();
    source = typed ? "type" : null;
    path = typed ? findPath(typed, true) || [] : [];
    drawSelection();
  });

  document.getElementById("submit").addEventListener("click", submit);
  document.getElementById("clear").addEventListener("click", clearSelection);
  endBtn.addEventListener("click", () => {
    if (finished()) {
      if (lastState) modal.classList.remove("hidden");
      return;
    }
    if (confirm("End the game now? Your score so far will count.")) endGame();
  });
  modal.querySelector(".modal-close").addEventListener("click", () => modal.classList.add("hidden"));
  modal.addEventListener("click", (e) => {
    if (e.target === modal) modal.classList.add("hidden");
  });
  window.addEventListener("resize", drawSelection);

  // ---------- Init ----------
  api(cfg.stateUrl).then((data) => {
    board = data.board;
    size = data.size;
    minLen = data.min_len;
    found = data.found;
    score = data.score;
    target = data.target;
    totalWords = data.total_words;
    totalSeconds = data.total_seconds;
    status = data.status;
    buildBoard();
    renderFound();
    if (finished()) {
      showResult(data);
    } else {
      deadline = performance.now() + data.seconds_left * 1000;
      tick();
      setInterval(tick, 250);
    }
  }).catch((e) => toast(e.message, 4000));
})();
