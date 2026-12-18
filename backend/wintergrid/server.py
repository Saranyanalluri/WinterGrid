"""Local ASGI entry point and health contract."""
from typing import Literal

from pydantic import BaseModel


class Health(BaseModel):
    service: Literal["wintergrid"] = "wintergrid"
    status: Literal["ok"] = "ok"


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("wintergrid.api.http:app", host="127.0.0.1", port=8080, access_log=False)
