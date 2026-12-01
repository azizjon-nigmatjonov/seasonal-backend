.PHONY: install secrets dev test lint migrate server-env serve backup install-services

install:
	uv sync --all-packages

# Creates .env with random secrets. Never overwrites one that exists.
secrets:
	@test ! -f .env || (echo ".env already exists" && exit 1)
	@uv run python scripts/make_env.py

dev:
	uv run python scripts/dev.py

test:
	uv run pytest

lint:
	uv run ruff check . && uv run ruff format --check .

# make migrate s=content m="add column"
migrate:
	uv run python -m seasonal_common.migrate revision seasonal_$(s) "$(m)"

# ---- a real server on this computer ----
# make server-env SITE=https://your-site   (once)
server-env:
	uv run python scripts/make_server_env.py $(SITE)

serve:
	uv run python scripts/serve.py

backup:
	SEASONAL_ENV_FILE=.env.production uv run python scripts/backup.py

# Start at login: backend, agent, daily backup (macOS)
install-services:
	uv run python scripts/install_services.py
