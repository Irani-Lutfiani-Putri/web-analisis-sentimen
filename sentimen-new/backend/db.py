import os
from datetime import datetime, timezone
from pathlib import Path

from alembic import command
from alembic.config import Config
from dotenv import load_dotenv
from sqlalchemy import JSON, ForeignKey, URL, create_engine, event
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

ROOT = Path(__file__).resolve().parent.parent


def load_settings():
    load_dotenv(ROOT / '.env')


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


class Base(DeclarativeBase):
    pass


class Dataset(Base):
    __tablename__ = 'datasets'
    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str] = mapped_column(index=True)
    name: Mapped[str]
    source: Mapped[str]
    status: Mapped[str]
    rejected: Mapped[int] = mapped_column(default=0)
    video_id: Mapped[str | None]
    fetched_at: Mapped[str | None]
    created_at: Mapped[str] = mapped_column(default=now)


class Comment(Base):
    __tablename__ = 'comments'
    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey('datasets.id'), index=True)
    text: Mapped[str]
    cleaned: Mapped[str | None]
    label: Mapped[str | None]
    youtube_id: Mapped[str | None]
    manual_excluded: Mapped[bool] = mapped_column(default=False)
    reason: Mapped[str | None]
    needs_review: Mapped[bool] = mapped_column(default=False)

    @property
    def excluded(self):
        return self.manual_excluded or self.reason is not None


class Run(Base):
    __tablename__ = 'runs'
    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str] = mapped_column(index=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey('datasets.id'))
    kind: Mapped[str]
    artifact: Mapped[str | None]
    result: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[str] = mapped_column(default=now)


class Prediction(Base):
    __tablename__ = 'predictions'
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey('runs.id'), index=True)
    text: Mapped[str]
    actual: Mapped[str | None]
    predicted: Mapped[str]


class Job(Base):
    __tablename__ = 'jobs'
    id: Mapped[int] = mapped_column(primary_key=True)
    owner: Mapped[str] = mapped_column(index=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey('datasets.id'), index=True)
    kind: Mapped[str]
    status: Mapped[str] = mapped_column(default='queued', index=True)
    params: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None]
    run_id: Mapped[int | None] = mapped_column(ForeignKey('runs.id'))
    created_at: Mapped[str] = mapped_column(default=now)


class Store:
    def __init__(self, data_dir=None):
        load_settings()
        self.directory = Path(data_dir or os.getenv('DATA_DIR') or ROOT / 'data').expanduser()
        if not self.directory.is_absolute():
            self.directory = ROOT / self.directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(URL.create('sqlite', database=str(self.directory / 'backend.sqlite3')))
        self.session = sessionmaker(self.engine)

        @event.listens_for(self.engine, 'connect')
        def configure(conn, _):
            conn.execute('PRAGMA foreign_keys=ON')
            conn.execute('PRAGMA busy_timeout=10000')

    def migrate(self):
        config = Config()
        config.set_main_option('script_location', str(Path(__file__).parent / 'migrations'))
        with self.engine.connect() as connection:
            config.attributes['connection'] = connection
            command.upgrade(config, 'head')
