import asyncio
import math

from bloo.core.config import Config
from bloo.core.db import connect
from bloo.rag.embed import build


def cosine(a, b):
    return sum(x * y for x, y in zip(a, b)) / (
        math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    )


async def main() -> None:
    cfg = Config()
    pool = await connect(cfg.database_url)
    embedder = build(cfg)
    rows = await pool.fetch(
        "select id, text, embedding::text as vec from chunks where embedding is not null limit 5"
    )
    for row in rows:
        stored = [float(x) for x in row["vec"].strip("[]").split(",")]
        fresh = (await embedder.embed_documents([row["text"]]))[0]
        print(row["id"], "cosine", round(cosine(stored, fresh), 6))
    await pool.close()


asyncio.run(main())
