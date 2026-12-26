from .admin import admin_bp
from .auth import auth_bp
from .intelligence import intel_bp
from .user import user_bp

__all__ = ["auth_bp", "user_bp", "admin_bp", "intel_bp"]
