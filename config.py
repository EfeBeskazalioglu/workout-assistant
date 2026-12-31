from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field, SecretStr, model_validator

class Settings(BaseSettings):
    llm_api_key: SecretStr
    llm_model: str
    coach_model: str | None = None  # the chat; LLM_MODEL when not set
    llm_base_url: str
    database_url: str
    timeout: float = Field(default=15)
    app_password: SecretStr | None = None
    demo_mode: bool = False
    # Embeddings for the coach's sources (Workers AI)
    cloudflare_account_id: str | None = None
    cloudflare_api_token: SecretStr | None = None
    model_config = SettingsConfigDict(env_file=".env", env_ignore_empty=True)

    @model_validator(mode="after")
    def password_required_unless_demo(self):
        # Fail at startup rather than run open to everyone by mistake
        if not self.demo_mode and not (self.app_password and self.app_password.get_secret_value()):
            raise ValueError("APP_PASSWORD is required unless DEMO_MODE=true")
        return self

settings = Settings()