import asyncio
from pathlib import Path

from bloo.core.config import Config
from bloo.core.db import connect
from bloo.ingest.chunk import ChunkOptions, chunk_blocks
from bloo.parse import Format, parse


async def main() -> None:
    cfg = Config()
    pool = await connect(cfg.database_url)
    for path in sorted(Path("content/seed").glob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        doc = parse(path.read_bytes(), Format.MARKDOWN)
        chunks = chunk_blocks(doc.blocks, ChunkOptions())
        row = await pool.fetchrow(
            "select id, status from documents where title = $1 order by version desc limit 1",
            path.name,
        )
        if row is None:
            print(f"{path.name}: no row, python chunks={len(chunks)}")
            continue
        db_texts = [
            r["text"]
            for r in await pool.fetch(
                "select text from chunks where document_id = $1 order by ord", row["id"]
            )
        ]
        same = len(db_texts) == len(chunks) and all(
            a == b.text for a, b in zip(db_texts, chunks)
        )
        print(
            f"{path.name}: db={len(db_texts)} py={len(chunks)} exact={same} "
            f"blocks={len(doc.blocks)} status={row['status']}"
        )
        if not same:
            for index, (a, b) in enumerate(zip(db_texts, chunks)):
                if a != b.text:
                    print(f"  first diff at {index}")
                    print("  db:", repr(a[:160]))
                    print("  py:", repr(b.text[:160]))
                    break
    await pool.close()


asyncio.run(main())
