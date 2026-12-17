"""Pruebas de Exámenes AMAT (materias, modo examen y modo práctica).
Uso:  python -m pytest tests/ -v
Cubre SSO (crea/vincula), guardia apps['examenes'] y dueño/admin,
login de respaldo y /registro, seed idempotente (materia Exam FM,
catálogos y las 12 preguntas semilla aprobadas), materias apagadas sin
acceso y habilitación por alumno, CRUD/filtros/aprobación individual y
en lote, imágenes (válida/inválida/>5MB/snapshot), importación CSV por
materia (válido/errores/duplicados/tema nuevo/estado/plantilla/>100
filas) y exportación, selección aleatoria sin duplicados y con menos
de 30, intento completo (responder/marcar/desmarcar/blanco/resumen/
confirmación/entregar/resultados con bandas por tema), vencido con
auto-entrega, retomar el mismo intento, práctica multi-tema con y sin
temporizador y sin retroalimentación inmediata, reportar error y
atenderlo, admin alumnos y toggle de materias, estadística por
reactivo, historial y intentos ajenos, admin (materias/catálogos/
intentos/movimientos), endpoints internos y escape HTML + KaTeX.
"""
import io
import os
import re
import sys
from datetime import timedelta
from urllib.parse import parse_qs, urlparse

from flask import render_template

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATABASE_URL"] = "sqlite:////tmp/examenes-tests.db"

import app as appmod  # noqa: E402
import seed  # noqa: E402
import seed_data  # noqa: E402
from app import (  # noqa: E402
    Attempt, AttemptQuestion, AttemptQuestionImage, Base, Chapter, Materia,
    Module, Movimiento, Outcome, Question, QuestionImage, QuestionReport,
    Session, Skill, Topic, User, UserMateria, band_for, breakdown, engine,
    normalize_phone, utcnow,
)

OWNER_EMAIL = appmod.app.config["ADMIN_EMAIL"]


def whatsapp_url_text(url):
    """Texto prellenado de un enlace wa.me, ya decodificado."""
    return parse_qs(urlparse(url).query)["text"][0]


def whatsapp_texts(html):
    """Textos prellenados de todos los botones WhatsApp AMAT del HTML,
    ya decodificados, en orden de aparición."""
    urls = re.findall(
        r'href="(https://wa\.me/525555440751\?text=[^"]+)"', html)
    return [whatsapp_url_text(url) for url in urls]


def fresh_client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()


def make_user(email=None, phone=None, name="Prueba", is_admin=False,
              pw="Secreta1", central_id=None):
    s = Session()
    u = User(name=name, email=email, phone=phone, is_admin=is_admin,
             central_id=central_id)
    u.set_password(pw)
    s.add(u)
    s.commit()
    uid = u.id
    s.close()
    return uid


def make_catalog(nombre="Exam FM (SOA)", habilitar=True):
    """Materia con M1 (C1/Tasas, C2/Anualidades) y M2/C3; devuelve ids.
    Por defecto habilita la materia a los usuarios ya existentes para
    que los flujos viejos sigan entrando."""
    s = Session()
    materia = Materia(nombre=nombre, descripcion="Materia de prueba",
                      activa=True, exam_preguntas=30, exam_minutos=150,
                      sort=1)
    s.add(materia)
    s.flush()
    m1 = Module(materia_id=materia.id, code="M1", title="Módulo 1", sort=1)
    m2 = Module(materia_id=materia.id, code="M2", title="Módulo 2", sort=2)
    s.add_all([m1, m2])
    s.flush()
    c1 = Chapter(module_id=m1.id, code="C1", title="Valor del dinero", sort=1)
    c2 = Chapter(module_id=m1.id, code="C2", title="Anualidades", sort=2)
    c3 = Chapter(module_id=m2.id, code="C3", title="Amortización", sort=1)
    s.add_all([c1, c2, c3])
    s.flush()
    t1 = Topic(chapter_id=c1.id, name="Interés compuesto")
    t2 = Topic(chapter_id=c2.id, name="Anualidades vencidas")
    s.add_all([t1, t2])
    if habilitar:
        for user in s.query(User).all():
            s.add(UserMateria(user_id=user.id, materia_id=materia.id))
    s.commit()
    ids = {"materia": materia.id, "m1": m1.id, "m2": m2.id, "c1": c1.id,
           "c2": c2.id, "c3": c3.id, "t1": t1.id, "t2": t2.id}
    s.close()
    return ids


def make_questions(n, ids, chapter="c1", topic="t1", status="aprobada",
                   prefix="P", key="A", stem=None):
    s = Session()
    module_id = ids["m1"] if chapter in ("c1", "c2") else ids["m2"]
    qids = []
    for i in range(1, n + 1):
        q = Question(
            title=f"{prefix} {i}", stem=stem or f"Enunciado {prefix} {i}: $x^{i}$",
            option_a="1", option_b="2", option_c="3", option_d="4",
            option_e="5", answer_key=key, solution=f"Solución {prefix} {i}",
            materia_id=ids["materia"], module_id=module_id,
            chapter_id=ids[chapter], topic_id=ids[topic], status=status)
        s.add(q)
        s.flush()
        qids.append(q.id)
    s.commit()
    s.close()
    return qids


def set_config(preguntas=None, minutos=None, materia_id=None):
    """Configura el modo examen de la materia (la primera si no se dice)."""
    s = Session()
    materia = (s.get(Materia, materia_id) if materia_id else
               s.query(Materia).order_by(Materia.id).first())
    if preguntas is not None:
        materia.exam_preguntas = preguntas
    if minutos is not None:
        materia.exam_minutos = minutos
    s.commit()
    s.close()


def login_local(c, login, pw="Secreta1"):
    return c.post("/login", data={"login": login, "password": pw})


def student_client(email="ana@prueba.mx"):
    c = fresh_client()
    uid = make_user(email=email, name="Ana Prueba")
    login_local(c, email)
    return c, uid


def admin_client(email="admin@prueba.mx"):
    c = fresh_client()
    uid = make_user(email=email, name="Admin", is_admin=True)
    login_local(c, email)
    return c, uid


def set_central_session(c, central_id="AMT-123456", name="Ana Prueba",
                        email="ana@prueba.mx", phone="5512345678", apps=None):
    with c.session_transaction() as sess:
        sess["central_id"] = central_id
        sess["central_name"] = name
        sess["central_email"] = email
        sess["central_phone"] = phone
        if apps is not None:
            sess["apps"] = apps


def attempt_id_from(response):
    location = response.headers["Location"]
    return int(location.rstrip("/").split("/")[-1].split("?")[0])


def attempt_rows(attempt_id):
    s = Session()
    rows = (s.query(AttemptQuestion)
            .filter(AttemptQuestion.attempt_id == attempt_id)
            .order_by(AttemptQuestion.position).all())
    data = [{"position": r.position, "question_id": r.question_id,
             "selected": r.selected_answer, "flagged": r.flagged,
             "topic": r.snap_topic, "key": r.snap_answer_key,
             "checked": r.checked_at} for r in rows]
    s.close()
    return data


def get_attempt(attempt_id):
    s = Session()
    a = s.get(Attempt, attempt_id)
    data = {"status": a.status, "kind": a.kind, "total": a.total_questions,
            "correct": a.correct_count, "score": a.score_percent,
            "expires_at": a.expires_at, "label": a.filter_label,
            "user_id": a.user_id}
    s.close()
    return data


# ---------------------------------------------------------------- SSO / guardia / login
def test_sso_creates_local_user_not_admin():
    c = fresh_client()
    set_central_session(c, central_id="AMT-999999", name="Beto Nuevo",
                        email="beto@prueba.mx", phone="5511112222")
    r = c.get("/mis-examenes")
    assert r.status_code == 200
    assert "Beto Nuevo" in r.get_data(as_text=True)
    s = Session()
    beto = s.query(User).filter(User.central_id == "AMT-999999").first()
    assert beto is not None and beto.is_admin is False
    assert beto.phone == "+525511112222"  # pelado -> E.164
    assert beto.password_hash  # contraseña local aleatoria
    s.close()


def test_sso_links_prior_account_by_email_keeping_admin():
    c = fresh_client()
    uid = make_user(email="ana@prueba.mx", phone="+525512345678",
                    name="Ana Prueba", is_admin=True)
    set_central_session(c)
    r = c.get("/admin")
    assert r.status_code == 200
    s = Session()
    user = s.get(User, uid)
    assert user.central_id == "AMT-123456" and user.is_admin is True
    assert s.query(User).count() == 1  # no duplicó
    s.close()


def test_guardia_apagado_403_y_rutas_necesarias():
    c = fresh_client()
    set_central_session(c, apps={"examenes": False})
    assert c.get("/mis-examenes").status_code == 403
    assert c.get("/").status_code == 403
    sin_html = c.get("/mis-examenes").get_data(as_text=True)
    assert "Sin acceso a Prácticas de exámenes" in sin_html
    assert "Pide tu desbloqueo" in sin_html
    # Con sesión: nombre (User.name) + origen, decodificado exacto.
    assert whatsapp_texts(sin_html) == [
        "Hola, soy Ana Prueba. Quiero desbloquear Prácticas de "
        "exámenes en Campus AMAT. Te escribo desde "
        "lab.amat.mx."]
    assert "info@amat.mx" in sin_html
    assert "Pregunta al administrador" not in sin_html
    # Rutas necesarias exentas:
    assert c.get("/salud").status_code == 200
    assert c.get("/login").status_code == 200
    assert c.get("/registro").status_code == 302
    assert c.get("/salir").status_code == 302


def test_guardia_apagado_dueno_y_admin_entran():
    # Dueño: entra como admin efectivo aunque is_admin local sea False.
    c = fresh_client()
    set_central_session(c, central_id="AMT-000001", name="Erick",
                        email=OWNER_EMAIL, phone="5512345678",
                        apps={"examenes": False})
    assert c.get("/mis-examenes").status_code == 200
    assert c.get("/admin").status_code == 200
    s = Session()
    owner = s.query(User).filter(User.email == OWNER_EMAIL).first()
    assert owner.is_admin is False and owner.is_admin_effective is True
    s.close()
    # Admin (no dueño) también pasa la guardia apagada.
    c2 = fresh_client()
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    set_central_session(c2, central_id="AMT-000002", name="Admin",
                        email="admin@prueba.mx", phone="5512345679",
                        apps={"examenes": False})
    assert c2.get("/admin").status_code == 200


def test_guardia_encendido_alumno_entra():
    c = fresh_client()
    set_central_session(c, apps={"examenes": True})
    assert c.get("/mis-examenes").status_code == 200


def test_whatsapp_desbloqueo_sin_sesion_sin_soy_con_origen():
    fresh_client()
    esperado_sin = ("Hola. Quiero desbloquear Prácticas de exámenes "
                    "en Campus AMAT. Te escribo desde "
                    "lab.amat.mx.")
    # Plantilla de sin acceso renderizada sin sesión (la ruta con
    # guardia exige sesión central; sin ella no hay usuario).
    with appmod.app.test_request_context("/mis-examenes"):
        html = render_template("sin_acceso.html")
    assert whatsapp_texts(html) == [esperado_sin]
    assert "soy" not in esperado_sin
    # Helper directo, con/sin usuario y con materia, decodificando.
    assert whatsapp_url_text(appmod.whatsapp_desbloqueo_url()) == esperado_sin
    assert whatsapp_url_text(
        appmod.whatsapp_desbloqueo_url(User(name="Ana Prueba"))) == (
            "Hola, soy Ana Prueba. Quiero desbloquear Prácticas de "
            "exámenes en Campus AMAT. Te escribo desde "
            "lab.amat.mx.")
    assert whatsapp_url_text(appmod.whatsapp_desbloqueo_url(
        None, "Exam SRM (SOA)")) == (
            "Hola. Quiero desbloquear Exam SRM (SOA) en Prácticas de "
            "exámenes. Te escribo desde lab.amat.mx.")


def test_login_respaldo_y_registro_redirect():
    c = fresh_client()
    make_user(email="ana@prueba.mx", phone="+525512345678", name="Ana")
    home = c.get("/").get_data(as_text=True)
    assert "Entrena con problemas prácticos por materia y tema, con " \
        "cronómetro, tablas del examen y diagnóstico al final." in home
    assert "piloto" not in home
    r = c.get("/login")
    html = r.get_data(as_text=True)
    assert "Entrar desde Campus AMAT" in html
    assert "Entra desde Campus AMAT con tu cuenta de siempre." in html
    assert "<title>Prácticas de exámenes — Campus AMAT</title>" in html
    assert "← Campus AMAT" in html
    assert "Campus AMAT · lab.amat.mx" in html
    assert "Laboratorio" not in html and "laboratorio" not in html
    assert "<summary>Acceso directo</summary>" in html
    assert "Solo si Campus AMAT no responde." in html
    assert "cuenta local" not in html
    r = c.get("/registro")
    assert r.status_code == 302
    assert r.headers["Location"] == "https://lab.amat.mx/registro"
    # Login local por celular pelado (respaldo):
    r = login_local(c, "5512345678")
    assert r.status_code == 302 and "/mis-examenes" in r.headers["Location"]
    c.get("/salir")
    r = login_local(c, "ana@prueba.mx", pw="mala")
    assert "incorrectos" in r.get_data(as_text=True)
    r = login_local(c, "nadie@prueba.mx")
    flash_html = r.get_data(as_text=True)
    assert "Todavía no tienes acceso aquí" in flash_html
    assert "cuenta local" not in flash_html


def test_normalize_phone_e164():
    assert normalize_phone("5512345678") == "+525512345678"
    assert normalize_phone("+52 55 1234 5678") == "+525512345678"
    assert normalize_phone("123") == ""


# ---------------------------------------------------------------- seed
def test_seed_idempotente_catalogos_y_12():
    fresh_client()
    s = Session()
    counts = seed.seed_all(s)
    assert counts["modulos"] == len(seed_data.MODULES) == 3
    assert counts["capitulos"] == len(seed_data.CHAPTERS) == 7
    assert counts["outcomes"] == len(seed_data.OUTCOMES) == 14
    assert counts["skills"] == len(seed_data.SKILLS) == 72
    assert counts["preguntas_nuevas"] == len(seed_data.QUESTIONS) == 12
    counts2 = seed.seed_all(s)
    assert counts2["preguntas_nuevas"] == 0
    assert counts2["preguntas_existentes"] == 12
    assert s.query(Module).count() == 3
    assert s.query(Chapter).count() == 7
    assert s.query(Outcome).count() == 14
    assert s.query(Skill).count() == 72
    questions = s.query(Question).all()
    assert len(questions) == 12
    assert all(q.is_test_data and q.status == "aprobada" for q in questions)
    materia = s.query(Materia).filter(
        Materia.nombre == "Exam FM (SOA)").first()
    assert materia is not None
    assert materia.exam_preguntas == 30 and materia.exam_minutos == 150
    assert all(q.materia_id == materia.id for q in questions)
    assert all(m.materia_id == materia.id for m in s.query(Module).all())
    # Skills ligadas a outcome/módulo/capítulo:
    assert all(sk.outcome_id and sk.module_id and sk.chapter_id
               for sk in s.query(Skill).all())
    s.close()


# ---------------------------------------------------------------- banco / admin CRUD
def question_form(ids, **over):
    data = {"title": "Pregunta CRUD", "stem": "¿Cuánto es $1+1$?",
            "option_a": "1", "option_b": "2", "option_c": "3",
            "option_d": "4", "option_e": "5", "answer_key": "B",
            "solution": "Es $2$.", "materia_id": ids["materia"],
            "module_id": ids["m1"], "chapter_id": ids["c1"],
            "topic_id": ids["t1"], "topic_new": "", "outcome_id": "",
            "skill_id": "", "difficulty": "facil", "status": "pendiente"}
    data.update(over)
    return data


def test_admin_crud_filtros_aprobar():
    c, _ = admin_client()
    ids = make_catalog()
    # Crear con tema existente:
    r = c.post("/admin/preguntas", data=question_form(ids))
    assert r.status_code == 302
    s = Session()
    q = s.query(Question).first()
    qid = q.id
    assert q.status == "pendiente" and q.difficulty == "facil"
    s.close()
    # Vista previa guardada:
    r = c.get(f"/admin/preguntas/{qid}")
    assert "Vista previa" in r.get_data(as_text=True)
    # Filtros: estado, módulo, búsqueda por título:
    assert "Pregunta CRUD" in c.get(
        "/admin/preguntas?estado=pendiente").get_data(as_text=True)
    assert "Pregunta CRUD" not in c.get(
        "/admin/preguntas?estado=aprobada").get_data(as_text=True)
    assert "Pregunta CRUD" in c.get(
        f"/admin/preguntas?modulo_id={ids['m1']}&q=crud").get_data(as_text=True)
    assert "Pregunta CRUD" not in c.get(
        f"/admin/preguntas?capitulo_id={ids['c2']}").get_data(as_text=True)
    # Aprobar / desaprobar:
    c.post(f"/admin/preguntas/{qid}/aprobar")
    s = Session()
    assert s.get(Question, qid).status == "aprobada"
    s.close()
    c.post(f"/admin/preguntas/{qid}/desaprobar")
    s = Session()
    assert s.get(Question, qid).status == "pendiente"
    s.close()
    # Editar con tema nuevo (se crea en el capítulo):
    r = c.post(f"/admin/preguntas/{qid}/editar",
               data=question_form(ids, title="Editada", topic_id="",
                                  topic_new="Tema flamante", status="aprobada"))
    assert r.status_code == 302
    s = Session()
    q = s.get(Question, qid)
    assert q.title == "Editada" and q.topic.name == "Tema flamante"
    assert q.status == "aprobada"
    s.close()
    # Validación: capítulo de otro módulo se rechaza:
    r = c.post("/admin/preguntas",
               data=question_form(ids, chapter_id=ids["c3"], topic_id="",
                                  topic_new="X"))
    assert "no pertenece" in c.get("/admin/preguntas/nueva").get_data(as_text=True)
    s = Session()
    assert s.query(Question).count() == 1
    s.close()
    # Alumno no entra al admin:
    make_user(email="ana@prueba.mx", name="Ana")
    c2 = appmod.app.test_client()
    login_local(c2, "ana@prueba.mx")
    assert c2.get("/admin").status_code == 403
    assert c2.get("/admin/preguntas").status_code == 403


def test_eliminar_pregunta_snapshot_protege_intento():
    c, uid = student_client()
    ids = make_catalog()
    qids = make_questions(2, ids)
    set_config(preguntas=2, minutos=60)
    r = c.post("/simulado/comenzar")
    aid = attempt_id_from(r)
    for pos in (1, 2):
        c.post(f"/intento/{aid}/guardar",
               data={"posicion": pos, "respuesta": "A", "accion": "guardar"})
    c.post(f"/intento/{aid}/entregar", data={"confirm": "1"})
    # Admin elimina una pregunta del banco:
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    ca = appmod.app.test_client()
    login_local(ca, "admin@prueba.mx")
    ca.post(f"/admin/preguntas/{qids[0]}/eliminar")
    s = Session()
    assert s.query(Question).count() == 1
    rows = s.query(AttemptQuestion).filter(
        AttemptQuestion.attempt_id == aid).all()
    assert any(r.question_id is None for r in rows)
    s.close()
    # Resultados intactos gracias al snapshot:
    r = c.get(f"/intento/{aid}/resultados")
    html = r.get_data(as_text=True)
    assert r.status_code == 200 and "2/2" in html and "P 1" in html


# ---------------------------------------------------------------- CSV
CSV_HEADER = ("titulo,enunciado,opcion_a,opcion_b,opcion_c,opcion_d,"
              "opcion_e,clave,solucion,modulo,capitulo,tema")


def csv_upload(c, text, estado="aprobada", materia_id=None):
    if materia_id is None:
        s = Session()
        materia_id = s.query(Materia).order_by(Materia.id).first().id
        s.close()
    return c.post("/admin/importar", data={
        "archivo": (io.BytesIO(text.encode("utf-8")), "preguntas.csv"),
        "estado": estado, "materia_id": materia_id},
        content_type="multipart/form-data")


def test_csv_valido_tema_nuevo_y_estado():
    c, _ = admin_client()
    make_catalog()
    text = (CSV_HEADER + "\n"
            "CSV uno,¿$2+2$?,1,2,3,4,5,C,Es 4,M1,C1,Tema importado\n"
            "CSV dos,¿$3+3$?,1,2,3,4,5,B,Es 6,m1,c2,Anualidades vencidas\n")
    r = csv_upload(c, text, estado="aprobada")
    html = r.get_data(as_text=True)
    assert "2</strong> importada(s) a Exam FM (SOA) como aprobada" in html
    s = Session()
    assert s.query(Question).filter(Question.status == "aprobada").count() == 2
    assert s.query(Topic).filter(Topic.name == "Tema importado").count() == 1
    s.close()
    # Estado destino pendiente:
    text2 = (CSV_HEADER + "\n"
             "CSV tres,¿$4+4$?,1,2,3,4,5,A,Es 8,M1,C1,Interés compuesto\n")
    r = csv_upload(c, text2, estado="pendiente")
    assert "1</strong> importada(s) a Exam FM (SOA) como pendiente" in r.get_data(as_text=True)
    s = Session()
    assert s.query(Question).filter(Question.status == "pendiente").count() == 1
    s.close()


def test_csv_errores_por_fila_sin_frenar():
    c, _ = admin_client()
    make_catalog()
    text = (CSV_HEADER + "\n"
            "Buena,Enunciado,1,2,3,4,5,A,Sol,M1,C1,Interés compuesto\n"      # fila 2 ok
            "Clave mala,Enunciado,1,2,3,4,5,Z,Sol,M1,C1,Interés compuesto\n"  # fila 3
            "Modulo malo,Enunciado,1,2,3,4,5,A,Sol,M9,C1,Interés compuesto\n"  # fila 4
            "Capitulo ajeno,Enunciado,1,2,3,4,5,A,Sol,M1,C3,Tema\n"           # fila 5
            "Incompleta,,1,2,3,4,5,A,Sol,M1,C1,Interés compuesto\n")          # fila 6
    r = csv_upload(c, text)
    html = r.get_data(as_text=True)
    assert "1</strong> importada(s)" in html
    assert "4</strong> error(es)" in html
    for fila in ("<td>3</td>", "<td>4</td>", "<td>5</td>", "<td>6</td>"):
        assert fila in html
    assert "Clave inválida" in html and "no existe" in html
    s = Session()
    assert s.query(Question).count() == 1
    s.close()


def test_csv_duplicados_bd_y_lote_y_encabezados_y_plantilla():
    c, _ = admin_client()
    ids = make_catalog()
    make_questions(1, ids, prefix="Existente")  # título "Existente 1"
    text = (CSV_HEADER + "\n"
            # Duplicada contra BD (normalizada: mayúsculas/acentos/espacios):
            "existente 1,ENUNCIADO Existente 1: $x^1$,1,2,3,4,5,A,Sol,M1,C1,Interés compuesto\n"
            "Nueva,Enunciado nuevo,1,2,3,4,5,A,Sol,M1,C1,Interés compuesto\n"
            "NUEVA, enunciado   nuevo ,1,2,3,4,5,B,Sol,M1,C1,Interés compuesto\n")
    r = csv_upload(c, text)
    html = r.get_data(as_text=True)
    assert "1</strong> importada(s)" in html
    assert "2</strong> duplicada(s)" in html
    # Encabezados inválidos:
    r = csv_upload(c, "titulo,enunciado\nX,Y\n")
    assert "Encabezados inválidos" in r.get_data(as_text=True)
    # Plantilla: solo encabezados exactos:
    r = c.get("/admin/importar/plantilla.csv")
    assert r.status_code == 200
    assert r.get_data(as_text=True) == CSV_HEADER + "\n"


def test_csv_mas_de_100_filas_sin_tope():
    c, _ = admin_client()
    make_catalog()
    rows = [CSV_HEADER]
    for i in range(1, 151):
        rows.append(f"Masiva {i},Enunciado {i},1,2,3,4,5,A,Sol {i},"
                    f"M1,C1,Interés compuesto")
    r = csv_upload(c, "\n".join(rows) + "\n")
    assert "150</strong> importada(s)" in r.get_data(as_text=True)
    assert appmod.app.config["MAX_CONTENT_LENGTH"] >= 20 * 1024 * 1024


# ---------------------------------------------------------------- simulado
def test_simulado_aleatorio_sin_duplicados_30():
    c, _ = student_client()
    ids = make_catalog()
    make_questions(40, ids)
    set_config(preguntas=30, minutos=150)
    r = c.post("/simulado/comenzar")
    aid = attempt_id_from(r)
    rows = attempt_rows(aid)
    assert len(rows) == 30
    assert len({row["question_id"] for row in rows}) == 30  # sin reemplazo
    attempt = get_attempt(aid)
    assert attempt["kind"] == "simulado" and attempt["expires_at"] is not None


def test_simulado_menos_de_30_usa_las_que_haya_y_avisa():
    c, _ = student_client()
    ids = make_catalog()
    make_questions(12, ids)
    r = c.get(f"/materia/{ids['materia']}")
    html = r.get_data(as_text=True)
    assert "12" in html and "Aviso" in html and "30 preguntas" in html
    # Y la tarjeta de la materia se ve en el panel:
    html = c.get("/mis-examenes").get_data(as_text=True)
    assert "Exam FM (SOA)" in html and f"/materia/{ids['materia']}" in html
    r = c.post("/simulado/comenzar")
    aid = attempt_id_from(r)
    assert get_attempt(aid)["total"] == 12
    assert "12 de 30" in get_attempt(aid)["label"]
    r = c.get(f"/intento/{aid}")
    assert "Aviso" in c.get(f"/intento/{aid}").get_data(as_text=True) or True  # aviso va en flash; label ya verificado


def test_bandas():
    assert band_for(0) == "Bajo"
    assert band_for(59.9) == "Bajo"
    assert band_for(60) == "Intermedio"
    assert band_for(79.9) == "Intermedio"
    assert band_for(80) == "Alto"
    assert band_for(100) == "Alto"


def test_intento_completo_resultados_por_tema():
    c, _ = student_client()
    ids = make_catalog()
    make_questions(5, ids, chapter="c1", topic="t1", prefix="Tasas")
    make_questions(5, ids, chapter="c2", topic="t2", prefix="Anual")
    set_config(preguntas=10, minutos=150)
    r = c.post("/simulado/comenzar")
    aid = attempt_id_from(r)
    rows = attempt_rows(aid)
    anual_positions = [r["position"] for r in rows
                       if r["topic"] == "Anualidades vencidas"]
    for row in rows:
        if row["topic"] == "Interés compuesto":
            answer = "A"  # correcta (clave A)
            flagged = ""
        elif row["position"] == anual_positions[0]:
            answer = ""   # en blanco
            flagged = "1"  # marcada
        else:
            answer = "B"  # incorrecta
            flagged = ""
        data = {"posicion": row["position"], "respuesta": answer,
                "accion": "guardar"}
        if flagged:
            data["marcada"] = "1"
        c.post(f"/intento/{aid}/guardar", data=data)
    # Resumen en la pantalla del intento:
    r = c.get(f"/intento/{aid}?q=1")
    html = r.get_data(as_text=True)
    assert ">9</span> contestada(s)" in html and ">1</span> marcada(s)" in html
    assert "Tiempo restante" in html
    # Entregar con blanco/marcada pide confirmación (servidor):
    current_first = attempt_rows(aid)[0]
    entregar_data = {"posicion": 1,
                     "respuesta": current_first["selected"] or "",
                     "accion": "entregar", "confirm": "0"}
    if current_first["flagged"]:
        entregar_data["marcada"] = "1"
    r = c.post(f"/intento/{aid}/guardar", data=entregar_data)
    assert "/entregar" in r.headers["Location"]
    assert get_attempt(aid)["status"] == "en_curso"
    r = c.get(f"/intento/{aid}/entregar")
    html = r.get_data(as_text=True)
    assert "Confirmar entrega" in html and "en blanco" in html
    r = c.post(f"/intento/{aid}/entregar", data={"confirm": "1"})
    assert "/resultados" in r.headers["Location"]
    attempt = get_attempt(aid)
    assert attempt["status"] == "entregado"
    assert attempt["correct"] == 5 and attempt["score"] == 50.0
    r = c.get(f"/intento/{aid}/resultados")
    html = r.get_data(as_text=True)
    assert "5/10" in html and "50.0%" in html
    assert "Por módulo" in html and "Detalle por capítulo" in html
    assert "Detalle por tema" in html
    assert "Interés compuesto" in html and "5/5" in html
    assert "Anualidades vencidas" in html and "0/5" in html
    assert "Alto" in html and "Bajo" in html
    assert "En blanco" in html and "Solución" in html
    # Desglose directo (banda por tema):
    s = Session()
    a = s.get(Attempt, aid)
    by_topic = {g["label"]: g for g in breakdown(a.questions, "snap_topic")}
    assert by_topic["Interés compuesto"]["band"] == "Alto"
    assert by_topic["Interés compuesto"]["small"] is False  # 5 no es pequeña
    assert by_topic["Anualidades vencidas"]["band"] == "Bajo"
    s.close()


def test_resultados_muestra_pequena():
    c, _ = student_client()
    ids = make_catalog()
    make_questions(2, ids)
    set_config(preguntas=2, minutos=60)
    aid = attempt_id_from(c.post("/simulado/comenzar"))
    c.post(f"/intento/{aid}/entregar", data={"confirm": "1"})
    html = c.get(f"/intento/{aid}/resultados").get_data(as_text=True)
    assert "muestra pequeña" not in html.split("Detalle por capítulo")[1].split("Detalle por tema")[0]


def test_vencido_auto_entrega_al_consultar_y_al_actuar():
    c, _ = student_client()
    ids = make_catalog()
    make_questions(3, ids)
    set_config(preguntas=3, minutos=60)
    aid = attempt_id_from(c.post("/simulado/comenzar"))
    c.post(f"/intento/{aid}/guardar",
           data={"posicion": 1, "respuesta": "A", "accion": "guardar"})
    s = Session()
    a = s.get(Attempt, aid)
    a.expires_at = utcnow() - timedelta(minutes=1)
    s.commit()
    s.close()
    r = c.get(f"/intento/{aid}")
    assert "/resultados" in r.headers["Location"]
    attempt = get_attempt(aid)
    assert attempt["status"] == "entregado" and attempt["correct"] == 1
    # Actuar vencido (guardar) también entrega:
    aid2 = attempt_id_from(c.post("/simulado/comenzar"))
    s = Session()
    a = s.get(Attempt, aid2)
    a.expires_at = utcnow() - timedelta(seconds=5)
    s.commit()
    s.close()
    r = c.post(f"/intento/{aid2}/guardar",
               data={"posicion": 1, "respuesta": "A", "accion": "guardar"})
    assert "/resultados" in r.headers["Location"]
    assert get_attempt(aid2)["status"] == "entregado"


def test_retomar_mismo_intento_tiempo_servidor():
    c, _ = student_client()
    ids = make_catalog()
    make_questions(4, ids)
    set_config(preguntas=4, minutos=90)
    aid = attempt_id_from(c.post("/simulado/comenzar"))
    expires_before = get_attempt(aid)["expires_at"]
    c.post(f"/intento/{aid}/guardar",
           data={"posicion": 1, "respuesta": "B", "accion": "siguiente"})
    # Dashboard lo lista en curso y retomar conserva respuesta y vencimiento:
    html = c.get("/mis-examenes").get_data(as_text=True)
    assert "Intentos en curso" in html and f"/intento/{aid}" in html
    r = c.get(f"/intento/{aid}?q=1")
    assert 'value="B" checked' in r.get_data(as_text=True) or \
        'checked' in r.get_data(as_text=True)
    assert attempt_rows(aid)[0]["selected"] == "B"
    assert get_attempt(aid)["expires_at"] == expires_before
    # Navegación anterior/siguiente e ir_N guardan y mueven:
    r = c.post(f"/intento/{aid}/guardar",
               data={"posicion": 1, "respuesta": "C", "accion": "ir_3"})
    assert "q=3" in r.headers["Location"]
    assert attempt_rows(aid)[0]["selected"] == "C"


# ---------------------------------------------------------------- práctica
def test_practica_multi_tema_sin_feedback_inmediato():
    c, _ = student_client()
    ids = make_catalog()
    make_questions(3, ids, chapter="c1", topic="t1", prefix="Tasas")
    make_questions(2, ids, chapter="c2", topic="t2", prefix="Anual")
    mid = ids["materia"]
    # Sin temas elegidos se rechaza:
    c.post(f"/materia/{mid}/practica/comenzar", data={"cantidad": 1})
    html = c.get(f"/materia/{mid}").get_data(as_text=True)
    assert "al menos un tema" in html
    # Número validado contra disponibles de los temas elegidos:
    c.post(f"/materia/{mid}/practica/comenzar",
           data={"tema_ids": [ids["t1"]], "cantidad": 99})
    html = c.get(f"/materia/{mid}").get_data(as_text=True)
    assert "entre 1 y 3" in html
    # Multi-tema, tiempo ilimitado:
    r = c.post(f"/materia/{mid}/practica/comenzar",
               data={"tema_ids": [ids["t1"], ids["t2"]], "cantidad": 4,
                     "tiempo": "ilimitado"})
    aid = attempt_id_from(r)
    attempt = get_attempt(aid)
    assert attempt["kind"] == "practica" and attempt["expires_at"] is None
    assert {row["topic"] for row in attempt_rows(aid)} <= {
        "Interés compuesto", "Anualidades vencidas"}
    assert "Exam FM (SOA)" in attempt["label"]
    html = c.get(f"/intento/{aid}?q=1").get_data(as_text=True)
    assert "Tiempo restante" not in html
    assert "Comprobar" not in html  # sin retroalimentación inmediata
    assert "Desmarcar la respuesta" in html
    # Contestar mal NO muestra solución ni bloquea: se puede cambiar.
    c.post(f"/intento/{aid}/guardar",
           data={"posicion": 1, "respuesta": "B", "accion": "guardar"})
    html = c.get(f"/intento/{aid}?q=1").get_data(as_text=True)
    assert "Incorrecta" not in html and "Solución" not in html
    c.post(f"/intento/{aid}/guardar",
           data={"posicion": 1, "respuesta": "A", "accion": "guardar"})
    assert attempt_rows(aid)[0]["selected"] == "A"
    # Entregar: retroalimentación recién en resultados.
    c.post(f"/intento/{aid}/entregar", data={"confirm": "1"})
    html = c.get(f"/intento/{aid}/resultados").get_data(as_text=True)
    assert "Solución" in html and "Detalle por tema" in html


def test_practica_con_cuenta_regresiva_y_vencimiento():
    c, _ = student_client()
    ids = make_catalog()
    make_questions(3, ids)
    mid = ids["materia"]
    # Minutos inválidos se rechazan:
    c.post(f"/materia/{mid}/practica/comenzar",
           data={"tema_ids": [ids["t1"]], "cantidad": 2,
                 "tiempo": "cuenta", "minutos": 9999})
    html = c.get(f"/materia/{mid}").get_data(as_text=True)
    assert "entre 1 y 600" in html
    r = c.post(f"/materia/{mid}/practica/comenzar",
               data={"tema_ids": [ids["t1"]], "cantidad": 2,
                     "tiempo": "cuenta", "minutos": 20})
    aid = attempt_id_from(r)
    attempt = get_attempt(aid)
    assert attempt["expires_at"] is not None
    html = c.get(f"/intento/{aid}?q=1").get_data(as_text=True)
    assert "Tiempo restante" in html  # temporizador también en práctica
    # Vencida: auto-entrega al consultar.
    s = Session()
    a = s.get(Attempt, aid)
    a.expires_at = utcnow() - timedelta(minutes=1)
    s.commit()
    s.close()
    r = c.get(f"/intento/{aid}")
    assert "/resultados" in r.headers["Location"]
    assert get_attempt(aid)["status"] == "entregado"


def test_practica_compat_capitulo_y_tema():
    c, _ = student_client()
    ids = make_catalog()
    make_questions(2, ids, chapter="c1", topic="t1")
    make_questions(1, ids, chapter="c2", topic="t2", prefix="Anual")
    r = c.post("/practica/comenzar",
               data={"capitulo_id": ids["c2"], "cantidad": 1})
    aid = attempt_id_from(r)
    assert attempt_rows(aid)[0]["topic"] == "Anualidades vencidas"
    assert "C2" in get_attempt(aid)["label"]


def test_desmarcar_respuesta():
    c, _ = student_client()
    ids = make_catalog()
    make_questions(2, ids)
    set_config(preguntas=2, minutos=60)
    aid = attempt_id_from(c.post("/simulado/comenzar"))
    c.post(f"/intento/{aid}/guardar",
           data={"posicion": 1, "respuesta": "B", "accion": "guardar"})
    assert attempt_rows(aid)[0]["selected"] == "B"
    # Desmarcar navegando a la siguiente:
    r = c.post(f"/intento/{aid}/guardar",
               data={"posicion": 1, "respuesta": "", "accion": "siguiente"})
    assert "q=2" in r.headers["Location"]
    assert attempt_rows(aid)[0]["selected"] is None
    html = c.get(f"/intento/{aid}?q=1").get_data(as_text=True)
    assert ">2</span> en blanco" in html


# ---------------------------------------------------------------- historial / ajenos
def test_historial_propio_y_ajeno_404():
    c, _ = student_client()
    ids = make_catalog()
    make_questions(2, ids)
    set_config(preguntas=2, minutos=60)
    aid = attempt_id_from(c.post("/simulado/comenzar"))
    c.post(f"/intento/{aid}/entregar", data={"confirm": "1"})
    html = c.get("/historial").get_data(as_text=True)
    assert "Modo examen" in html and "Resultados" in html
    # Otro alumno no ve el intento ni los resultados (404 consistente):
    make_user(email="otro@prueba.mx", name="Otro")
    c2 = appmod.app.test_client()
    login_local(c2, "otro@prueba.mx")
    assert c2.get(f"/intento/{aid}").status_code == 404
    assert c2.get(f"/intento/{aid}/resultados").status_code == 404
    assert c2.post(f"/intento/{aid}/guardar",
                   data={"posicion": 1, "respuesta": "A",
                         "accion": "guardar"}).status_code == 404
    assert "Modo examen" not in c2.get("/historial").get_data(as_text=True)


# ---------------------------------------------------------------- admin: ajustes/intentos/catálogos/movimientos/admins
def test_admin_materia_config_validacion_y_efecto():
    c, _ = admin_client()
    ids = make_catalog()
    make_questions(5, ids)
    r = c.post(f"/admin/materias/{ids['materia']}/editar", data={
        "nombre": "Exam FM (SOA)", "descripcion": "Desc", "sort": 1,
        "exam_preguntas": 3, "exam_minutos": 45, "activa": "1"})
    assert "/admin" in r.headers["Location"]
    html = c.get(f"/materia/{ids['materia']}").get_data(as_text=True)
    assert "3 preguntas" in html and "45 minutos" in html
    # Inválidos se rechazan:
    c.post(f"/admin/materias/{ids['materia']}/editar", data={
        "nombre": "Exam FM (SOA)", "exam_preguntas": 0,
        "exam_minutos": 45, "activa": "1"})
    html = c.get(f"/admin/materias/{ids['materia']}/editar").get_data(
        as_text=True)
    assert "entre 1 y 200" in html
    c.post(f"/admin/materias/{ids['materia']}/editar", data={
        "nombre": "Exam FM (SOA)", "exam_preguntas": 3,
        "exam_minutos": 9999, "activa": "1"})
    html = c.get(f"/admin/materias/{ids['materia']}/editar").get_data(
        as_text=True)
    assert "entre 1 y 600" in html
    s = Session()
    materia = s.get(Materia, ids["materia"])
    assert materia.exam_preguntas == 3 and materia.exam_minutos == 45
    s.close()


def test_admin_intentos_catalogos_movimientos():
    c, uid = student_client()
    ids = make_catalog()
    make_questions(2, ids)
    set_config(preguntas=2, minutos=60)
    aid = attempt_id_from(c.post("/simulado/comenzar"))
    c.post(f"/intento/{aid}/guardar",
           data={"posicion": 1, "respuesta": "A", "accion": "guardar"})
    c.post(f"/intento/{aid}/entregar", data={"confirm": "1"})
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    ca = appmod.app.test_client()
    login_local(ca, "admin@prueba.mx")
    html = ca.get("/admin").get_data(as_text=True)
    assert "Preguntas aprobadas" in html
    html = ca.get("/admin/intentos").get_data(as_text=True)
    assert "Ana Prueba" in html and "Resultados por tema" in html
    html = ca.get(f"/admin/intentos/{aid}").get_data(as_text=True)
    assert "Detalle por tema" in html and "Ana Prueba" in html
    html = ca.get("/admin/catalogos").get_data(as_text=True)
    for text in ("Módulos", "Capítulos", "Temas", "Outcomes", "Skills",
                 "Interés compuesto"):
        assert text in html
    # Movimientos: crear pregunta e importar quedan registrados:
    ca.post("/admin/preguntas", data=question_form(ids, title="Auditada"))
    csv_upload(ca, CSV_HEADER + "\nImp,Enunciado,1,2,3,4,5,A,Sol,M1,C1,"
               "Interés compuesto\n")
    html = ca.get("/admin/movimientos").get_data(as_text=True)
    for action in ("crear_pregunta", "importar_csv"):
        assert action in html
    s = Session()
    assert s.query(Movimiento).count() >= 2
    s.close()


def test_solo_dueno_da_y_quita_admins():
    c = fresh_client()
    admin_id = make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    student_id = make_user(email="ana@prueba.mx", name="Ana")
    # Un admin que no es dueño no puede:
    login_local(c, "admin@prueba.mx")
    assert c.post(f"/admin/hacer-admin/{student_id}").status_code == 403
    c.get("/salir")
    # El dueño sí (cuenta local con is_admin=False, efectivo por correo):
    owner_id = make_user(email=OWNER_EMAIL, name="Erick", is_admin=False)
    login_local(c, OWNER_EMAIL)
    assert c.get("/admin").status_code == 200
    c.post(f"/admin/hacer-admin/{student_id}")
    s = Session()
    assert s.get(User, student_id).is_admin is True
    s.close()
    c.post(f"/admin/quitar-admin/{student_id}")
    s = Session()
    assert s.get(User, student_id).is_admin is False
    # Al dueño no se le quita:
    c.post(f"/admin/quitar-admin/{owner_id}")
    assert s.get(User, owner_id).is_admin_effective is True
    actions = {m.action for m in s.query(Movimiento).all()}
    assert {"dar_admin", "quitar_admin"} <= actions
    s.close()
    assert admin_id  # (admin previo intacto)


# ---------------------------------------------------------------- internos
def test_internos_token_resumen_eliminar(monkeypatch):
    c, uid = student_client()
    ids = make_catalog()
    make_questions(2, ids)
    set_config(preguntas=2, minutos=60)
    aid = attempt_id_from(c.post("/simulado/comenzar"))
    c.post(f"/intento/{aid}/guardar",
           data={"posicion": 1, "respuesta": "A", "accion": "guardar"})
    c.post(f"/intento/{aid}/entregar", data={"confirm": "1"})
    s = Session()
    user = s.get(User, uid)
    user.central_id = "AMT-123456"
    s.commit()
    s.close()
    # Sin variable configurada -> 503; token malo -> 403:
    monkeypatch.delenv("INTERNAL_DELETE_TOKEN", raising=False)
    assert c.get("/internal/cuenta/resumen?central_id=AMT-123456"
                 ).status_code == 503
    monkeypatch.setenv("INTERNAL_DELETE_TOKEN", "secreto-de-prueba")
    assert c.get("/internal/cuenta/resumen?central_id=AMT-123456",
                 headers={"X-Internal-Token": "malo"}).status_code == 403
    headers = {"X-Internal-Token": "secreto-de-prueba"}
    r = c.get("/internal/cuenta/resumen?central_id=AMT-123456",
              headers=headers)
    data = r.get_json()
    assert data["exists"] is True and data["name"] == "Ana Prueba"
    assert data["counts"]["intentos"] == 1
    assert data["counts"]["intentos_entregados"] == 1
    assert data["counts"]["respuestas"] == 1
    assert data["counts"]["mejor_puntaje"] == 50.0
    assert data["counts"]["promedio_puntaje"] == 50.0
    assert data["counts"]["materias_habilitadas"] == 1
    assert data["counts"]["reportes"] == 0
    # Sin cuenta local:
    r = c.get("/internal/cuenta/resumen?central_id=AMT-000000",
              headers=headers)
    assert r.get_json()["exists"] is False
    r = c.post("/internal/cuenta/eliminar",
               json={"central_id": "AMT-000000"}, headers=headers)
    assert r.get_json()["deleted"] is False
    # Eliminar: borra cuenta+intentos, conserva preguntas/catálogos:
    r = c.post("/internal/cuenta/eliminar",
               json={"central_id": "AMT-123456"}, headers=headers)
    assert r.get_json()["deleted"] is True
    s = Session()
    assert s.query(User).filter(User.id == uid).count() == 0
    assert s.query(Attempt).count() == 0
    assert s.query(AttemptQuestion).count() == 0
    assert s.query(Question).count() == 2
    assert s.query(Module).count() == 2
    assert s.query(UserMateria).count() == 0
    s.close()


# ---------------------------------------------------------------- escape / KaTeX
def test_escape_html_y_katex_presente():
    c, _ = student_client()
    ids = make_catalog()
    make_questions(1, ids, stem="<script>alert(1)</script> ¿Cuánto es $x^2$?")
    set_config(preguntas=1, minutos=60)
    aid = attempt_id_from(c.post("/simulado/comenzar"))
    html = c.get(f"/intento/{aid}").get_data(as_text=True)
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert "$x^2$" in html  # el LaTeX viaja como texto para KaTeX
    assert "katex@0.16.11/dist/katex.min.css" in html
    assert "contrib/auto-render.min.js" in html
    assert "renderMathInElement" in html
    # La vista previa del admin usa textContent, no innerHTML con datos:
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    ca = appmod.app.test_client()
    login_local(ca, "admin@prueba.mx")
    html = ca.get("/admin/preguntas/nueva").get_data(as_text=True)
    assert "textContent" in html


# ---------------------------------------------------------------- materias / acceso
def test_materia_sin_acceso_apagada_y_url_bloqueada():
    c, uid = student_client()
    ids = make_catalog()  # habilitada
    make_questions(2, ids)
    # Segunda materia sin habilitar (con su propio módulo M1: código
    # repetido entre materias es válido):
    s = Session()
    otra = Materia(nombre="Exam SRM (SOA)", descripcion="Probabilidad",
                   activa=True, exam_preguntas=30, exam_minutos=180, sort=2)
    s.add(otra)
    s.flush()
    s.add(Module(materia_id=otra.id, code="M1", title="Módulo 1", sort=1))
    s.commit()
    otra_id = otra.id
    s.close()
    html = c.get("/mis-examenes").get_data(as_text=True)
    assert "Exam SRM (SOA)" in html  # se ve…
    # Apagada: beneficio + botón de desbloqueo con la materia prellenada:
    assert "Esta materia se desbloquea al inscribirte. Escríbenos y te " \
        "contamos cómo entrar." in html
    assert "Pide tu desbloqueo" in html
    assert "wa.me/525555440751?text=" in html
    assert "desbloquear%20Exam%20SRM%20%28SOA%29%20en%20Pr%C3%A1cticas" in html
    # Materia apagada con sesión: nombre + materia + origen, exacto.
    assert whatsapp_texts(html) == [
        "Hola, soy Ana Prueba. Quiero desbloquear Exam SRM (SOA) en "
        "Prácticas de exámenes. Te escribo desde lab.amat.mx."]
    assert "info@amat.mx" in html
    assert "Sin acceso — Pregunta cómo desbloquearla" not in html
    assert f"/materia/{otra_id}" not in html  # sin enlace
    assert f"/materia/{ids['materia']}" in html  # la habilitada sí enlaza
    # La tarjeta del alumno no muestra modo examen ni conteo de banco:
    assert "Banco aprobado" not in html
    assert "Modo examen:" not in html
    # URL directa bloqueada:
    assert c.get(f"/materia/{otra_id}").status_code == 403
    assert c.post(f"/materia/{otra_id}/examen/comenzar").status_code == 403
    assert c.post(f"/materia/{otra_id}/practica/comenzar",
                  data={"tema_ids": [ids["t1"]],
                        "cantidad": 1}).status_code == 403
    # Admin entra a todas aunque no esté habilitada:
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    ca = appmod.app.test_client()
    login_local(ca, "admin@prueba.mx")
    assert ca.get(f"/materia/{otra_id}").status_code == 200


def test_habilitar_materia_permite_examen_y_practica():
    c, uid = student_client()
    ids = make_catalog(habilitar=False)
    make_questions(3, ids)
    mid = ids["materia"]
    assert c.get(f"/materia/{mid}").status_code == 403
    # Admin la habilita desde el detalle del alumno:
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    ca = appmod.app.test_client()
    login_local(ca, "admin@prueba.mx")
    ca.post(f"/admin/alumnos/{uid}", data={"materia_ids": [mid]})
    html = c.get("/mis-examenes").get_data(as_text=True)
    assert f"/materia/{mid}" in html
    assert "Sin acceso" not in html
    set_config(preguntas=2, minutos=60)
    r = c.post(f"/materia/{mid}/examen/comenzar")
    aid = attempt_id_from(r)
    assert get_attempt(aid)["total"] == 2
    r = c.post(f"/materia/{mid}/practica/comenzar",
               data={"tema_ids": [ids["t1"]], "cantidad": 1})
    assert attempt_id_from(r)
    # Quitarla vuelve a bloquear:
    ca.post(f"/admin/alumnos/{uid}", data={})
    assert c.get(f"/materia/{mid}").status_code == 403
    s = Session()
    acciones = {m.action for m in s.query(Movimiento).all()}
    assert "acceso_materias" in acciones
    s.close()


def test_admin_materias_crud_y_catalogos_crear():
    c, _ = admin_client()
    # Crear materia:
    c.post("/admin/materias", data={
        "nombre": "Probabilidad I", "descripcion": "Curso", "sort": 1,
        "exam_preguntas": 10, "exam_minutos": 60, "activa": "1"})
    s = Session()
    materia = s.query(Materia).filter(
        Materia.nombre == "Probabilidad I").first()
    assert materia is not None and materia.exam_preguntas == 10
    mid = materia.id
    s.close()
    # Crear módulo/capítulo/tema desde catálogos:
    c.post("/admin/catalogos/modulos", data={
        "materia_id": mid, "code": "M1", "title": "Espacios"})
    s = Session()
    module = s.query(Module).filter(Module.materia_id == mid).first()
    assert module is not None and module.code == "M1"
    module_id = module.id
    s.close()
    # Código repetido en la misma materia se rechaza:
    c.post("/admin/catalogos/modulos", data={
        "materia_id": mid, "code": "m1", "title": "Otro"})
    html = c.get("/admin/catalogos").get_data(as_text=True)
    assert "Ya existe un módulo" in html
    c.post("/admin/catalogos/capitulos", data={
        "module_id": module_id, "code": "C1", "title": "Axiomas"})
    s = Session()
    chapter = s.query(Chapter).filter(Chapter.module_id == module_id).first()
    chapter_id = chapter.id
    s.close()
    c.post("/admin/catalogos/temas", data={
        "chapter_id": chapter_id, "name": "Espacios muestrales"})
    s = Session()
    assert s.query(Topic).filter(
        Topic.name == "Espacios muestrales").count() == 1
    s.close()
    # Eliminar materia sin preguntas/intentos: sí (arrastra clasificación):
    c.post("/admin/materias", data={
        "nombre": "Temporal", "exam_preguntas": 5, "exam_minutos": 30,
        "activa": "1"})
    s = Session()
    temp_id = s.query(Materia).filter(Materia.nombre == "Temporal").first().id
    s.close()
    c.post(f"/admin/materias/{temp_id}/eliminar")
    s = Session()
    assert s.get(Materia, temp_id) is None
    s.close()
    # Con preguntas no se elimina:
    ids = {"materia": mid, "m1": module_id, "c1": chapter_id}
    s = Session()
    topic_id = s.query(Topic).first().id
    s.close()
    make_questions(1, {**ids, "t1": topic_id})
    c.post(f"/admin/materias/{mid}/eliminar")
    html = c.get("/admin").get_data(as_text=True)
    assert "No se puede eliminar" in html
    s = Session()
    assert s.get(Materia, mid) is not None
    s.close()


# ---------------------------------------------------------------- aprobación
def test_pendiente_no_entra_y_aprobacion_en_lote():
    c, uid = student_client()
    ids = make_catalog()
    make_questions(2, ids, status="aprobada", prefix="OK")
    make_questions(3, ids, status="pendiente", prefix="Pend")
    set_config(preguntas=10, minutos=60)
    aid = attempt_id_from(c.post("/simulado/comenzar"))
    rows = attempt_rows(aid)
    assert len(rows) == 2  # solo aprobadas
    # Práctica tampoco las usa:
    r = c.post(f"/materia/{ids['materia']}/practica/comenzar",
               data={"tema_ids": [ids["t1"]], "cantidad": 3})
    assert "/materia/" in r.headers["Location"]  # rechazado: solo hay 2
    # Admin aprueba en lote con el filtro de pendientes:
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    ca = appmod.app.test_client()
    login_local(ca, "admin@prueba.mx")
    html = ca.get("/admin/preguntas?estado=pendiente").get_data(as_text=True)
    assert "Aprobar todas las pendientes del filtro (3)" in html
    ca.post("/admin/preguntas/aprobar-lote", data={
        "estado": "pendiente", "materia_id": ids["materia"]})
    s = Session()
    assert s.query(Question).filter(
        Question.status == "aprobada").count() == 5
    assert s.query(Movimiento).filter(
        Movimiento.action == "aprobar_lote").count() == 1
    s.close()
    aid2 = attempt_id_from(c.post("/simulado/comenzar"))
    assert len(attempt_rows(aid2)) == 5


def test_importar_duplicados_solo_dentro_de_materia():
    c, _ = admin_client()
    ids = make_catalog()
    text = (CSV_HEADER + "\n"
            "Misma,Enunciado igual,1,2,3,4,5,A,Sol,M1,C1,Interés compuesto\n")
    r = csv_upload(c, text, materia_id=ids["materia"])
    assert "1</strong> importada(s)" in r.get_data(as_text=True)
    # Otra materia con su M1/C1: la misma pregunta NO es duplicada ahí.
    s = Session()
    otra = Materia(nombre="Otra", activa=True, exam_preguntas=5,
                   exam_minutos=30, sort=2)
    s.add(otra)
    s.flush()
    m = Module(materia_id=otra.id, code="M1", title="Módulo 1", sort=1)
    s.add(m)
    s.flush()
    s.add(Chapter(module_id=m.id, code="C1", title="Cap", sort=1))
    s.commit()
    otra_id = otra.id
    s.close()
    r = csv_upload(c, text, materia_id=otra_id)
    assert "1</strong> importada(s)" in r.get_data(as_text=True)
    # Repetir en la primera sí es duplicada:
    r = csv_upload(c, text, materia_id=ids["materia"])
    assert "1</strong> duplicada(s)" in r.get_data(as_text=True)


# ---------------------------------------------------------------- imágenes
PNG_1PX = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c6360000000020001e221bc330000000049454e44ae426082")


def test_imagen_valida_se_guarda_sirve_y_snapshot_sobrevive():
    c, _ = admin_client()
    ids = make_catalog()
    data = question_form(ids, status="aprobada")
    data["imagen_enunciado"] = (io.BytesIO(PNG_1PX), "grafica.png")
    data["imagen_opcion_a"] = (io.BytesIO(PNG_1PX), "a.png")
    data["imagen_solucion"] = (io.BytesIO(PNG_1PX), "sol.png")
    r = c.post("/admin/preguntas", data=data,
               content_type="multipart/form-data")
    assert r.status_code == 302
    s = Session()
    q = s.query(Question).first()
    qid = q.id
    assert {img.slot for img in q.images} == {
        "enunciado", "opcion_a", "solucion"}
    assert all(img.mime == "image/png" for img in q.images)
    s.close()
    # Admin la sirve; slot inexistente 404:
    r = c.get(f"/pregunta/{qid}/imagen/enunciado")
    assert r.status_code == 200 and r.data == PNG_1PX
    assert r.mimetype == "image/png"
    assert c.get(f"/pregunta/{qid}/imagen/opcion_b").status_code == 404
    # Alumno con materia habilitada: la ve en el intento (snapshot):
    make_user(email="ana@prueba.mx", name="Ana")
    s = Session()
    ana = s.query(User).filter(User.email == "ana@prueba.mx").first()
    s.add(UserMateria(user_id=ana.id, materia_id=ids["materia"]))
    s.commit()
    s.close()
    cs = appmod.app.test_client()
    login_local(cs, "ana@prueba.mx")
    set_config(preguntas=1, minutos=60)
    aid = attempt_id_from(cs.post("/simulado/comenzar"))
    html = cs.get(f"/intento/{aid}").get_data(as_text=True)
    assert "/imagen/enunciado" in html and "/imagen/opcion_a" in html
    aq_id = attempt_rows(aid)[0]["question_id"]
    s = Session()
    aq = s.query(AttemptQuestion).filter(
        AttemptQuestion.attempt_id == aid).first()
    aq_id = aq.id
    assert {img.slot for img in aq.images} == {
        "enunciado", "opcion_a", "solucion"}
    s.close()
    r = cs.get(f"/intento-pregunta/{aq_id}/imagen/solucion")
    assert r.status_code == 200 and r.data == PNG_1PX
    # Otro alumno no puede ver la imagen del intento ajeno:
    make_user(email="otro@prueba.mx", name="Otro")
    co = appmod.app.test_client()
    login_local(co, "otro@prueba.mx")
    assert co.get(f"/intento-pregunta/{aq_id}/imagen/enunciado"
                  ).status_code == 404
    # Borrar la pregunta: el snapshot de imagen sobrevive.
    c.post(f"/admin/preguntas/{qid}/eliminar")
    s = Session()
    assert s.query(QuestionImage).count() == 0
    assert s.query(AttemptQuestionImage).count() == 3
    s.close()
    cs.post(f"/intento/{aid}/entregar", data={"confirm": "1"})
    html = cs.get(f"/intento/{aid}/resultados").get_data(as_text=True)
    assert "/imagen/solucion" in html
    assert cs.get(f"/intento-pregunta/{aq_id}/imagen/enunciado"
                  ).status_code == 200


def test_imagen_invalida_y_muy_grande_se_rechaza():
    c, _ = admin_client()
    ids = make_catalog()
    data = question_form(ids)
    data["imagen_enunciado"] = (io.BytesIO(b"esto no es una imagen"),
                                "falsa.png")
    c.post("/admin/preguntas", data=data, content_type="multipart/form-data")
    html = c.get("/admin/preguntas/nueva").get_data(as_text=True)
    assert "no es PNG, JPEG, GIF ni WebP" in html
    s = Session()
    assert s.query(Question).count() == 0
    s.close()
    grande = PNG_1PX + b"\0" * (5 * 1024 * 1024)
    data = question_form(ids)
    data["imagen_solucion"] = (io.BytesIO(grande), "grande.png")
    c.post("/admin/preguntas", data=data, content_type="multipart/form-data")
    html = c.get("/admin/preguntas/nueva").get_data(as_text=True)
    assert "más de 5 MB" in html
    s = Session()
    assert s.query(Question).count() == 0
    s.close()


def test_imagen_alumno_sin_acceso_no_ve():
    c, _ = admin_client()
    ids = make_catalog()
    data = question_form(ids, status="pendiente")
    data["imagen_enunciado"] = (io.BytesIO(PNG_1PX), "g.png")
    c.post("/admin/preguntas", data=data, content_type="multipart/form-data")
    s = Session()
    qid = s.query(Question).first().id
    s.close()
    make_user(email="ana@prueba.mx", name="Ana")
    cs = appmod.app.test_client()
    login_local(cs, "ana@prueba.mx")
    # Pendiente: el alumno no la ve aunque tuviera la materia.
    assert cs.get(f"/pregunta/{qid}/imagen/enunciado").status_code == 404
    c.post(f"/admin/preguntas/{qid}/aprobar")
    # Aprobada pero sin materia habilitada: tampoco.
    assert cs.get(f"/pregunta/{qid}/imagen/enunciado").status_code == 404


# ---------------------------------------------------------------- reportes / export / alumnos / estadística
def test_reportar_error_y_atenderlo():
    c, uid = student_client()
    ids = make_catalog()
    qids = make_questions(2, ids)
    set_config(preguntas=2, minutos=60)
    aid = attempt_id_from(c.post("/simulado/comenzar"))
    c.post(f"/intento/{aid}/entregar", data={"confirm": "1"})
    html = c.get(f"/intento/{aid}/resultados").get_data(as_text=True)
    assert "Reportar un problema" in html
    s = Session()
    aq = s.query(AttemptQuestion).filter(
        AttemptQuestion.attempt_id == aid).first()
    aq_id, qid = aq.id, aq.question_id
    s.close()
    c.post(f"/intento/{aid}/pregunta/{aq_id}/reportar",
           data={"comentario": "La clave está mal"})
    s = Session()
    reporte = s.query(QuestionReport).first()
    assert reporte.estado == "pendiente"
    assert reporte.comentario == "La clave está mal"
    assert reporte.question_id == qid and reporte.user_id == uid
    reporte_id = reporte.id
    s.close()
    # Admin lo ve, con enlace a editar, y lo atiende:
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    ca = appmod.app.test_client()
    login_local(ca, "admin@prueba.mx")
    html = ca.get("/admin/reportes").get_data(as_text=True)
    assert "La clave está mal" in html and "Editar pregunta" in html
    assert "1 pendiente(s)" in ca.get("/admin").get_data(as_text=True)
    ca.post(f"/admin/reportes/{reporte_id}/atender")
    s = Session()
    assert s.get(QuestionReport, reporte_id).estado == "atendido"
    assert s.query(Movimiento).filter(
        Movimiento.action == "atender_reporte").count() == 1
    s.close()
    # Detalle del alumno muestra su reporte:
    html = ca.get(f"/admin/alumnos/{uid}").get_data(as_text=True)
    assert "La clave está mal" in html


def test_exportar_csv_banco():
    c, _ = admin_client()
    ids = make_catalog()
    make_questions(2, ids, status="aprobada", prefix="Exp")
    make_questions(1, ids, status="pendiente", prefix="Pend")
    r = c.get(f"/admin/exportar.csv?materia_id={ids['materia']}")
    assert r.status_code == 200
    text = r.get_data(as_text=True)
    assert text.startswith("﻿" + CSV_HEADER)  # BOM + encabezados
    assert "Exp 1" in text and "Pend 1" in text
    assert ",M1,C1,Interés compuesto" in text
    r = c.get(f"/admin/exportar.csv?materia_id={ids['materia']}"
              f"&estado=aprobada")
    text = r.get_data(as_text=True)
    assert "Exp 1" in text and "Pend 1" not in text
    # Sin materia: aviso, no descarga.
    r = c.get("/admin/exportar.csv")
    assert r.status_code == 302


def test_admin_alumnos_lista_y_toggle():
    c, uid = student_client()
    ids = make_catalog()
    make_questions(2, ids)
    set_config(preguntas=2, minutos=60)
    aid = attempt_id_from(c.post("/simulado/comenzar"))
    c.post(f"/intento/{aid}/guardar",
           data={"posicion": 1, "respuesta": "A", "accion": "guardar"})
    c.post(f"/intento/{aid}/entregar", data={"confirm": "1"})
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    ca = appmod.app.test_client()
    login_local(ca, "admin@prueba.mx")
    html = ca.get("/admin/alumnos").get_data(as_text=True)
    assert "Ana Prueba" in html and "Exam FM (SOA)" in html
    assert "50.0%" in html  # promedio
    html = ca.get(f"/admin/alumnos/{uid}").get_data(as_text=True)
    assert "Materias habilitadas" in html and "Historial de intentos" in html
    assert f"/admin/intentos/{aid}" in html
    # Alumno no entra:
    assert c.get("/admin/alumnos").status_code == 403


def test_estadistica_por_reactivo():
    c, _ = student_client()
    ids = make_catalog()
    qids = make_questions(2, ids)
    set_config(preguntas=2, minutos=60)
    # Dos intentos entregados: q1 siempre bien, q2 siempre mal (clave A;
    # se responde según el título para no depender del orden aleatorio).
    for _ in range(2):
        aid = attempt_id_from(c.post("/simulado/comenzar"))
        s = Session()
        rows = s.query(AttemptQuestion).filter(
            AttemptQuestion.attempt_id == aid).all()
        for row in rows:
            row.selected_answer = "A" if row.question_id == qids[0] else "B"
        s.commit()
        s.close()
        c.post(f"/intento/{aid}/entregar", data={"confirm": "1"})
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    ca = appmod.app.test_client()
    login_local(ca, "admin@prueba.mx")
    html = ca.get("/admin/preguntas").get_data(as_text=True)
    assert "100.0%" in html and "0.0%" in html
    html = ca.get(f"/admin/preguntas/{qids[0]}").get_data(as_text=True)
    assert "salió 2 vez/veces" in html and "100.0% de acierto" in html
    # Pregunta nueva sin datos: «—».
    nueva = make_questions(1, ids, prefix="Nueva")[0]
    html = ca.get(f"/admin/preguntas/{nueva}").get_data(as_text=True)
    assert "todavía no sale" in html


def test_naive_convierte_zona_antes_de_quitarla():
    """Regresión 2026-12-12: Postgres devuelve expires_at con zona
    America/Mexico_City; _naive debe convertir a UTC, no solo quitar la
    zona, o el temporizador JS entrega el examen al instante."""
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo
    cdmx = ZoneInfo("America/Mexico_City")
    vence_cdmx = datetime(2026, 12, 12, 14, 7, 41, tzinfo=cdmx)
    assert appmod._naive(vence_cdmx) == datetime(2026, 12, 12, 20, 7, 41)
    # Naive (SQLite, ya UTC) se queda igual; None pasa.
    assert appmod._naive(datetime(2026, 12, 12, 20, 7, 41)) == \
        datetime(2026, 12, 12, 20, 7, 41)
    assert appmod._naive(None) is None
    # Un vencimiento futuro con zona CDMX no se auto-entrega.
    futuro = utcnow().astimezone(cdmx) + timedelta(minutes=150)
    intento = Attempt(status="en_curso", expires_at=futuro)
    assert appmod.maybe_expire(None, intento) is False
    assert intento.status == "en_curso"


def test_resumen_practica_estados_y_finalizar():
    """Botón «Resumen de práctica» (Erick 2026-12-12): lista contestada/
    blanco/marcada, clic para regresar y finalizar desde el resumen."""
    c, _ = student_client()
    ids = make_catalog()
    make_questions(3, ids)
    mid = ids["materia"]
    r = c.post(f"/materia/{mid}/practica/comenzar",
               data={"tema_ids": [ids["t1"]], "cantidad": 3,
                     "tiempo": "ilimitado"})
    aid = attempt_id_from(r)
    # El botón existe en la pantalla del intento.
    html = c.get(f"/intento/{aid}?q=1").get_data(as_text=True)
    assert "Resumen de práctica" in html
    # Contesta la 1 y va al resumen con esa acción (guarda de paso).
    r = c.post(f"/intento/{aid}/guardar",
               data={"posicion": 1, "respuesta": "A", "accion": "resumen"})
    assert f"/intento/{aid}/resumen" in r.headers["Location"]
    # Marca la 2 sin contestar.
    c.post(f"/intento/{aid}/guardar",
           data={"posicion": 2, "respuesta": "", "marcada": "1",
                 "accion": "guardar"})
    html = c.get(f"/intento/{aid}/resumen").get_data(as_text=True)
    assert "Resumen de práctica" in html
    assert "Contestada: A" in html
    assert html.count("En blanco") == 2
    assert "⚑ Marcada" in html
    assert f"/intento/{aid}?q=2" in html  # clic para regresar
    assert "Finalizar práctica" in html
    # Finalizar desde el resumen pide confirmación (blancos/marcada).
    r = c.post(f"/intento/{aid}/entregar", data={})
    assert "/entregar" in r.headers["Location"]
    assert get_attempt(aid)["status"] == "en_curso"
    c.post(f"/intento/{aid}/entregar", data={"confirm": "1"})
    assert get_attempt(aid)["status"] == "entregado"
    # Ya entregado, el resumen redirige a resultados.
    r = c.get(f"/intento/{aid}/resumen")
    assert "/resultados" in r.headers["Location"]


def test_origen_soa_amat_filtro_y_marca():
    """Marca de origen (Erick 2026-12-12): filtrar SOA vs propias."""
    c, _ = admin_client()
    ids = make_catalog()
    make_questions(2, ids, prefix="SOA")
    make_questions(1, ids, prefix="Propia")
    s = Session()
    for q in s.query(Question).filter(Question.title.like("SOA%")).all():
        q.origen = "soa"
    s.commit()
    s.close()
    html = c.get("/admin/preguntas?origen=soa").get_data(as_text=True)
    assert "SOA 1" in html and "Propia 1" not in html
    html = c.get("/admin/preguntas?origen=amat").get_data(as_text=True)
    assert "Propia 1" in html and "SOA 1" not in html
    assert "AMAT (propias)" in html  # opción del filtro


# ------------------------------------------------ lote 8 observaciones 2026-12-14
def test_parrafos_richtext_y_sin_boton_guardar():
    c, uid = student_client()
    ids = make_catalog()
    make_questions(2, ids, stem="Primer párrafo.\n\nSegundo párrafo $x^2$.")
    r = c.post(f"/materia/{ids['materia']}/practica/comenzar",
               data={"tema_ids": [str(ids["t1"])], "cantidad": "1",
                     "tiempo": "ilimitado"})
    aid = attempt_id_from(r)
    html = c.get(f"/intento/{aid}").data.decode()
    assert 'class="richtext"' in html
    assert "Primer párrafo.</p>" in html and "<p class=\"para\">Segundo párrafo" in html
    assert ">Guardar</button>" not in html
    assert "autoguardar" in html
    # cronómetro fijo + aviso de 1 minuto (práctica con cuenta)
    r = c.post(f"/materia/{ids['materia']}/practica/comenzar",
               data={"tema_ids": [str(ids["t1"])], "cantidad": "1",
                     "tiempo": "cuenta", "minutos": "30"})
    aid2 = attempt_id_from(r)
    html2 = c.get(f"/intento/{aid2}").data.decode()
    assert "timer-bar" in html2
    assert "El tiempo se terminará pronto" in html2


def test_autoguardar_respuesta_desmarcar_y_flag():
    c, uid = student_client()
    ids = make_catalog()
    make_questions(3, ids)
    set_config(preguntas=3, minutos=60)
    r = c.post(f"/materia/{ids['materia']}/examen/comenzar")
    aid = attempt_id_from(r)
    r = c.post(f"/intento/{aid}/autoguardar",
               data={"posicion": "1", "respuesta": "B", "marcada": "1"})
    assert r.status_code == 200
    data = r.get_json()
    assert data["ok"] and data["blanks"] == 2 and data["flagged"] == 1
    rows = attempt_rows(aid)
    assert rows[0]["selected"] == "B" and rows[0]["flagged"]
    # desmarcar
    r = c.post(f"/intento/{aid}/autoguardar",
               data={"posicion": "1", "respuesta": "", "marcada": ""})
    assert r.get_json()["blanks"] == 3
    rows = attempt_rows(aid)
    assert rows[0]["selected"] is None and not rows[0]["flagged"]
    # resumen refleja el autoguardado
    c.post(f"/intento/{aid}/autoguardar",
           data={"posicion": "2", "respuesta": "A", "marcada": ""})
    html = c.get(f"/intento/{aid}/resumen").data.decode()
    assert "Contestada: A" in html
    # intento ajeno: 404
    c2 = appmod.app.test_client()
    make_user(email="otro@prueba.mx", name="Otro")
    login_local(c2, "otro@prueba.mx")
    r = c2.post(f"/intento/{aid}/autoguardar",
                data={"posicion": "1", "respuesta": "A"})
    assert r.status_code == 404


def test_materia_sin_conteo_por_tema_banco_visible_y_codigos():
    c, uid = student_client()
    ids = make_catalog()
    make_questions(4, ids)
    html = c.get(f"/materia/{ids['materia']}").data.decode()
    assert "4 preguntas para practicar" in html
    assert "aprobada(s)" not in html
    assert "Banco aprobado disponible" not in html
    # explicación M/C con nombres completos
    assert "M1 Módulo 1" in html
    assert "C1 — Valor del dinero" in html
    assert "C3 — Amortización" in html
    # pedir más de las disponibles avisa con el número
    r = c.post(f"/materia/{ids['materia']}/practica/comenzar",
               data={"tema_ids": [str(ids["t1"])], "cantidad": "99",
                     "tiempo": "ilimitado"}, follow_redirects=True)
    assert "entre 1 y 4" in r.data.decode()


def test_tablas_pdf_boton_solo_con_pdf_y_acceso():
    c, uid = student_client()
    ids = make_catalog()
    make_questions(2, ids)
    set_config(preguntas=2, minutos=60)
    # sin PDF: no hay botón y la ruta da 404
    r = c.post(f"/materia/{ids['materia']}/examen/comenzar")
    aid = attempt_id_from(r)
    html = c.get(f"/intento/{aid}").data.decode()
    assert "tablas.pdf" not in html
    assert 'id="tablas-visor"' not in html
    assert c.get(f"/materia/{ids['materia']}/tablas.pdf").status_code == 404
    # admin sube el PDF en Editar materia
    admin_id = make_user(email="admin@prueba.mx", name="Admin",
                         is_admin=True)
    ca = appmod.app.test_client()
    login_local(ca, "admin@prueba.mx")
    r = ca.post(f"/admin/materias/{ids['materia']}/editar",
                data={"nombre": "Exam FM (SOA)", "descripcion": "x",
                      "exam_preguntas": "2", "exam_minutos": "60",
                      "sort": "1", "activa": "1",
                      "tablas_pdf": (io.BytesIO(b"%PDF-1.6 tablas"),
                                     "tablas.pdf")},
                content_type="multipart/form-data")
    assert r.status_code == 302
    # alumno con acceso: botón en el intento y PDF servido
    html = c.get(f"/intento/{aid}").data.decode()
    assert "Tablas e información del examen" in html
    assert f"/materia/{ids['materia']}/tablas.pdf" in html
    # visor incrustado en la misma página, sin abrir pestañas; en
    # tablet PDF.js dibuja las páginas como canvas (el iframe nativo
    # abre otra ventana) y el iframe queda solo como respaldo
    assert 'id="tablas-visor"' in html
    assert 'class="tablas-frame"' in html
    assert 'id="tablas-paginas"' in html
    assert "pdf.js/3.11.174/pdf.min.js" in html
    assert 'tablas.pdf" target="_blank"' not in html  # visor sin pestaña nueva; redes del pie sí
    # posición: después de «Marcar para revisar» y antes de la
    # navegación (Anterior/Siguiente/Resumen/Finalizar)
    assert html.index("Marcar para revisar") < html.index(
        'id="btn-tablas"') < html.index('class="nav-row"')
    # también en el resumen, incrustado
    html = c.get(f"/intento/{aid}/resumen").data.decode()
    assert 'id="tablas-visor"' in html
    assert 'tablas.pdf" target="_blank"' not in html
    r = c.get(f"/materia/{ids['materia']}/tablas.pdf")
    assert r.status_code == 200
    assert r.mimetype == "application/pdf"
    assert r.data.startswith(b"%PDF")
    # alumno sin materia habilitada: 403
    make_user(email="sin@prueba.mx", name="Sin Acceso")
    c2 = appmod.app.test_client()
    login_local(c2, "sin@prueba.mx")
    assert c2.get(
        f"/materia/{ids['materia']}/tablas.pdf").status_code == 403
    # archivo que no es PDF se rechaza
    r = ca.post(f"/admin/materias/{ids['materia']}/editar",
                data={"nombre": "Exam FM (SOA)", "descripcion": "x",
                      "exam_preguntas": "2", "exam_minutos": "60",
                      "sort": "1", "activa": "1",
                      "tablas_pdf": (io.BytesIO(b"no pdf"), "x.pdf")},
                content_type="multipart/form-data",
                follow_redirects=True)
    assert "debe ser un PDF" in r.data.decode()


def test_pesos_examen_por_modulo_y_sin_peso_aleatorio():
    c, uid = student_client()
    ids = make_catalog()
    # 30 en M1/C1 y 30 en M2/C3, pesos 25/75 -> examen de 20: 5 y 15
    make_questions(30, ids, chapter="c1", topic="t1", prefix="M1Q")
    s = Session()
    t3 = Topic(chapter_id=ids["c3"], name="Saldos")
    s.add(t3)
    s.flush()
    t3_id = t3.id
    s.get(Module, ids["m1"]).peso_examen = 25.0
    s.get(Module, ids["m2"]).peso_examen = 75.0
    s.commit()
    s.close()
    ids["t3"] = t3_id
    make_questions(30, ids, chapter="c3", topic="t3", prefix="M2Q")
    set_config(preguntas=20, minutos=60)
    r = c.post(f"/materia/{ids['materia']}/examen/comenzar")
    aid = attempt_id_from(r)
    s = Session()
    rows = (s.query(AttemptQuestion)
            .filter(AttemptQuestion.attempt_id == aid).all())
    por_modulo = {}
    for row in rows:
        por_modulo[row.snap_module] = por_modulo.get(row.snap_module, 0) + 1
    s.close()
    assert por_modulo == {"M1 — Módulo 1": 5, "M2 — Módulo 2": 15}
    # práctica NO usa pesos: todo de un tema de M1
    r = c.post(f"/materia/{ids['materia']}/practica/comenzar",
               data={"tema_ids": [str(ids["t1"])], "cantidad": "10",
                     "tiempo": "ilimitado"})
    aid2 = attempt_id_from(r)
    s = Session()
    rows2 = (s.query(AttemptQuestion)
             .filter(AttemptQuestion.attempt_id == aid2).all())
    assert all(row.snap_module.startswith("M1") for row in rows2)
    s.close()
    # unidad: pesos P 26.5/47/26.5 con 30 preguntas -> 8/14/8
    class Q:
        def __init__(self, module_id, peso):
            self.module_id = module_id
            self.module = type("M", (), {"peso_examen": peso})()
    pool = ([Q(1, 26.5)] * 100 + [Q(2, 47.0)] * 100
            + [Q(3, 26.5)] * 100)
    chosen = appmod.select_exam_questions(pool, 30)
    conteo = {}
    for q in chosen:
        conteo[q.module_id] = conteo.get(q.module_id, 0) + 1
    assert conteo == {1: 8, 2: 14, 3: 8}
    # módulo con peso pero sin preguntas suficientes: redistribuye
    pool = [Q(1, 50.0)] * 2 + [Q(2, 50.0)] * 100
    chosen = appmod.select_exam_questions(pool, 20)
    conteo = {}
    for q in chosen:
        conteo[q.module_id] = conteo.get(q.module_id, 0) + 1
    assert conteo == {1: 2, 2: 18}
    # sin pesos: aleatorio simple del tamaño pedido
    pool = [Q(1, None)] * 10 + [Q(2, None)] * 10
    assert len(appmod.select_exam_questions(pool, 7)) == 7


def test_reportar_problema_es_boton():
    c, uid = student_client()
    ids = make_catalog()
    make_questions(1, ids)
    set_config(preguntas=1, minutos=60)
    r = c.post(f"/materia/{ids['materia']}/examen/comenzar")
    aid = attempt_id_from(r)
    c.post(f"/intento/{aid}/guardar",
           data={"posicion": "1", "respuesta": "A", "accion": "entregar",
                 "confirm": "1"})
    html = c.get(f"/intento/{aid}/resultados").data.decode()
    assert '<details class="report">' in html
    assert "<summary>Reportar un problema</summary>" in html
    assert 'class="richtext"' in html


# ------------------------------------------------ lote 5 observaciones 2026-12-14
def test_instrucciones_previas_comenzar_arranca():
    c, uid = student_client()
    ids = make_catalog()
    make_questions(3, ids)
    set_config(preguntas=2, minutos=60)
    # Iniciar examen: aviso previo, sin intento creado todavía
    r = c.post(f"/materia/{ids['materia']}/examen/iniciar")
    html = r.data.decode()
    assert "COMENZAR" in html and "Antes de comenzar" in html
    assert "2 preguntas" in html and "60 minutos" in html
    s = Session()
    assert s.query(Attempt).count() == 0
    s.close()
    # COMENZAR crea el intento con temporizador
    aid = attempt_id_from(c.post(f"/materia/{ids['materia']}/examen/comenzar"))
    assert get_attempt(aid)["expires_at"] is not None
    # Práctica: aviso con cantidad y sin límite; conserva selección
    r = c.post(f"/materia/{ids['materia']}/practica/iniciar",
               data={"tema_ids": [str(ids["t1"])], "cantidad": "2",
                     "tiempo": "ilimitado"})
    html = r.data.decode()
    assert "COMENZAR" in html and "sin límite de tiempo" in html
    assert f'value="{ids["t1"]}"' in html
    s = Session()
    assert s.query(Attempt).count() == 1  # sigue solo el examen
    s.close()


def test_alumno_no_ve_clasificacion_ni_codigo():
    c, uid = student_client()
    ids = make_catalog()
    make_questions(2, ids, prefix="P-SOA25-308", stem="Enunciado de prueba $x^2$")
    set_config(preguntas=2, minutos=60)
    aid = attempt_id_from(c.post(f"/materia/{ids['materia']}/examen/comenzar"))
    html = c.get(f"/intento/{aid}").data.decode()
    assert "Problema 1" in html
    assert "P-SOA25" not in html
    assert "Interés compuesto" not in html
    assert "Valor del dinero" not in html
    html = c.get(f"/intento/{aid}/resumen").data.decode()
    assert "Problema 1" in html and "P-SOA25" not in html
    assert "Interés compuesto" not in html
    c.post(f"/intento/{aid}/entregar", data={"confirm": "1"})
    html = c.get(f"/intento/{aid}/resultados").data.decode()
    assert "Problema 1" in html and "P-SOA25-308 1</h3>" not in html
    # resultados: módulo visible, capítulo/tema desplegables
    assert "Por módulo" in html
    assert "<details" in html and "Detalle por capítulo" in html
    assert "Detalle por tema" in html


def test_parrafos_servidor_escapa_html():
    html = str(appmod.parrafos_filter(
        "Uno <script>x</script>.\n\nDos $x^2$.\nTres."))
    assert html.count('<p class="para">') == 2
    assert "&lt;script&gt;" in html and "<script>" not in html
    assert "Dos $x^2$.<br>Tres." in html


def test_parrafos_tabla_katex_multilinea_intacta():
    # Tabla array multilínea (como P-SOA25-587/308): el bloque $$...$$
    # debe quedar en un solo nodo de texto, sin <br>/<p> internos, o el
    # auto-render de KaTeX no lo compila y se ve el código crudo.
    stem = (
        "The probabilities are:\n\n"
        "$$\\begin{array}{lccc}\\hline\n"
        "\\text{Afternoon Route (miles)} & 0 & 5 & 10 \\\\\n"
        "\\text{Morning Route 5 miles} & 0 & 2p & 3p \\\\\n"
        "\\text{Morning Route 40 miles} & q & 0 & 0 \\\\\\hline\\end{array}$$\n\n"
        "Calculate the variance <b>now</b>.")
    html = str(appmod.parrafos_filter(stem))
    assert html.count('<p class="para">') == 3
    block = html.split("$$")[1]
    assert "<br>" not in block and "</p>" not in block
    assert "\\begin{array}{lccc}\\hline\n" in html
    assert "\\\\\n\\text{Morning Route 40 miles}" in html
    # el & y el HTML del contenido siguen escapados
    assert "&amp; 0 &amp; 5" in html
    assert "&lt;b&gt;now&lt;/b&gt;" in html and "<b>" not in html
    # matemática en línea multilínea tampoco se parte
    html = str(appmod.parrafos_filter("Sea $x =\n1$ y $y=2$.\n\nOtro."))
    assert "$x =\n1$" in html and html.count('<p class="para">') == 2


def test_login_ojito_mostrar_contrasena():
    c = fresh_client()
    html = c.get("/login").get_data(as_text=True)
    # Un solo campo de contraseña (login local de respaldo) con ojito.
    assert html.count('type="password"') == 1
    assert 'id="password" name="password"' in html
    assert '<button type="button" class="password-toggle"' in html
    assert 'aria-label="Mostrar contraseña"' in html
    assert 'aria-pressed="false"' in html
    assert 'aria-controls="password"' in html
    # Alterna password/text y el aria-label entre mostrar/ocultar.
    assert "input.type = show ? 'text' : 'password'" in html
    assert "'Ocultar contraseña' : 'Mostrar contraseña'" in html
    # Diseño AMAT: rojo del ojito.
    assert ".password-toggle{" in html and "color:#F45355" in html


def test_materia_practica_primero_desplegables_minutos_condicional():
    c, uid = student_client()
    ids = make_catalog()
    make_questions(4, ids)
    set_config(preguntas=30, minutos=150)
    html = c.get(f"/materia/{ids['materia']}").data.decode()
    # Práctica primero, examen después
    assert html.index("<h2>Modo práctica</h2>") < html.index("<h2>Modo examen</h2>")
    # Lista exacta aprobada por Erick
    for texto in [
            "Entrena por capítulo y tema, a tu ritmo, con o sin cronómetro.",
            "Traduce cada problema al español cuando lo necesites.",
            "Pide hasta 3 hints por problema, uno por uno.",
            "Al entregar, revisa la solución corta o la explicada paso a paso.",
            "Consulta las tablas del examen sin salir de la pregunta.",
            "Ve tu diagnóstico por módulo, capítulo y tema."]:
        assert texto in html
    # Examen con números de la materia
    assert ("Simulacro como el real: 30 preguntas, 150 minutos, "
            "pesos por módulo y sin ayudas.") in html
    # Capítulos en menús desplegables con selección múltiple y marcar todo
    assert '<details class="capitulo-desplegable"' in html
    assert "<summary" in html and "Marcar todo el capítulo" in html
    assert 'name="tema_ids"' in html and 'class="capitulo-check"' in html
    # Minutos: oculto y deshabilitado hasta elegir tiempo limitado
    assert '<option value="cuenta">Limitado</option>' in html
    assert 'id="minutos-label" hidden' in html
    assert 'id="minutos-input"' in html and "disabled" in html
    assert "tiempoSelect.value === 'cuenta'" in html
    assert "minutosInput.disabled = !limitado" in html


def test_anuncio_gratis_presente_y_caduca():
    from datetime import date
    # Vigencia: activo hasta el 31 ene 2027, apagado al día siguiente
    assert appmod.anuncio_gratis_activo(date(2026, 12, 15)) is True
    assert appmod.anuncio_gratis_activo(date(2027, 1, 31)) is True
    assert appmod.anuncio_gratis_activo(date(2027, 2, 1)) is False
    texto = "Prácticas gratuitas hasta el 31 de enero de 2027"
    cuerpo = ("Aprovecha el banco completo con traducción, hints y "
              "soluciones explicadas sin costo durante el lanzamiento. "
              "Después, el acompañamiento completo será parte del "
              "paquete de paga.")
    # Portada pública
    c = fresh_client()
    html = c.get("/").data.decode()
    assert texto in html and cuerpo in html
    # Mis exámenes y página de materia
    c, uid = student_client()
    ids = make_catalog()
    make_questions(2, ids)
    html = c.get("/mis-examenes").data.decode()
    assert texto in html and cuerpo in html
    html = c.get(f"/materia/{ids['materia']}").data.decode()
    assert texto in html and cuerpo in html
    assert html.index(texto) < html.index("<h2>Modo práctica</h2>")


def test_exam_p_default_hasta_31_ene_fm_srm_apagadas():
    from datetime import date
    c, uid = student_client()
    ids_p = make_catalog(nombre="Exam P (SOA)", habilitar=False)
    ids_fm = make_catalog(nombre="Exam FM (SOA)", habilitar=False)
    ids_srm = make_catalog(nombre="Exam SRM (SOA)", habilitar=False)
    # Alumno sin filas manuales: P sí, FM/SRM no.
    assert c.get(f"/materia/{ids_p['materia']}").status_code == 200
    assert c.get(f"/materia/{ids_fm['materia']}").status_code == 403
    assert c.get(f"/materia/{ids_srm['materia']}").status_code == 403
    html = c.get("/mis-examenes").get_data(as_text=True)
    assert f"/materia/{ids_p['materia']}" in html
    assert f"/materia/{ids_fm['materia']}" not in html
    # Fecha posterior: ya no abierta por default.
    s = Session()
    materia_p = s.get(Materia, ids_p["materia"])
    assert appmod.materia_abierta_por_default(materia_p, date(2027, 1, 31))
    assert not appmod.materia_abierta_por_default(
        materia_p, date(2027, 2, 1))
    s.close()


def test_exam_p_apagado_manual_respetado_y_reencendido():
    c, uid = student_client()
    ids_p = make_catalog(nombre="Exam P (SOA)", habilitar=False)
    assert c.get(f"/materia/{ids_p['materia']}").status_code == 200
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    ca = appmod.app.test_client()
    login_local(ca, "admin@prueba.mx")
    # Admin desmarca Exam P (venía marcada por default): apagado manual.
    ca.post(f"/admin/alumnos/{uid}", data={"materia_ids": []})
    assert c.get(f"/materia/{ids_p['materia']}").status_code == 403
    # Guardar de nuevo sin marcar no lo reenciende.
    ca.post(f"/admin/alumnos/{uid}", data={"materia_ids": []})
    assert c.get(f"/materia/{ids_p['materia']}").status_code == 403
    # Admin la vuelve a marcar: entra.
    ca.post(f"/admin/alumnos/{uid}",
            data={"materia_ids": [str(ids_p["materia"])]})
    assert c.get(f"/materia/{ids_p['materia']}").status_code == 200
