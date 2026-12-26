import os
from dataclasses import dataclass

PROVIDERS = ("demo", "openai", "anthropic", "gemini")


@dataclass(frozen=True)
class Settings:
    provider: str = "demo"
    model: str = ""
    api_key: str = ""
    host_passcode: str = ""
    database_path: str = "data/timings.db"

    def __post_init__(self) -> None:
        if self.provider not in PROVIDERS:
            raise ValueError(f"LLM_PROVIDER must be one of: {', '.join(PROVIDERS)}")
        if self.provider == "demo":
            return
        # Failing at startup beats discovering a missing key in the middle of a game.
        for name, value in (
            ("LLM_MODEL", self.model),
            ("LLM_API_KEY", self.api_key),
            ("HOST_PASSCODE", self.host_passcode),
        ):
            if not value:
                raise ValueError(f"{name} is required when LLM_PROVIDER={self.provider}")


def load_settings() -> Settings:
    env = os.environ
    return Settings(
        provider=(env.get("LLM_PROVIDER") or "demo").strip().lower(),
        model=env.get("LLM_MODEL", "").strip(),
        api_key=env.get("LLM_API_KEY", "").strip(),
        host_passcode=env.get("HOST_PASSCODE", "").strip(),
        database_path=env.get("DATABASE_PATH") or "data/timings.db",
    )
