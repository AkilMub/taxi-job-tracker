import os
from .models import User
from .security import hash_password
from sqlmodel import select, Session
def seed_initial_users(session: Session):
    existing = session.exec(select(User)).first()
    if existing: return
    admin_email = os.getenv("ADMIN_EMAIL")
    admin_pass = os.getenv("ADMIN_PASSWORD")
    dad_email = os.getenv("DAD_EMAIL")
    dad_pass = os.getenv("DAD_PASSWORD")
    if admin_email and admin_pass:
        session.add(User(email=admin_email, password_hash=hash_password(admin_pass), role="admin"))
    if dad_email and dad_pass:
        session.add(User(email=dad_email, password_hash=hash_password(dad_pass), role="dispatcher"))
    session.commit()
