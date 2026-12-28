import hashlib
import random
from functools import lru_cache
from pathlib import Path

DATA_DIR = Path(__file__).parent / "data"
LENGTHS = range(2, 9)
MAX_GUESSES = 6
DAILY_SALT = "game-hub-wordle"

CORRECT, PRESENT, ABSENT = "correct", "present", "absent"


@lru_cache(maxsize=None)
def valid_words(length):
    return frozenset((DATA_DIR / f"valid_{length}.txt").read_text().split())


@lru_cache(maxsize=None)
def answer_words(length):
    return tuple((DATA_DIR / f"answers_{length}.txt").read_text().split())


def is_valid_guess(word, length):
    return len(word) == length and word.isalpha() and (word in valid_words(length) or word in answer_words(length))


def random_answer(length):
    return random.choice(answer_words(length))


def daily_answer(length, day):
    answers = answer_words(length)
    digest = hashlib.sha256(f"{DAILY_SALT}:{day.isoformat()}:{length}".encode()).hexdigest()
    return answers[int(digest, 16) % len(answers)]


def score_guess(answer, guess):
    """Wordle scoring: greens first, then yellows only while unmatched copies of the letter remain."""
    result = [ABSENT] * len(answer)
    remaining = {}
    for i, (a, g) in enumerate(zip(answer, guess)):
        if a == g:
            result[i] = CORRECT
        else:
            remaining[a] = remaining.get(a, 0) + 1
    for i, g in enumerate(guess):
        if result[i] != CORRECT and remaining.get(g, 0) > 0:
            result[i] = PRESENT
            remaining[g] -= 1
    return result


def points_for(length, guesses_used):
    return (MAX_GUESSES + 1 - guesses_used) * length * 10
