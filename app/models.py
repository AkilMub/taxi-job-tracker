from typing import Optional
from datetime import datetime
from sqlmodel import SQLModel, Field
from pydantic import EmailStr
class User(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    email: EmailStr = Field(index=True, unique=True)
    password_hash: str
    role: str = Field(default="admin")
class Driver(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    name: str
    phone: Optional[str] = None
    vehicle_reg: Optional[str] = None
    notes: Optional[str] = None
class Job(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    status: str = Field(default="Assigned")
    date_booked: datetime = Field(default_factory=datetime.utcnow)
    pickup_address: str
    pickup_postcode: Optional[str] = None
    pickup_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    dropoff_address: str
    dropoff_postcode: Optional[str] = None
    customer_name: Optional[str] = None
    customer_phone: Optional[str] = None
    driver_id: Optional[int] = Field(default=None, foreign_key="driver.id")
    driver_name: Optional[str] = None
    vehicle_reg: Optional[str] = None
    price_gbp: Optional[float] = 0.0
    payment_method: Optional[str] = None
    notes: Optional[str] = None
class CalendarEvent(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    title: str
    start_time: datetime
    end_time: Optional[datetime] = None
    notes: Optional[str] = None
