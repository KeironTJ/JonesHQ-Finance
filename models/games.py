from datetime import datetime, timezone

from extensions import db


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


class GameSession(db.Model):
    __tablename__ = 'game_sessions'
    __table_args__ = (
        db.UniqueConstraint(
            'family_id', 'user_id', 'game', 'variant', 'mode', 'puzzle_key', name='uq_game_daily_puzzle',
        ),
        db.CheckConstraint("status IN ('in_progress', 'won', 'lost')", name='ck_game_session_status'),
        db.Index('ix_game_leaderboard', 'game', 'variant', 'mode', 'status'),
    )

    IN_PROGRESS = 'in_progress'
    WON = 'won'
    LOST = 'lost'

    id = db.Column(db.Integer, primary_key=True)
    family_id = db.Column(db.Integer, db.ForeignKey('families.id'), nullable=False, index=True)
    user_id = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=False, index=True)
    game = db.Column(db.String(32), nullable=False)
    variant = db.Column(db.String(32), nullable=False)
    mode = db.Column(db.String(16), nullable=False)
    puzzle_key = db.Column(db.String(32))
    state = db.Column(db.JSON, nullable=False, default=dict)
    status = db.Column(db.String(16), nullable=False, default=IN_PROGRESS)
    moves = db.Column(db.Integer, nullable=False, default=0)
    score = db.Column(db.Integer, nullable=False, default=0)
    duration = db.Column(db.Integer)
    started_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)
    finished_at = db.Column(db.DateTime)
    revision = db.Column(db.Integer, nullable=False)
    __mapper_args__ = {'version_id_col': revision}

    @property
    def finished(self):
        return self.status != self.IN_PROGRESS

    def finish(self, won, score=0, duration=None):
        self.status = self.WON if won else self.LOST
        self.score = score
        if duration is not None:
            self.duration = duration
        self.finished_at = utcnow()
