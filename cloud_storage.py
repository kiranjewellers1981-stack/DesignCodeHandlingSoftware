"""Cloudinary and Supabase configuration helpers.

Secrets are read at runtime from Streamlit secrets. No credentials are stored
in the repository.
"""

from __future__ import annotations

import streamlit as st


def cloud_configured() -> bool:
    """Return whether all required cloud credentials are present."""
    required = (
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "CLOUDINARY_CLOUD_NAME",
        "CLOUDINARY_API_KEY",
        "CLOUDINARY_API_SECRET",
    )
    return all(str(st.secrets.get(name, "")).strip() for name in required)


def require_cloud_config() -> dict[str, str]:
    """Return cloud settings or raise an actionable configuration error."""
    names = (
        "SUPABASE_URL",
        "SUPABASE_SERVICE_ROLE_KEY",
        "CLOUDINARY_CLOUD_NAME",
        "CLOUDINARY_API_KEY",
        "CLOUDINARY_API_SECRET",
    )
    missing = [name for name in names if not str(st.secrets.get(name, "")).strip()]
    if missing:
        raise RuntimeError("Missing Streamlit secrets: " + ", ".join(missing))
    return {name: str(st.secrets[name]) for name in names}
