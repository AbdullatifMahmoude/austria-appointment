from pydantic_settings import BaseSettings
from typing import List


class Settings(BaseSettings):
    DATABASE_URL: str ='postgresql://neondb_owner:npg_XdmgoyA5B9PF@ep-fragrant-grass-agsyzpcx-pooler.c-2.eu-central-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require'
    SECRET_KEY: str = "your-secret-key-change-in-production"
    BASE_URL: str = "https://appointment.bmeia.gv.at/?Office=Kairo"
    
    # Bot settings
    CHECK_INTERVAL_SECONDS: int = 30
    MAX_CAPTCHA_ATTEMPTS: int = 50
    HEADLESS: bool = True
    
    # Available calendars
    AVAILABLE_CALENDARS: dict = {
        "44279679": "Aufenthaltsbewilligung Student (nur Master, PhD und Stipendiate)",
        "44281520": "Aufenthaltsbewilligung Student (nur Bachelor)",
        "20950851": "Österreicher Personenstandsangelegenheiten (Eheschließung etc.)",
        # Add more calendars here
    }
    
    class Config:
        env_file = ".env"


settings = Settings()