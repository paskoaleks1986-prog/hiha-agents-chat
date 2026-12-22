engine = create_engine(os.getenv("HANDOFF_DB", "sqlite:///handoff.db"))
Db = sessionmaker(engine, expire_on_commit=False)

if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def _fk_on(conn, _):
        conn.execute("PRAGMA foreign_keys=ON")