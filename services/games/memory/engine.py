"""Memory Match: card layouts and scoring. Layouts are kept server-side only."""
import random

# variant -> (rows, cols)
VARIANTS = {"4x4": (4, 4), "4x6": (4, 6), "6x6": (6, 6)}

THEMES = {
    "Animals": "🐶 🐱 🐭 🐹 🐰 🦊 🐻 🐼 🐨 🐯 🦁 🐮 🐷 🐸 🐵 🐔 🐧 🦉 🦄 🐙 🦋 🐢".split(),
    "Food": "🍎 🍌 🍇 🍓 🍒 🍍 🥝 🍉 🍑 🥑 🌽 🥕 🍕 🍔 🌮 🍩 🍪 🧁 🍿 🥨 🍣 🧀".split(),
    "Space": "🚀 🛸 🌍 🌙 ⭐ ☄️ 🪐 🌞 👽 🛰️ 🌌 🔭 👨‍🚀 🌠 🌑 🌈 ⚡ 🔥 💫 🌋 🧑‍🔬 🤖".split(),
    "Sports": "⚽ 🏀 🏈 ⚾ 🎾 🏐 🏉 🎱 🏓 🏸 🥊 ⛳ 🏹 🎣 🛹 ⛸️ 🥌 🎿 🏆 🥇 🚴 🏄".split(),
    "Nature": "🌸 🌻 🌹 🌷 🌵 🌴 🍀 🍁 🍄 🌾 🌲 🌊 ❄️ 🌪️ 🐚 🪨 🌺 🪷 🌼 🍂 🌿 🪵".split(),
}

PAIR_POINTS = 100
EXTRA_MOVE_PENALTY = 15
SECOND_PENALTY = 2
MIN_POINTS_PER_PAIR = 10


def pairs_for(variant):
    rows, cols = VARIANTS[variant]
    return rows * cols // 2


def make_layout(variant, rng=None):
    """Return (theme_name, faces) where faces is a shuffled list holding each emoji twice."""
    rng = rng or random.Random()
    theme = rng.choice(sorted(THEMES))
    faces = rng.sample(THEMES[theme], pairs_for(variant)) * 2
    rng.shuffle(faces)
    return theme, faces


def daily(variant, day):
    return make_layout(variant, random.Random(f"memory:{day.isoformat()}:{variant}"))


def score_for(pairs, moves, seconds):
    """Each pair is worth 100; every move beyond the perfect `pairs` costs 15 and every second costs 2.
    A cleared board always earns at least 10 points per pair."""
    raw = pairs * PAIR_POINTS - max(0, moves - pairs) * EXTRA_MOVE_PENALTY - int(seconds) * SECOND_PENALTY
    return max(pairs * MIN_POINTS_PER_PAIR, raw)
