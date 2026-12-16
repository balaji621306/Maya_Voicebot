from datetime import datetime
from sqlalchemy import Column, Integer, String, Float, DateTime, Text, ForeignKey
from database.database import Base

class Customer(Base):
    __tablename__ = "customers"
    
    id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(String(50), unique=True, nullable=False, index=True)
    name = Column(String(100), nullable=False)
    phone_number = Column(String(20), nullable=False, index=True)
    date_of_birth = Column(String(20), nullable=False)  # YYYY-MM-DD
    overdue_amount = Column(Float, nullable=False)
    due_date = Column(String(20), nullable=False)
    loan_id = Column(String(50), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow)

class CallRecord(Base):
    __tablename__ = "call_records"
    
    id = Column(Integer, primary_key=True, index=True)
    call_sid = Column(String(64), unique=True, nullable=False, index=True)
    customer_id = Column(String(50), nullable=False)
    phone_number = Column(String(20), nullable=True)
    status = Column(String(30), default="initiated")
    language = Column(String(10), default="en")
    disposition = Column(String(50), nullable=True)
    notes = Column(Text, nullable=True)
    transcript = Column(Text, nullable=True)
    duration = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow)

class Authentication(Base):
    __tablename__ = "authentications"
    
    id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(String(50), nullable=False)
    call_sid = Column(String(64), nullable=True)
    verified_dob = Column(String(20), nullable=True)
    status = Column(String(20), default="pending")  # verified / failed
    created_at = Column(DateTime, default=datetime.utcnow)

class PromiseToPay(Base):
    __tablename__ = "promises_to_pay"
    
    id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(String(50), nullable=False)
    call_sid = Column(String(64), nullable=True)
    promise_date = Column(String(30), nullable=False)
    amount = Column(Float, nullable=False)
    payment_method = Column(String(30), default="online")
    status = Column(String(20), default="recorded")
    reference_id = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class Disposition(Base):
    __tablename__ = "dispositions"
    
    id = Column(Integer, primary_key=True, index=True)
    call_sid = Column(String(64), nullable=False)
    customer_id = Column(String(50), nullable=False)
    code = Column(String(50), nullable=False)
    reason = Column(String(200), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

class MessageLog(Base):
    __tablename__ = "sms_logs"  # Keep legacy table name for existing data.

    id = Column(Integer, primary_key=True, index=True)
    customer_id = Column(String(50), nullable=False, index=True)
    phone_number = Column(String(20), nullable=False)
    body = Column(Text, nullable=False)
    message_sid = Column(String(64), nullable=True, index=True)
    status = Column(String(30), default="queued")
    channel = Column(String(20), default="whatsapp")
    error_code = Column(String(20), nullable=True)
    error_message = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow)

