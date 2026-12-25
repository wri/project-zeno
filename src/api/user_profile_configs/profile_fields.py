"""Profile fields that the user model and the profile update share, and
the options for each coded field."""

from typing import List, Optional

from pydantic import BaseModel, Field, field_validator

from .countries import COUNTRIES
from .gis_expertise import GIS_EXPERTISE_LEVELS
from .languages import LANGUAGES
from .sectors import SECTOR_ROLES, SECTORS
from .topics import TOPICS


class ProfileFields(BaseModel):
    """The optional profile fields and the checks on their codes."""

    # Basic profile fields
    first_name: Optional[str] = None
    last_name: Optional[str] = None
    profile_description: Optional[str] = Field(
        None, description="What are you looking for or trying to do with Zeno?"
    )

    # Detailed profile fields
    sector_code: Optional[str] = None
    role_code: Optional[str] = None
    job_title: Optional[str] = None
    company_organization: Optional[str] = None
    country_code: Optional[str] = None
    preferred_language_code: Optional[str] = None
    gis_expertise_level: Optional[str] = None
    areas_of_interest: Optional[str] = None
    topics: Optional[List[str]] = None

    @field_validator("sector_code")
    def validate_sector_code(cls, v):
        if v is not None and v not in SECTORS:
            raise ValueError(f"Invalid sector code: {v}")
        return v

    @field_validator("role_code")
    def validate_role_code(cls, v, info):
        if v is not None:
            sector_code = info.data.get("sector_code")
            if sector_code and sector_code in SECTOR_ROLES:
                if v not in SECTOR_ROLES[sector_code]:
                    raise ValueError(
                        f"Invalid role code: {v} for sector: {sector_code}"
                    )
            elif v != "other":
                raise ValueError(f"Invalid role code: {v}")
        return v

    @field_validator("country_code")
    def validate_country_code(cls, v):
        if v is not None and v not in COUNTRIES:
            raise ValueError(f"Invalid country code: {v}")
        return v

    @field_validator("preferred_language_code")
    def validate_language_code(cls, v):
        if v is not None and v not in LANGUAGES:
            raise ValueError(f"Invalid language code: {v}")
        return v

    @field_validator("gis_expertise_level")
    def validate_gis_expertise(cls, v):
        if v is not None and v not in GIS_EXPERTISE_LEVELS:
            raise ValueError(f"Invalid GIS expertise level: {v}")
        return v

    @field_validator("topics")
    def validate_topics(cls, v):
        if v is not None:
            if not isinstance(v, list):
                raise ValueError("Topics must be a list")
            for topic in v:
                if topic not in TOPICS:
                    raise ValueError(f"Invalid topic: {topic}")
        return v


class ProfileConfigResponse(BaseModel):
    """Response schema for profile configuration options."""

    sectors: dict[str, str] = SECTORS
    sector_roles: dict[str, dict[str, str]] = SECTOR_ROLES
    countries: dict[str, str] = COUNTRIES
    languages: dict[str, str] = LANGUAGES
    gis_expertise_levels: dict[str, str] = GIS_EXPERTISE_LEVELS
    topics: dict[str, str] = TOPICS
