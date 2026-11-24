"""Generation smoke entry point; deterministic project-edit regression suite."""
import asyncio

from check_generation_quality import main

if __name__ == "__main__":
    asyncio.run(main())
