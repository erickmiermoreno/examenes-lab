"""Correo «Ya puedes practicar [materia]» al habilitar una materia.

Cubre: envío único al habilitar, sin duplicar al guardar sin cambios
ni al apagar/encender, Exam P por default en lanzamiento sin correo
retroactivo, datos de prueba sin correo y fail-safe sin clave.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "test_correo_materia.db")

import app as appmod  # noqa: E402
from app import Base, Materia, Session, User, UserMateria, engine  # noqa: E402


def fresh():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()


def make_user(email, name="Ana Prueba", is_admin=False, is_test_data=False):
    s = Session()
    u = User(name=name, email=email, is_admin=is_admin,
             is_test_data=is_test_data)
    u.set_password("Secreta1")
    s.add(u)
    s.commit()
    uid = u.id
    s.close()
    return uid


def make_materia(nombre="Exam FM (SOA)"):
    s = Session()
    m = Materia(nombre=nombre, descripcion="x", activa=True, sort=1)
    s.add(m)
    s.commit()
    mid = m.id
    s.close()
    return mid


def admin_client():
    make_user("admin@prueba.mx", name="Admin", is_admin=True)
    c = appmod.app.test_client()
    c.post("/login", data={"login": "admin@prueba.mx",
                           "password": "Secreta1"})
    return c


def capturar_correos(monkeypatch, resultado=True):
    enviados = []

    def falso(to_email, subject, html_body, text_body):
        enviados.append({"to": to_email, "subject": subject,
                         "html": html_body, "text": text_body})
        return resultado

    monkeypatch.setattr(appmod, "_enviar_resend", falso)
    return enviados


def test_habilitar_materia_envia_correo_una_sola_vez(monkeypatch):
    fresh()
    uid = make_user("ana@prueba.mx")
    mid = make_materia()
    ca = admin_client()
    enviados = capturar_correos(monkeypatch)

    ca.post(f"/admin/alumnos/{uid}", data={"materia_ids": [mid]})
    assert len(enviados) == 1
    correo = enviados[0]
    assert correo["to"] == "ana@prueba.mx"
    assert correo["subject"] == \
        "Ya puedes practicar Exam FM (SOA) en Campus AMAT"
    assert "Hola Ana," in correo["text"]
    assert "Ya quedó habilitada tu práctica de Exam FM (SOA)" in correo["text"]
    assert f"https://examenes.lab.amat.mx/materia/{mid}" in correo["text"]
    assert "info@amat.mx" in correo["text"]
    assert "55 5544 0751" in correo["text"]
    assert "Entrar a Prácticas" in correo["html"]

    # Guardar sin cambios no duplica:
    ca.post(f"/admin/alumnos/{uid}", data={"materia_ids": [mid]})
    assert len(enviados) == 1
    # Apagar y volver a encender tampoco (una vez por alumno/materia):
    ca.post(f"/admin/alumnos/{uid}", data={})
    ca.post(f"/admin/alumnos/{uid}", data={"materia_ids": [mid]})
    assert len(enviados) == 1


def test_exam_p_default_lanzamiento_sin_correo_retroactivo(monkeypatch):
    fresh()
    uid = make_user("ana@prueba.mx")
    mid = make_materia("Exam P (SOA)")
    ca = admin_client()
    enviados = capturar_correos(monkeypatch)

    # Exam P ya está abierta por default: guardar marcada no es
    # habilitación nueva y no manda correo.
    ca.post(f"/admin/alumnos/{uid}", data={"materia_ids": [mid]})
    assert enviados == []
    s = Session()
    assert s.query(UserMateria).count() == 0
    s.close()


def test_datos_de_prueba_sin_correo(monkeypatch):
    fresh()
    uid = make_user("prueba@prueba.mx", is_test_data=True)
    mid = make_materia()
    ca = admin_client()
    enviados = capturar_correos(monkeypatch)
    ca.post(f"/admin/alumnos/{uid}", data={"materia_ids": [mid]})
    assert enviados == []


def test_sin_clave_no_envia_y_habilitacion_sigue(monkeypatch):
    fresh()
    uid = make_user("ana@prueba.mx")
    mid = make_materia()
    ca = admin_client()
    monkeypatch.delenv("RESEND_API_KEY", raising=False)
    r = ca.post(f"/admin/alumnos/{uid}", data={"materia_ids": [mid]})
    assert r.status_code == 302
    s = Session()
    row = s.query(UserMateria).filter_by(user_id=uid, materia_id=mid).one()
    assert row.acceso is True
    # Sin envío queda sin marcar: se reintenta en una próxima
    # habilitación cuando ya haya clave.
    assert row.acceso_email_sent_at is None
    s.close()
