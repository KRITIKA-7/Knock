from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import declarative_base, sessionmaker
from backend.app.config import settings

engine = create_engine(
    settings.database_url,
    connect_args={"check_same_thread": False, "timeout": 30} if "sqlite" in settings.database_url else {},
)


@event.listens_for(engine, "connect")
def _enable_sqlite_fk(dbapi_connection, connection_record):
    if "sqlite" in settings.database_url:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA secure_delete=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=30000")
        cursor.close()


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def init_db() -> None:
    import backend.app.models  # noqa: F401
    Base.metadata.create_all(bind=engine)
    if "sqlite" in settings.database_url:
        with engine.begin() as conn:
            cols = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(candidates)")).fetchall()
            }
            if cols and "candidate_confirmed_emails" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE candidates ADD COLUMN candidate_confirmed_emails JSON NOT NULL DEFAULT '[]'"
                    )
                )
            if cols and "interest_domains" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE candidates ADD COLUMN interest_domains JSON NOT NULL DEFAULT '[]'"
                    )
                )
            if cols and "tag_correction_count" not in cols:
                conn.execute(
                    text(
                        "ALTER TABLE candidates ADD COLUMN tag_correction_count INTEGER NOT NULL DEFAULT 0"
                    )
                )
            dispute_cols = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(disputes)")).fetchall()
            }
            if dispute_cols and "regeneration_count" not in dispute_cols:
                conn.execute(
                    text(
                        "ALTER TABLE disputes ADD COLUMN regeneration_count INTEGER NOT NULL DEFAULT 0"
                    )
                )
            if dispute_cols and "question_history" not in dispute_cols:
                conn.execute(
                    text(
                        "ALTER TABLE disputes ADD COLUMN question_history JSON NOT NULL DEFAULT '[]'"
                    )
                )
            unlock_cols = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(unlocks)")).fetchall()
            }
            if unlock_cols and "session_id" not in unlock_cols:
                conn.execute(text("ALTER TABLE unlocks ADD COLUMN session_id VARCHAR(36)"))
            session_cols = {
                row[1]
                for row in conn.execute(text("PRAGMA table_info(test_sessions)")).fetchall()
            }
            if session_cols and "proof_preview_digest" not in session_cols:
                conn.execute(
                    text("ALTER TABLE test_sessions ADD COLUMN proof_preview_digest VARCHAR(64)")
                )


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
