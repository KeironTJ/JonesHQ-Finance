_GAME_LABELS = {
    'wordle': 'Wordle',
    'boggle': 'Boggle',
    'sudoku': 'Sudoku',
    'nonograms': 'Nonograms',
    'minesweeper': 'Minesweeper',
    'game2048': '2048',
    'memory': 'Memory Match',
    'snake': 'Snake',
    'tetris': 'Tetris',
    'connect4': 'Connect Four',
}


def register_blueprints(app):
    from . import boggle, connect4, game2048, memory, minesweeper, nonograms, snake, sudoku, tetris, wordle
    from .routes import bp
    from services.games.common import format_duration

    catalog = {}
    app.add_template_filter(format_duration, 'duration')
    app.register_blueprint(bp)
    for package in (wordle, boggle, sudoku, nonograms, minesweeper, game2048, memory, snake, tetris, connect4):
        game = package.GAME
        catalog[game.key] = game
        app.register_blueprint(package.bp)
    app.extensions['games_catalog'] = catalog


def settings_group(user):
    return {
        'label': 'Games', 'endpoint': 'games.settings',
        'pages': [{
            'label': 'Games settings', 'endpoint': 'games.settings',
            'values': {}, 'scope': 'household',
            'description': 'Games access and household rewards.',
        }],
    }


MODULE = {
    'key': 'games',
    'title': 'Games',
    'description': 'Play puzzles and arcade games, and compare scores on leaderboards.',
    'icon': 'bi-controller',
    'home_endpoint': 'games.index',
    'overview_label': 'Games library',
    'navigation_template': 'games/_navigation.html',
    'page_parents': {f'{key}.play': (f'{key}.lobby', label) for key, label in _GAME_LABELS.items()},
    'page_labels': {
        'games.leaderboard': 'Leaderboards',
        'games.stats': 'My stats',
        'games.settings': 'Games settings',
        **{f'{key}.lobby': label for key, label in _GAME_LABELS.items()},
        **{f'{key}.play': label for key, label in _GAME_LABELS.items()},
    },
    'status': 'available',
    'requires_household': True,
    'hide_without_access': True,
    'default_destination': True,
    'register_blueprints': register_blueprints,
    'settings_group': settings_group,
}
