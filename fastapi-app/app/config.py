import os

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "mysql+asyncmy://querylab:querylab_pass@localhost:3306/querylab_fastapi",
)

QUERYLAB_MODE = os.getenv("QUERYLAB_MODE", "debug")

POOL_SIZE = int(os.getenv("POOL_SIZE", "20"))
POOL_MAX_OVERFLOW = int(os.getenv("POOL_MAX_OVERFLOW", "0"))
POOL_RECYCLE = 1800
POOL_PRE_PING = True
POOL_TIMEOUT = int(os.getenv("POOL_TIMEOUT", "30"))
