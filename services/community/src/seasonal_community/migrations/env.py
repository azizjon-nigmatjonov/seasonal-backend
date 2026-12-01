from seasonal_common.migrate import run_env
from seasonal_community.models import Base, database

run_env(database, Base.metadata)
