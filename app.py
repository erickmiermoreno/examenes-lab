"""
Exámenes — Laboratorio AMAT (examenes.lab.amat.mx).

Plataforma de exámenes por materia. En vivo desde
el 2026-12-12. El alumno ve todas las materias activas; las que no tiene
habilitadas se ven apagadas y no puede entrar. Admin/dueño acceden a
todas.

Reglas de negocio:
- Cada materia tiene su banco de preguntas clasificadas módulo →
  capítulo → tema (outcome y skill opcionales) y su
  configuración de modo examen (preguntas/minutos). Los códigos de
  módulo son únicos por materia.
- Reactivos: entran «pendientes» (CSV o manual; el admin puede aprobar
  directo) y solo los «aprobados» entran a examen/práctica. No hay
  revisión entre creadores: aprueba cualquier administrador, con vista
  previa y clasificación, individual o en lote.
- Imágenes opcionales en enunciado, cada opción (A-E) y solución
  (PNG/JPEG/GIF/WebP por magic bytes, máx. 5 MB), guardadas en la base.
  El CSV no lleva imágenes.
- Modo examen: selección aleatoria sin reemplazo (SystemRandom) de las
  aprobadas de la materia; preguntas/minutos de la materia. Si hay
  menos aprobadas que las configuradas, usa las que haya y avisa. Si
  los módulos traen peso (peso_examen, % SOA por módulo), la selección
  respeta esos pesos: cupo por módulo por mayor resto sobre los pesos
  normalizados, con tope de disponibilidad y redistribución del
  faltante a módulos con cupo libre. Exam P usa los puntos medios del
  syllabus SOA ene 2027 (M1 23-30% → 26.5, M2 44-50% → 47,
  M3 23-30% → 26.5; suman 100). Sin pesos (FM/SRM por ahora) la
  selección es aleatoria simple. Los pesos NO aplican en práctica.
- Tablas del examen: cada materia puede tener un PDF (tablas de la
  normal e información adicional) que el alumno abre desde cualquier
  pregunta del intento, en pestaña nueva. El admin lo sube en Editar
  materia; sin PDF no se muestra el botón.
- Modo práctica: el alumno elige uno o varios temas, número de
  preguntas y tiempo ilimitado o cuenta regresiva. Misma mecánica que
  el examen y retroalimentación SOLO al final (resultados).
- El intento es persistente en servidor con expires_at de servidor
  cuando hay temporizador: al consultar o actuar vencido se entrega
  automáticamente. Se puede responder, cambiar, desmarcar (dejar en
  blanco) y marcar (flag); cada cambio se autoguardada al instante
  (POST /intento/<id>/autoguardar) y también al navegar/entregar.
  Entregar con blancos o marcadas pide confirmación. El cronómetro
  va fijo (sticky) y avisa cuando queda 1 minuto.
- Cada intento guarda una foto (snapshot) de materia/título/enunciado/
  opciones/clave/solución/clasificación e imágenes, así los resultados
  sobreviven a que la pregunta se edite o se elimine del banco.
- Resultados: total, correctas, % y desglose por módulo/capítulo/tema
  con bandas Bajo <60%, Intermedio 60–<80%, Alto ≥80% y aviso de
  muestra pequeña (<5). Desde resultados el alumno puede reportar un
  error en una pregunta; el admin los atiende en /admin/reportes.
- Las fórmulas se escriben en LaTeX entre $...$ o $$...$$ y se
  renderizan en el navegador con KaTeX. El contenido de las preguntas
  NUNCA se marca como HTML seguro: Jinja escapa todo y KaTeX solo
  interpreta el texto.
- Importación CSV de 12 columnas (titulo,enunciado,opcion_a..opcion_e,
  clave,solucion,modulo,capitulo,tema) a una materia elegida, sin tope
  de 100 filas: valida fila por fila, crea temas que falten, detecta
  duplicados dentro de la materia y reporta el resultado. Exportación
  del banco a CSV con las mismas columnas.
- Estadística por reactivo: veces que salió en intentos entregados y
  % de acierto.
- Acompañamiento (2026-12-14): traducción al español, 3 hints en orden
  y solución extendida por pregunta (snapshot en el intento) + asesor IA
  por pregunta tras entregar. Traducción e hints SOLO en modo práctica:
  el modo examen/simulacro va limpio, sin ayudas. La solución extendida
  y el asesor se ven en resultados (ambos modos, ya entregado). Todo
  pasa por el interruptor `users.acompanamiento` (default True: hoy
  para todos; mañana se apaga a quien no pague, ver
  tiene_acompanamiento). El asesor llama a un modelo compatible con
  OpenAI solo si hay ASESOR_IA_API_KEY y ASESOR_IA_MODELO en el
  entorno; sin eso la UI lo dice honesto («asesor en preparación») y
  no inventa respuestas. Reglas/notación del asesor: setting
  `asesor_ia_reglas`, editable en /admin/asesor.
- Todo cambio del admin (materias, catálogos, preguntas, aprobación,
  importación, acceso a materias, reportes, administradores) queda en
  la auditoría `movimientos`.
- Correo de materia habilitada (2026-12-16): al habilitar a mano una
  materia a un alumno que no tenía acceso efectivo se le manda una
  sola vez «Ya puedes practicar [materia] en Campus AMAT» vía Resend
  (avisos@envios.amat.mx, respuestas a info@amat.mx, WhatsApp AMAT en
  la ayuda); sin RESEND_API_KEY no se envía nada y la habilitación
  sigue igual. Exam P abierta por default en lanzamiento no genera
  correo retroactivo: guardar sin cambios no crea habilitación manual
  y las filas ya existentes quedaron marcadas como avisadas.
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
import html
import io
import json
import urllib.error
import urllib.parse
import urllib.request
import os
import re
import secrets
import unicodedata
from datetime import date, datetime, timedelta, timezone
from functools import wraps
from random import SystemRandom
from zoneinfo import ZoneInfo

from flask import (
    Flask, Response, abort, flash, jsonify, redirect, render_template,
    request, session, url_for,
)
from sqlalchemy import (
    Boolean, Column, DateTime, Float, ForeignKey, Integer, LargeBinary,
    String, Text, UniqueConstraint, case, create_engine, func,
    inspect as sa_inspect, text,
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from markupsafe import Markup, escape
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

QUESTION_STATUSES = ("pendiente", "aprobada")
# Valores viejos aceptados en formularios/importación (antes de 2026-12-12):
LEGACY_STATUSES = {"borrador": "pendiente", "publicada": "aprobada"}
IMAGE_SLOTS = ("enunciado", "opcion_a", "opcion_b", "opcion_c", "opcion_d",
               "opcion_e", "solucion")
IMAGE_MAX_BYTES = 5 * 1024 * 1024  # 5 MB por imagen
REPORT_STATUSES = ("pendiente", "atendido")
ANSWER_KEYS = ("A", "B", "C", "D", "E")
ATTEMPT_KINDS = ("simulado", "practica")
ATTEMPT_STATUSES = ("en_curso", "entregado")
DIFFICULTIES = ("facil", "media", "dificil")
ORIGENES = ("soa", "amat")  # marca para distinguir banco SOA de propio
CSV_COLUMNS = ["titulo", "enunciado", "opcion_a", "opcion_b", "opcion_c",
               "opcion_d", "opcion_e", "clave", "solucion", "modulo",
               "capitulo", "tema"]
# Valores por defecto del modo examen de una materia nueva (la tabla
# settings ya no configura el examen: cada materia trae los suyos; si
# settings trae valores viejos se usan como defaults de materia nueva).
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
    """SQLite devuelve fechas sin zona (ya en UTC); Postgres, con zona
    (la de la sesión, America/Mexico_City en el VPS). Normaliza a naive
    UTC convirtiendo primero: quitar la zona sin convertir dejaba el
    vencimiento 6 horas en el pasado y el temporizador JS entregaba el
    examen al instante (bug del 2026-12-12)."""
    if dt is None:
        return None
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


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
    # Interruptor del acompañamiento (traducción, hints, solución
    # extendida, asesor IA). Hoy True para todos; cuando sea de paga se
    # pone False a quien no pague (o el default pasa a False y se
    # enciende al pagar). Todo el acceso pasa por tiene_acompanamiento.
    acompanamiento = Column(Boolean, default=True, nullable=False)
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


class Materia(Base):
    """Una materia con su propio banco de preguntas y su configuración
    de modo examen. El alumno ve todas las activas; solo entra a las
    que tiene habilitadas (user_materias). Admin/dueño entran a todas."""
    __tablename__ = "materias"
    id = Column(Integer, primary_key=True)
    nombre = Column(String(200), nullable=False)
    descripcion = Column(Text, nullable=False, default="")
    activa = Column(Boolean, default=True, nullable=False)
    exam_preguntas = Column(Integer, default=DEFAULT_SIMULADO_PREGUNTAS,
                            nullable=False)
    exam_minutos = Column(Integer, default=DEFAULT_SIMULADO_MINUTOS,
                          nullable=False)
    # PDF de tablas e información adicional del examen (bytes en la
    # base, como las imágenes); NULL = sin botón de tablas.
    tablas_pdf = Column(LargeBinary, nullable=True)
    tablas_nombre = Column(String(200), nullable=True)
    sort = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    modules = relationship("Module", back_populates="materia",
                           order_by="Module.sort, Module.id")


class UserMateria(Base):
    """Materia habilitada para un alumno."""
    __tablename__ = "user_materias"
    __table_args__ = (UniqueConstraint("user_id", "materia_id"),)
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    materia_id = Column(Integer, ForeignKey("materias.id"), nullable=False)
    # True = habilitada a mano; False = apagada a mano por admin (se
    # respeta aunque la materia esté abierta por default, p. ej.
    # Exam P en lanzamiento). Sin fila = sin decisión manual.
    acceso = Column(Boolean, default=True, nullable=False)
    # Correo «Ya puedes practicar» enviado (una sola vez por
    # alumno/materia). NULL = aún no se manda; las filas anteriores a
    # esta columna se marcan en la migración para no avisar retroactivo.
    acceso_email_sent_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    user = relationship("User")
    materia = relationship("Materia")


class Module(Base):
    __tablename__ = "modules"
    __table_args__ = (UniqueConstraint("materia_id", "code"),)
    id = Column(Integer, primary_key=True)
    materia_id = Column(Integer, ForeignKey("materias.id"), nullable=False)
    code = Column(String(20), nullable=False)  # M1, M2, M3 (único por materia)
    title = Column(String(200), nullable=False)
    # Peso SOA del módulo en modo examen (%); NULL = sin peso definido
    # (selección aleatoria simple). Exam P: 26.5 / 47 / 26.5.
    peso_examen = Column(Float, nullable=True)
    sort = Column(Integer, default=0)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    materia = relationship("Materia", back_populates="modules")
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
    materia_id = Column(Integer, ForeignKey("materias.id"), nullable=False)
    module_id = Column(Integer, ForeignKey("modules.id"), nullable=False)
    chapter_id = Column(Integer, ForeignKey("chapters.id"), nullable=False)
    topic_id = Column(Integer, ForeignKey("topics.id"), nullable=False)
    outcome_id = Column(Integer, ForeignKey("outcomes.id"), nullable=True)
    skill_id = Column(Integer, ForeignKey("skills.id"), nullable=True)
    status = Column(String(20), default="pendiente", nullable=False)
    difficulty = Column(String(20), nullable=True)  # facil/media/dificil
    # Acompañamiento (opcionales; NULL = aún sin contenido cargado).
    # Traducción al español del enunciado y de cada opción; hints en
    # orden (1 orienta, 2 acerca, 3 casi resuelve); solución extendida
    # paso a paso para resultados. Mismo formato LaTeX $...$ que el resto.
    traduccion_enunciado = Column(Text, nullable=True)
    traduccion_opcion_a = Column(Text, nullable=True)
    traduccion_opcion_b = Column(Text, nullable=True)
    traduccion_opcion_c = Column(Text, nullable=True)
    traduccion_opcion_d = Column(Text, nullable=True)
    traduccion_opcion_e = Column(Text, nullable=True)
    hint_1 = Column(Text, nullable=True)
    hint_2 = Column(Text, nullable=True)
    hint_3 = Column(Text, nullable=True)
    solucion_extendida = Column(Text, nullable=True)
    origen = Column(String(20), default="amat", nullable=False)  # soa/amat
    anio_banco = Column(Integer, nullable=True)  # versión del banco, ej. 2026
    numero_origen = Column(Integer, nullable=True)  # núm. en el set origen
    is_test_data = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    materia = relationship("Materia")
    module = relationship("Module")
    chapter = relationship("Chapter")
    topic = relationship("Topic")
    outcome = relationship("Outcome")
    skill = relationship("Skill")
    images = relationship("QuestionImage", back_populates="question",
                          cascade="all, delete-orphan")

    def image_slots(self):
        return {img.slot for img in self.images}

    def options(self):
        return [("A", self.option_a), ("B", self.option_b),
                ("C", self.option_c), ("D", self.option_d),
                ("E", self.option_e)]

    @property
    def tiene_traduccion(self):
        return bool((self.traduccion_enunciado or "").strip())

    def traduccion_options(self):
        return [("A", self.traduccion_opcion_a),
                ("B", self.traduccion_opcion_b),
                ("C", self.traduccion_opcion_c),
                ("D", self.traduccion_opcion_d),
                ("E", self.traduccion_opcion_e)]

    def hints(self):
        """Hints cargados, en orden, como [(nivel, texto)] con niveles
        1..n compactos (si falta el 2, el 3 se abre como segundo)."""
        textos = [t for t in (self.hint_1, self.hint_2, self.hint_3)
                  if t and t.strip()]
        return list(enumerate(textos, start=1))


class QuestionImage(Base):
    """Imagen de una pregunta en un slot (enunciado, opcion_a..e,
    solucion). Una por slot; bytes en la base, como los logos de
    Constancias."""
    __tablename__ = "question_images"
    __table_args__ = (UniqueConstraint("question_id", "slot"),)
    id = Column(Integer, primary_key=True)
    question_id = Column(Integer, ForeignKey("questions.id"), nullable=False)
    slot = Column(String(20), nullable=False)
    mime = Column(String(60), nullable=False)
    data = Column(LargeBinary, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    question = relationship("Question", back_populates="images")


class Setting(Base):
    __tablename__ = "settings"
    id = Column(Integer, primary_key=True)
    key = Column(String(80), unique=True, nullable=False)
    # Text (no String(200)): las reglas del asesor IA son un texto largo.
    value = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class Attempt(Base):
    __tablename__ = "attempts"
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    materia_id = Column(Integer, ForeignKey("materias.id"), nullable=True)
    snap_materia = Column(String(200), nullable=False, default="")
    kind = Column(String(20), nullable=False)  # simulado / practica
    status = Column(String(20), default="en_curso", nullable=False)
    filter_label = Column(String(200), nullable=False, default="")
    started_at = Column(DateTime(timezone=True), default=utcnow)
    expires_at = Column(DateTime(timezone=True), nullable=True)  # si hay temporizador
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

    materia = relationship("Materia")

    @property
    def kind_label(self):
        return "Modo examen" if self.kind == "simulado" else "Modo práctica"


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
    # Snapshot del acompañamiento al crear el intento (mismo criterio
    # que el resto: editar la pregunta no cambia intentos en curso ni
    # resultados ya entregados).
    snap_traduccion_enunciado = Column(Text, nullable=True)
    snap_traduccion_opcion_a = Column(Text, nullable=True)
    snap_traduccion_opcion_b = Column(Text, nullable=True)
    snap_traduccion_opcion_c = Column(Text, nullable=True)
    snap_traduccion_opcion_d = Column(Text, nullable=True)
    snap_traduccion_opcion_e = Column(Text, nullable=True)
    snap_hint_1 = Column(Text, nullable=True)
    snap_hint_2 = Column(Text, nullable=True)
    snap_hint_3 = Column(Text, nullable=True)
    snap_solucion_extendida = Column(Text, nullable=True)
    snap_module = Column(String(220), nullable=False, default="")
    snap_chapter = Column(String(220), nullable=False, default="")
    snap_topic = Column(String(200), nullable=False, default="")
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    attempt = relationship("Attempt", back_populates="questions")
    question = relationship("Question")
    images = relationship("AttemptQuestionImage",
                          back_populates="attempt_question",
                          cascade="all, delete-orphan")

    def image_slots(self):
        return {img.slot for img in self.images}

    def options(self):
        return [("A", self.snap_option_a), ("B", self.snap_option_b),
                ("C", self.snap_option_c), ("D", self.snap_option_d),
                ("E", self.snap_option_e)]

    @property
    def tiene_traduccion(self):
        return bool((self.snap_traduccion_enunciado or "").strip())

    def traduccion_options(self):
        return [("A", self.snap_traduccion_opcion_a),
                ("B", self.snap_traduccion_opcion_b),
                ("C", self.snap_traduccion_opcion_c),
                ("D", self.snap_traduccion_opcion_d),
                ("E", self.snap_traduccion_opcion_e)]

    def hints(self):
        textos = [t for t in (self.snap_hint_1, self.snap_hint_2,
                              self.snap_hint_3) if t and t.strip()]
        return list(enumerate(textos, start=1))

    @property
    def is_correct(self):
        return self.selected_answer is not None and \
            self.selected_answer == self.snap_answer_key


class AttemptQuestionImage(Base):
    """Foto de la imagen de la pregunta al crear el intento: los
    resultados sobreviven a editar/borrar la pregunta."""
    __tablename__ = "attempt_question_images"
    __table_args__ = (UniqueConstraint("attempt_question_id", "slot"),)
    id = Column(Integer, primary_key=True)
    attempt_question_id = Column(
        Integer, ForeignKey("attempt_questions.id"), nullable=False)
    slot = Column(String(20), nullable=False)
    mime = Column(String(60), nullable=False)
    data = Column(LargeBinary, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    attempt_question = relationship("AttemptQuestion", back_populates="images")


class QuestionReport(Base):
    """Reporte de error de un alumno sobre una pregunta (desde
    resultados). snap_title conserva el título aunque la pregunta se
    elimine (question_id queda en NULL)."""
    __tablename__ = "question_reports"
    id = Column(Integer, primary_key=True)
    question_id = Column(Integer, ForeignKey("questions.id"), nullable=True)
    attempt_question_id = Column(
        Integer, ForeignKey("attempt_questions.id"), nullable=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    snap_title = Column(String(300), nullable=False, default="")
    comentario = Column(Text, nullable=False, default="")
    estado = Column(String(20), default="pendiente", nullable=False)
    # Aviso a Erick de reporte nuevo (una vez, solo al crear el
    # reporte; los anteriores a esta columna quedan marcados en la
    # migración para no avisar retroactivo).
    aviso_email_sent_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    question = relationship("Question")
    attempt_question = relationship("AttemptQuestion")
    user = relationship("User")


class HintUso(Base):
    """Un hint abierto por un alumno en una pregunta de su intento.
    Único por (attempt_question, nivel): pedir dos veces el mismo nivel
    no duplica; el siguiente nivel es count+1, sin saltar."""
    __tablename__ = "hint_usos"
    __table_args__ = (UniqueConstraint("attempt_question_id", "nivel"),)
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    attempt_question_id = Column(
        Integer, ForeignKey("attempt_questions.id"), nullable=False)
    nivel = Column(Integer, nullable=False)  # 1..3, en orden
    created_at = Column(DateTime(timezone=True), default=utcnow)

    user = relationship("User")
    attempt_question = relationship("AttemptQuestion")


class AsesorConversacion(Base):
    """Chat del alumno con el asesor IA sobre UNA pregunta ya entregada
    (una conversación por pregunta de intento). Se guarda completa para
    revisión del admin en /admin/asesor."""
    __tablename__ = "asesor_conversaciones"
    __table_args__ = (UniqueConstraint("attempt_question_id"),)
    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    attempt_question_id = Column(
        Integer, ForeignKey("attempt_questions.id"), nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow,
                        onupdate=utcnow)

    user = relationship("User")
    attempt_question = relationship("AttemptQuestion")
    mensajes = relationship("AsesorMensaje", back_populates="conversacion",
                            cascade="all, delete-orphan",
                            order_by="AsesorMensaje.id")


class AsesorMensaje(Base):
    __tablename__ = "asesor_mensajes"
    id = Column(Integer, primary_key=True)
    conversacion_id = Column(
        Integer, ForeignKey("asesor_conversaciones.id"), nullable=False)
    rol = Column(String(20), nullable=False)  # alumno / asesor
    contenido = Column(Text, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    conversacion = relationship("AsesorConversacion",
                                back_populates="mensajes")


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


def _migrate():
    """Columnas agregadas después del lanzamiento (create_all no altera
    tablas existentes). Idempotente y a prueba de la carrera entre los
    2 workers de gunicorn."""
    insp = sa_inspect(engine)
    tablas = insp.get_table_names()
    if "question_reports" in tablas:
        cols_rep = {c["name"]
                    for c in insp.get_columns("question_reports")}
        if "aviso_email_sent_at" not in cols_rep:
            try:
                with engine.begin() as conn:
                    conn.execute(text(
                        "ALTER TABLE question_reports ADD COLUMN "
                        "aviso_email_sent_at TIMESTAMP WITH TIME ZONE"))
                    conn.execute(text(
                        "UPDATE question_reports SET "
                        "aviso_email_sent_at = created_at "
                        "WHERE aviso_email_sent_at IS NULL"))
            except Exception:
                app.logger.exception(
                    "No se pudo migrar question_reports.aviso_email_sent_at")
    if "user_materias" not in tablas:
        return
    cols = {c["name"] for c in insp.get_columns("user_materias")}
    if "acceso_email_sent_at" not in cols:
        # Solo al crear la columna: las habilitaciones ya existentes
        # quedan marcadas como avisadas para no mandar correo
        # retroactivo (incluido Exam P del lanzamiento). Si el otro
        # worker ganó la carrera, su migración ya hizo esto.
        try:
            with engine.begin() as conn:
                conn.execute(text(
                    "ALTER TABLE user_materias ADD COLUMN "
                    "acceso_email_sent_at TIMESTAMP WITH TIME ZONE"))
                conn.execute(text(
                    "UPDATE user_materias SET acceso_email_sent_at = "
                    "created_at WHERE acceso_email_sent_at IS NULL"))
        except Exception:
            app.logger.exception(
                "No se pudo migrar user_materias.acceso_email_sent_at")


_migrate()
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


ANUNCIO_GRATIS_HASTA = date(2027, 1, 31)


def anuncio_gratis_activo(hoy=None):
    """Anuncio de lanzamiento: visible hasta el 31 de enero de 2027
    (hora de México) y desaparece solo al día siguiente."""
    hoy = hoy or datetime.now(CDMX).date()
    return hoy <= ANUNCIO_GRATIS_HASTA


WHATSAPP_AMAT_NUMBER = "525555440751"


def whatsapp_desbloqueo_url(user=None, materia_nombre=None):
    """Enlace wa.me de AMAT para pedir un desbloqueo: de la app
    (Prácticas de exámenes) o de una materia apagada, con el nombre de
    la sesión (User.name) si hay usuario y siempre con el origen
    (lab.amat.mx). Sin sesión no lleva «soy»."""
    name = (getattr(user, "name", "") or "").strip() if user else ""
    saludo = f"Hola, soy {name}." if name else "Hola."
    if materia_nombre:
        objetivo = f"{materia_nombre} en Prácticas de exámenes"
    else:
        objetivo = "Prácticas de exámenes en Campus AMAT"
    texto = (f"{saludo} Quiero desbloquear {objetivo}. "
             "Te escribo desde lab.amat.mx.")
    return (f"https://wa.me/{WHATSAPP_AMAT_NUMBER}?text="
            + urllib.parse.quote(texto, safe=""))


@app.context_processor
def inject_current_user():
    """El usuario actual para las plantillas, leído de la base de datos,
    y el enlace de WhatsApp de desbloqueo ya con su nombre (o sin
    nombre si no hay sesión); acepta el nombre de una materia apagada."""
    me = current_user()
    return {"me": me,
            "anuncio_gratis_activo": anuncio_gratis_activo(),
            "whatsapp_desbloqueo_url":
                lambda materia_nombre=None:
                    whatsapp_desbloqueo_url(me, materia_nombre)}


@app.template_filter("fecha")
def fecha_filter(value):
    return to_cdmx(value).strftime("%d/%m/%Y") if value else "—"


@app.template_filter("fecha_hora")
def fecha_hora_filter(value):
    return to_cdmx(value).strftime("%d/%m/%Y %H:%M") if value else "—"


_MATH_SEGMENT_RE = re.compile(
    r"\$\$.*?\$\$"                      # bloque $$...$$ (tablas array)
    r"|\\\[.*?\\\]"                     # bloque \[...\]
    r"|\\\((?:(?!\n\s*\n).)*?\\\)"      # en línea \(...\)
    r"|\$(?:(?!\n\s*\n)[^$])*?\$",      # en línea $...$
    re.DOTALL)


@app.template_filter("parrafos")
def parrafos_filter(value):
    """Párrafos reales en servidor: doble salto = <p>, salto simple =
    <br>. El texto se escapa siempre (nunca HTML del contenido); KaTeX
    renderiza $...$ sobre el texto ya escapado. Reemplaza al CSS
    pre-line, que no daba separación visual de párrafo.

    Los bloques matemáticos ($$...$$, \\[...\\], $...$, \\(...\\)) van
    como unidad intacta, con sus saltos de línea literales: meterles
    <br>/<p> parte el texto en varios nodos y el auto-render de KaTeX
    ya no encuentra el delimitador completo (las tablas array se veían
    como código crudo)."""
    text = (value or "").replace("\r\n", "\n").strip()
    if not text:
        return Markup("")
    paragraphs = [[]]  # lista de párrafos; cada uno, fragmentos HTML
    pos = 0
    for match in _MATH_SEGMENT_RE.finditer(text):
        _append_text(paragraphs, text[pos:match.start()])
        paragraphs[-1].append(str(escape(match.group(0))))
        pos = match.end()
    _append_text(paragraphs, text[pos:])
    html = "".join(
        '<p class="para">' + "".join(fragments).strip() + "</p>"
        for fragments in paragraphs if "".join(fragments).strip())
    return Markup(html)


def _append_text(paragraphs, chunk):
    """Texto fuera de matemáticas: doble salto abre párrafo nuevo y el
    salto simple se vuelve <br>, siempre escapado."""
    for i, part in enumerate(re.split(r"\n\s*\n", chunk)):
        if i:
            paragraphs.append([])
        if part:
            paragraphs[-1].append(
                str(escape(part)).replace("\n", "<br>"))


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


# ---------------------------------------------------------------- materias / acceso
def normalize_status(value):
    """Estado de pregunta válido; acepta los valores viejos
    borrador/publicada y los traduce a pendiente/aprobada."""
    value = (value or "").strip().lower()
    value = LEGACY_STATUSES.get(value, value)
    return value if value in QUESTION_STATUSES else None


def user_materia_ids(s, user_id):
    """Materias habilitadas a mano (acceso True)."""
    return {row.materia_id for row in s.query(UserMateria).filter(
        UserMateria.user_id == user_id,
        UserMateria.acceso.is_(True)).all()}


def materia_abierta_por_default(materia, hoy=None):
    """Lanzamiento gratuito: Exam P habilitada para todo alumno hasta
    el 31 de enero de 2027 (hora de México). FM y SRM no. Después de
    esa fecha vuelve a requerir habilitación manual."""
    if materia is None or not (materia.nombre or "").startswith("Exam P"):
        return False
    return anuncio_gratis_activo(hoy)


def can_access_materia(s, user, materia):
    """Admin/dueño: todas. Alumno: habilitada a mano, o abierta por
    default en lanzamiento salvo apagado manual del admin."""
    if user is None or materia is None:
        return False
    if user.is_admin_effective:
        return True
    if not materia.activa:
        return False
    row = s.query(UserMateria).filter(
        UserMateria.user_id == user.id,
        UserMateria.materia_id == materia.id).first()
    if row is not None:
        return bool(row.acceso)
    return materia_abierta_por_default(materia)


def materias_efectivas_ids(s, user, materias):
    """Ids con acceso efectivo para el panel; para admin/dueño, solo
    las manuales (su acceso total no se convierte en filas)."""
    if user.is_admin_effective:
        return user_materia_ids(s, user.id)
    return {m.id for m in materias if can_access_materia(s, user, m)}


# ---------------------------------------------------------------- correo de materia habilitada (Resend)
WHATSAPP_AMAT = "55 5544 0751"


def _registrar_correo_portal(to_email, subject, ok, provider_id=None):
    """Reporta solo metadatos al buzón dueño del portal."""
    try:
        base = (os.environ.get("PORTAL_INTERNAL_URL") or "http://127.0.0.1:8001").rstrip("/")
        data = json.dumps({"app_key": "examenes", "recipient": str(to_email or "")[:255], "subject": str(subject or "")[:255], "ok": bool(ok), "provider_id": provider_id}).encode("utf-8")
        req = urllib.request.Request(base + "/internal/correos/registrar", data=data, headers={"Content-Type": "application/json", "X-Internal-Token": os.environ.get("INTERNAL_DELETE_TOKEN") or ""}, method="POST")
        urllib.request.urlopen(req, timeout=2).read()
    except Exception:
        pass


def _enviar_resend(to_email, subject, html_body, text_body):
    """Envía vía Resend. True/False, nunca lanza ni registra la clave.
    Sin RESEND_API_KEY no envía (fail-safe: la habilitación sigue igual)."""
    api_key = os.environ.get("RESEND_API_KEY")
    if not api_key or not to_email:
        return False
    payload = {
        "from": os.environ.get(
            "RESEND_FROM", "Campus AMAT <avisos@envios.amat.mx>"),
        "to": [to_email],
        "reply_to": "info@amat.mx",
        "subject": subject,
        "html": html_body,
        "text": text_body,
    }
    req = urllib.request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Authorization": f"Bearer {api_key}",
                 "Content-Type": "application/json",
                 "User-Agent": "CampusAMAT/1.0 (+https://lab.amat.mx)"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            ok = 200 <= resp.status < 300
            provider_id = None
            try:
                provider_id = json.loads(resp.read().decode("utf-8")).get("id")
            except Exception:
                pass
            _registrar_correo_portal(to_email, subject, ok, provider_id)
            return ok
    except Exception:
        _registrar_correo_portal(to_email, subject, False)
        return False


def enviar_correo_materia_habilitada(s, user, materia, row_id):
    """Correo «Ya puedes practicar [materia]» una sola vez por
    alumno/materia. Reclama la fila atómicamente
    (acceso_email_sent_at) antes de enviar; si Resend falla o no hay
    clave, libera el reclamo para reintentar en una próxima
    habilitación. Datos de prueba y administradores no reciben correo.
    True si Resend aceptó."""
    if (not getattr(user, "email", None) or user.is_test_data
            or user.is_admin_effective):
        return False
    claimed = (s.query(UserMateria)
               .filter(UserMateria.id == row_id,
                       UserMateria.acceso_email_sent_at.is_(None))
               .update({"acceso_email_sent_at": utcnow()},
                       synchronize_session=False))
    s.commit()
    if not claimed:
        return False
    nombre = (user.name or "").strip().split(" ")[0] if user.name else ""
    base = os.environ.get(
        "EXAMENES_BASE_URL", "https://examenes.lab.amat.mx").rstrip("/")
    link = f"{base}/materia/{materia.id}"
    ayuda_html = ("<p>Si necesitas ayuda, responde a este correo y te "
                  "atendemos desde info@amat.mx, o escríbenos por "
                  f"WhatsApp al {WHATSAPP_AMAT}.</p>")
    ayuda_texto = ("Si necesitas ayuda, responde a este correo "
                   "(info@amat.mx) o escríbenos por WhatsApp al "
                   f"{WHATSAPP_AMAT}.")
    ok = _enviar_resend(
        user.email, f"Ya puedes practicar {materia.nombre} en Campus AMAT",
        (f"<p>Hola {html.escape(nombre)},</p>"
         f"<p>¡Buenas noticias! Ya quedó habilitada tu práctica de "
         f"{html.escape(materia.nombre)} en Campus AMAT.</p>"
         f'<p>Puedes entrar desde aquí: '
         f'<a href="{link}">Entrar a Prácticas</a></p>'
         + ayuda_html +
         "<p>¡A practicar!<br>Campus AMAT</p>"),
        (f"Hola {nombre},\n\n¡Buenas noticias! Ya quedó habilitada tu "
         f"práctica de {materia.nombre} en Campus AMAT.\n\n"
         f"Puedes entrar desde aquí:\n{link}\n\n"
         + ayuda_texto +
         "\n\n¡A practicar!\nCampus AMAT"))
    if not ok:
        (s.query(UserMateria)
         .filter(UserMateria.id == row_id)
         .update({"acceso_email_sent_at": None},
                 synchronize_session=False))
        s.commit()
    return ok


AVISO_REPORTE_EMAIL = "erick.mier.moreno@gmail.com"


def enviar_aviso_reporte_error(s, reporte_id):
    """Correo 7: aviso a Erick de un reporte de error nuevo. Lleva
    alumno, materia, clave/título de la pregunta (visible en admin,
    por eso sí va en el correo a Erick), comentario y enlace admin.
    Una vez por reporte (reclamo atómico), datos de prueba no,
    fail-safe: nunca rompe el reporte ya registrado. El registro en
    el buzón dueño del portal lo hace _enviar_resend con solo
    metadatos."""
    try:
        r = s.get(QuestionReport, reporte_id)
        if not r or r.aviso_email_sent_at:
            return False
        alumno = r.user
        pregunta = r.question
        if (alumno is not None and alumno.is_test_data) or (
                pregunta is not None and pregunta.is_test_data):
            return False
        claimed = (s.query(QuestionReport)
                   .filter(QuestionReport.id == reporte_id,
                           QuestionReport.aviso_email_sent_at.is_(None))
                   .update({"aviso_email_sent_at": utcnow()},
                           synchronize_session=False))
        s.commit()
        if not claimed:
            return False
        r = s.get(QuestionReport, reporte_id)
        alumno = r.user
        pregunta = r.question
        intento = (r.attempt_question.attempt
                   if r.attempt_question is not None else None)
        materia = ""
        if intento is not None and intento.snap_materia:
            materia = intento.snap_materia
        elif pregunta is not None and pregunta.materia is not None:
            materia = pregunta.materia.nombre
        materia = materia or "—"
        clave = (r.snap_title or "").strip() or "—"
        if pregunta is not None:
            origen = (pregunta.origen or "").strip().upper()
            detalle = " ".join(x for x in [
                origen,
                str(pregunta.anio_banco) if pregunta.anio_banco else "",
                (f"núm. origen {pregunta.numero_origen}"
                 if pregunta.numero_origen else ""),
            ] if x)
            if detalle:
                clave = f"{clave} ({detalle})"
        nombre_alumno = (alumno.name if alumno else "") or "—"
        correo_alumno = (alumno.email if alumno else "") or ""
        alumno_txt = (f"{nombre_alumno} ({correo_alumno})"
                      if correo_alumno else nombre_alumno)
        comentario = (r.comentario or "").strip() or "(sin comentario)"
        base = os.environ.get(
            "EXAMENES_BASE_URL",
            "https://examenes.lab.amat.mx").rstrip("/")
        link = f"{base}/admin/reportes"
        ok = _enviar_resend(
            AVISO_REPORTE_EMAIL,
            f"Reporte de error en una pregunta de {materia}",
            ("<p>Un alumno reportó un error en una pregunta de "
             "Prácticas de exámenes.</p>"
             f"<p>Alumno: {html.escape(alumno_txt)}<br>"
             f"Materia: {html.escape(materia)}<br>"
             f"Clave de la pregunta: {html.escape(clave)}</p>"
             f"<p>Comentario: {html.escape(comentario)}</p>"
             f'<p>Revísalo aquí: <a href="{link}">Reportes de error'
             "</a></p><p>Campus AMAT</p>"),
            ("Un alumno reportó un error en una pregunta de "
             "Prácticas de exámenes.\n\n"
             f"Alumno: {alumno_txt}\nMateria: {materia}\n"
             f"Clave de la pregunta: {clave}\n\n"
             f"Comentario: {comentario}\n\n"
             f"Revísalo aquí:\n{link}\n\nCampus AMAT"))
        if not ok:
            (s.query(QuestionReport)
             .filter(QuestionReport.id == reporte_id)
             .update({"aviso_email_sent_at": None},
                     synchronize_session=False))
            s.commit()
        return ok
    except Exception:
        try:
            s.rollback()
            (s.query(QuestionReport)
             .filter(QuestionReport.id == reporte_id)
             .update({"aviso_email_sent_at": None},
                     synchronize_session=False))
            s.commit()
        except Exception:
            s.rollback()
        return False


def default_materia(s):
    """Materia por defecto para las rutas viejas de compatibilidad:
    la primera activa (Exam FM en producción)."""
    return (s.query(Materia).filter(Materia.activa.is_(True))
            .order_by(Materia.sort, Materia.id).first()
            or s.query(Materia).order_by(Materia.sort, Materia.id).first())


# ---------------------------------------------------------------- imágenes
def detect_image_mime(data):
    """Tipo de imagen por magic bytes (no por nombre ni content-type).
    None si no es PNG/JPEG/GIF/WebP."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


SLOT_LABELS = {"enunciado": "enunciado", "opcion_a": "opción A",
               "opcion_b": "opción B", "opcion_c": "opción C",
               "opcion_d": "opción D", "opcion_e": "opción E",
               "solucion": "solución"}


def read_uploaded_images(files):
    """Lee las imágenes del formulario de pregunta. Devuelve
    (dict slot->(mime, data), error). Solo incluye slots con archivo."""
    images = {}
    for slot in IMAGE_SLOTS:
        upload = files.get(f"imagen_{slot}")
        if upload is None or not upload.filename:
            continue
        data = upload.read()
        if len(data) > IMAGE_MAX_BYTES:
            return None, (f"La imagen de {SLOT_LABELS[slot]} pesa más de "
                          f"5 MB; súbela más ligera.")
        mime = detect_image_mime(data)
        if mime is None:
            return None, (f"La imagen de {SLOT_LABELS[slot]} no es PNG, "
                          f"JPEG, GIF ni WebP válido.")
        images[slot] = (mime, data)
    return images, None


def apply_question_images(s, question, images, remove_slots):
    """Aplica altas/cambios/bajas de imágenes. No hace commit."""
    by_slot = {img.slot: img for img in question.images}
    for slot in remove_slots:
        if slot in by_slot and slot not in images:
            s.delete(by_slot[slot])
    for slot, (mime, data) in images.items():
        if slot in by_slot:
            by_slot[slot].mime = mime
            by_slot[slot].data = data
        else:
            s.add(QuestionImage(question_id=question.id, slot=slot,
                                mime=mime, data=data))


# ---------------------------------------------------------------- ajustes (defaults)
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


def materia_defaults(s):
    """(preguntas, minutos) por defecto para una materia nueva: los
    valores viejos de settings si existen, si no 30/150."""
    return (get_setting_int(s, "simulado_preguntas", DEFAULT_SIMULADO_PREGUNTAS),
            get_setting_int(s, "simulado_minutos", DEFAULT_SIMULADO_MINUTOS))


# ---------------------------------------------------------------- acompañamiento
def tiene_acompanamiento(user):
    """Interruptor del acompañamiento (traducción, hints, solución
    extendida y asesor IA). Hoy `users.acompanamiento` nace en True:
    disponible para todos. Cuando sea de paga: poner False a quien no
    pague (panel → alumno) o cambiar el default a False y encenderlo al
    registrar el pago; no hay que tocar ninguna ruta, todas pasan por
    aquí. Admin/dueño siempre lo tienen (para revisar contenido)."""
    if user is None:
        return False
    if user.is_admin_effective:
        return True
    return bool(getattr(user, "acompanamiento", True))


def acompanamiento_en_curso(attempt, user):
    """Ayudas durante el intento (traducción e hints): SOLO práctica.
    El modo examen/simulacro va limpio, sin ayudas, aunque el alumno
    tenga el acompañamiento encendido."""
    return (attempt is not None and attempt.kind == "practica"
            and tiene_acompanamiento(user))


def get_setting_text(s, key, default=""):
    row = s.query(Setting).filter(Setting.key == key).first()
    return row.value if row and row.value else default


ASESOR_REGLAS_KEY = "asesor_ia_reglas"
ASESOR_MAX_MENSAJES = 30  # preguntas del alumno por conversación
ASESOR_REGLAS_DEFAULT = (
    "Eres el asesor de AMAT para alumnos que ya entregaron su práctica "
    "o examen y están revisando una pregunta concreta. Responde en "
    "español, con calidez y claridad, como un profesor que explica en "
    "el pizarrón. Usa la notación del curso: probabilidad P(A), "
    "esperanza E[X], varianza Var(X), función de densidad f_X(x), "
    "función de distribución F_X(x); escribe las fórmulas en LaTeX "
    "entre $...$. Explica el porqué de cada paso, no solo el resultado; "
    "si el alumno se equivocó, señala dónde se desvió su razonamiento "
    "sin regañarlo. Apóyate solo en el enunciado, las opciones, la "
    "clave y la solución que se te dan: no inventes datos ni cambies "
    "la clave. Si la duda es de otro tema, respóndela breve y regresa "
    "a esta pregunta. Sé conciso: unos pocos párrafos, salvo que el "
    "alumno pida el desarrollo completo."
)


def asesor_reglas(s):
    """Reglas/notación del asesor: setting editable en /admin/asesor,
    con el texto por defecto de arriba si nadie lo ha editado."""
    return get_setting_text(s, ASESOR_REGLAS_KEY, ASESOR_REGLAS_DEFAULT)


def asesor_configurado():
    """True si el entorno trae clave y modelo. Se lee en cada llamada
    (nunca en import), igual que INTERNAL_DELETE_TOKEN. Sin esto, la UI
    dice «asesor en preparación» y no se inventa ninguna respuesta."""
    return bool(os.environ.get("ASESOR_IA_API_KEY")
                and os.environ.get("ASESOR_IA_MODELO"))


class AsesorError(Exception):
    """El modelo no respondió (red, clave, formato). Se le dice honesto
    al alumno; nunca se guarda una respuesta inventada."""


def llamar_asesor_ia(mensajes):
    """Llama a un endpoint compatible con OpenAI (chat/completions).
    Configuración SOLO por entorno: ASESOR_IA_API_KEY, ASESOR_IA_MODELO
    y ASESOR_IA_URL (opcional; default la de OpenAI). Devuelve el texto
    del asesor o levanta AsesorError."""
    api_key = os.environ.get("ASESOR_IA_API_KEY")
    modelo = os.environ.get("ASESOR_IA_MODELO")
    url = (os.environ.get("ASESOR_IA_URL")
           or "https://api.openai.com/v1/chat/completions")
    if not api_key or not modelo:
        raise AsesorError("asesor_no_configurado")
    payload = json.dumps({
        "model": modelo, "messages": mensajes, "temperature": 0.3,
    }).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={
        "Content-Type": "application/json",
        "Authorization": f"Bearer {api_key}",
    })
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        raise AsesorError(str(exc)) from exc
    try:
        texto = data["choices"][0]["message"]["content"].strip()
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise AsesorError("respuesta_inesperada") from exc
    if not texto:
        raise AsesorError("respuesta_vacia")
    return texto


def contexto_asesor(attempt, row):
    """Contexto que se le da al modelo: la pregunta completa con clave,
    solución y la respuesta del alumno (solo tras entregar)."""
    opciones = "\n".join(f"{letra}. {texto}"
                          for letra, texto in row.options())
    respuesta = row.selected_answer or "en blanco"
    partes = [
        f"Materia: {attempt.snap_materia} ({attempt.kind_label}).",
        f"Enunciado:\n{row.snap_stem}",
        f"Opciones:\n{opciones}",
        f"Clave correcta: {row.snap_answer_key}.",
        f"Respuesta del alumno: {respuesta}.",
        f"Solución corta:\n{row.snap_solution}",
    ]
    if row.snap_solucion_extendida:
        partes.append(
            f"Solución extendida:\n{row.snap_solucion_extendida}")
    if row.tiene_traduccion:
        partes.append(
            f"Traducción del enunciado:\n{row.snap_traduccion_enunciado}")
    return "\n\n".join(partes)


# ---------------------------------------------------------------- intentos
def approved_questions(s, materia_id=None):
    """Preguntas aprobadas (las únicas que entran a examen/práctica)."""
    query = s.query(Question).filter(Question.status == "aprobada")
    if materia_id is not None:
        query = query.filter(Question.materia_id == materia_id)
    return query


def select_exam_questions(pool, k, rng=None):
    """Elige k preguntas del pool para modo examen.

    Si algún módulo del pool trae peso_examen, reparte k entre módulos
    en proporción a los pesos normalizados (mayor resto), con tope de
    disponibilidad por módulo; el faltante de un módulo sin preguntas
    suficientes se redistribuye entre los que tengan cupo libre, en
    proporción a su peso. Módulos sin peso cuentan como peso 0 solo si
    otros sí traen; si ninguno trae peso, selección aleatoria simple.
    El orden final se baraja para no agrupar por módulo."""
    rng = rng or SystemRandom()
    k = min(k, len(pool))
    if k <= 0:
        return []
    by_module = {}
    for q in pool:
        by_module.setdefault(q.module_id, []).append(q)
    weights = {}
    for module_id, questions in by_module.items():
        module = questions[0].module
        peso = getattr(module, "peso_examen", None) if module else None
        weights[module_id] = float(peso) if peso and peso > 0 else 0.0
    if sum(weights.values()) <= 0:
        return rng.sample(pool, k)
    # Cupos por mayor resto, iterando para redistribuir faltantes.
    quotas = {module_id: 0 for module_id in by_module}
    remaining = k
    while remaining > 0:
        active = [m for m in by_module
                  if quotas[m] < len(by_module[m]) and weights[m] > 0]
        if not active:
            # Solo quedan módulos sin peso con preguntas: relleno simple.
            active = [m for m in by_module if quotas[m] < len(by_module[m])]
            if not active:
                break
            for m in active:
                weights[m] = 1.0
        total_weight = sum(weights[m] for m in active)
        raw = {m: remaining * weights[m] / total_weight for m in active}
        assigned = 0
        for m in active:
            give = min(int(raw[m]), len(by_module[m]) - quotas[m])
            quotas[m] += give
            assigned += give
        leftover = remaining - assigned
        # Mayor resto primero, respetando disponibilidad.
        for m in sorted(active, key=lambda m: raw[m] - int(raw[m]),
                        reverse=True):
            if leftover <= 0:
                break
            if quotas[m] < len(by_module[m]):
                quotas[m] += 1
                leftover -= 1
        if leftover == remaining:
            break  # sin avance posible (no debería pasar)
        remaining = leftover
    chosen = []
    for module_id, quota in quotas.items():
        if quota:
            chosen.extend(rng.sample(by_module[module_id], quota))
    rng.shuffle(chosen)
    return chosen


def create_attempt(s, user_id, kind, questions, filter_label, minutes=None,
                   materia=None):
    """Crea el intento con snapshot de cada pregunta (texto e
    imágenes). No hace commit."""
    now = utcnow()
    attempt = Attempt(
        user_id=user_id, kind=kind, status="en_curso",
        materia_id=materia.id if materia else None,
        snap_materia=materia.nombre if materia else "",
        filter_label=filter_label, started_at=now,
        expires_at=(now + timedelta(minutes=minutes)) if minutes else None,
        total_questions=len(questions))
    s.add(attempt)
    s.flush()
    for i, q in enumerate(questions, start=1):
        row = AttemptQuestion(
            attempt_id=attempt.id, question_id=q.id, position=i,
            snap_title=q.title, snap_stem=q.stem,
            snap_option_a=q.option_a, snap_option_b=q.option_b,
            snap_option_c=q.option_c, snap_option_d=q.option_d,
            snap_option_e=q.option_e, snap_answer_key=q.answer_key,
            snap_solution=q.solution,
            snap_traduccion_enunciado=q.traduccion_enunciado,
            snap_traduccion_opcion_a=q.traduccion_opcion_a,
            snap_traduccion_opcion_b=q.traduccion_opcion_b,
            snap_traduccion_opcion_c=q.traduccion_opcion_c,
            snap_traduccion_opcion_d=q.traduccion_opcion_d,
            snap_traduccion_opcion_e=q.traduccion_opcion_e,
            snap_hint_1=q.hint_1, snap_hint_2=q.hint_2,
            snap_hint_3=q.hint_3,
            snap_solucion_extendida=q.solucion_extendida,
            snap_module=q.module.label if q.module else "",
            snap_chapter=q.chapter.label if q.chapter else "",
            snap_topic=q.topic.name if q.topic else "")
        s.add(row)
        s.flush()
        for img in q.images:
            s.add(AttemptQuestionImage(
                attempt_question_id=row.id, slot=img.slot,
                mime=img.mime, data=img.data))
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
    """Si el intento con temporizador ya venció (reloj del servidor),
    se entrega solo.
    Devuelve True si lo entregó en esta llamada. No hace commit."""
    if attempt.status != "en_curso" or not attempt.expires_at:
        return False
    if _naive(utcnow()) >= _naive(attempt.expires_at):
        submit_attempt(s, attempt)
        return True
    return False


def attempt_pending(attempt):
    """(en blanco, marcadas) para pedir confirmación al entregar.
    Igual en examen y práctica: blanco = sin respuesta elegida."""
    blanks = sum(1 for r in attempt.questions if r.selected_answer is None)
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


def results_data(attempt, viewer=None):
    rows = attempt.questions
    return {
        # Solución extendida y asesor en resultados: con el interruptor
        # encendido (admin siempre). Sin viewer, se asume que sí.
        "acompanamiento": (tiene_acompanamiento(viewer)
                           if viewer is not None else True),
        "asesor_configurado": asesor_configurado(),
        "attempt": attempt, "rows": rows,
        "row_images": {r.id: r.image_slots() for r in rows},
        "by_module": breakdown(rows, "snap_module"),
        "by_chapter": breakdown(rows, "snap_chapter"),
        "by_topic": breakdown(rows, "snap_topic"),
        "band": band_for(attempt.score_percent),
    }


def question_stats(s, question_ids):
    """{question_id: {"veces": n, "acierto": %|None}} desde intentos
    entregados. Sin datos: veces 0 y acierto None (se muestra «—»)."""
    stats = {qid: {"veces": 0, "correctas": 0, "acierto": None}
             for qid in question_ids}
    if not question_ids:
        return stats
    rows = (s.query(AttemptQuestion.question_id,
                    func.count(AttemptQuestion.id),
                    func.sum(case(
                        (AttemptQuestion.selected_answer
                         == AttemptQuestion.snap_answer_key, 1), else_=0)))
            .join(Attempt, Attempt.id == AttemptQuestion.attempt_id)
            .filter(Attempt.status == "entregado",
                    AttemptQuestion.question_id.in_(list(question_ids)))
            .group_by(AttemptQuestion.question_id).all())
    for qid, veces, correctas in rows:
        correctas = int(correctas or 0)
        stats[qid] = {"veces": int(veces), "correctas": correctas,
                      "acierto": (round(100.0 * correctas / veces, 1)
                                  if veces else None)}
    return stats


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
    # Comparación en Python con casefold: func.lower de SQLite no baja
    # letras acentuadas («Árboles») y duplicaba el tema (bug 2026-12-12).
    topic = next((t for t in s.query(Topic)
                  .filter(Topic.chapter_id == chapter_id).all()
                  if t.name.casefold() == name.casefold()), None)
    if topic is None:
        topic = Topic(chapter_id=chapter_id, name=name)
        s.add(topic)
        s.flush()
    return topic


# ---------------------------------------------------------------- sesión única (validación contra el portal)
# La sesión compartida que pone el portal trae session_token y
# session_exempt. En cada petición con central_id (y sin exención) se
# valida el token contra el portal: si el alumno inició sesión en otro
# dispositivo, el portal rotó su token y esta sesión se cierra aquí.
# Exentos: session_exempt (dueño y administrativos aprobados, según el
# portal), is_owner y el admin local de esta app (is_admin en sesión lo
# acaba de refrescar la vinculación SSO desde la tabla local; en
# Academia/Exámenes es is_admin_effective). Un intento de examen en
# curso no se toca: solo se cierra la sesión, los datos quedan en el
# servidor y el alumno retoma al volver a entrar.
import hashlib as _hashlib
import json as _json
import time as _time
import urllib.parse as _urlparse
import urllib.request as _urlrequest

_SINGLE_SESSION_CACHE = {}
_SINGLE_SESSION_TTL = 20  # segundos; solo respuestas definitivas


def _portal_session_valid(central_id, token):
    """Valida (central_id, session_token) contra el portal.

    True = válida (o exenta según el portal), False = inválida
    definitiva (se inició sesión en otro dispositivo, o sesión vieja
    sin token que el portal ya no reconoce: se manda token vacío y se
    respeta su respuesta), None = no se pudo validar.

    FAIL-OPEN documentado: si el portal no responde (error de red,
    timeout de 1.5 s, 5xx —incluido el 503 de «sin token configurado»—
    o 403 de token interno malo), se devuelve None y la petición pasa:
    una caída del portal no tumba las apps y el candado se reanuda en
    cuanto el portal vuelva. Solo un valid=false explícito cierra.
    Caché en memoria de 20 s por (central_id, hash del token), solo
    para respuestas definitivas; los fallos no se cachean.
    """
    token = token or ""
    key = (central_id, _hashlib.sha256(token.encode("utf-8")).hexdigest())
    now = _time.monotonic()
    hit = _SINGLE_SESSION_CACHE.get(key)
    if hit is not None and hit[0] > now:
        return hit[1]
    base = (os.environ.get("PORTAL_INTERNAL_URL")
            or "http://127.0.0.1:8001").rstrip("/")
    query = _urlparse.urlencode({"central_id": central_id,
                                 "session_token": token})
    req = _urlrequest.Request(
        f"{base}/internal/sesion/validar?{query}",
        headers={"X-Internal-Token":
                 os.environ.get("INTERNAL_DELETE_TOKEN") or ""})
    try:
        with _urlrequest.urlopen(req, timeout=1.5) as resp:
            data = _json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None  # fail-open: ver docstring
    if not isinstance(data, dict) or "valid" not in data:
        return None
    valid = bool(data["valid"]) or bool(data.get("exempt"))
    if len(_SINGLE_SESSION_CACHE) > 1000:
        _SINGLE_SESSION_CACHE.clear()
    _SINGLE_SESSION_CACHE[key] = (now + _SINGLE_SESSION_TTL, valid)
    return valid


def _single_session_guard():
    """Cierra la sesión si el portal dice que el token ya no es válido.

    Se llama desde el before_request de vinculación SSO, ya con el
    usuario local vinculado (y sus flags en sesión). /salud, /static e
    /internal/* nunca se bloquean. En /login local solo se limpia la
    sesión y se deja ver el formulario (sin bucle de redirecciones);
    en el resto se redirige al login del portal con el aviso.
    """
    path = request.path
    if (path == "/salud" or path.startswith("/static")
            or path.startswith("/internal/")):
        return None
    if (session.get("session_exempt") or session.get("is_owner")
            or session.get("is_admin")):
        return None
    if _portal_session_valid(session.get("central_id"),
                             session.get("session_token")) is not False:
        return None
    session.clear()
    flash("Tu sesión se cerró porque iniciaste sesión en otro dispositivo",
          "error")
    if path == "/login":
        return None
    return redirect("https://lab.amat.mx/login")


def _local_login_blocked(user):
    """Login local de emergencia: solo admin/dueño locales.

    Si la cuenta local ya está vinculada al portal (central_id) y no es
    admin efectivo ni dueño, el login local se rechaza y se manda al
    portal: así nadie se salta la sesión única con una contraseña
    local vieja (la de las cuentas creadas por SSO ya es aleatoria;
    esto cierra las cuentas locales previas ya vinculadas). Las
    cuentas locales sin central_id (aún no vinculadas) y los
    admin/dueño locales sí pueden entrar por aquí en emergencia.
    """
    if not getattr(user, "central_id", None):
        return False
    effective = getattr(user, "is_admin_effective", None)
    if effective is None:
        effective = bool(user.is_admin) or bool(user.is_owner)
    return not effective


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
    _cierre_sesion_unica = _single_session_guard()
    if _cierre_sesion_unica is not None:
        return _cierre_sesion_unica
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
                if _local_login_blocked(user):
                    flash("Tu cuenta entra desde lab.amat.mx: inicia sesión ahí con tu cuenta de siempre.", "error")
                    return render_template("login.html")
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
                flash("Todavía no tienes acceso aquí. Entra desde "
                      "lab.amat.mx con tu cuenta de siempre.", "error")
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
    """Panel del alumno: tarjetas de materias (apagadas las no
    habilitadas), intentos en curso e historial reciente."""
    s = db()
    try:
        _expire_user_attempts(s, session["user_id"])
        user = s.get(User, session["user_id"])
        materias = (s.query(Materia)
                    .order_by(Materia.sort, Materia.id).all())
        if not (user and user.is_admin_effective):
            materias = [m for m in materias if m.activa]
        materia_rows = [{
            "materia": m,
            "acceso": can_access_materia(s, user, m),
            "disponibles": approved_questions(s, m.id).count(),
        } for m in materias]
        attempts = (s.query(Attempt)
                    .filter(Attempt.user_id == session["user_id"])
                    .order_by(Attempt.started_at.desc(), Attempt.id.desc())
                    .all())
        en_curso = [a for a in attempts if a.status == "en_curso"]
        recientes = attempts[:10]
        return render_template(
            "dashboard.html", materia_rows=materia_rows,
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


def _materia_o_403(s, materia_id):
    """Materia si existe y el alumno tiene acceso; si no, aborta
    (404 inexistente, 403 sin acceso)."""
    materia = s.get(Materia, materia_id)
    if materia is None:
        abort(404)
    user = s.get(User, session.get("user_id"))
    if not can_access_materia(s, user, materia):
        abort(403)
    return materia


@app.route("/materia/<int:materia_id>")
@login_required
def materia_view(materia_id):
    """Página de la materia: modo examen y modo práctica por temas."""
    s = db()
    try:
        materia = _materia_o_403(s, materia_id)
        _expire_user_attempts(s, session["user_id"])
        available = approved_questions(s, materia.id).count()
        chapters = (s.query(Chapter).join(Module)
                    .filter(Module.materia_id == materia.id)
                    .order_by(Module.sort, Chapter.sort, Chapter.id).all())
        chapter_rows = []
        for chapter in chapters:
            topic_rows = []
            chapter_total = 0
            for topic in chapter.topics:
                count = approved_questions(s, materia.id).filter(
                    Question.topic_id == topic.id).count()
                chapter_total += count
                topic_rows.append({"topic": topic, "count": count})
            chapter_rows.append({"chapter": chapter, "count": chapter_total,
                                 "topic_rows": topic_rows})
        modules = (s.query(Module).filter(Module.materia_id == materia.id)
                   .order_by(Module.sort, Module.id).all())
        return render_template(
            "materia.html", materia=materia, available=available,
            chapter_rows=chapter_rows, modules=modules)
    finally:
        s.close()


def _instrucciones(s, materia, kind, cantidad, minutos, form_data):
    """Aviso previo (Erick 2026-12-14): instrucciones simples y botón
    COMENZAR. El intento y el temporizador arrancan al dar COMENZAR,
    no al elegir el modo."""
    accion = ("examen" if kind == "simulado" else "practica")
    return render_template(
        "instrucciones.html", materia=materia, kind=kind,
        cantidad=cantidad, minutos=minutos, form_data=form_data,
        comenzar_url=url_for(f"comenzar_{accion}", materia_id=materia.id),
        tiene_tablas=_materia_tiene_tablas(s, materia.id))


def _start_examen(s, materia):
    pool = approved_questions(s, materia.id).all()
    if not pool:
        flash(f"Todavía no hay preguntas aprobadas en {materia.nombre}.",
              "error")
        return redirect(url_for("materia_view", materia_id=materia.id))
    k = min(materia.exam_preguntas, len(pool))
    chosen = select_exam_questions(pool, k)
    label = f"{materia.nombre} · Modo examen"
    if k < materia.exam_preguntas:
        label = (f"{materia.nombre} · Modo examen ({k} de "
                 f"{materia.exam_preguntas} preguntas: es todo el banco "
                 f"aprobado por ahora)")
        flash(f"Aviso: el banco aprobado de {materia.nombre} tiene "
              f"{len(pool)} pregunta(s), así que este examen trae {k} en "
              f"vez de {materia.exam_preguntas}.", "warn")
    attempt = create_attempt(s, session["user_id"], "simulado", chosen,
                             label, minutes=materia.exam_minutos,
                             materia=materia)
    s.commit()
    return redirect(url_for("attempt_view", attempt_id=attempt.id))


@app.route("/materia/<int:materia_id>/examen/iniciar", methods=["POST"])
@login_required
def start_examen(materia_id):
    s = db()
    try:
        materia = _materia_o_403(s, materia_id)
        pool = approved_questions(s, materia.id).count()
        if not pool:
            flash(f"Todavía no hay preguntas aprobadas en {materia.nombre}.",
                  "error")
            return redirect(url_for("materia_view", materia_id=materia.id))
        return _instrucciones(s, materia, "simulado",
                              min(materia.exam_preguntas, pool),
                              materia.exam_minutos, [])
    finally:
        s.close()


@app.route("/materia/<int:materia_id>/examen/comenzar", methods=["POST"])
@login_required
def comenzar_examen(materia_id):
    s = db()
    try:
        return _start_examen(s, _materia_o_403(s, materia_id))
    finally:
        s.close()


def _validar_practica(s, materia):
    """Valida la práctica pedida. Devuelve (topics, pool, cantidad,
    minutos) o una respuesta de redirección con el error."""
    topic_ids = [int(t) for t in request.form.getlist("tema_ids")
                 if t.isdigit()]
    cantidad = request.form.get("cantidad", type=int)
    tiempo = (request.form.get("tiempo") or "ilimitado").strip()
    minutos = request.form.get("minutos", type=int)
    if not topic_ids:
        flash("Elige al menos un tema para practicar.", "error")
        return redirect(url_for("materia_view", materia_id=materia.id))
    topics = (s.query(Topic).join(Chapter).join(Module)
              .filter(Topic.id.in_(topic_ids),
                      Module.materia_id == materia.id).all())
    if len(topics) != len(set(topic_ids)):
        flash("Alguno de esos temas no pertenece a esta materia.", "error")
        return redirect(url_for("materia_view", materia_id=materia.id))
    pool = approved_questions(s, materia.id).filter(
        Question.topic_id.in_(topic_ids)).all()
    if not pool:
        flash("No hay preguntas aprobadas en los temas elegidos todavía.",
              "error")
        return redirect(url_for("materia_view", materia_id=materia.id))
    if not cantidad or cantidad < 1 or cantidad > len(pool):
        flash(f"El número de preguntas debe estar entre 1 y {len(pool)} "
              f"(las aprobadas disponibles en los temas elegidos).",
              "error")
        return redirect(url_for("materia_view", materia_id=materia.id))
    if tiempo == "cuenta":
        if not minutos or not (1 <= minutos <= 600):
            flash("Los minutos de la cuenta regresiva deben estar entre "
                  "1 y 600.", "error")
            return redirect(url_for("materia_view", materia_id=materia.id))
    else:
        minutos = None
    return topics, pool, cantidad, minutos


@app.route("/materia/<int:materia_id>/practica/iniciar", methods=["POST"])
@login_required
def start_practica_materia(materia_id):
    """Aviso previo de práctica: valida y muestra instrucciones; el
    intento arranca con COMENZAR."""
    s = db()
    try:
        materia = _materia_o_403(s, materia_id)
        resultado = _validar_practica(s, materia)
        if not isinstance(resultado, tuple):
            return resultado
        topics, pool, cantidad, minutos = resultado
        form_data = [("tema_ids", str(t.id)) for t in topics] + [
            ("cantidad", str(cantidad)),
            ("tiempo", "cuenta" if minutos else "ilimitado"),
            ("minutos", str(minutos or ""))]
        return _instrucciones(s, materia, "practica", cantidad, minutos,
                              form_data)
    finally:
        s.close()


@app.route("/materia/<int:materia_id>/practica/comenzar", methods=["POST"])
@login_required
def comenzar_practica(materia_id):
    """Práctica: uno o varios temas, cantidad y tiempo ilimitado o
    cuenta regresiva. Retroalimentación solo al final."""
    s = db()
    try:
        materia = _materia_o_403(s, materia_id)
        resultado = _validar_practica(s, materia)
        if not isinstance(resultado, tuple):
            return resultado
        topics, pool, cantidad, minutos = resultado
        chosen = SystemRandom().sample(pool, cantidad)
        nombres = ", ".join(sorted(t.name for t in topics))
        label = f"{materia.nombre} · Práctica · {nombres}"
        if minutos:
            label += f" · {minutos} min"
        attempt = create_attempt(s, session["user_id"], "practica", chosen,
                                 label, minutes=minutos, materia=materia)
        s.commit()
        return redirect(url_for("attempt_view", attempt_id=attempt.id))
    finally:
        s.close()


@app.route("/simulado/iniciar", methods=["POST"])
@login_required
def start_simulado():
    """Compatibilidad: aviso previo del examen de la materia por defecto."""
    s = db()
    try:
        materia = default_materia(s)
        if materia is None:
            flash("Todavía no hay materias configuradas.", "error")
            return redirect(url_for("dashboard"))
        _materia_o_403(s, materia.id)
        pool = approved_questions(s, materia.id).count()
        return _instrucciones(s, materia, "simulado",
                              min(materia.exam_preguntas, pool),
                              materia.exam_minutos, [])
    finally:
        s.close()


@app.route("/simulado/comenzar", methods=["POST"])
@login_required
def comenzar_simulado():
    """Compatibilidad: comienza el examen de la materia por defecto."""
    s = db()
    try:
        materia = default_materia(s)
        if materia is None:
            flash("Todavía no hay materias configuradas.", "error")
            return redirect(url_for("dashboard"))
        _materia_o_403(s, materia.id)
        return _start_examen(s, materia)
    finally:
        s.close()


@app.route("/practica/iniciar", methods=["POST"])
@app.route("/practica/comenzar", methods=["POST"])
@login_required
def start_practica():
    """Compatibilidad: práctica de un capítulo o un tema de la materia
    por defecto, sin temporizador."""
    s = db()
    try:
        materia = default_materia(s)
        if materia is None:
            flash("Todavía no hay materias configuradas.", "error")
            return redirect(url_for("dashboard"))
        _materia_o_403(s, materia.id)
        chapter_id = request.form.get("capitulo_id", type=int)
        topic_id = request.form.get("tema_id", type=int)
        cantidad = request.form.get("cantidad", type=int)
        if bool(chapter_id) == bool(topic_id):
            flash("Elige un capítulo o un tema (solo uno) para practicar.",
                  "error")
            return redirect(url_for("materia_view", materia_id=materia.id))
        query = approved_questions(s, materia.id)
        if chapter_id:
            chapter = s.get(Chapter, chapter_id)
            if chapter is None or chapter.module.materia_id != materia.id:
                flash("Ese capítulo no existe en esta materia.", "error")
                return redirect(url_for("materia_view",
                                        materia_id=materia.id))
            query = query.filter(Question.chapter_id == chapter.id)
            label = f"{materia.nombre} · Práctica · {chapter.label}"
        else:
            topic = s.get(Topic, topic_id)
            if topic is None or topic.chapter.module.materia_id != materia.id:
                flash("Ese tema no existe en esta materia.", "error")
                return redirect(url_for("materia_view",
                                        materia_id=materia.id))
            query = query.filter(Question.topic_id == topic.id)
            label = (f"{materia.nombre} · Práctica · {topic.name} "
                     f"({topic.chapter.label})")
        pool = query.all()
        if not pool:
            flash("No hay preguntas aprobadas para esa práctica todavía.",
                  "error")
            return redirect(url_for("materia_view", materia_id=materia.id))
        if not cantidad or cantidad < 1 or cantidad > len(pool):
            flash(f"El número de preguntas debe estar entre 1 y "
                  f"{len(pool)} (las aprobadas disponibles).", "error")
            return redirect(url_for("materia_view", materia_id=materia.id))
        chosen = SystemRandom().sample(pool, cantidad)
        attempt = create_attempt(s, session["user_id"], "practica", chosen,
                                 label, materia=materia)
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
            flash("Se acabó el tiempo: tu examen se entregó "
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
        viewer = s.get(User, session.get("user_id"))
        hints_abiertos = []
        if current is not None:
            niveles = {u.nivel for u in s.query(HintUso).filter(
                HintUso.attempt_question_id == current.id).all()}
            hints_abiertos = [(n, t) for n, t in current.hints()
                              if n in niveles]
        return render_template(
            "intento.html", attempt=attempt, rows=attempt.questions,
            current=current, pos=pos, total=total, blanks=blanks,
            flagged=flagged, expires_ms=expires_ms,
            acompanamiento=acompanamiento_en_curso(attempt, viewer),
            hints_abiertos=hints_abiertos,
            tiene_tablas=_materia_tiene_tablas(s, attempt.materia_id),
            current_images=current.image_slots() if current else set())
    finally:
        s.close()


def _materia_tiene_tablas(s, materia_id):
    """True si la materia tiene PDF de tablas (sin cargar los bytes)."""
    if not materia_id:
        return False
    return s.query(Materia.id).filter(
        Materia.id == materia_id,
        Materia.tablas_nombre.isnot(None)).first() is not None


@app.route("/materia/<int:materia_id>/tablas.pdf")
@login_required
def materia_tablas(materia_id):
    """PDF de tablas e información adicional del examen. Solo alumnos
    con la materia habilitada (o admin); se despliega en la misma
    página del intento, sin salir del examen."""
    s = db()
    try:
        materia = _materia_o_403(s, materia_id)
        if not materia.tablas_pdf:
            abort(404)
        nombre = materia.tablas_nombre or "tablas.pdf"
        return Response(
            materia.tablas_pdf, mimetype="application/pdf",
            headers={
                "Content-Disposition": f'inline; filename="{nombre}"',
                "Cache-Control": "private, max-age=3600",
            })
    finally:
        s.close()


@app.route("/intento/<int:attempt_id>/autoguardar", methods=["POST"])
@login_required
def attempt_autosave(attempt_id):
    """Autoguardado al marcar/desmarcar respuesta o flag: guarda la
    pregunta indicada y devuelve el estado (blancos/marcadas) en JSON.
    La navegación y la entrega siguen guardando por el formulario."""
    s = db()
    try:
        attempt = get_own_attempt(s, attempt_id)
        if maybe_expire(s, attempt):
            s.commit()
            return jsonify(ok=False, entregado=True), 409
        if attempt.status == "entregado":
            return jsonify(ok=False, entregado=True), 409
        total = len(attempt.questions)
        pos = request.form.get("posicion", 1, type=int) or 1
        pos = max(1, min(pos, total)) if total else 1
        row = attempt.questions[pos - 1] if total else None
        if row is not None:
            answer = (request.form.get("respuesta") or "").strip().upper()
            row.selected_answer = answer if answer in ANSWER_KEYS else None
            row.flagged = request.form.get("marcada") == "1"
            s.commit()
        blanks, flagged = attempt_pending(attempt)
        return jsonify(ok=True, blanks=blanks, flagged=flagged,
                       contestadas=total - blanks)
    finally:
        s.close()


@app.route("/intento/<int:attempt_id>/guardar", methods=["POST"])
@login_required
def attempt_save(attempt_id):
    """Guarda la respuesta/marca de la pregunta actual (vacía =
    desmarcar) y navega o entrega según la acción. Sin retroalimentación
    inmediata en ningún modo: eso va en resultados."""
    s = db()
    try:
        attempt = get_own_attempt(s, attempt_id)
        if maybe_expire(s, attempt):
            s.commit()
            flash("Se acabó el tiempo: tu examen se entregó "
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
            # Respuesta vacía = desmarcar / dejar en blanco (ambos modos).
            answer = (request.form.get("respuesta") or "").strip().upper()
            row.selected_answer = answer if answer in ANSWER_KEYS else None
            row.flagged = request.form.get("marcada") == "1"
        if accion == "hint":
            # Pedir hint (solo práctica con acompañamiento): se guarda la
            # respuesta actual y se abre el siguiente nivel en orden, sin
            # saltar. En examen o sin acompañamiento no se abre nada.
            viewer = s.get(User, session.get("user_id"))
            if row is not None and acompanamiento_en_curso(attempt, viewer):
                abiertos = s.query(HintUso).filter(
                    HintUso.attempt_question_id == row.id).count()
                if abiertos < len(row.hints()):
                    s.add(HintUso(user_id=attempt.user_id,
                                  attempt_question_id=row.id,
                                  nivel=abiertos + 1))
            s.commit()
            return redirect(url_for("attempt_view",
                                    attempt_id=attempt.id, q=pos))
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
        elif accion == "resumen":
            # Guarda la respuesta actual (arriba) y va al resumen.
            return redirect(url_for("attempt_summary",
                                    attempt_id=attempt.id))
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
            flash("Se acabó el tiempo: tu examen se entregó "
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


@app.route("/intento/<int:attempt_id>/resumen")
@login_required
def attempt_summary(attempt_id):
    """Resumen de la práctica/examen (pedido de Erick 2026-12-12): todas
    las preguntas con su estado (contestada, en blanco, marcada), clic
    para regresar a cualquiera y opción de finalizar desde ahí."""
    s = db()
    try:
        attempt = get_own_attempt(s, attempt_id)
        if maybe_expire(s, attempt):
            s.commit()
            flash("Se acabó el tiempo: tu examen se entregó "
                  "automáticamente.", "warn")
            return redirect(url_for("attempt_results",
                                    attempt_id=attempt.id))
        if attempt.status == "entregado":
            return redirect(url_for("attempt_results",
                                    attempt_id=attempt.id))
        blanks, flagged = attempt_pending(attempt)
        expires_ms = None
        if attempt.expires_at:
            expires_ms = int(_naive(attempt.expires_at)
                             .replace(tzinfo=timezone.utc).timestamp() * 1000)
        return render_template(
            "resumen.html", attempt=attempt, rows=attempt.questions,
            total=len(attempt.questions), blanks=blanks, flagged=flagged,
            tiene_tablas=_materia_tiene_tablas(s, attempt.materia_id),
            expires_ms=expires_ms)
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
        data = results_data(
            attempt, viewer=s.get(User, session.get("user_id")))
        data["student"] = attempt.user
        data["is_admin_view"] = attempt.user_id != session.get("user_id")
        return render_template("resultados.html", **data)
    finally:
        s.close()


@app.route("/pregunta/<int:question_id>/imagen/<slot>")
@login_required
def question_image(question_id, slot):
    """Imagen de una pregunta del banco. Admin siempre; alumno solo si
    la pregunta está aprobada y tiene la materia habilitada."""
    if slot not in IMAGE_SLOTS:
        abort(404)
    s = db()
    try:
        question = s.get(Question, question_id)
        if question is None:
            abort(404)
        user = s.get(User, session.get("user_id"))
        if not (user and user.is_admin_effective):
            if question.status != "aprobada" or not can_access_materia(
                    s, user, question.materia):
                abort(404)
        img = s.query(QuestionImage).filter(
            QuestionImage.question_id == question.id,
            QuestionImage.slot == slot).first()
        if img is None:
            abort(404)
        return Response(img.data, mimetype=img.mime,
                        headers={"Cache-Control": "private, max-age=3600"})
    finally:
        s.close()


@app.route("/intento-pregunta/<int:aq_id>/imagen/<slot>")
@login_required
def attempt_question_image(aq_id, slot):
    """Imagen snapshot de una pregunta de intento: solo el dueño del
    intento o un administrador."""
    if slot not in IMAGE_SLOTS:
        abort(404)
    s = db()
    try:
        row = s.get(AttemptQuestion, aq_id)
        if row is None:
            abort(404)
        user = s.get(User, session.get("user_id"))
        if row.attempt.user_id != session.get("user_id") and not (
                user and user.is_admin_effective):
            abort(404)
        img = s.query(AttemptQuestionImage).filter(
            AttemptQuestionImage.attempt_question_id == row.id,
            AttemptQuestionImage.slot == slot).first()
        if img is None:
            abort(404)
        return Response(img.data, mimetype=img.mime,
                        headers={"Cache-Control": "private, max-age=3600"})
    finally:
        s.close()


@app.route("/intento/<int:attempt_id>/pregunta/<int:aq_id>/reportar",
           methods=["POST"])
@login_required
def report_question(attempt_id, aq_id):
    """El alumno reporta un error en una pregunta desde resultados."""
    s = db()
    try:
        attempt = get_own_attempt(s, attempt_id)
        row = s.get(AttemptQuestion, aq_id)
        if row is None or row.attempt_id != attempt.id:
            abort(404)
        if attempt.status != "entregado":
            flash("Puedes reportar errores al ver tus resultados.", "warn")
            return redirect(url_for("attempt_view", attempt_id=attempt.id))
        comentario = (request.form.get("comentario") or "").strip()[:2000]
        # Anti-duplicados: reenviar el mismo reporte (doble clic)
        # mientras sigue pendiente no crea otro ni reavisa.
        existente = (s.query(QuestionReport)
                     .filter(QuestionReport.user_id == session["user_id"],
                             QuestionReport.attempt_question_id == row.id,
                             QuestionReport.comentario == comentario,
                             QuestionReport.estado == "pendiente")
                     .first())
        if existente is None:
            reporte = QuestionReport(
                question_id=row.question_id, attempt_question_id=row.id,
                user_id=session["user_id"], snap_title=row.snap_title,
                comentario=comentario, estado="pendiente")
            s.add(reporte)
            s.commit()
            enviar_aviso_reporte_error(s, reporte.id)
        flash("Gracias: tu reporte quedó registrado y lo revisará un "
              "administrador.", "ok")
        return redirect(url_for("attempt_results", attempt_id=attempt.id))
    finally:
        s.close()


@app.route("/intento/<int:attempt_id>/pregunta/<int:aq_id>/asesor",
           methods=["GET", "POST"])
@login_required
def asesor_chat(attempt_id, aq_id):
    """Chat con el asesor IA sobre una pregunta YA entregada. Sin clave
    en el entorno, la pantalla completa se muestra con el mensaje
    honesto de «asesor en preparación» y no se guarda ni se inventa
    ninguna respuesta."""
    s = db()
    try:
        attempt = get_own_attempt(s, attempt_id)
        row = s.get(AttemptQuestion, aq_id)
        if row is None or row.attempt_id != attempt.id:
            abort(404)
        if maybe_expire(s, attempt):
            s.commit()
        if attempt.status != "entregado":
            flash("El asesor IA está disponible al entregar, en tus "
                  "resultados.", "warn")
            return redirect(url_for("attempt_view",
                                    attempt_id=attempt.id))
        viewer = s.get(User, session.get("user_id"))
        if not tiene_acompanamiento(viewer):
            flash("El acompañamiento (traducción, hints, solución "
                  "explicada y asesor IA) no está activado en tu cuenta. "
                  "Pregunta en AMAT cómo desbloquearlo.", "warn")
            return redirect(url_for("attempt_results",
                                    attempt_id=attempt.id))
        conversacion = s.query(AsesorConversacion).filter(
            AsesorConversacion.attempt_question_id == row.id).first()
        if request.method == "POST":
            if not asesor_configurado():
                flash("El asesor IA está en preparación: todavía no "
                      "puede responder. Tu duda no se envió.", "warn")
                return redirect(url_for("asesor_chat",
                                        attempt_id=attempt.id, aq_id=row.id))
            pregunta = (request.form.get("pregunta") or "").strip()[:2000]
            if not pregunta:
                flash("Escribe tu duda para el asesor.", "warn")
                return redirect(url_for("asesor_chat",
                                        attempt_id=attempt.id, aq_id=row.id))
            if conversacion is None:
                conversacion = AsesorConversacion(
                    user_id=attempt.user_id, attempt_question_id=row.id)
                s.add(conversacion)
                s.flush()
            hechas = sum(1 for m in conversacion.mensajes
                         if m.rol == "alumno")
            if hechas >= ASESOR_MAX_MENSAJES:
                flash("Llegaste al límite de preguntas de esta "
                      "conversación. Si sigues con duda, pregúntale a tu "
                      "profesor.", "warn")
                return redirect(url_for("asesor_chat",
                                        attempt_id=attempt.id, aq_id=row.id))
            s.add(AsesorMensaje(conversacion_id=conversacion.id,
                                rol="alumno", contenido=pregunta))
            s.flush()
            mensajes = [{
                "role": "system",
                "content": asesor_reglas(s) + "\n\n" + contexto_asesor(
                    attempt, row),
            }]
            for m in conversacion.mensajes[-20:]:
                mensajes.append({
                    "role": "user" if m.rol == "alumno" else "assistant",
                    "content": m.contenido})
            try:
                respuesta = llamar_asesor_ia(mensajes)
            except AsesorError:
                s.commit()  # la duda del alumno sí queda registrada
                flash("El asesor IA no pudo responder ahorita. Tu duda "
                      "quedó guardada; inténtalo de nuevo en un rato.",
                      "warn")
                return redirect(url_for("asesor_chat",
                                        attempt_id=attempt.id, aq_id=row.id))
            s.add(AsesorMensaje(conversacion_id=conversacion.id,
                                rol="asesor", contenido=respuesta))
            conversacion.updated_at = utcnow()
            s.commit()
            return redirect(url_for("asesor_chat",
                                    attempt_id=attempt.id, aq_id=row.id))
        return render_template(
            "asesor.html", attempt=attempt, row=row,
            conversacion=conversacion,
            mensajes=conversacion.mensajes if conversacion else [],
            asesor_configurado=asesor_configurado(),
            row_images=row.image_slots())
    finally:
        s.close()


# ---------------------------------------------------------------- admin
@app.route("/admin")
@login_required
@admin_required
def admin():
    s = db()
    try:
        users = s.query(User).order_by(User.name).all()
        counts = {
            "aprobadas": approved_questions(s).count(),
            "pendientes": s.query(Question).filter(
                Question.status == "pendiente").count(),
            "materias": s.query(Materia).count(),
            "modulos": s.query(Module).count(),
            "capitulos": s.query(Chapter).count(),
            "temas": s.query(Topic).count(),
            "outcomes": s.query(Outcome).count(),
            "skills": s.query(Skill).count(),
            "intentos": s.query(Attempt).count(),
            "entregados": s.query(Attempt).filter(
                Attempt.status == "entregado").count(),
            "alumnos": s.query(User).count(),
            "reportes_pendientes": s.query(QuestionReport).filter(
                QuestionReport.estado == "pendiente").count(),
            "conversaciones_asesor": s.query(AsesorConversacion).count(),
        }
        materias = (s.query(Materia)
                    .order_by(Materia.sort, Materia.id).all())
        materia_rows = [{
            "materia": m,
            "aprobadas": approved_questions(s, m.id).count(),
            "pendientes": s.query(Question).filter(
                Question.materia_id == m.id,
                Question.status == "pendiente").count(),
            "alumnos": s.query(UserMateria).filter(
                UserMateria.materia_id == m.id).count(),
        } for m in materias]
        preguntas_def, minutos_def = materia_defaults(s)
        return render_template("admin.html", counts=counts, users=users,
                               materia_rows=materia_rows,
                               preguntas_def=preguntas_def,
                               minutos_def=minutos_def)
    finally:
        s.close()


def _materia_from_form(form):
    nombre = (form.get("nombre") or "").strip()
    descripcion = (form.get("descripcion") or "").strip()
    preguntas = form.get("exam_preguntas", type=int)
    minutos = form.get("exam_minutos", type=int)
    sort = form.get("sort", type=int) or 0
    if not nombre:
        return None, "La materia necesita un nombre."
    if not preguntas or not (1 <= preguntas <= 200):
        return None, "Las preguntas del modo examen deben estar entre 1 y 200."
    if not minutos or not (1 <= minutos <= 600):
        return None, "Los minutos del modo examen deben estar entre 1 y 600."
    return {"nombre": nombre, "descripcion": descripcion,
            "exam_preguntas": preguntas, "exam_minutos": minutos,
            "sort": sort, "activa": form.get("activa") == "1"}, None


@app.route("/admin/materias", methods=["POST"])
@login_required
@admin_required
def admin_materia_create():
    s = db()
    try:
        data, error = _materia_from_form(request.form)
        if error:
            flash(error, "error")
            return redirect(url_for("admin"))
        materia = Materia(**data)
        s.add(materia)
        s.flush()
        log_movimiento(s, admin_user(s), "crear_materia",
                       f"Creó la materia «{materia.nombre}» "
                       f"({materia.exam_preguntas} preguntas / "
                       f"{materia.exam_minutos} minutos).")
        s.commit()
        flash(f"Materia «{materia.nombre}» creada. Crea sus módulos y "
              f"capítulos en Catálogos.", "ok")
        return redirect(url_for("admin"))
    finally:
        s.close()


@app.route("/admin/materias/<int:materia_id>/editar", methods=["GET", "POST"])
@login_required
@admin_required
def admin_materia_edit(materia_id):
    s = db()
    try:
        materia = s.get(Materia, materia_id)
        if materia is None:
            abort(404)
        if request.method == "POST":
            data, error = _materia_from_form(request.form)
            if error:
                flash(error, "error")
                return redirect(url_for("admin_materia_edit",
                                        materia_id=materia.id))
            for key, value in data.items():
                setattr(materia, key, value)
            archivo = request.files.get("tablas_pdf")
            if archivo and archivo.filename:
                datos = archivo.read()
                if not datos.startswith(b"%PDF"):
                    flash("El archivo de tablas debe ser un PDF.",
                          "error")
                    return redirect(url_for("admin_materia_edit",
                                            materia_id=materia.id))
                if len(datos) > 10 * 1024 * 1024:
                    flash("El PDF de tablas no puede pasar de 10 MB.",
                          "error")
                    return redirect(url_for("admin_materia_edit",
                                            materia_id=materia.id))
                materia.tablas_pdf = datos
                materia.tablas_nombre = os.path.basename(
                    archivo.filename)[:200]
            elif request.form.get("quitar_tablas") == "1":
                materia.tablas_pdf = None
                materia.tablas_nombre = None
            log_movimiento(s, admin_user(s), "editar_materia",
                           f"Editó la materia «{materia.nombre}» "
                           f"({'activa' if materia.activa else 'inactiva'}, "
                           f"{materia.exam_preguntas} preguntas / "
                           f"{materia.exam_minutos} minutos).")
            s.commit()
            flash("Materia actualizada.", "ok")
            return redirect(url_for("admin"))
        return render_template("admin_materia_form.html", materia=materia)
    finally:
        s.close()


@app.route("/admin/materias/<int:materia_id>/eliminar", methods=["POST"])
@login_required
@admin_required
def admin_materia_delete(materia_id):
    s = db()
    try:
        materia = s.get(Materia, materia_id)
        if materia is None:
            abort(404)
        preguntas = s.query(Question).filter(
            Question.materia_id == materia.id).count()
        intentos = s.query(Attempt).filter(
            Attempt.materia_id == materia.id).count()
        if preguntas or intentos:
            flash(f"No se puede eliminar «{materia.nombre}»: tiene "
                  f"{preguntas} pregunta(s) y {intentos} intento(s). "
                  f"Desactívala mejor.", "error")
            return redirect(url_for("admin"))
        nombre = materia.nombre
        s.query(UserMateria).filter(
            UserMateria.materia_id == materia.id).delete(
            synchronize_session=False)
        for module in list(materia.modules):
            for chapter in list(module.chapters):
                s.query(Topic).filter(
                    Topic.chapter_id == chapter.id).delete(
                    synchronize_session=False)
                s.delete(chapter)
            s.delete(module)
        s.flush()
        s.delete(materia)
        log_movimiento(s, admin_user(s), "eliminar_materia",
                       f"Eliminó la materia «{nombre}» (sin preguntas ni "
                       f"intentos).")
        s.commit()
        flash(f"Materia «{nombre}» eliminada.", "ok")
        return redirect(url_for("admin"))
    finally:
        s.close()


def _catalogs(s):
    return {
        "materias": (s.query(Materia)
                     .order_by(Materia.sort, Materia.id).all()),
        "modules": (s.query(Module).join(Materia)
                    .order_by(Materia.sort, Module.sort, Module.id).all()),
        "chapters": (s.query(Chapter).join(Module).join(Materia)
                     .order_by(Materia.sort, Module.sort, Chapter.sort,
                               Chapter.id).all()),
        "topics": (s.query(Topic).join(Chapter)
                   .order_by(Chapter.sort, Topic.name).all()),
        "outcomes": s.query(Outcome).order_by(Outcome.code).all(),
        "skills": s.query(Skill).order_by(Skill.code).all(),
    }


def _question_filter_query(s, args):
    """Consulta de preguntas con los filtros de la lista (materia,
    módulo, capítulo, tema, estado, búsqueda)."""
    query = s.query(Question)
    materia_id = args.get("materia_id", type=int)
    module_id = args.get("modulo_id", type=int)
    chapter_id = args.get("capitulo_id", type=int)
    topic_id = args.get("tema_id", type=int)
    status = normalize_status(args.get("estado")) or ""
    origen = (args.get("origen") or "").strip().lower()
    anio = args.get("anio", type=int)
    if origen not in ORIGENES:
        origen = ""
    q = (args.get("q") or "").strip()
    if materia_id:
        query = query.filter(Question.materia_id == materia_id)
    if module_id:
        query = query.filter(Question.module_id == module_id)
    if chapter_id:
        query = query.filter(Question.chapter_id == chapter_id)
    if topic_id:
        query = query.filter(Question.topic_id == topic_id)
    if status:
        query = query.filter(Question.status == status)
    if origen:
        query = query.filter(Question.origen == origen)
    if anio:
        query = query.filter(Question.anio_banco == anio)
    if q:
        query = query.filter(func.lower(Question.title).like(f"%{q.lower()}%"))
    filtro = {"materia_id": materia_id, "modulo_id": module_id,
              "capitulo_id": chapter_id, "tema_id": topic_id,
              "estado": status, "origen": origen, "anio": anio, "q": q}
    return query, filtro


@app.route("/admin/preguntas")
@login_required
@admin_required
def admin_questions():
    s = db()
    try:
        query, filtro = _question_filter_query(s, request.args)
        questions = (query.order_by(Question.materia_id, Question.module_id,
                                    Question.chapter_id, Question.id)
                     .limit(500).all())
        stats = question_stats(s, [q.id for q in questions])
        pendientes_filtro = 0
        if filtro["estado"] == "pendiente":
            pendientes_filtro = query.count()
        return render_template(
            "admin_preguntas.html", questions=questions, stats=stats,
            pendientes_filtro=pendientes_filtro, **_catalogs(s),
            filtro=filtro)
    finally:
        s.close()


@app.route("/admin/preguntas/aprobar-lote", methods=["POST"])
@login_required
@admin_required
def admin_questions_approve_bulk():
    """Aprueba todas las pendientes que cumplen el filtro actual."""
    s = db()
    try:
        query, filtro = _question_filter_query(s, request.form)
        pendientes = query.filter(Question.status == "pendiente").all()
        for question in pendientes:
            question.status = "aprobada"
        log_movimiento(s, admin_user(s), "aprobar_lote",
                       f"Aprobó en lote {len(pendientes)} pregunta(s) "
                       f"pendientes del filtro.")
        s.commit()
        flash(f"{len(pendientes)} pregunta(s) aprobada(s) en lote.", "ok")
        params = {k: v for k, v in filtro.items() if v}
        return redirect(url_for("admin_questions", **{
            "materia_id": params.get("materia_id"),
            "modulo_id": params.get("modulo_id"),
            "capitulo_id": params.get("capitulo_id"),
            "tema_id": params.get("tema_id"),
            "estado": params.get("estado"),
            "q": params.get("q") or None}))
    finally:
        s.close()


@app.route("/admin/exportar.csv")
@login_required
@admin_required
def admin_export_csv():
    """Exporta el banco de una materia (opcional: solo un estado) con
    las mismas 12 columnas de importación, UTF-8 con BOM para Excel."""
    s = db()
    try:
        materia_id = request.args.get("materia_id", type=int)
        materia = s.get(Materia, materia_id) if materia_id else None
        if materia is None:
            flash("Elige una materia para exportar su banco.", "error")
            return redirect(url_for("admin_questions"))
        query = s.query(Question).filter(Question.materia_id == materia.id)
        status = normalize_status(request.args.get("estado"))
        if status:
            query = query.filter(Question.status == status)
        questions = (query.order_by(Question.module_id, Question.chapter_id,
                                    Question.id).all())
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(CSV_COLUMNS + ["origen"])
        for q in questions:
            writer.writerow([q.title, q.stem, q.option_a, q.option_b,
                             q.option_c, q.option_d, q.option_e,
                             q.answer_key, q.solution, q.module.code,
                             q.chapter.code, q.topic.name, q.origen])
        body = "﻿" + out.getvalue()  # BOM para Excel
        filename = f"banco-{materia.id}.csv"
        return Response(body, mimetype="text/csv; charset=utf-8", headers={
            "Content-Disposition": f"attachment; filename={filename}"})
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
        "traduccion_enunciado": clean("traduccion_enunciado") or None,
        "traduccion_opcion_a": clean("traduccion_opcion_a") or None,
        "traduccion_opcion_b": clean("traduccion_opcion_b") or None,
        "traduccion_opcion_c": clean("traduccion_opcion_c") or None,
        "traduccion_opcion_d": clean("traduccion_opcion_d") or None,
        "traduccion_opcion_e": clean("traduccion_opcion_e") or None,
        "hint_1": clean("hint_1") or None,
        "hint_2": clean("hint_2") or None,
        "hint_3": clean("hint_3") or None,
        "solucion_extendida": clean("solucion_extendida") or None,
        "status": normalize_status(clean("status")) or "pendiente",
        "difficulty": clean("difficulty") or None,
        "origen": clean("origen").lower() or "amat",
        "anio_banco": int(clean("anio_banco"))
        if clean("anio_banco").isdigit() else None,
        "numero_origen": int(clean("numero_origen"))
        if clean("numero_origen").isdigit() else None,
    }
    required = ["title", "stem", "option_a", "option_b", "option_c",
                "option_d", "option_e", "solution"]
    if any(not data[k] for k in required):
        return None, "Completa título, enunciado, las cinco opciones y la solución."
    if data["answer_key"] not in ANSWER_KEYS:
        return None, "La clave debe ser una letra de la A a la E."
    if clean("status") and normalize_status(clean("status")) is None:
        return None, "El estado debe ser pendiente o aprobada."
    if data["origen"] not in ORIGENES:
        return None, "El origen debe ser SOA o AMAT."
    if data["difficulty"] and data["difficulty"] not in DIFFICULTIES:
        return None, "La dificultad debe ser fácil, media o difícil (o vacía)."
    materia = s.get(Materia, form.get("materia_id", type=int) or -1)
    module = s.get(Module, form.get("module_id", type=int) or -1)
    chapter = s.get(Chapter, form.get("chapter_id", type=int) or -1)
    if materia is None:
        return None, "Elige la materia de la pregunta."
    if module is None or chapter is None:
        return None, "Elige módulo y capítulo del catálogo."
    if module.materia_id != materia.id:
        return None, "Ese módulo no pertenece a la materia elegida."
    if chapter.module_id != module.id:
        return None, "Ese capítulo no pertenece al módulo elegido."
    data["materia_id"] = materia.id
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
        images, img_error = (None, None) if error else read_uploaded_images(
            request.files)
        if error or img_error:
            s.rollback()
            flash(error or img_error, "error")
            return redirect(url_for("admin_question_new"))
        question = Question(**data)
        s.add(question)
        s.flush()
        apply_question_images(s, question, images, [])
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
        stats = question_stats(s, [question.id])[question.id]
        return render_template("admin_pregunta_detalle.html",
                               question=question, stats=stats)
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
            images, img_error = (None, None) if error else \
                read_uploaded_images(request.files)
            if error or img_error:
                s.rollback()
                flash(error or img_error, "error")
                return redirect(url_for("admin_question_edit",
                                        question_id=question.id))
            for key, value in data.items():
                setattr(question, key, value)
            remove_slots = [slot for slot in IMAGE_SLOTS
                            if request.form.get(f"quitar_{slot}") == "1"]
            apply_question_images(s, question, images, remove_slots)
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
            "aprobar_pregunta" if status == "aprobada"
            else "desaprobar_pregunta",
            f"{'Aprobó' if status == 'aprobada' else 'Desaprobó'} la "
            f"pregunta «{question.title}».")
        s.commit()
        flash("Pregunta aprobada: ya entra a examen y práctica."
              if status == "aprobada"
              else "Pregunta desaprobada (quedó pendiente).", "ok")
        return redirect(request.referrer or url_for("admin_questions"))
    finally:
        s.close()


@app.route("/admin/preguntas/<int:question_id>/aprobar", methods=["POST"])
@login_required
@admin_required
def admin_question_approve(question_id):
    return _set_question_status(question_id, "aprobada")


@app.route("/admin/preguntas/<int:question_id>/desaprobar", methods=["POST"])
@login_required
@admin_required
def admin_question_unapprove(question_id):
    return _set_question_status(question_id, "pendiente")


# Alias viejos (publicar = aprobar, despublicar = desaprobar).
@app.route("/admin/preguntas/<int:question_id>/publicar", methods=["POST"])
@login_required
@admin_required
def admin_question_publish(question_id):
    return _set_question_status(question_id, "aprobada")


@app.route("/admin/preguntas/<int:question_id>/despublicar", methods=["POST"])
@login_required
@admin_required
def admin_question_unpublish(question_id):
    return _set_question_status(question_id, "pendiente")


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
        s.query(QuestionReport).filter(
            QuestionReport.question_id == question.id).update(
            {"question_id": None}, synchronize_session=False)
        s.query(QuestionImage).filter(
            QuestionImage.question_id == question.id).delete(
            synchronize_session=False)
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
    s = db()
    try:
        materias = (s.query(Materia)
                    .order_by(Materia.sort, Materia.id).all())
        return render_template("admin_importar.html", report=report,
                               columns=CSV_COLUMNS, materias=materias)
    finally:
        s.close()


def _import_csv(req):
    """Importa el CSV de 12 columnas. Errores por fila sin frenar el lote;
    duplicados por título+enunciado normalizados contra la BD y el lote;
    crea temas que falten. Devuelve el reporte para la plantilla."""
    estado = normalize_status(req.form.get("estado")) or "pendiente"
    materia_id = req.form.get("materia_id", type=int)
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
    if headers not in (CSV_COLUMNS, CSV_COLUMNS + ["origen"]):
        return {"error": "Encabezados inválidos. Se esperaban exactamente: "
                         + ",".join(CSV_COLUMNS),
                "importadas": 0, "duplicadas": [], "errores": []}
    s = db()
    try:
        materia = s.get(Materia, materia_id) if materia_id else None
        if materia is None:
            return {"error": "Elige la materia destino de la importación.",
                    "importadas": 0, "duplicadas": [], "errores": []}
        modules = {m.code.upper(): m for m in s.query(Module).filter(
            Module.materia_id == materia.id).all()}
        chapters = {}
        for chapter in (s.query(Chapter).join(Module).filter(
                Module.materia_id == materia.id).all()):
            chapters[(chapter.module_id, chapter.code.upper())] = chapter
        seen = {(normalize_text(q.title), normalize_text(q.stem))
                for q in s.query(Question).filter(
                    Question.materia_id == materia.id).all()}
        importadas = 0
        duplicadas = []
        errores = []
        for fila, raw in enumerate(reader, start=2):
            row = {k: (raw.get(k) or "").strip()
                   for k in CSV_COLUMNS + ["origen"]}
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
                                f"Módulo «{row['modulo']}» no existe en la "
                                f"materia {materia.nombre}."})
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
                solution=row["solucion"], materia_id=materia.id,
                module_id=module.id, chapter_id=chapter.id,
                topic_id=topic.id, status=estado,
                origen=row["origen"].lower()
                if row["origen"].lower() in ORIGENES else "amat"))
            seen.add(key)
            importadas += 1
        log_movimiento(s, admin_user(s), "importar_csv",
                       f"Importó CSV a {materia.nombre} como {estado}: "
                       f"{importadas} importada(s), {len(duplicadas)} "
                       f"duplicada(s), {len(errores)} error(es).")
        s.commit()
        return {"error": None, "estado": estado, "materia": materia.nombre,
                "importadas": importadas, "duplicadas": duplicadas,
                "errores": errores}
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
                aprobadas = approved_questions(s).filter(
                    model_fk == row.id).count()
                result.append({"row": row, "total": total,
                               "aprobadas": aprobadas})
            return result

        return render_template(
            "admin_catalogos.html", materias=catalogs["materias"],
            modules=catalogs["modules"], chapters=catalogs["chapters"],
            module_rows=counts(Question.module_id, catalogs["modules"]),
            chapter_rows=counts(Question.chapter_id, catalogs["chapters"]),
            topic_rows=counts(Question.topic_id, catalogs["topics"]),
            outcome_rows=counts(Question.outcome_id, catalogs["outcomes"]),
            skill_rows=counts(Question.skill_id, catalogs["skills"]))
    finally:
        s.close()


@app.route("/admin/catalogos/modulos", methods=["POST"])
@login_required
@admin_required
def admin_module_create():
    s = db()
    try:
        materia = s.get(Materia, request.form.get("materia_id", type=int)
                        or -1)
        code = (request.form.get("code") or "").strip()
        title = (request.form.get("title") or "").strip()
        if materia is None or not code or not title:
            flash("Para crear un módulo elige materia y escribe código "
                  "y título.", "error")
            return redirect(url_for("admin_catalogs"))
        exists = s.query(Module).filter(
            Module.materia_id == materia.id,
            func.upper(Module.code) == code.upper()).first()
        if exists:
            flash(f"Ya existe un módulo {code} en {materia.nombre}.",
                  "error")
            return redirect(url_for("admin_catalogs"))
        sort = (s.query(func.max(Module.sort)).filter(
            Module.materia_id == materia.id).scalar() or 0) + 1
        peso = request.form.get("peso_examen", type=float)
        module = Module(materia_id=materia.id, code=code, title=title,
                        sort=sort,
                        peso_examen=peso if peso and peso > 0 else None)
        s.add(module)
        s.flush()
        log_movimiento(s, admin_user(s), "crear_modulo",
                       f"Creó el módulo {code} — {title} en "
                       f"{materia.nombre}.")
        s.commit()
        flash(f"Módulo {code} creado en {materia.nombre}.", "ok")
        return redirect(url_for("admin_catalogs"))
    finally:
        s.close()


@app.route("/admin/catalogos/modulos/<int:module_id>/peso",
           methods=["POST"])
@login_required
@admin_required
def admin_module_peso(module_id):
    """Peso SOA (%) del módulo en modo examen; vacío = sin peso."""
    s = db()
    try:
        module = s.get(Module, module_id)
        if module is None:
            abort(404)
        texto = (request.form.get("peso_examen") or "").strip()
        if texto:
            try:
                peso = float(texto.replace(",", "."))
            except ValueError:
                peso = None
            if peso is None or not (0 < peso <= 100):
                flash("El peso debe ser un número entre 0 y 100, o "
                      "vacío para quitarlo.", "error")
                return redirect(url_for("admin_catalogs"))
            module.peso_examen = peso
        else:
            module.peso_examen = None
        log_movimiento(
            s, admin_user(s), "peso_modulo",
            f"Peso de examen de {module.materia.nombre} · "
            f"{module.code}: {module.peso_examen}.")
        s.commit()
        flash(f"Peso de {module.code} actualizado.", "ok")
        return redirect(url_for("admin_catalogs"))
    finally:
        s.close()


@app.route("/admin/catalogos/capitulos", methods=["POST"])
@login_required
@admin_required
def admin_chapter_create():
    s = db()
    try:
        module = s.get(Module, request.form.get("module_id", type=int)
                       or -1)
        code = (request.form.get("code") or "").strip()
        title = (request.form.get("title") or "").strip()
        if module is None or not code or not title:
            flash("Para crear un capítulo elige módulo y escribe código "
                  "y título.", "error")
            return redirect(url_for("admin_catalogs"))
        exists = s.query(Chapter).filter(
            Chapter.module_id == module.id,
            func.upper(Chapter.code) == code.upper()).first()
        if exists:
            flash(f"Ya existe un capítulo {code} en el módulo "
                  f"{module.code}.", "error")
            return redirect(url_for("admin_catalogs"))
        sort = (s.query(func.max(Chapter.sort)).filter(
            Chapter.module_id == module.id).scalar() or 0) + 1
        chapter = Chapter(module_id=module.id, code=code, title=title,
                          sort=sort)
        s.add(chapter)
        s.flush()
        log_movimiento(s, admin_user(s), "crear_capitulo",
                       f"Creó el capítulo {code} — {title} en "
                       f"{module.materia.nombre} · {module.code}.")
        s.commit()
        flash(f"Capítulo {code} creado.", "ok")
        return redirect(url_for("admin_catalogs"))
    finally:
        s.close()


@app.route("/admin/catalogos/temas", methods=["POST"])
@login_required
@admin_required
def admin_topic_create():
    s = db()
    try:
        chapter = s.get(Chapter, request.form.get("chapter_id", type=int)
                        or -1)
        name = " ".join((request.form.get("name") or "").split())
        if chapter is None or not name:
            flash("Para crear un tema elige capítulo y escribe el nombre.",
                  "error")
            return redirect(url_for("admin_catalogs"))
        exists = s.query(Topic).filter(
            Topic.chapter_id == chapter.id,
            func.lower(Topic.name) == name.lower()).first()
        if exists:
            flash(f"Ya existe el tema «{name}» en ese capítulo.", "error")
            return redirect(url_for("admin_catalogs"))
        topic = Topic(chapter_id=chapter.id, name=name)
        s.add(topic)
        s.flush()
        log_movimiento(s, admin_user(s), "crear_tema",
                       f"Creó el tema «{name}» en "
                       f"{chapter.module.materia.nombre} · "
                       f"{chapter.module.code} · {chapter.code}.")
        s.commit()
        flash(f"Tema «{name}» creado.", "ok")
        return redirect(url_for("admin_catalogs"))
    finally:
        s.close()


@app.route("/admin/alumnos")
@login_required
@admin_required
def admin_alumnos():
    s = db()
    try:
        users = s.query(User).order_by(User.name).all()
        rows = []
        for user in users:
            attempts = s.query(Attempt).filter(
                Attempt.user_id == user.id).all()
            delivered = [a for a in attempts if a.status == "entregado"]
            scores = [a.score_percent for a in delivered
                      if a.score_percent is not None]
            rows.append({
                "user": user,
                "materias": [m for m in s.query(Materia).filter(
                                 Materia.activa.is_(True))
                             .order_by(Materia.sort, Materia.id).all()
                             if m.id in materias_efectivas_ids(
                                 s, user, s.query(Materia).all())],
                "intentos": len(attempts),
                "promedio": (round(sum(scores) / len(scores), 1)
                             if scores else None),
            })
        return render_template("admin_alumnos.html", rows=rows)
    finally:
        s.close()


@app.route("/admin/alumnos/<int:user_id>", methods=["GET", "POST"])
@login_required
@admin_required
def admin_alumno_detail(user_id):
    s = db()
    try:
        user = s.get(User, user_id)
        if user is None:
            abort(404)
        materias = (s.query(Materia)
                    .order_by(Materia.sort, Materia.id).all())
        if request.method == "POST":
            chosen = {int(m) for m in request.form.getlist("materia_ids")
                      if m.isdigit()}
            # Contra acceso efectivo (incluye Exam P por default en
            # lanzamiento): guardar sin cambios no crea habilitación
            # manual permanente; desmarcar Exam P la apaga a mano.
            current = materias_efectivas_ids(s, user, materias)
            added = [m for m in materias
                     if m.id in chosen and m.id not in current]
            removed = [m for m in materias
                       if m.id in current and m.id not in chosen]
            added_rows = []
            for materia in added:
                row = s.query(UserMateria).filter(
                    UserMateria.user_id == user.id,
                    UserMateria.materia_id == materia.id).first()
                if row is None:
                    row = UserMateria(user_id=user.id,
                                      materia_id=materia.id, acceso=True)
                    s.add(row)
                else:
                    row.acceso = True
                added_rows.append((row, materia))
            # Apagar a mano deja fila acceso=False: se respeta aunque
            # la materia esté abierta por default (Exam P lanzamiento).
            for materia in removed:
                row = s.query(UserMateria).filter(
                    UserMateria.user_id == user.id,
                    UserMateria.materia_id == materia.id).first()
                if row is None:
                    s.add(UserMateria(user_id=user.id,
                                      materia_id=materia.id, acceso=False))
                else:
                    row.acceso = False
            if added or removed:
                detail = f"Acceso a materias de {user.name}:"
                if added:
                    detail += (" habilitó "
                               + ", ".join(m.nombre for m in added) + ";")
                if removed:
                    detail += (" quitó "
                               + ", ".join(m.nombre for m in removed) + ";")
                log_movimiento(s, admin_user(s), "acceso_materias", detail)
            s.commit()
            # Correo «Ya puedes practicar» solo por habilitaciones
            # nuevas (added va contra acceso efectivo: Exam P por
            # default en lanzamiento no genera correo retroactivo, y
            # guardar sin cambios tampoco). Una vez por alumno/materia.
            enviados = []
            for row, materia in added_rows:
                if enviar_correo_materia_habilitada(s, user, materia,
                                                    row.id):
                    enviados.append(materia.nombre)
            mensaje = f"Materias de {user.name} actualizadas."
            if enviados:
                mensaje += (" Se le envió el correo de acceso a "
                            + ", ".join(enviados) + ".")
            flash(mensaje, "ok")
            return redirect(url_for("admin_alumno_detail", user_id=user.id))
        attempts = (s.query(Attempt).filter(Attempt.user_id == user.id)
                    .order_by(Attempt.started_at.desc(), Attempt.id.desc())
                    .all())
        reportes = (s.query(QuestionReport)
                    .filter(QuestionReport.user_id == user.id)
                    .order_by(QuestionReport.created_at.desc(),
                              QuestionReport.id.desc()).all())
        return render_template(
            "admin_alumno_detalle.html", user=user, materias=materias,
            habilitadas=materias_efectivas_ids(s, user, materias),
            attempts=attempts,
            reportes=reportes)
    finally:
        s.close()


@app.route("/admin/alumnos/<int:user_id>/acompanamiento",
           methods=["POST"])
@login_required
@admin_required
def admin_alumno_acompanamiento(user_id):
    """Interruptor del acompañamiento por alumno (hoy encendido para
    todos; es la palanca para restringirlo a paga después)."""
    s = db()
    try:
        user = s.get(User, user_id)
        if user is None:
            abort(404)
        user.acompanamiento = request.form.get("acompanamiento") == "1"
        log_movimiento(
            s, admin_user(s), "acompanamiento",
            f"{'Encendió' if user.acompanamiento else 'Apagó'} el "
            f"acompañamiento de {user.name}.")
        s.commit()
        flash(f"Acompañamiento de {user.name}: "
              f"{'encendido' if user.acompanamiento else 'apagado'}.", "ok")
        return redirect(url_for("admin_alumno_detail", user_id=user.id))
    finally:
        s.close()


@app.route("/admin/asesor", methods=["GET", "POST"])
@login_required
@admin_required
def admin_asesor():
    """Reglas/notación del asesor IA (setting editable) y conversaciones
    recientes para revisión. El estado dice si hay clave/modelo en el
    entorno, sin mostrar ningún valor secreto."""
    s = db()
    try:
        if request.method == "POST":
            reglas = (request.form.get("reglas") or "").strip()[:8000]
            if not reglas:
                flash("Las reglas no pueden quedar vacías.", "error")
                return redirect(url_for("admin_asesor"))
            set_setting(s, ASESOR_REGLAS_KEY, reglas)
            log_movimiento(s, admin_user(s), "asesor_reglas",
                           "Editó las reglas/notación del asesor IA.")
            s.commit()
            flash("Reglas del asesor IA guardadas.", "ok")
            return redirect(url_for("admin_asesor"))
        conversaciones = (s.query(AsesorConversacion)
                          .order_by(AsesorConversacion.updated_at.desc(),
                                    AsesorConversacion.id.desc())
                          .limit(100).all())
        return render_template(
            "admin_asesor.html", reglas=asesor_reglas(s),
            asesor_configurado=asesor_configurado(),
            modelo=os.environ.get("ASESOR_IA_MODELO") or "",
            conversaciones=conversaciones)
    finally:
        s.close()


@app.route("/admin/asesor/<int:conversacion_id>")
@login_required
@admin_required
def admin_asesor_detalle(conversacion_id):
    s = db()
    try:
        conversacion = s.get(AsesorConversacion, conversacion_id)
        if conversacion is None:
            abort(404)
        row = conversacion.attempt_question
        return render_template(
            "admin_asesor_detalle.html", conversacion=conversacion,
            row=row, attempt=row.attempt if row else None)
    finally:
        s.close()


@app.route("/admin/reportes")
@login_required
@admin_required
def admin_reportes():
    s = db()
    try:
        reportes = (s.query(QuestionReport)
                    .order_by(
                        case((QuestionReport.estado == "pendiente", 0),
                                  else_=1),
                        QuestionReport.created_at.desc(),
                        QuestionReport.id.desc())
                    .limit(300).all())
        return render_template("admin_reportes.html", reportes=reportes)
    finally:
        s.close()


@app.route("/admin/reportes/<int:report_id>/atender", methods=["POST"])
@login_required
@admin_required
def admin_reporte_atender(report_id):
    s = db()
    try:
        reporte = s.get(QuestionReport, report_id)
        if reporte is None:
            abort(404)
        reporte.estado = "atendido"
        log_movimiento(s, admin_user(s), "atender_reporte",
                       f"Marcó atendido el reporte sobre "
                       f"«{reporte.snap_title}» de {reporte.user.name}.")
        s.commit()
        flash("Reporte marcado como atendido.", "ok")
        return redirect(url_for("admin_reportes"))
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
        data = results_data(
            attempt, viewer=s.get(User, session.get("user_id")))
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
            flash(f"{user.name} ahora es administrador de Prácticas de exámenes.", "ok")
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
            "mejor_puntaje": None, "promedio_puntaje": None,
            "materias_habilitadas": 0, "reportes": 0,
            "hints_usados": 0, "conversaciones_asesor": 0}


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
        "materias_habilitadas": s.query(UserMateria).filter(
            UserMateria.user_id == user.id).count(),
        "reportes": s.query(QuestionReport).filter(
            QuestionReport.user_id == user.id).count(),
        "hints_usados": s.query(HintUso).filter(
            HintUso.user_id == user.id).count(),
        "conversaciones_asesor": s.query(AsesorConversacion).filter(
            AsesorConversacion.user_id == user.id).count(),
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
        aq_ids = [r.id for r in s.query(AttemptQuestion).filter(
            AttemptQuestion.attempt_id.in_(attempt_ids)).all()]
        if aq_ids:
            s.query(AttemptQuestionImage).filter(
                AttemptQuestionImage.attempt_question_id.in_(aq_ids)
            ).delete(synchronize_session=False)
            s.query(HintUso).filter(
                HintUso.attempt_question_id.in_(aq_ids)
            ).delete(synchronize_session=False)
            conv_ids = [c.id for c in s.query(AsesorConversacion).filter(
                AsesorConversacion.attempt_question_id.in_(aq_ids)).all()]
            if conv_ids:
                s.query(AsesorMensaje).filter(
                    AsesorMensaje.conversacion_id.in_(conv_ids)
                ).delete(synchronize_session=False)
                s.query(AsesorConversacion).filter(
                    AsesorConversacion.id.in_(conv_ids)
                ).delete(synchronize_session=False)
        s.query(AttemptQuestion).filter(
            AttemptQuestion.attempt_id.in_(attempt_ids)).delete(
            synchronize_session=False)
    s.query(Attempt).filter(Attempt.user_id == user.id).delete(
        synchronize_session=False)
    s.query(QuestionReport).filter(
        QuestionReport.user_id == user.id).delete(
        synchronize_session=False)
    s.query(UserMateria).filter(UserMateria.user_id == user.id).delete(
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
                "se_borra": ["intentos de examen y práctica",
                             "respuestas y resultados",
                             "materias habilitadas",
                             "reportes de error",
                             "hints usados y conversaciones con el "
                             "asesor IA"],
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
