from flask_sqlalchemy import SQLAlchemy
from datetime import datetime

db = SQLAlchemy()

class User(db.Model):
    __tablename__ = 'users'

    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.String(80), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

    # 一对多关系
    sleep_records = db.relationship(
        'SleepRecord',
        backref='user',
        lazy=True,
        cascade="all, delete-orphan"
    )

    def __repr__(self):
        return f"<User {self.user_id}>"



class SleepRecord(db.Model):
    __tablename__ = 'sleep_records'

    id = db.Column(db.Integer, primary_key=True)

    user_id = db.Column(
        db.Integer,
        db.ForeignKey('users.id'),
        nullable=False,
        index=True
    )

    record_time = db.Column(
        db.DateTime,
        nullable=False,
        index=True
    )

    sleep_state = db.Column(
        db.Integer,
        nullable=False
    )

    respiratory_rate = db.Column(
        db.Float,
        nullable=False
    )

    created_at = db.Column(
        db.DateTime,
        default=datetime.utcnow
    )

    __table_args__ = (
        db.Index('idx_user_time', 'user_id', 'record_time'),
    )

    def __repr__(self):
        return f"<SleepRecord user={self.user_id} time={self.record_time}>"