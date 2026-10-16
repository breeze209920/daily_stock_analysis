from sqlalchemy import text

from src.storage import DatabaseManager


def fix():
    db = DatabaseManager.get_instance()
    session = db.get_session()
    
    # Check tables
    # analysis_history -> analysis_summary (JSON) -> rating
    
    try:
        # Since analysis_summary is a JSON string, we can do a simple string replace if it's stored as JSON
        # For sqlite, json_set can be used if json1 extension is loaded, or simple REPLACE
        
        # update analysis_history set analysis_summary = replace(analysis_summary, '"rating": "medium"', '"rating": "low"')
        result = session.execute(text("""
            UPDATE analysis_history 
            SET analysis_summary = REPLACE(analysis_summary, '"rating": "medium"', '"rating": "low"')
            WHERE analysis_summary LIKE '%"rating": "medium"%'
        """))
        print(f"analysis_history modified: {result.rowcount}")
        
        # Also there might be a "rating": "medium" in other fields?
        
        session.commit()
    except Exception as e:
        session.rollback()
        print(e)
    finally:
        session.close()

if __name__ == "__main__":
    fix()
