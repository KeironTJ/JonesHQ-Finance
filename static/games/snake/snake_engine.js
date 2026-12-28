/* Deterministic Snake simulation. Must stay identical to services/games/snake/engine.py,
   because the server replays the recorded inputs to verify every score. */
(function (root) {
  const WIDTH = 20, HEIGHT = 20;
  const UP = 0, RIGHT = 1, DOWN = 2, LEFT = 3;
  const DELTAS = [[0, -1], [1, 0], [0, 1], [-1, 0]];

  function mulberry32(seed) {
    let a = seed >>> 0;
    return function () {
      a = (a + 0x6D2B79F5) | 0;
      let t = Math.imul(a ^ (a >>> 15), a | 1);
      t = (t + Math.imul(t ^ (t >>> 7), t | 61)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  }

  const key = (x, y) => y * WIDTH + x;

  class Game {
    constructor(seed) {
      this.rng = mulberry32(seed);
      this.snake = [[10, 10], [9, 10], [8, 10]]; // head first, [x, y]
      this.cells = new Set(this.snake.map(([x, y]) => key(x, y)));
      this.direction = RIGHT;
      this.tick = 0;
      this.apples = 0;
      this.alive = true;
      this.full = false;
      this.food = this.spawn();
    }

    spawn() {
      const free = WIDTH * HEIGHT - this.cells.size;
      if (free <= 0) return null;
      let k = Math.floor(this.rng() * free);
      for (let y = 0; y < HEIGHT; y++) {
        for (let x = 0; x < WIDTH; x++) {
          if (this.cells.has(key(x, y))) continue;
          if (k === 0) return [x, y];
          k--;
        }
      }
      return null;
    }

    canTurn(from, to) {
      return to !== from && (to + 2) % 4 !== from;
    }

    turn(direction) {
      if (!this.canTurn(this.direction, direction)) return false;
      this.direction = direction;
      return true;
    }

    step(direction) {
      if (!this.alive) return;
      if (direction !== undefined && direction !== null) this.turn(direction);
      const [dx, dy] = DELTAS[this.direction];
      const hx = this.snake[0][0] + dx, hy = this.snake[0][1] + dy;
      this.tick++;
      if (hx < 0 || hx >= WIDTH || hy < 0 || hy >= HEIGHT) {
        this.alive = false;
        return;
      }
      const grow = this.food !== null && hx === this.food[0] && hy === this.food[1];
      if (!grow) {
        const [tx, ty] = this.snake.pop();
        this.cells.delete(key(tx, ty));
      }
      if (this.cells.has(key(hx, hy))) {
        this.alive = false;
        return;
      }
      this.snake.unshift([hx, hy]);
      this.cells.add(key(hx, hy));
      if (grow) {
        this.apples++;
        this.food = this.spawn();
        if (this.food === null) {
          this.alive = false;
          this.full = true;
        }
      }
    }
  }

  const api = { WIDTH, HEIGHT, UP, RIGHT, DOWN, LEFT, DELTAS, mulberry32, Game };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  else root.SnakeEngine = api;
})(typeof window !== "undefined" ? window : this);
