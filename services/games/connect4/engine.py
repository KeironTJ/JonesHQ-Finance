"""Connect Four rules and computer opponent.

The board is stored in game state as 7 strings (one per column, bottom-up) of "R"/"Y".
Rows exposed to the UI are counted from the top (0 = top row, 5 = bottom row).
The AI converts the board to bitboards (Pascal Pons' layout: 7 bits per column, the
7th bit being an always-empty sentinel) and runs a negamax search with alpha-beta.
"""
import random
import time

COLS = 7
ROWS = 6
PLAYER = "R"
COMPUTER = "Y"
LEVELS = ["easy", "medium", "hard"]

_H1 = ROWS + 1
_BOTTOM = sum(1 << (c * _H1) for c in range(COLS))
_BOARD = _BOTTOM * ((1 << ROWS) - 1)
_COLUMN = [((1 << ROWS) - 1) << (c * _H1) for c in range(COLS)]
_LOW_ROWS = _BOTTOM | (_BOTTOM << 1)
_NEAR_CENTRE = _COLUMN[2] | _COLUMN[4]
# Rows 1/3/5 and 2/4/6 counted from the bottom: zugzwang favours the first player's odd-row threats
_ODD_ROWS = _BOTTOM * 0b10101
_EVEN_ROWS = _BOTTOM * 0b101010
_CENTRE_ORDER = [3, 2, 4, 1, 5, 0, 6]
_WIN = 1000

# Search settings per level: (max depth, time budget in seconds or None)
SEARCH = {"medium": (4, None), "hard": (12, 0.9)}


# ---------- Rules on the simple list representation ----------

def new_board():
    return [""] * COLS


def legal_moves(cols):
    return [c for c in range(COLS) if len(cols[c]) < ROWS]


def is_full(cols):
    return all(len(col) >= ROWS for col in cols)


def drop(cols, column, piece):
    """Return (new_cols, row_from_top). Raises ValueError for an illegal move."""
    if not isinstance(column, int) or isinstance(column, bool) or not 0 <= column < COLS:
        raise ValueError("No such column")
    if len(cols[column]) >= ROWS:
        raise ValueError("That column is full")
    new = list(cols)
    new[column] = cols[column] + piece
    return new, ROWS - len(new[column])


def cell(cols, row, col):
    """Piece at (row_from_top, col) or None."""
    height = ROWS - 1 - row
    if 0 <= col < COLS and 0 <= height < len(cols[col]):
        return cols[col][height]
    return None


def winning_cells(cols, piece):
    """Return the [row, col] cells (rows from top) of a four-in-a-row for `piece`, or None."""
    for col in range(COLS):
        for row in range(ROWS):
            if cell(cols, row, col) != piece:
                continue
            for dr, dc in ((0, 1), (1, 0), (1, 1), (-1, 1)):
                line = [(row + i * dr, col + i * dc) for i in range(4)]
                if all(cell(cols, r, c) == piece for r, c in line):
                    # Include any extra stones continuing the same line
                    r, c = line[-1]
                    while cell(cols, r + dr, c + dc) == piece:
                        r, c = r + dr, c + dc
                        line.append((r, c))
                    return [[r, c] for r, c in line]
    return None


def to_grid(cols):
    """6x7 grid (rows from top) of "R"/"Y"/"" for rendering."""
    return [[cell(cols, r, c) or "" for c in range(COLS)] for r in range(ROWS)]


# ---------- Bitboards ----------

def _popcount(x):
    return bin(x).count("1")


def to_bitboards(cols, piece):
    """Return (stones of `piece`, mask of all stones, number of moves played)."""
    pos = mask = 0
    for c, col in enumerate(cols):
        for h, p in enumerate(col):
            bit = 1 << (c * _H1 + h)
            mask |= bit
            if p == piece:
                pos |= bit
    return pos, mask, _popcount(mask)


def _winning_positions(pos, mask):
    """Empty cells that would complete four-in-a-row for `pos`."""
    r = (pos << 1) & (pos << 2) & (pos << 3)
    for s in (_H1, _H1 - 1, _H1 + 1):
        p = (pos << s) & (pos << 2 * s)
        r |= p & (pos << 3 * s)
        r |= p & (pos >> s)
        p = (pos >> s) & (pos >> 2 * s)
        r |= p & (pos << s)
        r |= p & (pos >> 3 * s)
    return r & (_BOARD ^ mask)


def _possible(mask):
    return (mask + _BOTTOM) & _BOARD


def _evaluate(pos, mask, moves):
    """Heuristic score for the side to move: threats (open threes), their parity and centre control."""
    opp = pos ^ mask
    mine = _winning_positions(pos, mask)
    theirs = _winning_positions(opp, mask)
    score = 4 * (_popcount(mine) - _popcount(theirs))
    score += 3 * (_popcount(mine & _LOW_ROWS) - _popcount(theirs & _LOW_ROWS))
    mine_good, theirs_good = (_ODD_ROWS, _EVEN_ROWS) if moves % 2 == 0 else (_EVEN_ROWS, _ODD_ROWS)
    score += 5 * (_popcount(mine & mine_good) - _popcount(theirs & theirs_good))
    score += 2 * (_popcount(pos & _COLUMN[3]) - _popcount(opp & _COLUMN[3]))
    score += _popcount(pos & _NEAR_CENTRE) - _popcount(opp & _NEAR_CENTRE)
    return score


class _Timeout(Exception):
    pass


class _Searcher:
    EXACT, LOWER, UPPER = 0, 1, 2

    def __init__(self, deadline=None):
        self.tt = {}
        self.deadline = deadline
        self.nodes = 0

    def negamax(self, pos, mask, moves, depth, alpha, beta):
        self.nodes += 1
        if self.deadline and not self.nodes & 1023 and time.perf_counter() > self.deadline:
            raise _Timeout
        possible = _possible(mask)
        if _winning_positions(pos, mask) & possible:
            return _WIN - moves
        if moves >= COLS * ROWS - 1:
            return 0
        opp = pos ^ mask
        opp_wins = _winning_positions(opp, mask)
        forced = possible & opp_wins
        if forced:
            if forced & (forced - 1):
                return -(_WIN - moves - 1)
            candidates = forced
        else:
            # Never play directly beneath a cell where the opponent would win
            candidates = possible & ~(opp_wins >> 1)
        if not candidates:
            return -(_WIN - moves - 1)
        if depth <= 0:
            return _evaluate(pos, mask, moves)

        key = pos + mask
        entry = self.tt.get(key)
        alpha_orig = alpha
        if entry and entry[0] >= depth:
            _, flag, value = entry
            if flag == self.EXACT:
                return value
            if flag == self.LOWER:
                alpha = max(alpha, value)
            else:
                beta = min(beta, value)
            if alpha >= beta:
                return value

        ordered = []
        for c in _CENTRE_ORDER:
            bit = candidates & _COLUMN[c]
            if bit:
                ordered.append((_popcount(_winning_positions(pos | bit, mask)), bit))
        ordered.sort(key=lambda t: -t[0])

        best = -_WIN * 2
        for _, bit in ordered:
            value = -self.negamax(opp, mask | bit, moves + 1, depth - 1, -beta, -alpha)
            if value > best:
                best = value
                if value > alpha:
                    alpha = value
                    if alpha >= beta:
                        break

        flag = self.EXACT
        if best <= alpha_orig:
            flag = self.UPPER
        elif best >= beta:
            flag = self.LOWER
        self.tt[key] = (depth, flag, best)
        return best

    def root_scores(self, pos, mask, moves, depth, columns):
        """Score each root column; ties with the best are scored exactly so we can pick among them."""
        scores = {}
        best = -_WIN * 2
        opp = pos ^ mask
        for c in sorted(columns, key=_CENTRE_ORDER.index):
            bit = _possible(mask) & _COLUMN[c]
            value = -self.negamax(opp, mask | bit, moves + 1, depth - 1, -_WIN * 2, -(best - 1))
            scores[c] = value
            best = max(best, value)
        return scores


def immediate_wins(cols, piece):
    """Columns where `piece` would win right now."""
    pos, mask, _ = to_bitboards(cols, piece)
    wins = _winning_positions(pos, mask) & _possible(mask)
    return [c for c in range(COLS) if wins & _COLUMN[c]]


def choose_move(cols, piece, level, rng=None):
    """Pick a column for `piece` at the given AI level ("easy", "medium" or "hard")."""
    rng = rng or random
    legal = legal_moves(cols)
    if not legal:
        raise ValueError("Board is full")
    opponent = PLAYER if piece == COMPUTER else COMPUTER

    wins = immediate_wins(cols, piece)
    if level == "easy":
        if wins and rng.random() < 0.5:
            return rng.choice(wins)
        # Lean slightly towards the middle so easy games still look sensible
        weights = [1 + (3 - abs(3 - c)) * 0.5 for c in legal]
        return rng.choices(legal, weights=weights)[0]

    if wins:
        return rng.choice(wins)
    threats = immediate_wins(cols, opponent)
    if len(threats) == 1:
        return threats[0]

    max_depth, budget = SEARCH.get(level, SEARCH["medium"])
    pos, mask, moves = to_bitboards(cols, piece)
    searcher = _Searcher(time.perf_counter() + budget if budget else None)
    scores = {c: 0 for c in legal}
    # Iterative deepening when there is a time budget: keep the last fully searched depth
    for depth in range(2 if budget else max_depth, max_depth + 1):
        try:
            scores = searcher.root_scores(pos, mask, moves, depth, legal)
        except _Timeout:
            break
        if max(scores.values()) > _WIN - COLS * ROWS or depth >= COLS * ROWS - moves:
            break
    best = max(scores.values())
    return rng.choice([c for c, v in scores.items() if v == best])
