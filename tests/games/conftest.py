import pytest
from flask import g

from tests.games.helpers import sign_in


@pytest.fixture(autouse=True)
def clear_login_cache(app):
    g.pop('_login_user', None)
    yield
    g.pop('_login_user', None)


@pytest.fixture
def client(app):
    return app.test_client()


@pytest.fixture
def player_client(client):
    sign_in(client)
    return client
