import asyncio
from src.agent_core.managers.mongo_manager import get_mongo_manager

async def wipe():
    mongo = get_mongo_manager()
    await mongo.connect()
    result = await mongo.db.screening_prompts.delete_many({"is_system": True})
    print(f"Deleted {result.deleted_count} system prompts")

if __name__ == "__main__":
    asyncio.run(wipe())
