import pytest

from extensions import db
from services.games.memory import engine
from models.games import GameSession
from tests.games.helpers import sign_in


def start(player_client, variant="4x4", mode="random"):
    res = player_client.post("/games/memory/start", data={"variant": variant, "mode": mode})
    assert res.status_code == 302
    return int(res.headers["Location"].rstrip("/").split("/")[-1])


def faces_of(app, sid):
    with app.app_context():
        return db.session.get(GameSession, sid).state["faces"]


def flip(player_client, sid, index):
    return player_client.post(f"/games/memory/api/{sid}/flip", json={"index": index})


def mismatch_pair(faces):
    return 0, next(i for i, f in enumerate(faces) if f != faces[0])


def test_themes_have_enough_unique_faces():
    for theme, faces in engine.THEMES.items():
        assert len(set(faces)) == len(faces) >= 18, theme


def test_daily_layout_is_shared_and_seeded(app, player_client):
    sid = start(player_client, "6x6", "daily")
    faces = faces_of(app, sid)
    assert len(faces) == 36 and all(faces.count(f) == 2 for f in faces)
    with app.app_context():
        day = db.session.get(GameSession, sid).puzzle_key
    from datetime import date
    assert engine.daily("6x6", date.fromisoformat(day))[1] == faces
    assert start(player_client, "6x6", "daily") == sid


def test_hidden_faces_never_leak(app, player_client):
    sid = start(player_client)
    faces = faces_of(app, sid)
    state = player_client.get(f"/games/memory/api/{sid}").get_json()
    assert state["faces"] == [None] * 16
    assert not any(f in str(state) for f in set(faces))

    a, b = mismatch_pair(faces)
    data = flip(player_client, sid, a).get_json()
    assert data["flip"]["face"] == faces[a]
    assert [i for i, f in enumerate(data["faces"]) if f] == [a]
    hidden = set(faces) - {faces[a]}
    assert not any(f in str(data) for f in hidden)


def test_flipping_open_or_matched_card_rejected(app, player_client):
    sid = start(player_client)
    faces = faces_of(app, sid)
    assert flip(player_client, sid, 0).status_code == 200
    assert flip(player_client, sid, 0).status_code == 400
    twin = next(i for i in range(1, 16) if faces[i] == faces[0])
    assert flip(player_client, sid, twin).get_json()["flip"]["result"] == "match"
    assert flip(player_client, sid, 0).status_code == 400
    assert flip(player_client, sid, twin).status_code == 400
    for bad in (-1, 16, "3", None, True):
        assert flip(player_client, sid, bad).status_code == 400


def test_mismatch_closes_cards(app, player_client):
    sid = start(player_client)
    faces = faces_of(app, sid)
    a, b = mismatch_pair(faces)
    flip(player_client, sid, a)
    data = flip(player_client, sid, b).get_json()
    assert data["flip"]["result"] == "mismatch"
    assert data["flip"]["pair_faces"] == [faces[a], faces[b]]
    assert data["faces"] == [None] * 16 and data["open"] is None and data["moves"] == 1

    c = next(i for i in range(16) if i not in (a, b))
    data = flip(player_client, sid, c).get_json()
    assert data["open"] == c
    assert [i for i, f in enumerate(data["faces"]) if f] == [c]
    # A closed card can be flipped again
    assert flip(player_client, sid, a).status_code == 200


def test_full_playthrough_wins(app, player_client):
    sid = start(player_client, "4x6")
    faces = faces_of(app, sid)
    a, b = mismatch_pair(faces)
    flip(player_client, sid, a)
    flip(player_client, sid, b)
    done = set()
    for i, face in enumerate(faces):
        if i in done:
            continue
        j = next(k for k in range(i + 1, len(faces)) if faces[k] == face)
        flip(player_client, sid, i)
        data = flip(player_client, sid, j).get_json()
        done |= {i, j}
    assert data["status"] == "won"
    assert data["moves"] == 13
    assert data["score"] == engine.score_for(12, 13, data["duration"])
    assert data["faces"] == faces
    with app.app_context():
        s = db.session.get(GameSession, sid)
        assert s.status == "won" and s.moves == 13 and s.score == 1200 - 15 - 2 * s.duration
    assert flip(player_client, sid, 0).status_code == 400
    board = player_client.get("/games/leaderboard?game=memory&variant=4x6&mode=random")
    assert board.status_code == 200 and b"alice" in board.data
    assert "13 moves".encode() in player_client.get("/games/stats").data
    # A new unlimited game starts after a finished one
    assert start(player_client, "4x6") != sid


def test_score_formula():
    assert engine.score_for(8, 8, 0) == 800
    assert engine.score_for(8, 10, 20) == 800 - 30 - 40
    assert engine.score_for(8, 200, 9999) == 80


def test_forfeit_unlimited_only(app, player_client):
    daily = start(player_client, "4x4", "daily")
    assert player_client.post(f"/games/memory/api/{daily}/forfeit").status_code == 400
    sid = start(player_client)
    data = player_client.post(f"/games/memory/api/{sid}/forfeit").get_json()
    assert data["status"] == "lost"


def test_pages_render(app, player_client):
    assert player_client.get("/games/memory/").status_code == 200
    sid = start(player_client)
    assert start(player_client) == sid  # resumes unfinished game
    assert player_client.get(f"/games/memory/play/{sid}").status_code == 200
    assert player_client.get("/games/leaderboard?game=memory").status_code == 200
    assert player_client.get("/games/stats").status_code == 200
    other = app.test_client()
    sign_in(other, "bob")
    assert other.get(f"/games/memory/api/{sid}").status_code == 404
    assert app.test_client().get("/games/memory/").status_code == 200
