from fastapi import FastAPI, Query, Body, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, EmailStr
from sqlalchemy import (
    create_engine,
    Column,
    Integer,
    String,
    Boolean,
    Text,
    DateTime,
    text,
)
from sqlalchemy.orm import declarative_base, sessionmaker
from datetime import datetime
from threading import Lock
import os
from typing import List

# =========================
# DATABASE CONFIG
# =========================

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE_URL = f"sqlite:///{os.path.join(BASE_DIR, 'leads.db')}"

engine = create_engine(
    DATABASE_URL,
    connect_args={
        "check_same_thread": False,
        "timeout": 30,
    },
)

SessionLocal = sessionmaker(
    bind=engine,
    autocommit=False,
    autoflush=False,
)

Base = declarative_base()
db_lock = Lock()

# =========================
# DATABASE MODEL
# =========================

class Lead(Base):
    __tablename__ = "leads"

    id = Column(Integer, primary_key=True, index=True)

    # Datos del solicitante
    nombre_completo = Column(String, nullable=False)
    telefono = Column(String, nullable=False)
    email = Column(String, nullable=False)

    # Datos del inmueble
    ciudad_inmueble = Column(String, nullable=False)
    direccion_inmueble = Column(String, nullable=False)
    tipo_inmueble = Column(String, nullable=False)
    tiene_hipoteca = Column(Boolean, nullable=False)

    # CTL
    tiene_ctl = Column(Boolean, nullable=False)
    pin_ctl = Column(String, nullable=True)

    comentarios = Column(Text, nullable=True)

    # Automatización / IA
    status = Column(String, default="pending")  # pending | processed
    classification = Column(String, nullable=True)
    result = Column(Text, nullable=True)  # Aquí se guardan los subtemas IA
    last_analyzed_at = Column(DateTime, nullable=True)

    # Auditoría
    created_at = Column(DateTime, default=datetime.utcnow)

# =========================
# FASTAPI APP
# =========================

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# =========================
# STARTUP EVENT
# =========================

@app.on_event("startup")
def on_startup():
    with engine.connect() as conn:
        conn.execute(text("PRAGMA journal_mode=WAL;"))
    Base.metadata.create_all(bind=engine)

# =========================
# SCHEMAS
# =========================

class LeadIn(BaseModel):
    nombre_completo: str
    telefono: str
    email: EmailStr

    ciudad_inmueble: str
    direccion_inmueble: str
    tipo_inmueble: str
    tiene_hipoteca: bool

    tiene_ctl: bool
    pin_ctl: str | None = None

    comentarios: str | None = None

class Subtema(BaseModel):
    subtema: str
    relevancia: str  # alta | media | baja

class LeadAnalysis(BaseModel):
    subtemas_ia: List[Subtema]

class LeadFinalResult(BaseModel):
    classification: str
    score: int
    confidence: float
    rules_version: str
    reasons: List[str]


# =========================
# DOMAIN LOGIC
# =========================

def create_lead_record(db, lead_in: LeadIn) -> Lead:
    with db_lock:
        lead = Lead(
            nombre_completo=lead_in.nombre_completo,
            telefono=lead_in.telefono,
            email=lead_in.email,
            ciudad_inmueble=lead_in.ciudad_inmueble,
            direccion_inmueble=lead_in.direccion_inmueble,
            tipo_inmueble=lead_in.tipo_inmueble,
            tiene_hipoteca=lead_in.tiene_hipoteca,
            tiene_ctl=lead_in.tiene_ctl,
            pin_ctl=lead_in.pin_ctl,
            comentarios=lead_in.comentarios,
            status="pending",
            classification=None,
            result=None,
            last_analyzed_at=None,
        )

        db.add(lead)
        db.commit()
        db.refresh(lead)
        return lead

# =========================
# API ENDPOINTS
# =========================

@app.post("/api/leads")
def create_lead(lead: LeadIn):
    db = SessionLocal()
    try:
        new_lead = create_lead_record(db, lead)
        return {
            "status": "ok",
            "message": "Solicitud recibida correctamente",
            "lead_id": new_lead.id,
            "lead_status": new_lead.status,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

# =========================
# INTERNAL ENDPOINTS (N8N)
# =========================

@app.get("/api/internal/leads")
def get_pending_leads(
    status: str = Query(default="pending"),
    limit: int = Query(default=10, ge=1, le=100),
):
    db = SessionLocal()
    try:
        with db_lock:
            leads = (
                db.query(Lead)
                .filter(Lead.status == status)
                .order_by(Lead.created_at.asc())
                .limit(limit)
                .all()
            )

        return {
            "count": len(leads),
            "items": [
                {
                    "id": l.id,
                    "nombre_completo": l.nombre_completo,
                    "telefono": l.telefono,
                    "email": l.email,
                    "ciudad_inmueble": l.ciudad_inmueble,
                    "direccion_inmueble": l.direccion_inmueble,
                    "tipo_inmueble": l.tipo_inmueble,
                    "tiene_hipoteca": l.tiene_hipoteca,
                    "tiene_ctl": l.tiene_ctl,
                    "pin_ctl": l.pin_ctl,
                    "comentarios": l.comentarios,
                    "status": l.status,
                    "created_at": l.created_at.isoformat(),
                }
                for l in leads
            ],
        }
    finally:
        db.close()

@app.post("/api/internal/leads/lock")
def lock_next_lead():
    db = SessionLocal()
    try:
        with db_lock:
            lead = (
                db.query(Lead)
                .filter(Lead.status == "pending")
                .order_by(Lead.created_at.asc())
                .first()
            )

            if not lead:
                return {"locked": False, "items": []}

            # ❌ NO CAMBIAR STATUS AQUÍ
            # lead.status = "processing"

            db.commit()
            db.refresh(lead)

            return {
                "locked": True,
                "items": [{
                    "id": lead.id,
                    "nombre_completo": lead.nombre_completo,
                    "telefono": lead.telefono,
                    "email": lead.email,
                    "ciudad_inmueble": lead.ciudad_inmueble,
                    "direccion_inmueble": lead.direccion_inmueble,
                    "tipo_inmueble": lead.tipo_inmueble,
                    "tiene_hipoteca": lead.tiene_hipoteca,
                    "tiene_ctl": lead.tiene_ctl,
                    "pin_ctl": lead.pin_ctl,
                    "comentarios": lead.comentarios,
                    "status": lead.status,
                    "created_at": lead.created_at.isoformat(),
                }]
            }
    finally:
        db.close()




# =========================
# PATCH Endpoint: Actualizar resultado IA
# =========================

@app.patch("/api/internal/leads/{lead_id}")
def patch_lead(lead_id: int, body: LeadFinalResult):
    db = SessionLocal()
    try:
        with db_lock:
            lead = db.query(Lead).filter(Lead.id == lead_id).first()
            if not lead:
                raise HTTPException(status_code=404, detail="Lead not found")

            # Validaciones defensivas
            if body.classification not in ["NO_VIABLE", "VIABLE", "ALTAMENTE_VIABLE"]:
                raise HTTPException(status_code=400, detail="Invalid classification")

            if not (0 <= body.confidence <= 1):
                raise HTTPException(status_code=400, detail="Invalid confidence")

            # Persistencia
            import json
            lead.classification = body.classification
            lead.result = json.dumps({
                "score": body.score,
                "confidence": body.confidence,
                "rules_version": body.rules_version,
                "reasons": body.reasons
            })
            lead.status = "processed"
            lead.last_analyzed_at = datetime.utcnow()

            db.commit()
            db.refresh(lead)

        return {
            "status": "ok",
            "lead_id": lead_id,
            "classification": lead.classification,
            "processed_at": lead.last_analyzed_at.isoformat()
        }

    finally:
        db.close()





@app.post("/api/internal/leads/lock_batch")
def lock_pending_leads(limit: int = 10):
    db = SessionLocal()
    try:
        with db_lock:
            leads = (
                db.query(Lead)
                .filter(Lead.status == "pending")
                .order_by(Lead.created_at.asc())
                .limit(limit)
                .all()
            )

            if not leads:
                return {"locked": False, "items": []}

            # ❌ NO CAMBIAR STATUS
            # ❌ NO COMMIT POR CADA LEAD

            return {
                "locked": True,
                "items": [
                    {
                        "id": l.id,
                        "nombre_completo": l.nombre_completo,
                        "telefono": l.telefono,
                        "email": l.email,
                        "ciudad_inmueble": l.ciudad_inmueble,
                        "direccion_inmueble": l.direccion_inmueble,
                        "tipo_inmueble": l.tipo_inmueble,
                        "tiene_hipoteca": l.tiene_hipoteca,
                        "tiene_ctl": l.tiene_ctl,
                        "pin_ctl": l.pin_ctl,
                        "comentarios": l.comentarios,
                        "status": l.status,
                        "created_at": l.created_at.isoformat(),
                    }
                    for l in leads
                ]
            }
    finally:
        db.close()
