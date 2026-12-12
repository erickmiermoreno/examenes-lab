"""
Exámenes — Laboratorio AMAT (examenes.lab.amat.mx).

Simulador de exámenes SOA (piloto: Exam FM) + práctica por capítulo/tema.
Construido en local siguiendo el molde de Academia; NO desplegado todavía.

Reglas de negocio:
- Banco de preguntas clasificadas módulo → capítulo → tema (con outcome y
  skill opcionales). Solo las preguntas «publicadas» entran a simulados y
  prácticas; las «borrador» solo las ve el admin.
- Simulado FM: selección aleatoria sin reemplazo (SystemRandom) de las
  publicadas; por defecto 30 preguntas / 150 minutos, configurable por el
  admin en Ajustes (tabla settings). Si hay menos publicadas que las
  configuradas, el simulado usa las que haya y avisa. El intento es
  persistente en servidor con expires_at de servidor: al consultar o
  actuar sobre un intento vencido se entrega automáticamente. Se puede
  responder, cambiar, dejar en blanco y marcar (flag); entregar con
  blancos o marcadas pide confirmación.
- Práctica por capítulo o tema, sin temporizador, con retroalimentación
  INMEDIATA: al comprobar una pregunta la respuesta se bloquea y se
  muestra si fue correcta o incorrecta junto con la solución.
- Cada intento guarda una foto (snapshot) de título/enunciado/opciones/
  clave/solución/módulo/capítulo/tema, así los resultados sobreviven a
  que la pregunta se edite o se elimine del banco.
- Resultados: total, correctas, % y desglose por módulo/capítulo/tema
  con bandas Bajo <60%, Intermedio 60–<80%, Alto ≥80% y aviso de muestra
  pequeña cuando el grupo tiene menos de 5 preguntas.
- Las fórmulas se escriben en LaTeX entre $...$ o $$...$$ y se renderizan
  en el navegador con KaTeX. El contenido de las preguntas NUNCA se marca
  como HTML seguro: Jinja escapa todo y KaTeX solo interpreta el texto.
- Importación CSV de 12 columnas (titulo,enunciado,opcion_a..opcion_e,
  clave,solucion,modulo,capitulo,tema), sin tope de 100 filas: valida
  fila por fila, crea temas que falten, detecta duplicados por
  título+enunciado normalizados y reporta importadas/duplicadas/errores.
- Todo cambio del admin (preguntas, importación, ajustes,
  administradores) queda en la auditoría `movimientos`.
- Roles: Erick (ADMIN_EMAIL) es el dueño, único que puede agregar o
  quitar administradores. El dueño entra como administrador efectivo
  aunque su is_admin local sea False.

Pila: Python + Flask + SQLAlchemy.
- Local: SQLite (archivo examenes.db).
- Producción: PostgreSQL vía DATABASE_URL.
- Entrada única por el portal (lab.amat.mx) con sesión compartida
  *.lab.amat.mx; el login local es solo respaldo de emergencia.
  Guardia de acceso por app: apps["examenes"].
"""
import csv
import io
import os
import re
import secrets
import unicodedata
from datetime import datetime, timedelta, timezone
from functools import wraps
from random import SystemRandom
from zoneinfo import ZoneInfo

from flask import (
    Flask, Response, abort, flash, redirect, render_template, request,
    session, url_for,
)
from sqlalchemy import (
    Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text,
    UniqueConstraint, create_engine, func,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from werkzeug.security import check_password_hash, generate_password_hash

# ---------------------------------------------------------------- config
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATABASE_URL = os.environ.get(
    "DATABASE_URL", "sqlite:///" + os.path.join(BASE_DIR, "examenes.db"))
# SQLAlchemy usa por defecto el driver psycopg2 para postgresql://, pero en
# producción instalamos psycopg 3, así que hay que pedirlo explícitamente.
if DATABASE_URL.startswith("postgresql://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgresql://", "postgresql+psycopg://", 1)
elif DATABASE_URL.startswith("postgres://"):
    DATABASE_URL = DATABASE_URL.replace(
        "postgres://", "postgresql+psycopg://", 1)
# SQLite necesita este flag para trabajar con Flask en un solo hilo.
CONNECT_ARGS = {"check_same_thread": False} if DATABASE_URL.startswith("sqlite") else {}

app = Flask(__name__)

# ---------------------------------------------------------------- sesión compartida (inicio de sesión único)
# La misma SECRET_KEY debe estar puesta a mano en todos los servicios de
# lab.amat.mx (portal + apps): si cada servicio genera la suya, la cookie
# de sesión no se puede leer entre apps. Por eso render.yaml usa
# sync: false para SECRET_KEY.
DEV_SECRET_KEY = "cambiar-esta-clave-en-produccion"


def resolve_secret_key(secret_key=None, database_url=None):
    """Devuelve la SECRET_KEY a usar. En producción (Postgres) es un error
    arrancar sin SECRET_KEY: nunca se usa el valor de desarrollo conocido.
    En local/pruebas (SQLite) se permite el valor de desarrollo."""
    if secret_key:
        return secret_key
    db_url = database_url or ""
    if db_url.startswith(("postgres://", "postgresql://", "postgresql+psycopg://")):
        raise RuntimeError(
            "Falta SECRET_KEY y DATABASE_URL es Postgres: pon la misma "
            "SECRET_KEY en los servicios de lab.amat.mx (nunca uses el "
            "valor de desarrollo en producción).")
    return DEV_SECRET_KEY


app.secret_key = resolve_secret_key(os.environ.get("SECRET_KEY"), DATABASE_URL)
# Cookie compartida entre subdominios *.lab.amat.mx (la "pulsera" del SSO).
app.config["SESSION_COOKIE_DOMAIN"] = os.environ.get("SESSION_COOKIE_DOMAIN") or None
app.config["SESSION_COOKIE_SECURE"] = (
    os.environ.get("SESSION_COOKIE_SECURE", "false").strip().lower() == "true"
)
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["ADMIN_EMAIL"] = os.environ.get(
    "ADMIN_EMAIL", "erick.mier.moreno@gmail.com")
app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(hours=12)
# La importación CSV debe aceptar archivos grandes (los 461 reactivos de
# la matriz y más): 25 MB, sin tope de filas.
app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024

engine = create_engine(DATABASE_URL, connect_args=CONNECT_ARGS, pool_pre_ping=True)
Session = sessionmaker(bind=engine, autoflush=False)
Base = declarative_base()

QUESTION_STATUSES = ("borrador", "publicada")
ANSWER_KEYS = ("A", "B", "C", "D", "E")
ATTEMPT_KINDS = ("simulado", "practica")
ATTEMPT_STATUSES = ("en_curso", "entregado")
DIFFICULTIES = ("facil", "media", "dificil")
CSV_COLUMNS = ["titulo", "enunciado", "opcion_a", "opcion_b", "opcion_c",
               "opcion_d", "opcion_e", "clave", "solucion", "modulo",
               "capitulo", "tema"]
# Ajustes del simulado (tabla settings); estos son los valores por defecto.
DEFAULT_SIMULADO_PREGUNTAS = 30
DEFAULT_SIMULADO_MINUTOS = 150
SMALL_SAMPLE = 5  # menos de 5 preguntas en un grupo = muestra pequeña


def is_owner_email(email):
    """True si el correo es el del dueño (Erick, ADMIN_EMAIL)."""
    if not email:
        return False
    return email.strip().lower() == app.config["ADMIN_EMAIL"].strip().lower()


def utcnow():
    return datetime.now(timezone.utc)


# Las fechas se piensan y se muestran en hora de México; se guardan en UTC.
CDMX = ZoneInfo("America/Mexico_City")


def to_cdmx(dt):
    """Datetime guardado (UTC, con o sin zona) -> hora de México."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(CDMX)


def _naive(dt):
    """SQLite devuelve fechas sin zona; Postgres, con zona. Normaliza a naive UTC."""
    if dt is None:
        return None
    return dt.replace(tzinfo=None) if dt.tzinfo is not None else dt


def normalize_text(value):
    """Normaliza para comparar duplicados: minúsculas, sin acentos, solo
    letras/números separados por un espacio."""
    text = unicodedata.normalize("NFKD", str(value or ""))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^a-z0-9]+", " ", text.lower())
    return " ".join(text.split())


def band_for(percent):
    """Banda de desempeño: Bajo <60, Intermedio 60–<80, Alto ≥80."""
    if percent is None:
        return "—"
    if percent < 60:
        return "Bajo"
    if percent < 80:
        return "Intermedio"
    return "Alto"


# ---------------------------------------------------------------- modelos
class User(Base):
    __tablename__ = "users"
    id = Column(Integer, primary_key=True)
    name = Column(String(120), nullable=False)
    email = Column(String(160), unique=True, nullable=True)
    phone = Column(String(30), unique=True, nullable=True)  # E.164 (+52...)
    password_hash = Column(String(255), nullable=False)
    is_admin = Column(Boolean, default=False)
    is_test_data = Column(Boolean, default=False)  # datos de prueba del seed
    central_id = Column(String(20), unique=True, nullable=True)  # ID central AMT-XXXXXX del portal
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    attempts = relationship("Attempt", back_populates="user",
                            cascade="all, delete-orphan")

    def set_password(self, pw):
        self.password_hash = generate_password_hash(pw)

    def check_password(self, pw):
        return check_password_hash(self.password_hash, pw)

    @property
    def is_owner(self):
        """El dueño es Erick (ADMIN_EMAIL): único que gestiona administradores."""
        return is_owner_email(self.email)

    @property
    def is_admin_effective(self):
        """Admin para operar la app: is_admin local o el dueño."""
        return bool(self.is_admin) or self.is_owner


class Module(Base):
    __tablename__ = "modules"
    id = Column(Integer, primary_key=True)
    code = Column(String(20), unique=True, nullable=False)  # M1, M2, M3
    title = Column(String(200), nullable=False)
    sort = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    chapters = relationship("Chapter", back_populates="module",
                            order_by="Chapter.sort, Chapter.id")

    @property
    def label(self):
        return f"{self.code} — {self.title}"


class Chapter(Base):
    __tablename__ = "chapters"
    __table_args__ = (UniqueConstraint("module_id", "code"),)
    id = Column(Integer, primary_key=True)
    module_id = Column(Integer, ForeignKey("modules.id"), nullable=False)
    code = Column(String(20), nullable=False)  # C1..C7
    title = Column(String(200), nullable=False)
    sort = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    module = relationship("Module", back_populates="chapters")
    topics = relationship("Topic", back_populates="chapter",
                          order_by="Topic.name")

    @property
    def label(self):
        return f"{self.code} — {self.title}"


class Topic(Base):
    __tablename__ = "topics"
    __table_args__ = (UniqueConstraint("chapter_id", "name"),)
    id = Column(Integer, primary_key=True)
    chapter_id = Column(Integer, ForeignKey("chapters.id"), nullable=False)
    name = Column(String(200), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    chapter = relationship("Chapter", back_populates="topics")


class Outcome(Base):
    """Objetivo oficial del syllabus SOA (learning outcome)."""
    __tablename__ = "outcomes"
    id = Column(Integer, primary_key=True)
    code = Column(String(40), unique=True, nullable=False)
    workbook_code = Column(String(40), unique=True, nullable=True)
    title = Column(Text, nullable=False)
    official_locator = Column(String(40), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Skill(Base):
    """Habilidad del catálogo, ligada a un outcome y ubicada en
    módulo/capítulo. `topic` es la etiqueta de tema del catálogo."""
    __tablename__ = "skills"
    id = Column(Integer, primary_key=True)
    code = Column(String(60), unique=True, nullable=False)
    title = Column(String(300), nullable=False)
    topic = Column(String(200), nullable=True)
    kind = Column(String(60), nullable=True)
    outcome_id = Column(Integer, ForeignKey("outcomes.id"), nullable=True)
    module_id = Column(Integer, ForeignKey("modules.id"), nullable=True)
    chapter_id = Column(Integer, ForeignKey("chapters.id"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    outcome = relationship("Outcome")
    module = relationship("Module")
    chapter = relationship("Chapter")


class Question(Base):
    __tablename__ = "questions"
    id = Column(Integer, primary_key=True)
    title = Column(String(300), nullable=False)
    stem = Column(Text, nullable=False)  # enunciado (LaTeX entre $...$)
    option_a = Column(Text, nullable=False)
    option_b = Column(Text, nullable=False)
    option_c = Column(Text, nullable=False)
    option_d = Column(Text, nullable=False)
    option_e = Column(Text, nullable=False)
    answer_key = Column(String(1), nullable=False)  # A..E
    solution = Column(Text, nullable=False)
    module_id = Column(Integer, ForeignKey("modules.id"), nullable=False)
    chapter_id = Column(Integer, ForeignKey("chapters.id"), nullable=False)
    topic_id = Column(Integer, ForeignKey("topics.id"), nullable=False)
    outcome_id = Column(Integer, ForeignKey("outcomes.id"), nullable=True)
    skill_id = Column(Integer, ForeignKey("skills.id"), nullable=True)
    status = Column(String(20), default="borrador", nullable=False)
    difficulty = Column(String(20), nullable=True)  # facil/media/dificil
    is_test_data = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    module = relationship("Module")
    chapter = relationship("Chapter")
    topic = relationship("Topic")
    outcome = relationship("Outcome")
    skill = relationship("Skill")

    def options(self):
        return [("A", self.option_a), ("B", self.option_b),
                ("C", self.option_c), ("D", self.option_d),
                ("E", self.option_e)]


class Setting(Base):
    __tablename__ = "settings"
    id = Column(Integer, primary_key=True)
    key = Column(String(80), unique=True, nullable=False)
    value = Column(String(200), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Attempt(Base):
    __tablename__ = "attempts"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    kind = Column(String(20), nullable=False)  # simulado / practica
    status = Column(String(20), default="en_curso", nullable=False)
    filter_label = Column(String(200), nullable=False, default="")
    started_at = Column(DateTime(timezone=True), default=utcnow)
    expires_at = Column(DateTime(timezone=True), nullable=True)  # solo simulado
    submitted_at = Column(DateTime(timezone=True), nullable=True)
    total_questions = Column(Integer, default=0)
    correct_count = Column(Integer, nullable=True)
    score_percent = Column(Float, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    user = relationship("User", back_populates="attempts")
    questions = relationship("AttemptQuestion", back_populates="attempt",
                             cascade="all, delete-orphan",
                             order_by="AttemptQuestion.position")

    @property
    def kind_label(self):
        return "Simulado FM" if self.kind == "simulado" else "Práctica"


class AttemptQuestion(Base):
    """Pregunta dentro de un intento, con foto (snapshot) del contenido al
    momento de crear el intento: los resultados sobreviven a que la
    pregunta se edite o se elimine (question_id queda en NULL)."""
    __tablename__ = "attempt_questions"
    __table_args__ = (UniqueConstraint("attempt_id", "position"),)
    id = Column(Integer, primary_key=True)
    attempt_id = Column(Integer, ForeignKey("attempts.id"), nullable=False)
    question_id = Column(Integer, ForeignKey("questions.id"), nullable=True)
    position = Column(Integer, nullable=False)  # 1..N
    selected_answer = Column(String(1), nullable=True)  # A..E o NULL=blanco
    flagged = Column(Boolean, default=False)
    checked_at = Column(DateTime(timezone=True), nullable=True)  # práctica
    snap_title = Column(String(300), nullable=False)
    snap_stem = Column(Text, nullable=False)
    snap_option_a = Column(Text, nullable=False)
    snap_option_b = Column(Text, nullable=False)
    snap_option_c = Column(Text, nullable=False)
    snap_option_d = Column(Text, nullable=False)
    snap_option_e = Column(Text, nullable=False)
    snap_answer_key = Column(String(1), nullable=False)
    snap_solution = Column(Text, nullable=False)
    snap_module = Column(String(220), nullable=False, default="")
    snap_chapter = Column(String(220), nullable=False, default="")
    snap_topic = Column(String(200), nullable=False, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    attempt = relationship("Attempt", back_populates="questions")
    question = relationship("Question")

    def options(self):
        return [("A", self.snap_option_a), ("B", self.snap_option_b),
                ("C", self.snap_option_c), ("D", self.snap_option_d),
                ("E", self.snap_option_e)]

    @property
    def is_correct(self):
        return self.selected_answer is not None and \
            self.selected_answer == self.snap_answer_key


class Movimiento(Base):
    """Auditoría: qué hizo qué administrador y cuándo. admin_label es
    una foto del nombre/correo al momento del cambio, para que el
    historial se lea aunque la cuenta se borre después (admin_id se
    pone en NULL al eliminar la cuenta)."""
    __tablename__ = "movimientos"
    id = Column(Integer, primary_key=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    admin_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    admin_label = Column(String(200), nullable=False, default="")
    action = Column(String(60), nullable=False)
    detail = Column(Text, nullable=False, default="")

    admin = relationship("User")


Base.metadata.create_all(engine)
# ------------------------------------------------- teléfonos con código de país
# Bloque canónico: se copia idéntico en las demás apps del laboratorio.
# El teléfono se guarda en E.164 en la misma columna de siempre
# (p. ej. "+525512345678"); no hay columna nueva ni migración de esquema.
# Cada renglón: (nombre, código ISO, código de país con +, largos
# nacionales válidos sin el código). El orden es el del selector y
# México (+52) va preseleccionado. Varios países comparten el +1.
PHONE_COUNTRIES = (
    ("México", "MX", "+52", (10,)),
    ("Estados Unidos", "US", "+1", (10,)),
    ("Canadá", "CA", "+1", (10,)),
    ("Colombia", "CO", "+57", (10,)),
    ("Argentina", "AR", "+54", (10,)),
    ("Chile", "CL", "+56", (9,)),
    ("Perú", "PE", "+51", (9,)),
    ("Brasil", "BR", "+55", (10, 11)),
    ("España", "ES", "+34", (9,)),
    ("Guatemala", "GT", "+502", (8,)),
    ("Costa Rica", "CR", "+506", (8,)),
    ("Panamá", "PA", "+507", (8,)),
    ("República Dominicana", "DO", "+1", (10,)),
    ("Ecuador", "EC", "+593", (9,)),
    ("Bolivia", "BO", "+591", (8,)),
    ("Paraguay", "PY", "+595", (9,)),
    ("Uruguay", "UY", "+598", (8,)),
    ("Venezuela", "VE", "+58", (10,)),
    ("El Salvador", "SV", "+503", (8,)),
    ("Honduras", "HN", "+504", (8,)),
    ("Nicaragua", "NI", "+505", (8,)),
    ("Puerto Rico", "PR", "+1", (10,)),
)

PHONE_INVALID_MESSAGE = (
    "Escribe un celular válido con su código de país "
    "(p. ej. +52 55 1234 5678)."
)

# Largos nacionales por código de país (sin +); el +1 se comparte.
_PHONE_LENGTHS_BY_CODE = {}
for _name, _iso, _code, _lengths in PHONE_COUNTRIES:
    _PHONE_LENGTHS_BY_CODE.setdefault(_code[1:], set()).update(_lengths)
# Código de país (sin +) por ISO, para el país por defecto.
_PHONE_CODE_BY_ISO = {iso: code[1:] for _name, iso, code, _l in PHONE_COUNTRIES}


def _phone_code_digits(country_code):
    """Código de país conocido en dígitos (sin +) o "" si no calza."""
    cleaned = re.sub(r"[\s\-().]", "", str(country_code or ""))
    digits = cleaned[1:] if cleaned.startswith("+") else cleaned
    return digits if digits in _PHONE_LENGTHS_BY_CODE else ""


def _match_phone_code(digits):
    """Código conocido (sin +) que encabeza ``digits`` dejando un largo
    nacional válido; prefiere el código más largo si hay ambigüedad.
    Devuelve "" si ninguno calza."""
    for code in sorted(_PHONE_LENGTHS_BY_CODE, key=len, reverse=True):
        if digits.startswith(code) and (
            len(digits) - len(code) in _PHONE_LENGTHS_BY_CODE[code]
        ):
            return code
    return ""


def normalize_phone(value, default_country="MX", country_code=None):
    """Normaliza un celular a E.164 ("+<código><nacional>") o "" si es
    inválido.

    Quita espacios, guiones, paréntesis y puntos. Con "+" manda el "+":
    valida código conocido y largo nacional. Si viene ``country_code``
    (el selector del formulario) y el número es nacional válido para ese
    código, se le antepone; si ya trae ese código pegado y calza, no se
    duplica; si no calza con ese código, es inválido. Sin "+" ni
    selector, un número nacional del país por defecto se trata como de
    ese país (con MX: diez dígitos = mexicano, con prioridad sobre un
    código pegado) y un código pegado sin "+" solo se acepta si calza
    código conocido + largo válido.
    """
    cleaned = re.sub(r"[\s\-().]", "", str(value or ""))
    if not cleaned:
        return ""
    if cleaned.startswith("+"):
        digits = cleaned[1:]
        if not digits.isdigit() or not _match_phone_code(digits):
            return ""
        return "+" + digits
    if not cleaned.isdigit():
        return ""
    digits = cleaned
    if country_code is not None:
        code = _phone_code_digits(country_code)
        if not code:
            return ""
        if len(digits) in _PHONE_LENGTHS_BY_CODE[code]:
            return "+" + code + digits
        if digits.startswith(code) and (
            len(digits) - len(code) in _PHONE_LENGTHS_BY_CODE[code]
        ):
            return "+" + digits
        return ""
    default_code = _PHONE_CODE_BY_ISO.get(
        str(default_country or "").strip().upper(), "52")
    if len(digits) in _PHONE_LENGTHS_BY_CODE[default_code]:
        return "+" + default_code + digits
    if _match_phone_code(digits):
        return "+" + digits
    return ""


def valid_phone(value, default_country="MX", country_code=None):
    return bool(normalize_phone(value, default_country, country_code))


def phone_lookup_candidates(value, country_code=None):
    """Candidatos únicos, en orden, para buscar un celular guardado:
    [E.164 normalizado, valor pelado transitorio].

    El pelado permite encontrar filas viejas aún sin migrar: si la
    entrada son diez dígitos incluye esos diez, y si normaliza a +52
    más diez dígitos incluye también el nacional de diez. Para números de otro
    país solo va el E.164 (el nacional pelado chocaría con un mexicano
    viejo). Entrada inválida: lista vacía.
    """
    normalized = normalize_phone(value, country_code=country_code)
    if not normalized:
        return []
    candidates = [normalized]
    if normalized.startswith("+52") and len(normalized) == 13:
        candidates.append(normalized[3:])
    return candidates


def split_phone(value):
    """Separa un celular guardado en (código con +, número nacional)
    para preseleccionar el selector del formulario. Una fila vieja de
    diez dígitos pelados se trata como mexicana (+52); con +1 basta que
    quede +1. Si no calza, devuelve ("+52", dígitos) para que la
    persona lo corrija en el formulario."""
    normalized = normalize_phone(value)
    if normalized:
        code = _match_phone_code(normalized[1:])
        return "+" + code, normalized[1 + len(code):]
    return "+52", re.sub(r"\D", "", str(value or ""))


# ---------------------------------------------------------------- helpers
def db():
    return Session()


def current_user():
    uid = session.get("user_id")
    if not uid:
        return None
    s = db()
    try:
        return s.get(User, uid)
    finally:
        s.close()


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not session.get("user_id"):
            flash("Primero inicia sesión.", "warn")
            return redirect(url_for("login"))
        return fn(*a, **kw)
    return wrapper


def admin_required(fn):
    """Solo administradores (o el dueño). Se verifica contra la base de
    datos, no contra la sesión: si a alguien le quitan el rol, su sesión
    vieja no le sirve."""
    @wraps(fn)
    def wrapper(*a, **kw):
        uid = session.get("user_id")
        if not uid:
            abort(403)
        s = db()
        try:
            user = s.get(User, uid)
            if not user or not user.is_admin_effective:
                abort(403)
        finally:
            s.close()
        return fn(*a, **kw)
    return wrapper


def owner_required(fn):
    """Solo el dueño (Erick) puede gestionar administradores."""
    @wraps(fn)
    def wrapper(*a, **kw):
        s = db()
        try:
            user = s.get(User, session.get("user_id"))
            if not user or not user.is_owner:
                abort(403)
        finally:
            s.close()
        return fn(*a, **kw)
    return wrapper


@app.context_processor
def inject_current_user():
    """El usuario actual para las plantillas, leído de la base de datos."""
    return {"me": current_user()}


@app.template_filter("fecha")
def fecha_filter(value):
    return to_cdmx(value).strftime("%d/%m/%Y") if value else "—"


@app.template_filter("fecha_hora")
def fecha_hora_filter(value):
    return to_cdmx(value).strftime("%d/%m/%Y %H:%M") if value else "—"


def find_user_by_login(s, login):
    """Busca por correo o por celular. El celular se busca por candidatos
    en orden (E.164 y luego el pelado mexicano transitorio), así entra
    igual quien escribe 5512345678, +52 55 1234 5678 o 525512345678."""
    login = (login or "").strip()
    if "@" in login:
        return s.query(User).filter(func.lower(User.email) == login.lower()).first()
    for candidate in phone_lookup_candidates(login):
        user = s.query(User).filter(User.phone == candidate).first()
        if user is not None:
            return user
    return None


def admin_user(s):
    """El administrador en sesión, leído de la base (para auditoría)."""
    return s.get(User, session.get("user_id"))


def log_movimiento(s, admin, action, detail):
    """Registra un movimiento de auditoría. No hace commit: va en la
    misma transacción que el cambio que describe."""
    label = ""
    if admin is not None:
        label = admin.name + (f" ({admin.email})" if admin.email else "")
    s.add(Movimiento(admin_id=admin.id if admin else None,
                     admin_label=label, action=action, detail=detail))


# ---------------------------------------------------------------- ajustes del simulado
def get_setting_int(s, key, default):
    row = s.query(Setting).filter(Setting.key == key).first()
    try:
        value = int(row.value) if row else default
    except (TypeError, ValueError):
        return default
    return value if value > 0 else default


def set_setting(s, key, value):
    row = s.query(Setting).filter(Setting.key == key).first()
    if row is None:
        s.add(Setting(key=key, value=str(value)))
    else:
        row.value = str(value)


def simulado_config(s):
    """(preguntas, minutos) configurados para el simulado FM."""
    return (get_setting_int(s, "simulado_preguntas", DEFAULT_SIMULADO_PREGUNTAS),
            get_setting_int(s, "simulado_minutos", DEFAULT_SIMULADO_MINUTOS))


# ---------------------------------------------------------------- intentos
def published_questions(s):
    return s.query(Question).filter(Question.status == "publicada")


def create_attempt(s, user_id, kind, questions, filter_label, minutes=None):
    """Crea el intento con snapshot de cada pregunta. No hace commit."""
    now = utcnow()
    attempt = Attempt(
        user_id=user_id, kind=kind, status="en_curso",
        filter_label=filter_label, started_at=now,
        expires_at=(now + timedelta(minutes=minutes)) if minutes else None,
        total_questions=len(questions))
    s.add(attempt)
    s.flush()
    for i, q in enumerate(questions, start=1):
        s.add(AttemptQuestion(
            attempt_id=attempt.id, question_id=q.id, position=i,
            snap_title=q.title, snap_stem=q.stem,
            snap_option_a=q.option_a, snap_option_b=q.option_b,
            snap_option_c=q.option_c, snap_option_d=q.option_d,
            snap_option_e=q.option_e, snap_answer_key=q.answer_key,
            snap_solution=q.solution,
            snap_module=q.module.label if q.module else "",
            snap_chapter=q.chapter.label if q.chapter else "",
            snap_topic=q.topic.name if q.topic else ""))
    s.flush()
    return attempt


def submit_attempt(s, attempt):
    """Entrega el intento: califica contra el snapshot. No hace commit."""
    rows = attempt.questions
    correct = sum(1 for r in rows if r.is_correct)
    attempt.status = "entregado"
    attempt.submitted_at = utcnow()
    attempt.correct_count = correct
    attempt.total_questions = len(rows)
    attempt.score_percent = (round(100.0 * correct / len(rows), 1)
                             if rows else 0.0)
    return attempt


def maybe_expire(s, attempt):
    """Si el simulado ya venció (reloj del servidor), se entrega solo.
    Devuelve True si lo entregó en esta llamada. No hace commit."""
    if attempt.status != "en_curso" or not attempt.expires_at:
        return False
    if _naive(utcnow()) >= _naive(attempt.expires_at):
        submit_attempt(s, attempt)
        return True
    return False


def attempt_pending(attempt):
    """(en blanco, marcadas) para pedir confirmación al entregar. En
    práctica, una pregunta sin comprobar cuenta como pendiente."""
    blanks = 0
    for r in attempt.questions:
        if attempt.kind == "practica":
            if r.checked_at is None:
                blanks += 1
        elif r.selected_answer is None:
            blanks += 1
    flagged = sum(1 for r in attempt.questions if r.flagged)
    return blanks, flagged


def breakdown(rows, attr):
    """Desglose por módulo/capítulo/tema desde el snapshot, en orden de
    aparición: etiqueta, correctas, total, %, banda, muestra pequeña."""
    groups = {}
    for r in rows:
        label = getattr(r, attr) or "Sin clasificar"
        g = groups.setdefault(label, {"label": label, "correct": 0, "total": 0})
        g["total"] += 1
        if r.is_correct:
            g["correct"] += 1
    result = []
    for g in groups.values():
        pct = round(100.0 * g["correct"] / g["total"], 1) if g["total"] else 0.0
        result.append({**g, "percent": pct, "band": band_for(pct),
                       "small": g["total"] < SMALL_SAMPLE})
    return result


def results_data(attempt):
    rows = attempt.questions
    return {
        "attempt": attempt, "rows": rows,
        "by_module": breakdown(rows, "snap_module"),
        "by_chapter": breakdown(rows, "snap_chapter"),
        "by_topic": breakdown(rows, "snap_topic"),
        "band": band_for(attempt.score_percent),
    }


def get_own_attempt(s, attempt_id, allow_admin=False):
    """Intento del alumno en sesión (o cualquiera si allow_admin y es
    admin). Ajeno o inexistente -> 404, sin filtrar que existe."""
    attempt = s.get(Attempt, attempt_id)
    if attempt is None:
        abort(404)
    if attempt.user_id != session.get("user_id"):
        user = s.get(User, session.get("user_id"))
        if not (allow_admin and user and user.is_admin_effective):
            abort(404)
    return attempt


def get_or_create_topic(s, chapter_id, name):
    """Tema por nombre dentro del capítulo (sin distinguir mayúsculas);
    lo crea si falta. No hace commit."""
    name = " ".join(str(name or "").split())
    topic = (s.query(Topic)
             .filter(Topic.chapter_id == chapter_id,
                     func.lower(Topic.name) == name.lower()).first())
    if topic is None:
        topic = Topic(chapter_id=chapter_id, name=name)
        s.add(topic)
        s.flush()
    return topic


# ---------------------------------------------------------------- sesión compartida (SSO del portal)
@app.before_request
def _link_shared_session():
    """Vincula la sesión compartida del portal con el usuario local.

    La sesión que pone el portal lleva central_id (AMT-XXXXXX) y los datos
    del alumno (central_name, central_email, central_phone, apps). Aquí se
    busca el User local por central_id; si no existe, se vincula una
    cuenta previa sin central_id por correo o celular normalizado, o se
    crea el registro local con is_admin=False y contraseña aleatoria.
    Los roles de admin son POR APP: el is_admin local manda siempre.
    Sin central_id en sesión (login local) no se hace nada.

    Guardia de acceso por app: si apps['examenes'] es False, el alumno no
    entra (salvo dueño/administradores, y salvo /login, /registro,
    /salir, /salud, estáticos y los endpoints internos).
    """
    central_id = session.get("central_id")
    if not central_id:
        return None
    # La sesión compartida dura 12 h (PERMANENT_SESSION_LIFETIME): hay que
    # marcarla permanente aquí para que la cookie no pierda su vigencia.
    session.permanent = True
    user = None
    s = db()
    try:
        uid = session.get("user_id")
        if uid:
            user = s.get(User, uid)
            if user is not None and user.central_id != central_id:
                # El usuario local en sesión está vinculado a otro central_id.
                user = None
        if user is None:
            user = s.query(User).filter(User.central_id == central_id).first()
        name = (session.get("central_name") or "").strip()
        email = (session.get("central_email") or "").strip() or None
        phone = normalize_phone(session.get("central_phone")) or None

        def _find_unlinked_prior():
            """Cuenta local previa sin central_id: primero por correo y
            luego por candidatos de teléfono (E.164 y pelado)."""
            if email:
                prior = s.query(User).filter(
                    func.lower(User.email) == email.lower(),
                    User.central_id.is_(None)).first()
                if prior is not None:
                    return prior
            if phone:
                for candidate in phone_lookup_candidates(phone):
                    prior = s.query(User).filter(
                        User.phone == candidate,
                        User.central_id.is_(None)).first()
                    if prior is not None:
                        return prior
            return None

        def _adopt_e164(target):
            """Si la fila trae el celular viejo pelado (o ninguno) y el
            E.164 entrante es el mismo número, se actualiza a E.164 salvo
            que otra fila ya tenga ese E.164."""
            if not phone or target.phone == phone:
                return
            if target.phone and normalize_phone(target.phone) != phone:
                return
            clash = s.query(User).filter(
                User.phone == phone, User.id != target.id).first()
            if clash is None:
                target.phone = phone

        if user is not None:
            if phone and user.phone and user.phone != phone \
                    and normalize_phone(user.phone) == phone:
                _adopt_e164(user)
                try:
                    s.commit()
                except Exception:
                    s.rollback()
                    user = s.query(User).filter(
                        User.central_id == central_id).first()
        else:
            user = _find_unlinked_prior()
            if user is not None:
                user.central_id = central_id
                _adopt_e164(user)
                try:
                    s.commit()
                except Exception:
                    s.rollback()
                    user = _find_unlinked_prior()
                    if user is not None:
                        user.central_id = central_id
                        try:
                            s.commit()
                        except Exception:
                            s.rollback()
                            user = None
            else:
                user = User(name=name or "Alumno AMAT", email=email,
                            phone=phone, central_id=central_id,
                            is_admin=False, is_test_data=False)
                # Contraseña aleatoria sin uso: el acceso es por la
                # sesión compartida del portal.
                user.set_password(secrets.token_urlsafe(32))
                s.add(user)
                try:
                    s.commit()
                except Exception:
                    # El correo o el celular ya existen en una cuenta
                    # local sin central_id: se vincula esa cuenta.
                    s.rollback()
                    user = _find_unlinked_prior()
                    if user is not None:
                        user.central_id = central_id
                        _adopt_e164(user)
                        try:
                            s.commit()
                        except Exception:
                            s.rollback()
                            user = None
        if user is not None:
            session["user_id"] = user.id
            session["is_admin"] = bool(user.is_admin_effective)
            session["is_owner"] = bool(user.is_owner)
    finally:
        s.close()
    apps = session.get("apps") or {}
    if apps.get("examenes", True) is False:
        exempt = (request.path in ("/login", "/registro", "/salir",
                                   "/logout", "/salud")
                  or request.path.startswith("/static")
                  or request.path.startswith("/internal/"))
        is_staff = bool(user and user.is_admin_effective)
        if not exempt and not is_staff:
            return render_template("sin_acceso.html"), 403
    return None


# ---------------------------------------------------------------- rutas públicas / alumno
@app.route("/")
def index():
    if current_user():
        return redirect(url_for("dashboard"))
    return render_template("index.html")


@app.route("/registro", methods=["GET", "POST"])
def register():
    """No hay registro local: el registro único vive en el portal."""
    return redirect("https://lab.amat.mx/registro", code=302)


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        s = db()
        try:
            user = find_user_by_login(s, request.form.get("login"))
            if user and user.check_password(request.form.get("password", "")):
                session.permanent = True
                session["user_id"] = user.id
                session["is_admin"] = bool(user.is_admin_effective)
                session["is_owner"] = bool(user.is_owner)
                return redirect(url_for("admin" if user.is_admin_effective
                                        else "dashboard"))
            if user:
                flash("Correo/celular o contraseña incorrectos.", "error")
            else:
                # La cuenta local solo se crea al entrar por SSO desde el
                # portal: quien se registró en el Laboratorio y nunca
                # entró aquí no tiene cuenta local todavía.
                flash("No tienes una cuenta local en esta app todavía. Si te "
                      "registraste en el Laboratorio, entra desde "
                      "lab.amat.mx para crearla.", "error")
        finally:
            s.close()
    return render_template("login.html")


@app.route("/salir")
def logout():
    session.clear()
    return redirect(url_for("index"))


def _expire_user_attempts(s, user_id):
    """Entrega los simulados vencidos del alumno (para listados)."""
    changed = False
    for attempt in s.query(Attempt).filter(
            Attempt.user_id == user_id,
            Attempt.status == "en_curso").all():
        changed = maybe_expire(s, attempt) or changed
    if changed:
        s.commit()


@app.route("/mis-examenes")
@login_required
def dashboard():
    """Panel del alumno: banco publicado disponible, iniciar simulado FM,
    práctica por capítulo o tema, intentos en curso e historial reciente."""
    s = db()
    try:
        _expire_user_attempts(s, session["user_id"])
        preguntas_cfg, minutos_cfg = simulado_config(s)
        available = published_questions(s).count()
        chapters = (s.query(Chapter).join(Module)
                    .order_by(Module.sort, Chapter.sort, Chapter.id).all())
        chapter_rows = []
        topic_rows = []
        for chapter in chapters:
            count = published_questions(s).filter(
                Question.chapter_id == chapter.id).count()
            chapter_rows.append({"chapter": chapter, "count": count})
            for topic in chapter.topics:
                tcount = published_questions(s).filter(
                    Question.topic_id == topic.id).count()
                if tcount:
                    topic_rows.append({"topic": topic, "chapter": chapter,
                                       "count": tcount})
        attempts = (s.query(Attempt)
                    .filter(Attempt.user_id == session["user_id"])
                    .order_by(Attempt.started_at.desc(), Attempt.id.desc())
                    .all())
        en_curso = [a for a in attempts if a.status == "en_curso"]
        recientes = attempts[:10]
        return render_template(
            "dashboard.html", available=available,
            preguntas_cfg=preguntas_cfg, minutos_cfg=minutos_cfg,
            chapter_rows=chapter_rows, topic_rows=topic_rows,
            en_curso=en_curso, recientes=recientes)
    finally:
        s.close()


@app.route("/historial")
@login_required
def historial():
    s = db()
    try:
        _expire_user_attempts(s, session["user_id"])
        attempts = (s.query(Attempt)
                    .filter(Attempt.user_id == session["user_id"])
                    .order_by(Attempt.started_at.desc(), Attempt.id.desc())
                    .all())
        return render_template("historial.html", attempts=attempts)
    finally:
        s.close()


@app.route("/simulado/iniciar", methods=["POST"])
@login_required
def start_simulado():
    s = db()
    try:
        preguntas_cfg, minutos_cfg = simulado_config(s)
        pool = published_questions(s).all()
        if not pool:
            flash("Todavía no hay preguntas publicadas en el banco.", "error")
            return redirect(url_for("dashboard"))
        k = min(preguntas_cfg, len(pool))
        chosen = SystemRandom().sample(pool, k)
        label = "Simulado FM"
        if k < preguntas_cfg:
            label = (f"Simulado FM ({k} de {preguntas_cfg} preguntas: "
                     f"es todo el banco publicado por ahora)")
            flash(f"Aviso: el banco publicado tiene {len(pool)} pregunta(s), "
                  f"así que este simulado trae {k} en vez de "
                  f"{preguntas_cfg}.", "warn")
        attempt = create_attempt(s, session["user_id"], "simulado", chosen,
                                 label, minutes=minutos_cfg)
        s.commit()
        return redirect(url_for("attempt_view", attempt_id=attempt.id))
    finally:
        s.close()


@app.route("/practica/iniciar", methods=["POST"])
@login_required
def start_practica():
    s = db()
    try:
        chapter_id = request.form.get("capitulo_id", type=int)
        topic_id = request.form.get("tema_id", type=int)
        cantidad = request.form.get("cantidad", type=int)
        if bool(chapter_id) == bool(topic_id):
            flash("Elige un capítulo o un tema (solo uno) para practicar.",
                  "error")
            return redirect(url_for("dashboard"))
        query = published_questions(s)
        if chapter_id:
            chapter = s.get(Chapter, chapter_id)
            if chapter is None:
                flash("Ese capítulo no existe.", "error")
                return redirect(url_for("dashboard"))
            query = query.filter(Question.chapter_id == chapter.id)
            label = f"Práctica · {chapter.label}"
        else:
            topic = s.get(Topic, topic_id)
            if topic is None:
                flash("Ese tema no existe.", "error")
                return redirect(url_for("dashboard"))
            query = query.filter(Question.topic_id == topic.id)
            label = f"Práctica · {topic.name} ({topic.chapter.label})"
        pool = query.all()
        if not pool:
            flash("No hay preguntas publicadas para esa práctica todavía.",
                  "error")
            return redirect(url_for("dashboard"))
        if not cantidad or cantidad < 1 or cantidad > len(pool):
            flash(f"El número de preguntas debe estar entre 1 y "
                  f"{len(pool)} (las publicadas disponibles).", "error")
            return redirect(url_for("dashboard"))
        chosen = SystemRandom().sample(pool, cantidad)
        attempt = create_attempt(s, session["user_id"], "practica", chosen,
                                 label)
        s.commit()
        return redirect(url_for("attempt_view", attempt_id=attempt.id))
    finally:
        s.close()


@app.route("/intento/<int:attempt_id>")
@login_required
def attempt_view(attempt_id):
    """Una pregunta por vez (?q=posición), con resumen clicable. Si el
    simulado venció, se entrega solo y se va a resultados."""
    s = db()
    try:
        attempt = get_own_attempt(s, attempt_id)
        if maybe_expire(s, attempt):
            s.commit()
            flash("Se acabó el tiempo: tu simulado se entregó "
                  "automáticamente.", "warn")
            return redirect(url_for("attempt_results",
                                    attempt_id=attempt.id))
        if attempt.status == "entregado":
            return redirect(url_for("attempt_results",
                                    attempt_id=attempt.id))
        total = len(attempt.questions)
        pos = request.args.get("q", 1, type=int) or 1
        pos = max(1, min(pos, total)) if total else 1
        current = attempt.questions[pos - 1] if total else None
        blanks, flagged = attempt_pending(attempt)
        expires_ms = None
        if attempt.expires_at:
            expires_ms = int(_naive(attempt.expires_at)
                             .replace(tzinfo=timezone.utc).timestamp() * 1000)
        return render_template(
            "intento.html", attempt=attempt, rows=attempt.questions,
            current=current, pos=pos, total=total, blanks=blanks,
            flagged=flagged, expires_ms=expires_ms)
    finally:
        s.close()


@app.route("/intento/<int:attempt_id>/guardar", methods=["POST"])
@login_required
def attempt_save(attempt_id):
    """Guarda la respuesta/marca de la pregunta actual y navega, comprueba
    (práctica) o entrega según la acción. Todo se valida en servidor."""
    s = db()
    try:
        attempt = get_own_attempt(s, attempt_id)
        if maybe_expire(s, attempt):
            s.commit()
            flash("Se acabó el tiempo: tu simulado se entregó "
                  "automáticamente.", "warn")
            return redirect(url_for("attempt_results",
                                    attempt_id=attempt.id))
        if attempt.status == "entregado":
            return redirect(url_for("attempt_results",
                                    attempt_id=attempt.id))
        total = len(attempt.questions)
        pos = request.form.get("posicion", 1, type=int) or 1
        pos = max(1, min(pos, total)) if total else 1
        row = attempt.questions[pos - 1] if total else None
        accion = request.form.get("accion", "guardar")
        if row is not None:
            locked = (attempt.kind == "practica"
                      and row.checked_at is not None)
            if not locked:
                answer = (request.form.get("respuesta") or "").strip().upper()
                row.selected_answer = answer if answer in ANSWER_KEYS else None
                row.flagged = request.form.get("marcada") == "1"
            if accion == "comprobar" and attempt.kind == "practica":
                if locked:
                    pass  # ya estaba bloqueada; se muestra la retroalimentación
                elif row.selected_answer is None:
                    s.commit()
                    flash("Elige una opción antes de comprobar.", "warn")
                    return redirect(url_for("attempt_view",
                                            attempt_id=attempt.id, q=pos))
                else:
                    row.checked_at = utcnow()
        s.commit()
        if accion == "anterior":
            pos = max(1, pos - 1)
        elif accion == "siguiente":
            pos = min(total, pos + 1)
        elif accion.startswith("ir_"):
            try:
                pos = max(1, min(int(accion[3:]), total))
            except ValueError:
                pass
        elif accion == "entregar":
            return _deliver(s, attempt,
                            confirm=request.form.get("confirm") == "1")
        return redirect(url_for("attempt_view", attempt_id=attempt.id, q=pos))
    finally:
        s.close()


def _deliver(s, attempt, confirm=False):
    """Entrega o pide confirmación si hay blancos/marcadas sin confirmar."""
    if attempt.status == "entregado":
        return redirect(url_for("attempt_results", attempt_id=attempt.id))
    blanks, flagged = attempt_pending(attempt)
    if (blanks or flagged) and not confirm:
        return redirect(url_for("attempt_confirm", attempt_id=attempt.id))
    submit_attempt(s, attempt)
    s.commit()
    return redirect(url_for("attempt_results", attempt_id=attempt.id))


@app.route("/intento/<int:attempt_id>/entregar", methods=["GET", "POST"])
@login_required
def attempt_confirm(attempt_id):
    """Confirmación de entrega (funciona sin JS): GET muestra la pantalla
    si hay blancos/marcadas; POST con confirm=1 entrega."""
    s = db()
    try:
        attempt = get_own_attempt(s, attempt_id)
        if maybe_expire(s, attempt):
            s.commit()
            flash("Se acabó el tiempo: tu simulado se entregó "
                  "automáticamente.", "warn")
            return redirect(url_for("attempt_results",
                                    attempt_id=attempt.id))
        if attempt.status == "entregado":
            return redirect(url_for("attempt_results",
                                    attempt_id=attempt.id))
        if request.method == "POST":
            return _deliver(s, attempt,
                            confirm=request.form.get("confirm") == "1")
        blanks, flagged = attempt_pending(attempt)
        if not blanks and not flagged:
            return _deliver(s, attempt, confirm=True)
        return render_template("confirmar_entrega.html", attempt=attempt,
                               blanks=blanks, flagged=flagged)
    finally:
        s.close()


@app.route("/intento/<int:attempt_id>/resultados")
@login_required
def attempt_results(attempt_id):
    s = db()
    try:
        attempt = get_own_attempt(s, attempt_id, allow_admin=True)
        if maybe_expire(s, attempt):
            s.commit()
        if attempt.status != "entregado":
            return redirect(url_for("attempt_view", attempt_id=attempt.id))
        data = results_data(attempt)
        data["student"] = attempt.user
        data["is_admin_view"] = attempt.user_id != session.get("user_id")
        return render_template("resultados.html", **data)
    finally:
        s.close()


# ---------------------------------------------------------------- admin
@app.route("/admin")
@login_required
@admin_required
def admin():
    s = db()
    try:
        preguntas_cfg, minutos_cfg = simulado_config(s)
        users = s.query(User).order_by(User.name).all()
        counts = {
            "publicadas": published_questions(s).count(),
            "borradores": s.query(Question).filter(
                Question.status == "borrador").count(),
            "modulos": s.query(Module).count(),
            "capitulos": s.query(Chapter).count(),
            "temas": s.query(Topic).count(),
            "outcomes": s.query(Outcome).count(),
            "skills": s.query(Skill).count(),
            "intentos": s.query(Attempt).count(),
            "entregados": s.query(Attempt).filter(
                Attempt.status == "entregado").count(),
            "alumnos": s.query(User).count(),
        }
        return render_template("admin.html", counts=counts, users=users,
                               preguntas_cfg=preguntas_cfg,
                               minutos_cfg=minutos_cfg)
    finally:
        s.close()


@app.route("/admin/ajustes", methods=["POST"])
@login_required
@admin_required
def admin_settings():
    s = db()
    try:
        preguntas = request.form.get("simulado_preguntas", type=int)
        minutos = request.form.get("simulado_minutos", type=int)
        if not preguntas or not (1 <= preguntas <= 200):
            flash("Las preguntas del simulado deben estar entre 1 y 200.",
                  "error")
            return redirect(url_for("admin"))
        if not minutos or not (1 <= minutos <= 600):
            flash("Los minutos del simulado deben estar entre 1 y 600.",
                  "error")
            return redirect(url_for("admin"))
        set_setting(s, "simulado_preguntas", preguntas)
        set_setting(s, "simulado_minutos", minutos)
        log_movimiento(s, admin_user(s), "ajustes_simulado",
                       f"Simulado FM configurado a {preguntas} preguntas / "
                       f"{minutos} minutos.")
        s.commit()
        flash("Ajustes del simulado guardados.", "ok")
        return redirect(url_for("admin"))
    finally:
        s.close()


def _catalogs(s):
    return {
        "modules": s.query(Module).order_by(Module.sort, Module.id).all(),
        "chapters": (s.query(Chapter).join(Module)
                     .order_by(Module.sort, Chapter.sort, Chapter.id).all()),
        "topics": (s.query(Topic).join(Chapter)
                   .order_by(Chapter.sort, Topic.name).all()),
        "outcomes": s.query(Outcome).order_by(Outcome.code).all(),
        "skills": s.query(Skill).order_by(Skill.code).all(),
    }


@app.route("/admin/preguntas")
@login_required
@admin_required
def admin_questions():
    s = db()
    try:
        query = s.query(Question)
        module_id = request.args.get("modulo_id", type=int)
        chapter_id = request.args.get("capitulo_id", type=int)
        topic_id = request.args.get("tema_id", type=int)
        status = (request.args.get("estado") or "").strip()
        q = (request.args.get("q") or "").strip()
        if module_id:
            query = query.filter(Question.module_id == module_id)
        if chapter_id:
            query = query.filter(Question.chapter_id == chapter_id)
        if topic_id:
            query = query.filter(Question.topic_id == topic_id)
        if status in QUESTION_STATUSES:
            query = query.filter(Question.status == status)
        if q:
            query = query.filter(
                func.lower(Question.title).like(f"%{q.lower()}%"))
        questions = (query.order_by(Question.module_id, Question.chapter_id,
                                    Question.id).limit(500).all())
        return render_template(
            "admin_preguntas.html", questions=questions, **_catalogs(s),
            filtro={"modulo_id": module_id, "capitulo_id": chapter_id,
                    "tema_id": topic_id, "estado": status, "q": q})
    finally:
        s.close()


def _question_from_form(s, form):
    """Valida el formulario de pregunta. Devuelve (datos, error). El tema
    puede ser uno existente o texto nuevo (se crea en el capítulo)."""
    def clean(name):
        return (form.get(name) or "").strip()
    data = {
        "title": clean("title"), "stem": clean("stem"),
        "option_a": clean("option_a"), "option_b": clean("option_b"),
        "option_c": clean("option_c"), "option_d": clean("option_d"),
        "option_e": clean("option_e"),
        "answer_key": clean("answer_key").upper(),
        "solution": clean("solution"),
        "status": clean("status") or "borrador",
        "difficulty": clean("difficulty") or None,
    }
    required = ["title", "stem", "option_a", "option_b", "option_c",
                "option_d", "option_e", "solution"]
    if any(not data[k] for k in required):
        return None, "Completa título, enunciado, las cinco opciones y la solución."
    if data["answer_key"] not in ANSWER_KEYS:
        return None, "La clave debe ser una letra de la A a la E."
    if data["status"] not in QUESTION_STATUSES:
        return None, "El estado debe ser borrador o publicada."
    if data["difficulty"] and data["difficulty"] not in DIFFICULTIES:
        return None, "La dificultad debe ser fácil, media o difícil (o vacía)."
    module = s.get(Module, form.get("module_id", type=int) or -1)
    chapter = s.get(Chapter, form.get("chapter_id", type=int) or -1)
    if module is None or chapter is None:
        return None, "Elige módulo y capítulo del catálogo."
    if chapter.module_id != module.id:
        return None, "Ese capítulo no pertenece al módulo elegido."
    data["module_id"] = module.id
    data["chapter_id"] = chapter.id
    topic_new = clean("topic_new")
    if topic_new:
        data["topic_id"] = get_or_create_topic(s, chapter.id, topic_new).id
    else:
        topic = s.get(Topic, form.get("topic_id", type=int) or -1)
        if topic is None:
            return None, "Elige un tema existente o escribe uno nuevo."
        if topic.chapter_id != chapter.id:
            return None, "Ese tema no pertenece al capítulo elegido."
        data["topic_id"] = topic.id
    outcome_id = form.get("outcome_id", type=int)
    skill_id = form.get("skill_id", type=int)
    if outcome_id and s.get(Outcome, outcome_id) is None:
        return None, "Ese outcome no existe."
    if skill_id and s.get(Skill, skill_id) is None:
        return None, "Esa skill no existe."
    data["outcome_id"] = outcome_id or None
    data["skill_id"] = skill_id or None
    return data, None


@app.route("/admin/preguntas/nueva")
@login_required
@admin_required
def admin_question_new():
    s = db()
    try:
        return render_template("admin_pregunta_form.html", question=None,
                               **_catalogs(s))
    finally:
        s.close()


@app.route("/admin/preguntas", methods=["POST"])
@login_required
@admin_required
def admin_question_create():
    s = db()
    try:
        data, error = _question_from_form(s, request.form)
        if error:
            s.rollback()
            flash(error, "error")
            return redirect(url_for("admin_question_new"))
        question = Question(**data)
        s.add(question)
        s.flush()
        log_movimiento(s, admin_user(s), "crear_pregunta",
                       f"Creó la pregunta «{question.title}» "
                       f"({question.status}).")
        s.commit()
        flash("Pregunta creada.", "ok")
        return redirect(url_for("admin_question_detail",
                                question_id=question.id))
    finally:
        s.close()


@app.route("/admin/preguntas/<int:question_id>")
@login_required
@admin_required
def admin_question_detail(question_id):
    """Vista previa renderizada (KaTeX) de la pregunta guardada."""
    s = db()
    try:
        question = s.get(Question, question_id)
        if question is None:
            abort(404)
        return render_template("admin_pregunta_detalle.html",
                               question=question)
    finally:
        s.close()


@app.route("/admin/preguntas/<int:question_id>/editar",
           methods=["GET", "POST"])
@login_required
@admin_required
def admin_question_edit(question_id):
    s = db()
    try:
        question = s.get(Question, question_id)
        if question is None:
            abort(404)
        if request.method == "POST":
            data, error = _question_from_form(s, request.form)
            if error:
                s.rollback()
                flash(error, "error")
                return redirect(url_for("admin_question_edit",
                                        question_id=question.id))
            for key, value in data.items():
                setattr(question, key, value)
            log_movimiento(s, admin_user(s), "editar_pregunta",
                           f"Editó la pregunta «{question.title}» "
                           f"({question.status}).")
            s.commit()
            flash("Pregunta actualizada. Los intentos ya creados conservan "
                  "su foto original.", "ok")
            return redirect(url_for("admin_question_detail",
                                    question_id=question.id))
        return render_template("admin_pregunta_form.html", question=question,
                               **_catalogs(s))
    finally:
        s.close()


def _set_question_status(question_id, status):
    s = db()
    try:
        question = s.get(Question, question_id)
        if question is None:
            abort(404)
        question.status = status
        log_movimiento(
            s, admin_user(s),
            "publicar_pregunta" if status == "publicada"
            else "despublicar_pregunta",
            f"{'Publicó' if status == 'publicada' else 'Despublicó'} la "
            f"pregunta «{question.title}».")
        s.commit()
        flash("Pregunta publicada." if status == "publicada"
              else "Pregunta despublicada (quedó en borrador).", "ok")
        return redirect(request.referrer or url_for("admin_questions"))
    finally:
        s.close()


@app.route("/admin/preguntas/<int:question_id>/publicar", methods=["POST"])
@login_required
@admin_required
def admin_question_publish(question_id):
    return _set_question_status(question_id, "publicada")


@app.route("/admin/preguntas/<int:question_id>/despublicar", methods=["POST"])
@login_required
@admin_required
def admin_question_unpublish(question_id):
    return _set_question_status(question_id, "borrador")


@app.route("/admin/preguntas/<int:question_id>/eliminar", methods=["POST"])
@login_required
@admin_required
def admin_question_delete(question_id):
    s = db()
    try:
        question = s.get(Question, question_id)
        if question is None:
            abort(404)
        title = question.title
        # El snapshot protege los intentos: solo se desliga la referencia.
        s.query(AttemptQuestion).filter(
            AttemptQuestion.question_id == question.id).update(
            {"question_id": None}, synchronize_session=False)
        s.delete(question)
        log_movimiento(s, admin_user(s), "eliminar_pregunta",
                       f"Eliminó la pregunta «{title}». Los intentos "
                       f"existentes conservan su foto.")
        s.commit()
        flash("Pregunta eliminada. Los intentos existentes conservan su "
              "foto, así que sus resultados no se pierden.", "ok")
        return redirect(url_for("admin_questions"))
    finally:
        s.close()


# ---------------------------------------------------------------- importación CSV
@app.route("/admin/importar/plantilla.csv")
@login_required
@admin_required
def admin_import_template():
    body = ",".join(CSV_COLUMNS) + "\n"
    return Response(body, mimetype="text/csv", headers={
        "Content-Disposition":
            "attachment; filename=plantilla-preguntas-examenes.csv"})


@app.route("/admin/importar", methods=["GET", "POST"])
@login_required
@admin_required
def admin_import():
    report = None
    if request.method == "POST":
        report = _import_csv(request)
    return render_template("admin_importar.html", report=report,
                           columns=CSV_COLUMNS)


def _import_csv(req):
    """Importa el CSV de 12 columnas. Errores por fila sin frenar el lote;
    duplicados por título+enunciado normalizados contra la BD y el lote;
    crea temas que falten. Devuelve el reporte para la plantilla."""
    estado = (req.form.get("estado") or "borrador").strip()
    if estado not in QUESTION_STATUSES:
        estado = "borrador"
    upload = req.files.get("archivo")
    if upload is None or not upload.filename:
        return {"error": "Elige un archivo CSV.", "importadas": 0,
                "duplicadas": [], "errores": []}
    try:
        text = upload.read().decode("utf-8-sig")
    except UnicodeDecodeError:
        return {"error": "El archivo no es texto UTF-8 válido.",
                "importadas": 0, "duplicadas": [], "errores": []}
    reader = csv.DictReader(io.StringIO(text))
    headers = [(h or "").strip() for h in (reader.fieldnames or [])]
    if headers != CSV_COLUMNS:
        return {"error": "Encabezados inválidos. Se esperaban exactamente: "
                         + ",".join(CSV_COLUMNS),
                "importadas": 0, "duplicadas": [], "errores": []}
    s = db()
    try:
        modules = {m.code.upper(): m for m in s.query(Module).all()}
        chapters = {}
        for chapter in s.query(Chapter).all():
            chapters[(chapter.module_id, chapter.code.upper())] = chapter
        seen = {(normalize_text(q.title), normalize_text(q.stem))
                for q in s.query(Question).all()}
        importadas = 0
        duplicadas = []
        errores = []
        for fila, raw in enumerate(reader, start=2):
            row = {k: (raw.get(k) or "").strip() for k in CSV_COLUMNS}
            if not any(row.values()):
                continue  # fila vacía al final del archivo
            missing = [k for k in CSV_COLUMNS if not row[k]]
            if missing:
                errores.append({"fila": fila, "motivo":
                                "Faltan campos: " + ", ".join(missing)})
                continue
            clave = row["clave"].upper()
            if clave not in ANSWER_KEYS:
                errores.append({"fila": fila, "motivo":
                                f"Clave inválida «{row['clave']}» "
                                f"(debe ser A, B, C, D o E)."})
                continue
            module = modules.get(row["modulo"].upper())
            if module is None:
                errores.append({"fila": fila, "motivo":
                                f"Módulo «{row['modulo']}» no existe en el "
                                f"catálogo."})
                continue
            chapter = chapters.get((module.id, row["capitulo"].upper()))
            if chapter is None:
                errores.append({"fila": fila, "motivo":
                                f"Capítulo «{row['capitulo']}» no existe en "
                                f"el módulo {module.code}."})
                continue
            key = (normalize_text(row["titulo"]),
                   normalize_text(row["enunciado"]))
            if key in seen:
                duplicadas.append({"fila": fila, "titulo": row["titulo"]})
                continue
            topic = get_or_create_topic(s, chapter.id, row["tema"])
            s.add(Question(
                title=row["titulo"], stem=row["enunciado"],
                option_a=row["opcion_a"], option_b=row["opcion_b"],
                option_c=row["opcion_c"], option_d=row["opcion_d"],
                option_e=row["opcion_e"], answer_key=clave,
                solution=row["solucion"], module_id=module.id,
                chapter_id=chapter.id, topic_id=topic.id, status=estado))
            seen.add(key)
            importadas += 1
        log_movimiento(s, admin_user(s), "importar_csv",
                       f"Importó CSV como {estado}: {importadas} "
                       f"importada(s), {len(duplicadas)} duplicada(s), "
                       f"{len(errores)} error(es).")
        s.commit()
        return {"error": None, "estado": estado, "importadas": importadas,
                "duplicadas": duplicadas, "errores": errores}
    finally:
        s.close()


@app.route("/admin/catalogos")
@login_required
@admin_required
def admin_catalogs():
    s = db()
    try:
        catalogs = _catalogs(s)

        def counts(model_fk, rows):
            result = []
            for row in rows:
                total = s.query(Question).filter(model_fk == row.id).count()
                publicadas = published_questions(s).filter(
                    model_fk == row.id).count()
                result.append({"row": row, "total": total,
                               "publicadas": publicadas})
            return result

        return render_template(
            "admin_catalogos.html",
            module_rows=counts(Question.module_id, catalogs["modules"]),
            chapter_rows=counts(Question.chapter_id, catalogs["chapters"]),
            topic_rows=counts(Question.topic_id, catalogs["topics"]),
            outcome_rows=counts(Question.outcome_id, catalogs["outcomes"]),
            skill_rows=counts(Question.skill_id, catalogs["skills"]))
    finally:
        s.close()


@app.route("/admin/intentos")
@login_required
@admin_required
def admin_attempts():
    s = db()
    try:
        attempts = (s.query(Attempt)
                    .order_by(Attempt.started_at.desc(), Attempt.id.desc())
                    .limit(300).all())
        return render_template("admin_intentos.html", attempts=attempts)
    finally:
        s.close()


@app.route("/admin/intentos/<int:attempt_id>")
@login_required
@admin_required
def admin_attempt_detail(attempt_id):
    s = db()
    try:
        attempt = s.get(Attempt, attempt_id)
        if attempt is None:
            abort(404)
        if maybe_expire(s, attempt):
            s.commit()
        if attempt.status != "entregado":
            flash("Ese intento sigue en curso; aún no hay resultados.",
                  "warn")
            return redirect(url_for("admin_attempts"))
        data = results_data(attempt)
        data["student"] = attempt.user
        data["is_admin_view"] = True
        return render_template("resultados.html", **data)
    finally:
        s.close()


@app.route("/admin/movimientos")
@login_required
@admin_required
def admin_movimientos():
    """Auditoría: movimientos recientes primero."""
    s = db()
    try:
        movimientos = (s.query(Movimiento)
                       .order_by(Movimiento.created_at.desc(),
                                 Movimiento.id.desc())
                       .limit(300).all())
        return render_template("admin_movimientos.html",
                               movimientos=movimientos)
    finally:
        s.close()


@app.route("/admin/hacer-admin/<int:user_id>", methods=["POST"])
@login_required
@owner_required
def admin_make_admin(user_id):
    """Solo el dueño puede dar de alta administradores."""
    s = db()
    try:
        user = s.get(User, user_id)
        if not user:
            flash("No encontramos a ese alumno.", "error")
        elif user.is_owner:
            flash("Esa cuenta ya es la del dueño.", "error")
        else:
            user.is_admin = True
            log_movimiento(s, admin_user(s), "dar_admin",
                           f"Hizo administrador a {user.name}"
                           + (f" ({user.email})" if user.email else "") + ".")
            s.commit()
            flash(f"{user.name} ahora es administrador de Exámenes.", "ok")
    finally:
        s.close()
    return redirect(url_for("admin"))


@app.route("/admin/quitar-admin/<int:user_id>", methods=["POST"])
@login_required
@owner_required
def admin_remove_admin(user_id):
    """Solo el dueño puede quitar administradores. Al dueño no se le quita."""
    s = db()
    try:
        user = s.get(User, user_id)
        if not user:
            flash("No encontramos a ese alumno.", "error")
        elif user.is_owner:
            flash("Al dueño no se le puede quitar el rol de administrador.", "error")
        else:
            user.is_admin = False
            log_movimiento(s, admin_user(s), "quitar_admin",
                           f"Quitó el rol de administrador a {user.name}"
                           + (f" ({user.email})" if user.email else "") + ".")
            s.commit()
            flash(f"{user.name} ya no es administrador.", "ok")
    finally:
        s.close()
    return redirect(url_for("admin"))


# ---------------------------------------------------------------- eliminación de cuenta (interna)
# El portal puede pedir la eliminación completa de una cuenta con los
# endpoints internos de abajo. El secreto compartido INTERNAL_DELETE_TOKEN
# se lee EN CADA PETICIÓN (nunca en import), igual que en las demás apps.
def _zero_account_counts():
    return {"intentos": 0, "intentos_entregados": 0, "respuestas": 0,
            "mejor_puntaje": None, "promedio_puntaje": None}


def find_local_user_by_central(s, central_id=None, email=None):
    """Busca el usuario local por central_id y, si no hay, por correo."""
    central_id = (central_id or "").strip() or None
    email = (email or "").strip() or None
    user = None
    if central_id:
        user = s.query(User).filter(User.central_id == central_id).first()
    if user is None and email:
        user = s.query(User).filter(
            func.lower(User.email) == email.lower()).first()
    return user


def student_account_counts(s, user):
    """Resumen de lo del alumno que se borra con su cuenta."""
    attempts = s.query(Attempt).filter(Attempt.user_id == user.id).all()
    delivered = [a for a in attempts if a.status == "entregado"]
    scores = [a.score_percent for a in delivered
              if a.score_percent is not None]
    attempt_ids = [a.id for a in attempts]
    respuestas = 0
    if attempt_ids:
        respuestas = s.query(AttemptQuestion).filter(
            AttemptQuestion.attempt_id.in_(attempt_ids),
            AttemptQuestion.selected_answer.isnot(None)).count()
    return {
        "intentos": len(attempts),
        "intentos_entregados": len(delivered),
        "respuestas": respuestas,
        "mejor_puntaje": max(scores) if scores else None,
        "promedio_puntaje": (round(sum(scores) / len(scores), 1)
                             if scores else None),
    }


def delete_student_account(s, user):
    """Borra la cuenta local con todo lo suyo: intentos y sus respuestas.
    Nunca borra preguntas ni catálogos. La auditoría se conserva: los
    movimientos de esa cuenta quedan con admin_id en NULL y su etiqueta
    de texto. Devuelve los conteos previos; no hace commit."""
    counts = student_account_counts(s, user)
    attempt_ids = [a.id for a in s.query(Attempt).filter(
        Attempt.user_id == user.id).all()]
    if attempt_ids:
        s.query(AttemptQuestion).filter(
            AttemptQuestion.attempt_id.in_(attempt_ids)).delete(
            synchronize_session=False)
    s.query(Attempt).filter(Attempt.user_id == user.id).delete(
        synchronize_session=False)
    s.query(Movimiento).filter(Movimiento.admin_id == user.id).update(
        {"admin_id": None}, synchronize_session=False)
    s.delete(user)
    return counts


def _internal_token_status():
    """None si el token está bien; (cuerpo, código) si no. Sin la variable
    configurada -> 503; sin token o incorrecto -> 403."""
    token = os.environ.get("INTERNAL_DELETE_TOKEN")
    if not token:
        return {"error": "internal_delete_no_configurado"}, 503
    if request.headers.get("X-Internal-Token") != token:
        return {"error": "token_invalido"}, 403
    return None


@app.route("/internal/cuenta/resumen")
def internal_cuenta_resumen():
    """GET /internal/cuenta/resumen?central_id=AMT-XXXXXX&email=..."""
    bad = _internal_token_status()
    if bad:
        return bad
    s = db()
    try:
        user = find_local_user_by_central(
            s, request.args.get("central_id"), request.args.get("email"))
        if user is None:
            return {"exists": False, "name": None,
                    "counts": _zero_account_counts(),
                    "se_borra": [], "se_conserva": []}
        return {"exists": True, "name": user.name,
                "counts": student_account_counts(s, user),
                "se_borra": ["intentos de simulado y práctica",
                             "respuestas y resultados"],
                "se_conserva": ["preguntas y catálogos (banco)",
                                "auditoría de movimientos"]}
    finally:
        s.close()


@app.route("/internal/cuenta/eliminar", methods=["POST"])
def internal_cuenta_eliminar():
    """POST JSON {"central_id": "...", "email": "..."} con header
    X-Internal-Token. Sin cuenta local -> {"deleted": false, ...}."""
    bad = _internal_token_status()
    if bad:
        return bad
    data = request.get_json(silent=True) or {}
    s = db()
    counts = _zero_account_counts()
    try:
        user = find_local_user_by_central(
            s, data.get("central_id"), data.get("email"))
        if user is None:
            return {"deleted": False, "reason": "sin_cuenta",
                    "counts": _zero_account_counts()}
        try:
            counts = delete_student_account(s, user)
            s.commit()
        except Exception:
            s.rollback()
            app.logger.exception("No se pudo eliminar la cuenta interna")
            return {"deleted": False, "reason": "error", "counts": counts}
        return {"deleted": True, "reason": "ok", "counts": counts}
    finally:
        s.close()


@app.route("/salud")
def health():
    return {"status": "ok", "app": "examenes-lab"}, 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", "5000")), debug=True)
