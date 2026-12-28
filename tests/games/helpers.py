from extensions import db
from models.family import Family, HouseholdMembership
from models.users import User
from tests.auth_helpers import login_client


def sign_in(client, name='alice', *, family=None):
    if family is None:
        family = Family(name=f'{name} household')
        db.session.add(family)
        db.session.flush()
    user = User(name=name, email=f'{name}@games.example', family_id=family.id, password_hash='unused')
    db.session.add(user)
    db.session.flush()
    membership = db.session.query(HouseholdMembership).filter_by(user_id=user.id, family_id=family.id).one()
    membership.allowed_modules = ['games']
    membership.member_name = name
    db.session.commit()
    login_client(client, user.id)
    return user
