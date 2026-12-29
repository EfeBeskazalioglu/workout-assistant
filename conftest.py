import os

# Set before any test imports main. These win over .env, so the tests
# never depend on (or see) the real password.
os.environ["APP_PASSWORD"] = "test-password"
os.environ["DEMO_MODE"] = "false"
