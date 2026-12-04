"""Configuration. Secrets only via environment; nothing hard-coded."""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "KEDERGІSІZ AI"
    environment: str = "development"
    debug: bool = False

    # Database: PostgreSQL in production; SQLite for local dev.
    database_url: str = "sqlite:///./kedergisiz.db"

    # Auth
    jwt_secret: str = "change-me-in-production"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24 * 7

    # --- Inclusive Hub Maps (AI service; §13) ---
    inclusive_hub_maps_url: str = "http://127.0.0.1:8000"
    inclusive_hub_maps_token: str | None = None
    inclusive_hub_maps_timeout_seconds: float = 75.0

    # --- Maps ---
    maps_provider: str = "osm"  # osm | google
    google_maps_api_key: str | None = None  # optional; frontend-only key, env-provided
    map_default_center_lat: float = 45.8801  # Kyzylorda
    map_default_center_lng: float = 63.8717
    map_default_zoom: int = 13

    # --- Routing ---
    osrm_base_url: str = "https://router.project-osrm.org"
    osrm_timeout_seconds: float = 8.0
    osrm_enabled: bool = True

    # --- Uploads ---
    photo_storage_dir: str = "./storage/photos"
    max_file_size_bytes: int = 10 * 1024 * 1024
    max_image_dimension: int = 2048

    # --- CORS ---
    cors_origins: str = "*"

    # --- Static frontend ---
    frontend_dir: str = ""  # if set, served at /

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def street_view_enabled(self) -> bool:
        return self.maps_provider == "google" and bool(self.google_maps_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
