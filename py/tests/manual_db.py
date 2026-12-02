import asyncio

from bloo.core.config import Config
from bloo.core.db import connect, migrate


async def main() -> None:
    cfg = Config()
    pool = await connect(cfg.database_url)
    print("db ok, documents =", await pool.fetchval("select count(*) from documents"))
    await migrate(pool)
    print("migrations ok")
    await pool.close()


asyncio.run(main())
