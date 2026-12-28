"""Boggle rules: dice, board shaking, dictionary, solver and scoring.

The dictionary is the ENABLE list shipped with Wordle (hub/games/wordle/data/valid_N.txt,
read-only), which only covers 3 to 8 letter words, so longer words can't be played.
"""
import hashlib
import random
from functools import lru_cache
from pathlib import Path

WORDLE_DATA = Path(__file__).resolve().parent.parent / "wordle" / "data"
DICT_LENGTHS = range(3, 9)
MAX_WORD_LEN = 8
GAME_SECONDS = 180
GRACE_SECONDS = 2
DAILY_SALT = "game-hub-boggle"

# Classic Boggle (16 dice) and Big Boggle (25 dice). "Q" is the "Qu" face.
DICE = {
    4: [
        "AAEEGN", "ABBJOO", "ACHOPS", "AFFKPS", "AOOTTW", "CIMOTU", "DEILRX", "DELRVY",
        "DISTTY", "EEGHNW", "EEINSU", "EHRTVW", "EIOSST", "ELRTTY", "HIMNUQ", "HLNNRZ",
    ],
    5: [
        "AAAFRS", "AAEEEE", "AAFIRS", "ADENNN", "AEEEEM", "AEEGMU", "AEGMNN", "AFIRSY",
        "BJKQXZ", "CCNSTW", "CEIILT", "CEILPT", "CEIPST", "DDLNOR", "DHHLOR", "DHHNOT",
        "DHLNOR", "EIIITT", "EMOTTT", "ENSSSU", "FIPRSY", "GORRVW", "HIPRRY", "NOOTUW", "OOOTTU",
    ],
}
SIZES = tuple(DICE)
# Big Boggle traditionally disallows 3-letter words
MIN_LENGTH = {4: 3, 5: 4}
# Re-shake boards that offer too little to find
MIN_WORDS = {4: 40, 5: 80}
# Points needed to "hit the target" (a won game): 10% of what the board offers,
# clamped per size so rich boards stay reachable in three minutes
TARGET_SHARE = 0.10
TARGET_RANGE = {4: (10, 30), 5: (15, 45)}

POINTS = {3: 1, 4: 1, 5: 2, 6: 3, 7: 5}


def points_for(word):
    """Classic scoring by letter count ("Qu" counts as two letters)."""
    if len(word) < 3:
        return 0
    return POINTS.get(len(word), 11)


def target_for(size, total_points):
    low, high = TARGET_RANGE[size]
    return min(high, max(low, round(total_points * TARGET_SHARE)))


@lru_cache(maxsize=None)
def words_of_length(length):
    return frozenset((WORDLE_DATA / f"valid_{length}.txt").read_text().split())


@lru_cache(maxsize=None)
def dictionary(min_len):
    words = set()
    for n in DICT_LENGTHS:
        if n >= min_len:
            words |= words_of_length(n)
    return frozenset(words)


@lru_cache(maxsize=None)
def prefixes(min_len):
    return frozenset(w[:i] for w in dictionary(min_len) for i in range(1, len(w) + 1))


@lru_cache(maxsize=None)
def neighbors(size):
    result = []
    for i in range(size * size):
        r, c = divmod(i, size)
        result.append(tuple(
            (r + dr) * size + (c + dc)
            for dr in (-1, 0, 1) for dc in (-1, 0, 1)
            if (dr or dc) and 0 <= r + dr < size and 0 <= c + dc < size
        ))
    return tuple(result)


def board_size(board):
    return int(round(len(board) ** 0.5))


def shake(size, rng):
    """Roll the dice into a board: a list of lowercase faces ("qu" for the Q die)."""
    dice = list(DICE[size])
    rng.shuffle(dice)
    faces = [rng.choice(die) for die in dice]
    return ["qu" if f == "Q" else f.lower() for f in faces]


@lru_cache(maxsize=256)
def _solve(board, min_len):
    adj = neighbors(board_size(board))
    words, pre = dictionary(min_len), prefixes(min_len)
    found = set()

    def dfs(i, word, used):
        word += board[i]
        if word not in pre:
            return
        if len(word) >= min_len and word in words:
            found.add(word)
        used.add(i)
        for j in adj[i]:
            if j not in used:
                dfs(j, word, used)
        used.discard(i)

    for i in range(len(board)):
        dfs(i, "", set())
    return tuple(sorted(found, key=lambda w: (-len(w), w)))


def solve(board, min_len):
    """All dictionary words on the board, longest first."""
    return _solve(tuple(board), min_len)


def find_path(board, word):
    """Return the cell indices spelling `word` (adjacent, no cell reused), or None."""
    if not word:
        return None
    adj = neighbors(board_size(board))

    def dfs(i, pos, path):
        face = board[i]
        if not word.startswith(face, pos):
            return None
        path.append(i)
        pos += len(face)
        if pos == len(word):
            return list(path)
        for j in adj[i]:
            if j not in path:
                found = dfs(j, pos, path)
                if found:
                    return found
        path.pop()
        return None

    for i in range(len(board)):
        path = dfs(i, 0, [])
        if path:
            return path
    return None


def new_board(size, rng):
    min_len = MIN_LENGTH[size]
    board = None
    for _ in range(200):
        board = shake(size, rng)
        if len(solve(board, min_len)) >= MIN_WORDS[size]:
            break
    return board


def random_board(size):
    return new_board(size, random.Random())


def daily_board(size, day):
    digest = hashlib.sha256(f"{DAILY_SALT}:{day.isoformat()}:{size}".encode()).hexdigest()
    return new_board(size, random.Random(int(digest, 16)))
