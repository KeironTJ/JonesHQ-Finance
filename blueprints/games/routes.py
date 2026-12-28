from flask import Blueprint, current_app, flash, redirect, render_template, request, url_for
from flask_login import login_required
from sqlalchemy.exc import SQLAlchemyError

from extensions import db
from services.games.game_reward_service import GameRewardService
from services.games.game_service import GameService
from utils.reauth import recent_auth_required


bp = Blueprint('games', __name__, url_prefix='/games')


def _catalog():
    return current_app.extensions['games_catalog']


@bp.route('', strict_slashes=False)
@login_required
def index():
    games = _catalog().values()
    category = request.args.get('category', '')
    search = request.args.get('q', '').strip()
    return render_template(
        'games/index.html', games=[
            game for game in games if (not category or game.category == category)
            and search.casefold() in f'{game.name} {game.description}'.casefold()
        ], categories=sorted({game.category for game in games}), category=category, search=search,
        in_progress=GameService.in_progress(), catalog=_catalog(),
    )


@bp.route('/leaderboard')
@login_required
def leaderboard():
    catalog = _catalog()
    game = catalog.get(request.args.get('game')) or next(iter(catalog.values()), None)
    variant = request.args.get('variant')
    mode = request.args.get('mode')
    period = request.args.get('period')
    if period not in ('all', 'week', 'today'):
        period = 'all'
    scope = 'global' if request.args.get('scope') == 'global' else 'household'
    rows = []
    if game:
        variant = variant if variant in dict(game.variants) else game.default_variant or game.variants[0][0]
        mode = mode if mode in dict(game.modes) else game.modes[0][0]
        rows = GameService.leaderboard(game, variant, mode, period, scope)
    return render_template(
        'games/leaderboard.html', catalog=catalog, game=game, variant=variant, mode=mode,
        period=period, scope=scope, rows=rows,
    )


@bp.route('/stats')
@login_required
def stats():
    return render_template(
        'games/stats.html', catalog=_catalog(), rows=GameService.stats(), recent=GameService.recent_games(),
    )


@bp.route('/settings')
@login_required
def settings():
    return render_template('games/settings.html', points=GameRewardService.points_setting())


@bp.route('/settings/rewards', methods=['POST'])
@login_required
@recent_auth_required
def update_rewards():
    try:
        GameRewardService.update_settings(request.form)
    except ValueError as error:
        db.session.rollback()
        flash(str(error), 'danger')
    except SQLAlchemyError:
        db.session.rollback()
        current_app.logger.exception('Unable to update household game rewards')
        flash('Unable to update game rewards. No changes were saved.', 'danger')
    else:
        flash('Game rewards updated.', 'success')
    return redirect(url_for('games.settings'))
