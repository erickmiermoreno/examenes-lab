"""Identidad Campus AMAT en Prácticas de exámenes.

Uso:  python -m pytest tests/test_identidad_campus.py -v
Cubre: logo oficial AMAT embebido como data URI en el encabezado (en
lugar de la marca tipográfica), nombre homologado «Prácticas de
exámenes» junto al logo y tarjeta de bienvenida con «Reglas de uso»
desplegable tras el H1, tanto en la portada pública como en el
dashboard del alumno, sin duplicar el anuncio de prácticas gratuitas.
"""
import base64
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if "app" not in sys.modules:
    # Solo al correr este módulo solo: base temporal propia. En la suite
    # completa manda la base que ya fijó el primer módulo que importó app.
    os.environ.setdefault(
        "DATABASE_URL", "sqlite:////tmp/examenes-identidad-test.db")

import app as appmod  # noqa: E402
from app import Base, engine  # noqa: E402


def fresh_client():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()


def set_central_session(c):
    with c.session_transaction() as sess:
        sess["central_id"] = "AMT-123456"
        sess["central_name"] = "Ana Prueba"
        sess["central_email"] = "ana@prueba.mx"
        sess["central_phone"] = "5512345678"


def assert_logo(html):
    m = re.search(
        r'<img alt="AMAT" height="34"[^>]*'
        r'src="data:image/png;base64,([A-Za-z0-9+/=]+)">', html)
    assert m, "falta el logo AMAT embebido como data URI"
    # Es un PNG real (firma PNG), no un marcador vacío.
    assert base64.b64decode(m.group(1))[:8] == b"\x89PNG\r\n\x1a\n"
    assert 'class="brand-name"' not in html
    assert ".brand{display:flex;align-items:center;" in html
    assert ('<span class="brand-app">Prácticas de exámenes</span>'
            in html)


def assert_bienvenida(html):
    h1 = html.index("<h1>Prácticas de exámenes</h1>")
    tarjeta = html.index('class="bienvenida"')
    assert h1 < tarjeta  # tras el H1
    assert "background:#FFFFFF;border:1px solid #E5E5E8;" \
        "border-radius:14px" in html
    assert "Te damos la bienvenida a Prácticas de exámenes." in html
    assert "entrenas por materia y tema" in html
    assert "modo práctica" in html
    assert "traducción, los hints uno por uno y las soluciones" in html
    assert "modo examen" in html and "cronometrado" in html
    assert "diagnóstico por tema" in html
    # Reglas desplegables, limpias, tras el texto de bienvenida.
    assert "<details" in html
    assert '<summary style="font-weight:700;cursor:pointer">' \
        "Reglas de uso</summary>" in html
    assert "Tu cuenta es personal e intransferible" in html
    assert "una sesión activa a la vez" in html
    assert "máximo de 2 dispositivos registrados" in html
    assert "reactivos, traducciones, hints y soluciones son para " \
        "tu uso personal" in html
    assert "no los compartas ni los publiques" in html
    assert "En modo examen trabaja sin ayudas" in html


def test_portada_publica_logo_y_bienvenida():
    c = fresh_client()
    r = c.get("/")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert_logo(html)
    assert_bienvenida(html)
    # El anuncio de prácticas gratuitas no se duplica con la bienvenida.
    assert html.count("Prácticas gratuitas hasta el 31 de enero "
                      "de 2027") <= 1


def test_dashboard_logo_y_bienvenida():
    c = fresh_client()
    set_central_session(c)
    r = c.get("/mis-examenes")
    assert r.status_code == 200
    html = r.get_data(as_text=True)
    assert_logo(html)
    assert_bienvenida(html)
    assert html.count("Prácticas gratuitas hasta el 31 de enero "
                      "de 2027") <= 1

def test_pie_trae_redes_sociales_amat():
    html = fresh_client().get("/").get_data(as_text=True)
    assert "https://www.facebook.com/AMAT.Mexico" in html
    assert "https://www.instagram.com/amat.actuary" in html
