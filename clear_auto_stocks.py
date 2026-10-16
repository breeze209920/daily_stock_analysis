from sqlalchemy import delete

from src.storage import DatabaseManager, LockedStock, TrackedPrediction


def clear_auto_stocks():
    db = DatabaseManager.get_instance()
    with db.get_session() as session:
        # Delete shadow locked stocks
        res1 = session.execute(
            delete(LockedStock).where(LockedStock.priority == "SHADOW")
        )
        print(f"Deleted {res1.rowcount} SHADOW locked stocks.")
        
        # Delete all tracked predictions
        res2 = session.execute(
            delete(TrackedPrediction)
        )
        print(f"Deleted {res2.rowcount} TrackedPredictions.")
        
        session.commit()

if __name__ == "__main__":
    clear_auto_stocks()
