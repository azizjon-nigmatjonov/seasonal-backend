import os

# Before any service reads its settings.
os.environ.update(
    ENV="test",
    JWT_SECRET="test-secret-test-secret-test-secret-1",
    INTERNAL_TOKEN="test-internal-token-123",
    AGENT_TOKEN="test-agent-token-12345",
    EMAIL_BACKEND="console",
    SCHEDULER_ENABLED="false",
)
