from pydantic_settings import BaseSettings
from typing import List


class Settings(BaseSettings):
    DATABASE_URL: str = "sqlite:///./app.db"
    SECRET_KEY: str = "your-secret-key-change-in-production"
    BASE_URL: str = "https://appointment.bmeia.gv.at/?Office=Kairo"
    
    # Bot settings
    CHECK_INTERVAL_SECONDS: int = 30
    MAX_CAPTCHA_ATTEMPTS: int = 50
    HEADLESS: bool = True
    BROWSER_WS_ENDPOINT: str = ""
    BROWSER_CONNECT_TYPE: str = "cdp"
    
    # Available calendars
    AVAILABLE_CALENDARS: dict = {
        "44279679": "Student (nur Master, PhD und Stipendiate)",
        "44281520": "Student (nur Bachelor)",
        "10605" :  "Studierender (residency permit student)",
        "20950851": "(Eheschließung etc.)",
        # Add more calendars here
    }
    
    class Config:
        env_file = ".env"


settings = Settings()
