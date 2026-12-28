import re

import pytest
from flask import g

from extensions import db
from models.family import Family, HouseholdMembership
from models.games import GameSession
from models.rewards import RewardPointEntry
from tests.games.helpers import sign_in
from tests.games.test_wordle import answer_of, start


def test_revoked_games_grant_denies_every_games_route_even_without_csrf(app, client, monkeypatch):
    user = sign_in(client)
    user.get_active_household_membership().allowed_modules = ['household']
    db.session.commit()
    monkeypatch.setitem(app.config, 'WTF_CSRF_ENABLED', True)
    routes = [rule for rule in app.url_map.iter_rules() if rule.rule.startswith('/games')]
    assert len({rule.endpoint.split('.')[0] for rule in routes}) == 11
    for rule in routes:
        path = rule.rule.replace('<int:session_id>', '1')
        for method in rule.methods & {'GET', 'POST'}:
            assert client.open(path, method=method).status_code == 403, (method, path)
        if path.endswith('/'):
            assert client.get(path.rstrip('/')).status_code == 403

    user.get_active_household_membership().allowed_modules = ['games']
    db.session.commit()
    assert client.get('/games').status_code == 200
    assert client.post('/games/wordle/start', data={'length': 5}).status_code == 400


def test_games_starting_preference_respects_revocation(client):
    user = sign_in(client)
    user.preferences = {'default_workspace': 'games'}
    db.session.commit()
    assert client.get('/').location == '/games'
    user.get_active_household_membership().allowed_modules = []
    db.session.commit()
    assert client.get('/').location == '/central/'


def test_same_account_cannot_resume_or_read_game_from_another_selected_household(app, client):
    player = sign_in(client)
    original = player.family_id
    other = Family(name='Second household')
    db.session.add(other)
    db.session.flush()
    db.session.add(HouseholdMembership(user_id=player.id, family_id=other.id, allowed_modules=['games']))
    db.session.commit()

    sid = start(client, mode='daily')
    assert f'/games/wordle/play/{sid}'.encode() in client.get('/games').data
    assert client.post('/central/family/select', data={'family_id': other.id}).status_code == 302
    assert f'/games/wordle/play/{sid}'.encode() not in client.get('/games').data
    assert client.get(f'/games/wordle/api/{sid}').status_code == 404
    assert client.post(f'/games/wordle/api/{sid}/guess', json={'guess': 'crane'}).status_code == 404
    other_session = db.session.get(GameSession, start(client, mode='daily'))
    assert other_session.id != sid and other_session.family_id == other.id
    assert client.post('/central/family/select', data={'family_id': original}).status_code == 302
    assert start(client, mode='daily') == sid


def test_household_names_and_global_aggregates_have_separate_privacy(app, client):
    player = sign_in(client)
    player.get_active_household_membership().member_name = 'Local alias'
    other_client = app.test_client()
    foreign = sign_in(other_client, 'Cross-household name')
    for member, score in [(player, 12), (foreign, 941)]:
        session = GameSession(
            family_id=member.family_id, user_id=member.id, game='wordle', variant='5', mode='daily',
            state={'answer': 'very-private-state'},
        )
        session.finish(won=True, score=score)
        db.session.add(session)
    db.session.commit()
    g.pop('_login_user', None)
    household = client.get('/games/leaderboard?game=wordle').get_data(as_text=True)
    assert 'Local alias' in household
    assert 'Cross-household name' not in household and '>941<' not in household
    global_board = client.get('/games/leaderboard?game=wordle&scope=global').get_data(as_text=True)
    assert re.search(r'Player [0-9a-f]{12}', global_board)
    assert global_board.index('>941<') < global_board.index('>12<')
    assert all(text not in global_board for text in ('Cross-household name', 'Local alias', 'very-private-state'))
    assert '>941<' not in client.get('/games/stats').get_data(as_text=True)


def finish_wordle(app, client, length, mode='daily'):
    sid = start(client, length=length, mode=mode)
    response = client.post(f'/games/wordle/api/{sid}/guess', json={'guess': answer_of(app, sid)})
    assert response.status_code == 200 and response.json['status'] == 'won'
    return sid


def test_owner_enables_automatic_points_with_one_win_cap(app, client):
    user = sign_in(client)
    member = user.get_active_household_membership()
    member.role = 'admin'
    member.allowed_modules = ['household', 'games']
    member.rewards_participant = True
    db.session.commit()
    finish_wordle(app, client, 3)
    assert db.session.query(RewardPointEntry).count() == 0
    assert client.post('/games/settings/rewards', data={'points': '18'}).status_code == 302
    assert db.session.get(Family, member.family_id).game_reward_points == 0
    assert client.post('/games/settings/rewards', data={'points': '3'}).status_code == 302
    assert db.session.get(Family, member.family_id).game_reward_points == 3
    finish_wordle(app, client, 4, mode='random')
    assert db.session.query(RewardPointEntry).count() == 0
    sid = finish_wordle(app, client, 4)
    finish_wordle(app, client, 5)
    assert client.post(f'/games/wordle/api/{sid}/guess', json={'guess': answer_of(app, sid)}).status_code == 400
    entry = db.session.query(RewardPointEntry).one()
    assert (entry.kind, entry.points, entry.game_session_id, entry.family_id, entry.membership_id) == (
        'game', 3, sid, member.family_id, member.id,
    )
    assert b'Daily game reward' in client.get('/household/rewards/activity?type=games').data
    assert client.post('/games/settings/rewards', data={'points': '0'}).status_code == 302
    assert db.session.get(Family, member.family_id).game_reward_points == 0


@pytest.mark.parametrize('is_child', [False, True])
def test_only_eligible_participants_earn_and_non_owners_cannot_configure(app, client, is_child):
    player = sign_in(client)
    member = player.get_active_household_membership()
    member.allowed_modules = ['household', 'games']
    if is_child:
        player.account_type = 'child'
    household = db.session.get(Family, player.family_id)
    household.game_reward_points = 2
    db.session.commit()
    assert client.post('/games/settings/rewards', data={'points': '9'}).status_code == 403
    finish_wordle(app, client, 5)
    assert db.session.query(RewardPointEntry).count() == int(is_child)
