import asyncio

from src.agent_core.managers.mongo_manager import get_mongo_manager


async def fix_medium_rating():
    mongo = get_mongo_manager()
    await mongo.initialize()
    db = mongo.db
    if db is None:
        print("Database not connected")
        return
    
    # 1. stock_value_assessments
    result = await db.stock_value_assessments.update_many(
        {"rating": "medium"},
        {"$set": {"rating": "low", "decision": "avoid"}}
    )
    print(f"stock_value_assessments: matched {result.matched_count}, modified {result.modified_count}")
    
    # 2. analysis_history
    result2 = await db.analysis_history.update_many(
        {"analysis_summary.rating": "medium"},
        {"$set": {"analysis_summary.rating": "low"}}
    )
    print(f"analysis_history: matched {result2.matched_count}, modified {result2.modified_count}")
    
if __name__ == "__main__":
    asyncio.run(fix_medium_rating())
