# filepath: /Users/Lyos/workspace/py-sw-online-order/backend/src/services/session_service.py
from quart import session, request, jsonify
from functools import wraps
from src.dao.user_dao import UserDAO

def start_session(user):
    """
    Start a session for the user.
    This is typically called after the user successfully logs in.
    """
    session.clear()  # Clear any existing session data
    session["user_id"] = user.user_id  # Store user ID in session
    session["user_email"] = user.email
    session["user_name"] = user.username  # Store user name in session
    session["mfa_type"] = user.mfa  # Store MFA type if applicable
    session["mfa_challenge_validated"] = True  # Initially set to False
    session["user_role"] = user.role  # Store user role for authorization checks
   
def end_session():
    """
    End the current user session.
    This is typically called when the user logs out.
    """
    session.clear()  # Clear all session data 
    
def set_session_user(user_id):
    session["user_id"] = user_id
 
def validate_mfa_challenge():
    """
    Validate the MFA challenge by checking if the user has passed the MFA challenge.
    This is typically called after the user submits their MFA code.
    """
    if "mfa_challenge_validated" in session and session["mfa_challenge_validated"]:
        return True
    return False

def set_mfa_challenge_validated(challenge_validated):
    """
    Set the MFA challenge as validated.
    This is typically called after the user successfully completes the MFA challenge.
    """
    session["mfa_challenge_validated"] = challenge_validated
    
def clear_mfa_session():
    session.pop("mfa_user_id", None)
    session.pop("mfa_type", None)
    session.pop("mfa_challenge_validated", None)

def get_mfa_session():
    return {
        "user_id": session.get("user_id"),
        "mfa_type": session.get("mfa_type"),
        "mfa_challenge_validated": session.get("mfa_challenge_validated", False)
    }
        
def get_session_user():
    return session.get("user_id")

def delete_session_user():
    end_session()
        
def require_session_auth(func):
    """
    Decorator to enforce authentication based on session user_id.
    Returns 401 if not authenticated.
    """
    @wraps(func)
    async def wrapper(*args, **kwargs):
        user_id = get_session_user()
        if not user_id or not UserDAO.get({"user_id": user_id}):
            return jsonify({"error": "Authentication required (session)"}), 401
        return await func(*args, **kwargs)
    return wrapper

def session_role_required(*roles):
    """
    Decorator to restrict access to users with specific roles using session.
    Usage: @session_role_required(UserRole.ADMIN, UserRole.USER)
    """
    def decorator(func):
        @wraps(func)
        async def wrapper(*args, **kwargs):
            user_id = get_session_user()
            user = UserDAO.get({"user_id": user_id}) if user_id else None
            if not user or user.role not in roles:
                return jsonify({"error": "Forbidden"}), 403
            return await func(*args, **kwargs)
        return wrapper
    return decorator