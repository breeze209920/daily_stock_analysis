"""Shared lazy accessors for the collector engines' Mongo/Milvus managers."""


class StorageBackendMixin:
    """Lazily initialize and cache the shared Mongo/Milvus managers."""

    _mongo_manager = None
    _milvus_manager = None

    async def _get_mongo(self):
        if self._mongo_manager is None:
            from src.agent_core.managers import mongo_manager

            if not mongo_manager.is_initialized:
                await mongo_manager.initialize()
            self._mongo_manager = mongo_manager
        return self._mongo_manager

    async def _get_milvus(self):
        if self._milvus_manager is None:
            from src.agent_core.managers import milvus_manager

            if not milvus_manager.is_initialized:
                await milvus_manager.initialize()
            self._milvus_manager = milvus_manager
        return self._milvus_manager
