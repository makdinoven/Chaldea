from pydantic import BaseSettings

class Settings(BaseSettings):
    DB_HOST: str
    DB_PORT: int = 3306
    DB_USERNAME: str
    DB_PASSWORD: str
    DB_DATABASE: str
    RABBITMQ_URL: str = "amqp://guest:guest@rabbitmq:5672"
    CHARACTER_SERVICE_URL: str = "http://character-service:8005"
    USER_SERVICE_URL: str = "http://user-service:8000"
    ATTRIBUTES_SERVICE_URL: str = "http://character-attributes-service:8002"
    INVENTORY_SERVICE_URL: str = "http://inventory-service:8004"
    BATTLE_SERVICE_URL: str = "http://battle-service:8010"
    SKILLS_SERVICE_URL: str = "http://skills-service:8003"
    PARTY_SERVICE_URL: str = "http://party-service:8014"
    BATTLEPASS_SERVICE_URL: str = ""
    # FEAT-221 §3.3: background quest sweep (expiry / fail conditions); off -> failures happen lazily on reads
    QUEST_SWEEP_ENABLED: bool = True
    QUEST_SWEEP_SECONDS: int = 60
    # FEAT-246: AI replies of NPCs. Empty key = the feature is off (no API calls, ai_replies=false everywhere).
    ANTHROPIC_API_KEY: str = ""
    # FEAT-247: OpenRouter key for the `vendor/model` ids (DeepSeek). Empty = those models are unavailable.
    OPENROUTER_API_KEY: str = ""

settings = Settings()
