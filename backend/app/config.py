"""Configuration. Secrets only via environment; nothing hard-coded."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


BACKEND_DIR = Path(__file__).resolve().parents[1]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "KEDERGІSІZ AI"
    environment: str = "development"
    debug: bool = False

    # Database: PostgreSQL in production; SQLite for local dev.
    database_url: str = Field(default="sqlite:///./kedergisiz.db", validate_default=True)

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
    map_default_center_lat: float = 44.8427  # Kyzylorda
    map_default_center_lng: float = 65.5036
    map_default_zoom: int = 13

    # --- Routing (own graph from an OpenStreetMap extract; external fallback) ---
    osm_data_dir: str = "data/osm"  # relative to backend/
    osm_region_name: str = "kyzylorda"
    osm_region_bbox: str = "44.78,65.40,44.90,65.62"  # south,west,north,east
    osm_auto_import: bool = False  # download the region at startup if missing
    overpass_url: str = "https://overpass-api.de/api/interpreter"
    external_routing_enabled: bool = True  # FOSSGIS car/foot; does not model wheelchairs
    external_routing_url: str = "https://routing.openstreetmap.de"
    external_routing_timeout_seconds: float = 8.0
    osm_tile_url: str = "https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png"

    # --- Automatic collection of open geotagged photos (see app/imagery) ---
    imagery_auto_scan: bool = True  # background scan of the city while the server runs
    imagery_sources: str = "kartaview,panoramax,commons,mapillary"
    imagery_scan_interval_hours: float = 6.0
    imagery_refresh_days: int = 7  # an area is asked again only after this
    imagery_auto_analyze: bool = True  # send permitted photos to the AI service automatically
    imagery_ai_daily_limit: int = 20  # AI calls cost quota/money
    imagery_user_agent: str = "KEDERGIZIS-accessibility-map/1.0 (accessibility mapping bot) httpx"
    mapillary_access_token: str | None = None  # client token from mapillary.com/dashboard/developers
    mapillary_ai_enabled: bool = False  # read https://www.mapillary.com/terms before enabling

    # --- Demo (synthetic, clearly marked) data; disable in production ---
    seed_demo_data: bool = False  # false also removes earlier demo rows at startup

    # --- Rate limiting (per client IP and action; 0 disables) ---
    rate_limit_enabled: bool = True

    # --- Uploads ---
    photo_storage_dir: str = Field(default="./storage/photos", validate_default=True)
    max_file_size_bytes: int = 10 * 1024 * 1024
    max_image_dimension: int = 2048

    # --- CORS ---
    cors_origins: str = "*"

    # --- Static frontend ---
    frontend_dir: str = ""  # if set, served at /

    @field_validator("database_url")
    @classmethod
    def _driver(cls, v: str) -> str:
        """Railway & co give postgres:// URLs; we ship the psycopg (v3) driver."""
        if v.startswith("sqlite:///./"):  # same database whatever directory the app is started from
            return "sqlite:///" + (BACKEND_DIR / v[len("sqlite:///./"):]).as_posix()
        for prefix in ("postgresql://", "postgres://"):
            if v.startswith(prefix):
                return "postgresql+psycopg://" + v[len(prefix):]
        return v

    @field_validator("photo_storage_dir")
    @classmethod
    def _photo_dir(cls, v: str) -> str:
        return v if Path(v).is_absolute() else str((BACKEND_DIR / v).resolve())

    def check_production_secrets(self) -> None:
        weak = self.jwt_secret.startswith("change-me") or len(self.jwt_secret) < 32
        if self.environment.lower() == "production" and weak:
            raise RuntimeError("Set a random JWT_SECRET (32+ characters) before running in production.")

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def street_view_enabled(self) -> bool:
        return self.maps_provider == "google" and bool(self.google_maps_api_key)


@lru_cache
def get_settings() -> Settings:
    return Settings()
