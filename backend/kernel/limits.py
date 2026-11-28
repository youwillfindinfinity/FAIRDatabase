"""Rate limiting for plugin routes. ``limiter`` is the app's Flask-Limiter; ``user_key`` keys a limit by the signed-in user
(falling back to the address) so one guest cannot start many heavy jobs.

    @routes.post("/x")
    @limiter.limit("10 per minute", key_func=user_key)
"""
from flask import request, session

from config import limiter

__all__ = ["limiter", "user_key"]


def user_key():
    return str(session.get("user") or request.remote_addr or "anonymous")
