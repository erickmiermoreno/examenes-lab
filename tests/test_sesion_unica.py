"""Sesión única: validación del session_token contra el portal (Exámenes).

Uso:  python -m pytest tests/test_sesion_unica.py -v
Cubre: token inválido cierra la sesión con aviso y redirección al login
del portal (en /login local solo limpia y deja ver el formulario),
portal caído = fail-open (la petición pasa), exentos (session_exempt y
admin local) no validan, /salud no se bloquea, login local de alumno
vinculado rechazado y de admin vinculado permitido (emergencia), y la
llamada real al portal con urllib mockeado (URL, header interno, caché
de 20 s y fail-open ante error/5xx). Sin red real.
"""
import itertools
import json
import os
import sys
import urllib.error
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if "app" not in sys.modules:
    # Solo al correr este módulo solo: base temporal propia. En la suite
    # completa manda la base que ya fijó el primer módulo que importó app.
    os.environ.setdefault(
        "DATABASE_URL", "sqlite:////tmp/examenes-lab-sesion-unica-test.db")

import pytest  # noqa: E402

import app as appmod  # noqa: E402
from app import Base, Session, User, engine  # noqa: E402

_contador = itertools.count(1)


def _datos():
    n = next(_contador)
    return {"central_id": f"AMT-77{n:04d}",
             "email": f"unica-{n}@prueba.mx",
             "phone": f"5599{n:06d}"}


def cliente():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()



def make_user(datos, is_admin=False, central_id="__datos__", pw="Secreta1"):
    s = Session()
    u = User(name="Prueba Sesión Única", email=datos["email"],
             phone=datos["phone"], is_admin=is_admin,
             central_id=datos["central_id"] if central_id == "__datos__"
             else central_id)
    u.set_password(pw)
    s.add(u)
    s.commit()
    uid = u.id
    s.close()
    return uid


def sesion_central(c, datos, token="token-vigente", exempt=False):
    """Simula la cookie compartida que deja el portal."""
    with c.session_transaction() as sess:
        sess["central_id"] = datos["central_id"]
        sess["central_name"] = "Prueba Sesión Única"
        sess["central_email"] = datos["email"]
        sess["central_phone"] = datos["phone"]
        if token is not None:
            sess["session_token"] = token
        if exempt:
            sess["session_exempt"] = True


@pytest.fixture(autouse=True)
def _limpiar_cache():
    appmod._SINGLE_SESSION_CACHE.clear()
    yield
    appmod._SINGLE_SESSION_CACHE.clear()



def test_token_invalido_cierra_sesion_con_aviso_y_redirect():
    c = cliente()
    datos = _datos()
    sesion_central(c, datos, token="token-viejo")
    with mock.patch.object(appmod, "_portal_session_valid",
                           return_value=False) as validar:
        r = c.get("/")
    validar.assert_called_once_with(datos["central_id"], "token-viejo")
    assert r.status_code == 302
    assert r.headers["Location"] == "https://lab.amat.mx/login"
    with c.session_transaction() as sess:
        assert "central_id" not in sess
        assert "user_id" not in sess
        flashes = [m for _cat, m in sess.get("_flashes", [])]
    assert any("otro dispositivo" in m for m in flashes)


def test_token_invalido_en_login_local_solo_limpia_sin_bucle():
    c = cliente()
    datos = _datos()
    sesion_central(c, datos, token="token-viejo")
    with mock.patch.object(appmod, "_portal_session_valid",
                           return_value=False):
        r = c.get("/login")
    assert r.status_code == 200
    assert "otro dispositivo" in r.get_data(as_text=True)
    with c.session_transaction() as sess:
        assert "central_id" not in sess


def test_sesion_vieja_sin_token_se_valida_con_token_vacio():
    c = cliente()
    datos = _datos()
    sesion_central(c, datos, token=None)
    with mock.patch.object(appmod, "_portal_session_valid",
                           return_value=False) as validar:
        r = c.get("/")
    validar.assert_called_once_with(datos["central_id"], None)
    assert r.status_code == 302
    assert r.headers["Location"] == "https://lab.amat.mx/login"


def test_portal_caido_fail_open_deja_pasar():
    c = cliente()
    datos = _datos()
    sesion_central(c, datos)
    with mock.patch.object(appmod, "_portal_session_valid",
                           return_value=None):
        r = c.get("/")
    assert r.headers.get("Location") != "https://lab.amat.mx/login"
    with c.session_transaction() as sess:
        assert sess.get("central_id") == datos["central_id"]


def test_exento_session_exempt_no_valida():
    c = cliente()
    datos = _datos()
    sesion_central(c, datos, exempt=True)
    with mock.patch.object(appmod, "_portal_session_valid",
                           return_value=False) as validar:
        r = c.get("/")
    validar.assert_not_called()
    assert r.headers.get("Location") != "https://lab.amat.mx/login"
    with c.session_transaction() as sess:
        assert sess.get("central_id") == datos["central_id"]


def test_admin_local_exento_no_valida():
    c = cliente()
    datos = _datos()
    make_user(datos, is_admin=True)
    sesion_central(c, datos, token="token-viejo")
    with mock.patch.object(appmod, "_portal_session_valid",
                           return_value=False) as validar:
        r = c.get("/")
    validar.assert_not_called()
    assert r.headers.get("Location") != "https://lab.amat.mx/login"
    with c.session_transaction() as sess:
        assert sess.get("central_id") == datos["central_id"]
        assert sess.get("is_admin") is True


def test_salud_no_se_bloquea():
    c = cliente()
    datos = _datos()
    sesion_central(c, datos, token="token-viejo")
    with mock.patch.object(appmod, "_portal_session_valid",
                           return_value=False) as validar:
        r = c.get("/salud")
    validar.assert_not_called()
    assert r.status_code == 200


def test_login_local_alumno_vinculado_rechazado():
    c = cliente()
    datos = _datos()
    make_user(datos, is_admin=False)
    r = c.post("/login", data={"login": datos["email"],
                               "password": "Secreta1"})
    assert r.status_code == 200
    assert "lab.amat.mx" in r.get_data(as_text=True)
    with c.session_transaction() as sess:
        assert "user_id" not in sess


def test_login_local_admin_vinculado_permitido_emergencia():
    c = cliente()
    datos = _datos()
    uid = make_user(datos, is_admin=True)
    r = c.post("/login", data={"login": datos["email"],
                               "password": "Secreta1"})
    assert r.status_code == 302
    with c.session_transaction() as sess:
        assert sess.get("user_id") == uid


class _Resp:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self):
        return self._body


def test_validacion_contra_portal_url_header_y_cache():
    env = {"PORTAL_INTERNAL_URL": "http://portal.local:8001",
           "INTERNAL_DELETE_TOKEN": "secreto-interno"}
    with mock.patch.dict(os.environ, env), \
            mock.patch.object(appmod._urlrequest, "urlopen",
                              return_value=_Resp({"valid": False,
                                                  "exempt": False})) as abrir:
        assert appmod._portal_session_valid("AMT-000001", "tok") is False
        # Segunda llamada dentro de la caché de 20 s: sin red.
        assert appmod._portal_session_valid("AMT-000001", "tok") is False
        assert abrir.call_count == 1
        req = abrir.call_args[0][0]
        assert req.full_url == (
            "http://portal.local:8001/internal/sesion/validar"
            "?central_id=AMT-000001&session_token=tok")
        assert req.get_header("X-internal-token") == "secreto-interno"
        assert abrir.call_args[1]["timeout"] == 1.5
        # Sesión vieja sin token: se manda token vacío.
        appmod._portal_session_valid("AMT-000001", None)
        assert "session_token=" in abrir.call_args[0][0].full_url
        assert abrir.call_args[0][0].full_url.endswith("session_token=")


def test_validacion_portal_caido_o_5xx_es_fail_open():
    with mock.patch.object(appmod._urlrequest, "urlopen",
                           side_effect=urllib.error.URLError("sin ruta")):
        assert appmod._portal_session_valid("AMT-000002", "tok") is None
    appmod._SINGLE_SESSION_CACHE.clear()
    error503 = urllib.error.HTTPError(
        "http://portal.local", 503, "sin token", None, None)
    with mock.patch.object(appmod._urlrequest, "urlopen",
                           side_effect=error503):
        assert appmod._portal_session_valid("AMT-000002", "tok") is None
