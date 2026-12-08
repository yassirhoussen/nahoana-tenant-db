
from quart import request, jsonify, session
from functools import wraps
from src.dao.user_dao import UserDAO

def get_current_user_role(request):
    user_id = request.headers.get("X-User-Id")
    if not user_id:
        return None
    user = UserDAO.get({"user_id": user_id})
    if not user:
        return None
    return user.role

def role_required(roles):
    if isinstance(roles, str):
        roles = [roles]
    def decorator(f):
        @wraps(f)
        async def decorated_function(*args, **kwargs):
            user = session.get('user')
            if not user or user.get('role') not in roles:
                return jsonify({"error": "Forbidden"}), 403
            return await f(*args, **kwargs)
        return decorated_function
    return decorator

def require_auth(func):
    @wraps(func)
    async def wrapper(*args, **kwargs):
        user_id = request.headers.get("X-User-Id")
        if not user_id or not UserDAO.get({"user_id": user_id}):
            return jsonify({"error": "Authentication required"}), 401
        return await func(*args, **kwargs)
    return wrapper
