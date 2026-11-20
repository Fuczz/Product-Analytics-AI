import os
from sqlalchemy import create_engine

engine = create_engine(
    os.getenv("DATABASE_URL", "postgresql://analytics:analytics@localhost:5432/analytics"),
    pool_pre_ping=True,
)
