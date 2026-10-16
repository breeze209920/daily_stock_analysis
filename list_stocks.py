from src.storage import DatabaseManager, LockedStock

db = DatabaseManager.get_instance()
with db.get_session() as session:
    stocks = session.query(LockedStock).all()
    for s in stocks:
        print(f"ID: {s.id}, Code: {s.code}, Priority: {s.priority}, Value_level: {s.value_level}")
