from src.storage import DatabaseManager, LockedStock, TrackedPrediction
from sqlalchemy import delete

def clear_all():
    db = DatabaseManager.get_instance()
    with db.get_session() as session:
        # Delete ALL locked stocks
        res1 = session.execute(delete(LockedStock))
        print(f"Deleted {res1.rowcount} LockedStock records.")
        
        # Delete ALL tracked predictions
        res2 = session.execute(delete(TrackedPrediction))
        print(f"Deleted {res2.rowcount} TrackedPrediction records.")
        
        session.commit()

if __name__ == "__main__":
    clear_all()
