import pytest
from helpers import run_async
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from scenarios import ALL

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("scenario", ALL, ids=lambda f: f.__name__)
def test_graph_on_postgres(dsn, scenario):
    async def run():
        async with AsyncPostgresSaver.from_conn_string(dsn) as cp:
            await cp.setup()
            await scenario(cp)
    run_async(run())
