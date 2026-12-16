import os
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker, scoped_session
from config import Config

def _normalize_db_uri(uri: str) -> str:
    # Cloud providers often emit postgres://, which SQLAlchemy 2.0 rejects.
    if uri.startswith("postgres://"):
        return "postgresql://" + uri[len("postgres://"):]
    if uri.startswith("sqlite:///"):
        rel = uri[len("sqlite:///"):]
        if rel and not os.path.isabs(rel) and not (len(rel) >= 2 and rel[1] == ":"):
            abs_path = os.path.join(Config.BASE_DIR, rel)
            return f"sqlite:///{abs_path}"
    return uri


_db_uri = _normalize_db_uri(Config.DATABASE_URI)
_is_sqlite = _db_uri.startswith("sqlite")

engine_kwargs = {"pool_pre_ping": not _is_sqlite}
if _is_sqlite:
    engine_kwargs["connect_args"] = {"check_same_thread": False, "timeout": 15}

engine = create_engine(_db_uri, **engine_kwargs)
SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
SessionLocal = scoped_session(SessionFactory)
Base = declarative_base()

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

def init_db():
    import database.models
    Base.metadata.create_all(bind=engine)


