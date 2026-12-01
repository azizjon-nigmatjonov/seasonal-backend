from seasonal_common.migrate import run_env
from seasonal_content.models import Base, database

run_env(database, Base.metadata)
