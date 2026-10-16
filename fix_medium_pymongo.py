from pymongo import MongoClient


def fix():
    client = MongoClient("mongodb://localhost:27017/")
    db = client["daily_stock_analysis"]
    
    result = db.stock_value_assessments.update_many(
        {"rating": "medium"},
        {"$set": {"rating": "low", "decision": "avoid"}}
    )
    print(f"stock_value_assessments: matched {result.matched_count}, modified {result.modified_count}")
    
    result2 = db.analysis_history.update_many(
        {"analysis_summary.rating": "medium"},
        {"$set": {"analysis_summary.rating": "low"}}
    )
    print(f"analysis_history: matched {result2.matched_count}, modified {result2.modified_count}")

if __name__ == "__main__":
    fix()
