"""Pruebas del acompañamiento (2026-12-14): traducción ES, hints en
orden, solución extendida y asesor IA, con interruptor por usuario.
Uso:  python -m pytest tests/test_acompanamiento.py -v
Reglas: traducción e hints SOLO en práctica (examen limpio); solución
extendida y asesor en resultados tras entregar; todo gateado por
users.acompanamiento (default True); sin clave de IA, mensaje honesto
y ninguna respuesta inventada ni guardada.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if "app" not in sys.modules:
    # Misma base temporal que test_examenes.py: en la suite completa
    # manda el primer módulo que importó app (patrón de
    # test_sesion_unica.py); con otra base, los demás archivos fallan.
    os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/examenes-tests.db")

import app as appmod  # noqa: E402
from app import (  # noqa: E402
    AsesorConversacion, AsesorMensaje, AttemptQuestion, Base, Chapter,
    HintUso, Materia, Module, Question, Session, Setting, Topic, User,
    UserMateria, engine, tiene_acompanamiento,
)

ACOMP = dict(
    traduccion_enunciado="¿Cuál es $P(A)$ en español?",
    traduccion_opcion_a="uno", traduccion_opcion_b="dos",
    traduccion_opcion_c="tres", traduccion_opcion_d="cuatro",
    traduccion_opcion_e="cinco",
    hint_1="Hint uno: piensa en el complemento.",
    hint_2="Hint dos: $P(A)=1-P(A^c)$.",
    hint_3="Hint tres: sustituye y da $0.3$.",
    solucion_extendida="Explicada paso a paso: primero el complemento…",
)


def fresh():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    appmod.app.config["TESTING"] = True
    return appmod.app.test_client()


def make_user(email="ana@prueba.mx", name="Ana", is_admin=False, **kw):
    s = Session()
    u = User(name=name, email=email, is_admin=is_admin, **kw)
    u.set_password("Secreta1")
    s.add(u)
    s.commit()
    uid = u.id
    s.close()
    return uid


def login(c, email="ana@prueba.mx"):
    return c.post("/login", data={"login": email, "password": "Secreta1"})


def make_materia_con_pregunta(uid, con_acomp=True, n=1):
    s = Session()
    materia = Materia(nombre="Exam P (SOA)", descripcion="x", activa=True,
                      exam_preguntas=n, exam_minutos=60, sort=1)
    s.add(materia)
    s.flush()
    m1 = Module(materia_id=materia.id, code="M1", title="Módulo 1", sort=1)
    s.add(m1)
    s.flush()
    c1 = Chapter(module_id=m1.id, code="C1", title="Cap 1", sort=1)
    s.add(c1)
    s.flush()
    t1 = Topic(chapter_id=c1.id, name="Tema 1")
    s.add(t1)
    s.flush()
    qids = []
    for i in range(1, n + 1):
        q = Question(
            title=f"P {i}", stem=f"What is $P(A)$? ({i})",
            option_a="1", option_b="2", option_c="3", option_d="4",
            option_e="5", answer_key="A", solution="Solución corta.",
            materia_id=materia.id, module_id=m1.id, chapter_id=c1.id,
            topic_id=t1.id, status="aprobada",
            **(ACOMP if con_acomp else {}))
        s.add(q)
        s.flush()
        qids.append(q.id)
    s.add(UserMateria(user_id=uid, materia_id=materia.id))
    s.commit()
    ids = {"materia": materia.id, "m1": m1.id, "c1": c1.id, "t1": t1.id,
           "qids": qids}
    s.close()
    return ids


def start_practica(c, ids):
    r = c.post(f"/materia/{ids['materia']}/practica/comenzar", data={
        "tema_ids": [str(ids["t1"])], "cantidad": "1", "tiempo": "sin"})
    assert r.status_code == 302, r.get_data(as_text=True)
    return int(r.headers["Location"].rstrip("/").split("/")[-1]
               .split("?")[0])


def aq_id(attempt_id):
    s = Session()
    row = (s.query(AttemptQuestion)
           .filter(AttemptQuestion.attempt_id == attempt_id).first())
    rid = row.id
    s.close()
    return rid


def entregar(c, attempt_id):
    c.post(f"/intento/{attempt_id}/guardar", data={
        "posicion": 1, "respuesta": "B", "accion": "guardar"})
    return c.post(f"/intento/{attempt_id}/entregar", data={"confirm": "1"})


# ---------------------------------------------------------------- snapshot
def test_snapshot_acompanamiento_sobrevive_edicion():
    c = fresh()
    uid = make_user()
    login(c)
    ids = make_materia_con_pregunta(uid)
    aid = start_practica(c, ids)
    s = Session()
    row = s.query(AttemptQuestion).first()
    assert row.snap_traduccion_enunciado == ACOMP["traduccion_enunciado"]
    assert row.snap_hint_2 == ACOMP["hint_2"]
    assert row.snap_solucion_extendida == ACOMP["solucion_extendida"]
    q = s.get(Question, ids["qids"][0])
    q.hint_1 = "EDITADO"
    q.solucion_extendida = "EDITADA"
    s.commit()
    s.expire_all()
    row = s.query(AttemptQuestion).first()
    assert row.snap_hint_1 == ACOMP["hint_1"]
    assert row.snap_solucion_extendida == ACOMP["solucion_extendida"]
    s.close()


# ---------------------------------------------------------------- traducción
def test_traduccion_solo_practica_y_solo_si_hay():
    c = fresh()
    uid = make_user()
    login(c)
    ids = make_materia_con_pregunta(uid)
    aid = start_practica(c, ids)
    html = c.get(f"/intento/{aid}").get_data(as_text=True)
    assert "Traducir al español" in html
    assert "en español" in html  # traducción del enunciado
    assert "What is" in html  # inglés primero
    # Modo examen: limpio, sin traducción ni hints en el HTML.
    r = c.post(f"/materia/{ids['materia']}/examen/comenzar")
    examen_id = int(r.headers["Location"].rstrip("/").split("/")[-1]
                    .split("?")[0])
    html = c.get(f"/intento/{examen_id}").get_data(as_text=True)
    assert "Traducir al español" not in html
    assert "en español" not in html
    assert "Pedir hint" not in html
    assert "Hint uno" not in html
    # Sin contenido cargado no aparece el botón:
    c2 = fresh()
    uid2 = make_user(email="beto@prueba.mx", name="Beto")
    login(c2, "beto@prueba.mx")
    ids2 = make_materia_con_pregunta(uid2, con_acomp=False)
    aid2 = start_practica(c2, ids2)
    html = c2.get(f"/intento/{aid2}").get_data(as_text=True)
    assert "Traducir al español" not in html
    assert "Pedir hint" not in html


# ---------------------------------------------------------------- hints
def test_hints_en_orden_registro_y_tope():
    c = fresh()
    uid = make_user()
    login(c)
    ids = make_materia_con_pregunta(uid)
    aid = start_practica(c, ids)
    html = c.get(f"/intento/{aid}").get_data(as_text=True)
    assert "Pedir hint (1 de 3)" in html
    assert "Hint uno" not in html  # aún cerrado
    for nivel in (1, 2, 3):
        c.post(f"/intento/{aid}/guardar", data={
            "posicion": 1, "respuesta": "", "accion": "hint"})
        s = Session()
        usos = (s.query(HintUso).order_by(HintUso.nivel).all())
        assert [u.nivel for u in usos] == list(range(1, nivel + 1))
        assert all(u.user_id == uid for u in usos)
        s.close()
    html = c.get(f"/intento/{aid}").get_data(as_text=True)
    assert "Hint uno" in html and "Hint tres" in html
    assert "Pedir hint" not in html  # ya no quedan
    # Pedir de más no crea un cuarto nivel:
    c.post(f"/intento/{aid}/guardar", data={
        "posicion": 1, "respuesta": "", "accion": "hint"})
    s = Session()
    assert s.query(HintUso).count() == 3
    s.close()


def test_hint_en_examen_no_abre_nada():
    c = fresh()
    uid = make_user()
    login(c)
    ids = make_materia_con_pregunta(uid)
    r = c.post(f"/materia/{ids['materia']}/examen/comenzar")
    examen_id = int(r.headers["Location"].rstrip("/").split("/")[-1]
                    .split("?")[0])
    c.post(f"/intento/{examen_id}/guardar", data={
        "posicion": 1, "respuesta": "", "accion": "hint"})
    s = Session()
    assert s.query(HintUso).count() == 0
    s.close()


# ---------------------------------------------------------------- interruptor
def test_interruptor_apagado_oculta_todo():
    c = fresh()
    uid = make_user(acompanamiento=False)
    login(c)
    ids = make_materia_con_pregunta(uid)
    aid = start_practica(c, ids)
    html = c.get(f"/intento/{aid}").get_data(as_text=True)
    assert "Traducir al español" not in html
    assert "Pedir hint" not in html
    c.post(f"/intento/{aid}/guardar", data={
        "posicion": 1, "respuesta": "", "accion": "hint"})
    entregar(c, aid)
    html = c.get(f"/intento/{aid}/resultados").get_data(as_text=True)
    assert "Ver solución explicada" not in html
    assert "Preguntar al asesor IA" not in html
    rid = aq_id(aid)
    r = c.get(f"/intento/{aid}/pregunta/{rid}/asesor")
    assert r.status_code == 302  # de vuelta a resultados
    s = Session()
    assert s.query(HintUso).count() == 0
    assert tiene_acompanamiento(s.get(User, uid)) is False
    s.close()
    # Admin siempre lo tiene (para revisar contenido):
    admin_id = make_user(email="admin@prueba.mx", name="Admin",
                         is_admin=True, acompanamiento=False)
    s = Session()
    assert tiene_acompanamiento(s.get(User, admin_id)) is True
    assert tiene_acompanamiento(None) is False
    s.close()


def test_admin_toggle_acompanamiento():
    c = fresh()
    uid = make_user()
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    login(c, "admin@prueba.mx")
    html = c.get(f"/admin/alumnos/{uid}").get_data(as_text=True)
    assert "Acompañamiento" in html and "Encendido" in html
    c.post(f"/admin/alumnos/{uid}/acompanamiento",
           data={"acompanamiento": "0"})
    s = Session()
    assert s.get(User, uid).acompanamiento is False
    s.close()
    c.post(f"/admin/alumnos/{uid}/acompanamiento",
           data={"acompanamiento": "1"})
    s = Session()
    assert s.get(User, uid).acompanamiento is True
    s.close()


# ---------------------------------------------------------------- solución extendida
def test_solucion_extendida_en_resultados_ambos_modos():
    c = fresh()
    uid = make_user()
    login(c)
    ids = make_materia_con_pregunta(uid)
    aid = start_practica(c, ids)
    # Antes de entregar no se ve en el intento:
    assert "Explicada paso a paso" not in c.get(
        f"/intento/{aid}").get_data(as_text=True)
    entregar(c, aid)
    html = c.get(f"/intento/{aid}/resultados").get_data(as_text=True)
    assert "Ver solución explicada" in html
    assert "Explicada paso a paso" in html
    assert "Solución corta" in html  # junto a la corta
    # También tras un examen (ya entregado):
    r = c.post(f"/materia/{ids['materia']}/examen/comenzar")
    examen_id = int(r.headers["Location"].rstrip("/").split("/")[-1]
                    .split("?")[0])
    entregar(c, examen_id)
    html = c.get(f"/intento/{examen_id}/resultados").get_data(as_text=True)
    assert "Ver solución explicada" in html


# ---------------------------------------------------------------- asesor IA
def test_asesor_sin_clave_mensaje_honesto(monkeypatch):
    monkeypatch.delenv("ASESOR_IA_API_KEY", raising=False)
    monkeypatch.delenv("ASESOR_IA_MODELO", raising=False)
    c = fresh()
    uid = make_user()
    login(c)
    ids = make_materia_con_pregunta(uid)
    aid = start_practica(c, ids)
    rid = aq_id(aid)
    # Antes de entregar, el asesor no existe:
    r = c.get(f"/intento/{aid}/pregunta/{rid}/asesor")
    assert r.status_code == 302
    entregar(c, aid)
    html = c.get(f"/intento/{aid}/resultados").get_data(as_text=True)
    assert "Preguntar al asesor IA" in html
    html = c.get(f"/intento/{aid}/pregunta/{rid}/asesor").get_data(
        as_text=True)
    assert "asesor IA está en preparación" in html
    assert "What is" in html  # contexto de la pregunta visible
    # POST sin clave: no guarda nada ni inventa respuesta.
    c.post(f"/intento/{aid}/pregunta/{rid}/asesor",
           data={"pregunta": "¿Por qué?"})
    s = Session()
    assert s.query(AsesorConversacion).count() == 0
    assert s.query(AsesorMensaje).count() == 0
    s.close()


def test_asesor_con_modelo_registra_y_contexto(monkeypatch):
    monkeypatch.setenv("ASESOR_IA_API_KEY", "clave-de-prueba")
    monkeypatch.setenv("ASESOR_IA_MODELO", "modelo-prueba")
    capturado = {}

    def falso_llamar(mensajes):
        capturado["mensajes"] = mensajes
        return "Porque el complemento suma $1$."

    monkeypatch.setattr(appmod, "llamar_asesor_ia", falso_llamar)
    c = fresh()
    uid = make_user()
    login(c)
    ids = make_materia_con_pregunta(uid)
    aid = start_practica(c, ids)
    rid = aq_id(aid)
    entregar(c, aid)  # respondió B, clave A
    c.post(f"/intento/{aid}/pregunta/{rid}/asesor",
           data={"pregunta": "¿Por qué no es B?"})
    html = c.get(f"/intento/{aid}/pregunta/{rid}/asesor").get_data(
        as_text=True)
    assert "¿Por qué no es B?" in html
    assert "Porque el complemento" in html
    sistema = capturado["mensajes"][0]["content"]
    assert "Clave correcta: A" in sistema
    assert "Respuesta del alumno: B" in sistema
    assert "Solución corta" in sistema
    assert "Explicada paso a paso" in sistema  # solución extendida
    assert "E[X]" in sistema  # reglas/notación por defecto
    s = Session()
    conv = s.query(AsesorConversacion).one()
    assert [m.rol for m in conv.mensajes] == ["alumno", "asesor"]
    s.close()
    # Admin revisa la conversación y edita reglas:
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    ca = appmod.app.test_client()
    login(ca, "admin@prueba.mx")
    html = ca.get("/admin/asesor").get_data(as_text=True)
    assert "Conectado" in html and "modelo-prueba" in html
    assert "clave-de-prueba" not in html  # nunca el valor secreto
    s = Session()
    conv_id = s.query(AsesorConversacion).one().id
    s.close()
    html = ca.get(f"/admin/asesor/{conv_id}").get_data(as_text=True)
    assert "¿Por qué no es B?" in html
    ca.post("/admin/asesor", data={"reglas": "Reglas nuevas de Erick."})
    s = Session()
    row = s.query(Setting).filter(Setting.key == "asesor_ia_reglas").one()
    assert row.value == "Reglas nuevas de Erick."
    s.close()
    # Alumno no entra al panel del asesor:
    assert c.get("/admin/asesor").status_code == 403


def test_asesor_error_del_modelo_no_inventa(monkeypatch):
    monkeypatch.setenv("ASESOR_IA_API_KEY", "clave-de-prueba")
    monkeypatch.setenv("ASESOR_IA_MODELO", "modelo-prueba")

    def falla(mensajes):
        raise appmod.AsesorError("red")

    monkeypatch.setattr(appmod, "llamar_asesor_ia", falla)
    c = fresh()
    uid = make_user()
    login(c)
    ids = make_materia_con_pregunta(uid)
    aid = start_practica(c, ids)
    rid = aq_id(aid)
    entregar(c, aid)
    c.post(f"/intento/{aid}/pregunta/{rid}/asesor",
           data={"pregunta": "¿Y esto?"})
    s = Session()
    conv = s.query(AsesorConversacion).one()
    assert [m.rol for m in conv.mensajes] == ["alumno"]  # sin invento
    s.close()


def test_llamar_asesor_sin_env_levanta(monkeypatch):
    monkeypatch.delenv("ASESOR_IA_API_KEY", raising=False)
    monkeypatch.delenv("ASESOR_IA_MODELO", raising=False)
    assert appmod.asesor_configurado() is False
    try:
        appmod.llamar_asesor_ia([{"role": "user", "content": "hola"}])
        raise AssertionError("debió levantar AsesorError")
    except appmod.AsesorError:
        pass


# ---------------------------------------------------------------- admin pregunta
def test_admin_formulario_y_vista_previa_acompanamiento():
    c = fresh()
    make_user(email="admin@prueba.mx", name="Admin", is_admin=True)
    login(c, "admin@prueba.mx")
    uid = make_user()
    ids = make_materia_con_pregunta(uid, con_acomp=False)
    form = {
        "title": "Con acompañamiento", "stem": "What is $P(A)$?",
        "option_a": "1", "option_b": "2", "option_c": "3",
        "option_d": "4", "option_e": "5", "answer_key": "A",
        "solution": "Corta.", "materia_id": ids["materia"],
        "module_id": ids["m1"], "chapter_id": ids["c1"],
        "topic_id": ids["t1"], "topic_new": "", "status": "aprobada",
        **ACOMP,
    }
    r = c.post("/admin/preguntas", data=form)
    assert r.status_code == 302
    s = Session()
    q = (s.query(Question)
         .filter(Question.title == "Con acompañamiento").one())
    assert q.traduccion_opcion_c == "tres"
    assert q.hint_3 == ACOMP["hint_3"]
    assert q.solucion_extendida == ACOMP["solucion_extendida"]
    qid = q.id
    s.close()
    html = c.get(f"/admin/preguntas/{qid}").get_data(as_text=True)
    assert "Traducción al español" in html
    assert "Hint 1 de 3" in html
    assert "Solución explicada" in html
    html = c.get(f"/admin/preguntas/{qid}/editar").get_data(as_text=True)
    assert "Hint uno" in html and "Explicada paso a paso" in html
    # Vaciar un campo lo deja en NULL (sin botón para el alumno):
    form["hint_1"] = form["hint_2"] = form["hint_3"] = ""
    c.post(f"/admin/preguntas/{qid}/editar", data=form)
    s = Session()
    assert s.get(Question, qid).hint_1 is None
    s.close()
