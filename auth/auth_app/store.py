"""User storage (SQLAlchemy). Works on SQLite for local runs and on Postgres in Docker."""

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import DateTime, String, create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


class Base(DeclarativeBase):
    pass


class UserRow(Base):
    __tablename__ = "auth_users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    username: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    display_name: Mapped[str] = mapped_column(String(64))
    password_hash: Mapped[str] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


@dataclass(frozen=True)
class User:
    id: str
    username: str
    display_name: str
    password_hash: str


class UsernameTaken(Exception):
    pass


def _to_user(row: UserRow) -> User:
    return User(row.id, row.username, row.display_name, row.password_hash)


class UserStore:
    def __init__(self, database_url: str):
        self.engine: Engine = create_engine(database_url, pool_pre_ping=True)
        self._session = sessionmaker(self.engine, expire_on_commit=False)

    def create_tables(self) -> None:
        Base.metadata.create_all(self.engine)

    def close(self) -> None:
        self.engine.dispose()

    def create_user(self, username: str, display_name: str, password_hash: str) -> User:
        row = UserRow(
            id=str(uuid.uuid4()),
            username=username,
            display_name=display_name,
            password_hash=password_hash,
            created_at=datetime.now(timezone.utc),
        )
        with self._session() as session:
            session.add(row)
            try:
                session.commit()
            except IntegrityError as error:  # the unique index also covers two registrations racing
                session.rollback()
                raise UsernameTaken(username) from error
        return _to_user(row)

    def get_by_username(self, username: str) -> User | None:
        return self._first(select(UserRow).where(UserRow.username == username))

    def get_by_id(self, user_id: str) -> User | None:
        return self._first(select(UserRow).where(UserRow.id == user_id))

    def _first(self, statement) -> User | None:
        with self._session() as session:
            row = session.execute(statement).scalar_one_or_none()
            return _to_user(row) if row else None
