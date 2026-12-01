from __future__ import annotations


class FakeVectorStore:
    def __init__(self) -> None:
        self.healthy = True

    async def ping(self) -> None:
        if not self.healthy:
            raise ConnectionError("fake vector store is down")

    async def close(self) -> None:
        return None
