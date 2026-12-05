import asyncio
import math

from bloo.core.config import Config
from bloo.rag.embed import build


async def main() -> None:
    cfg = Config()
    embedder = build(cfg)
    print("embedder", embedder.name(), embedder.dim())
    vectors = await embedder.embed_documents(["The hostel fee is 48000 per semester."])
    print("len", len(vectors[0]), "norm", math.sqrt(sum(v * v for v in vectors[0])))
    query = await embedder.embed_query("hostel fee")
    print("query len", len(query), "first", query[:3])


asyncio.run(main())
