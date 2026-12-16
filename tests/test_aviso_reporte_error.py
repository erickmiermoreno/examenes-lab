"""Correo 7: aviso a Erick cuando un alumno reporta un error.

Alumno, materia, clave/título de la pregunta (visible en admin),
comentario y enlace admin. Una vez por reporte, sin duplicar al
reenviar el mismo reporte pendiente, datos de prueba no, fail-safe
y registro de metadatos en el buzón dueño.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATABASE_URL"] = "sqlite:///:memory:"

import app as appmod  # noqa: E402
from app import (Attempt, AttemptQuestion, Base, Chapter, Materia,  # noqa: E402
                 Module, Question, QuestionReport, Session, Topic, User,
                 engine)

ERICK = "erick.mier.moreno@gmail.com"


def fresh():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()


def capturar(monkeypatch, resultado=True):
    enviados = []

    def falso(to_email, subject, html_body, text_body):
        enviados.append({"to": to_email, "subject": subject,
                         "html": html_body, "text": text_body})
        if isinstance(resultado, Exception):
            raise resultado
        return resultado

    monkeypatch.setattr(appmod, "_enviar_resend", falso)
    return enviados


def escenario(prueba_alumno=False, prueba_pregunta=False):
    """Alumno con un intento entregado de una pregunta; devuelve
    (attempt_id, attempt_question_id, user_id)."""
    s = Session()
    u = User(name="Ana López", email="ana@correo.mx",
             is_test_data=prueba_alumno)
    u.set_password("Secreta1")
    m = Materia(nombre="Exam P (SOA)", descripcion="x", activa=True)
    s.add_all([u, m])
    s.flush()
    mod = Module(materia_id=m.id, code="M1", title="Módulo 1")
    s.add(mod)
    s.flush()
    ch = Chapter(module_id=mod.id, code="C1", title="Probabilidad")
    s.add(ch)
    s.flush()
    top = Topic(chapter_id=ch.id, name="Bayes")
    s.add(top)
    s.flush()
    q = Question(title="P-SOA25-001", stem="¿Cuánto es $x$?",
                 option_a="1", option_b="2", option_c="3", option_d="4",
                 option_e="5", answer_key="A", solution="Es 1.",
                 materia_id=m.id, module_id=mod.id, chapter_id=ch.id,
                 topic_id=top.id, status="aprobada", origen="soa",
                 anio_banco=2025, numero_origen=1,
                 is_test_data=prueba_pregunta)
    s.add(q)
    s.flush()
    a = Attempt(user_id=u.id, materia_id=m.id,
                snap_materia="Exam P (SOA)", kind="practica",
                status="entregado", total_questions=1)
    s.add(a)
    s.flush()
    aq = AttemptQuestion(
        attempt_id=a.id, question_id=q.id, position=1,
        snap_title="P-SOA25-001", snap_stem="¿Cuánto es $x$?",
        snap_option_a="1", snap_option_b="2", snap_option_c="3",
        snap_option_d="4", snap_option_e="5", snap_answer_key="A",
        snap_solution="Es 1.")
    s.add(aq)
    s.commit()
    ids = (a.id, aq.id, u.id)
    s.close()
    return ids


def login(c):
    c.post("/login", data={"login": "ana@correo.mx",
                           "password": "Secreta1"})


def test_reporte_avisa_a_erick_con_todo(monkeypatch):
    c = fresh()
    aid, aq_id, _uid = escenario()
    login(c)
    enviados = capturar(monkeypatch)
    r = c.post(f"/intento/{aid}/pregunta/{aq_id}/reportar",
               data={"comentario": "La opción <b>B</b> está mal"},
               follow_redirects=False)
    assert r.status_code in (302, 303)
    assert len(enviados) == 1
    correo = enviados[0]
    assert correo["to"] == ERICK
    assert "Exam P (SOA)" in correo["subject"]
    for cuerpo in (correo["html"], correo["text"]):
        assert "Ana López (ana@correo.mx)" in cuerpo
        assert "Exam P (SOA)" in cuerpo
        # Clave de la pregunta (visible en admin: sí va a Erick):
        assert "P-SOA25-001" in cuerpo
        assert "SOA 2025" in cuerpo
        assert "https://examenes.lab.amat.mx/admin/reportes" in cuerpo
    assert "La opción <b>B</b> está mal" in correo["text"]
    # En HTML el comentario del alumno va escapado:
    assert "&lt;b&gt;B&lt;/b&gt;" in correo["html"]


def test_reenvio_mismo_reporte_no_duplica(monkeypatch):
    c = fresh()
    aid, aq_id, _uid = escenario()
    login(c)
    enviados = capturar(monkeypatch)
    for _ in range(2):
        c.post(f"/intento/{aid}/pregunta/{aq_id}/reportar",
               data={"comentario": "La clave está mal"})
    s = Session()
    assert s.query(QuestionReport).count() == 1
    s.close()
    assert len(enviados) == 1
    # Un comentario distinto sí es un reporte nuevo y avisa:
    c.post(f"/intento/{aid}/pregunta/{aq_id}/reportar",
           data={"comentario": "También el enunciado"})
    s = Session()
    assert s.query(QuestionReport).count() == 2
    s.close()
    assert len(enviados) == 2


def test_datos_de_prueba_no_avisan(monkeypatch):
    c = fresh()
    aid, aq_id, _uid = escenario(prueba_alumno=True)
    login(c)
    enviados = capturar(monkeypatch)
    c.post(f"/intento/{aid}/pregunta/{aq_id}/reportar",
           data={"comentario": "Reporte de prueba"})
    s = Session()
    assert s.query(QuestionReport).count() == 1  # el reporte sí queda
    s.close()
    assert enviados == []

    c = fresh()
    aid, aq_id, _uid = escenario(prueba_pregunta=True)
    login(c)
    enviados = capturar(monkeypatch)
    c.post(f"/intento/{aid}/pregunta/{aq_id}/reportar",
           data={"comentario": "Pregunta de prueba"})
    assert enviados == []


def test_fail_safe_no_rompe_reporte_y_libera(monkeypatch):
    c = fresh()
    aid, aq_id, _uid = escenario()
    login(c)
    capturar(monkeypatch, resultado=RuntimeError("resend caído"))
    r = c.post(f"/intento/{aid}/pregunta/{aq_id}/reportar",
               data={"comentario": "Algo está mal"},
               follow_redirects=False)
    assert r.status_code in (302, 303)  # el reporte no se rompe
    s = Session()
    reporte = s.query(QuestionReport).one()
    assert reporte.aviso_email_sent_at is None  # reclamo liberado
    rid = reporte.id
    # Al recuperarse el envío, avisa una sola vez:
    enviados = capturar(monkeypatch)
    assert appmod.enviar_aviso_reporte_error(s, rid) is True
    assert appmod.enviar_aviso_reporte_error(s, rid) is False
    assert len(enviados) == 1
    assert enviados[0]["to"] == ERICK
    s.close()


def test_enviar_resend_registra_en_buzon_dueno(monkeypatch):
    fresh()
    registros = []
    monkeypatch.setattr(
        appmod, "_registrar_correo_portal",
        lambda *a: registros.append(a))
    monkeypatch.setenv("RESEND_API_KEY", "clave-de-prueba")

    class Resp:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return json.dumps({"id": "resend-456"}).encode()

    monkeypatch.setattr("urllib.request.urlopen",
                        lambda req, timeout=None: Resp())
    assert appmod._enviar_resend(
        ERICK, "Reporte de error en una pregunta de Exam P (SOA)",
        "<p>x</p>", "x") is True
    assert registros == [(ERICK,
                          "Reporte de error en una pregunta de "
                          "Exam P (SOA)", True, "resend-456")]


def test_migracion_marca_reportes_existentes_sin_aviso(monkeypatch):
    """Base anterior sin la columna: _migrate la agrega y marca lo ya
    existente como avisado (sin correo retroactivo al desplegar)."""
    from sqlalchemy import inspect, text
    c = fresh()
    aid, aq_id, _uid = escenario()
    login(c)
    capturar(monkeypatch)
    c.post(f"/intento/{aid}/pregunta/{aq_id}/reportar",
           data={"comentario": "Reporte previo"})
    with engine.begin() as conn:
        conn.execute(text(
            "ALTER TABLE question_reports "
            "DROP COLUMN aviso_email_sent_at"))
    appmod._migrate()
    cols = {c2["name"]
            for c2 in inspect(engine).get_columns("question_reports")}
    assert "aviso_email_sent_at" in cols
    enviados = capturar(monkeypatch)
    s = Session()
    reporte = s.query(QuestionReport).one()
    assert reporte.aviso_email_sent_at is not None
    assert appmod.enviar_aviso_reporte_error(s, reporte.id) is False
    assert enviados == []
    s.close()
