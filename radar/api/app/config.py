from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    bot_token: str
    database_url: str
    redis_url: str
    jwt_secret: str
    reservoir_api_key: str = ""
    ingest_key: str = ""
    pro_stars_price: int = 250
    admin_telegram_ids: str = ""
    next_public_app_url: str

    @property
    def admins(self) -> set[int]:
        return {int(v) for v in self.admin_telegram_ids.split(",") if v.strip()}


settings = Settings()
