"""Carga la materia Exam FM, sus catálogos oficiales y las preguntas
semilla en Exámenes.

Uso:  python seed.py
Se puede correr varias veces: es idempotente (actualiza catálogos por
código y no duplica preguntas). NO va en el startCommand de producción:
se corre UNA sola vez a mano al crear la base.

Los catálogos (módulos, capítulos, outcomes, skills) son datos reales del
syllabus FM y NO se marcan como prueba. Las preguntas semilla de
seed_data.QUESTIONS son las 12 reales del CSV de ejemplo del repo
original, pero en esta app se marcan is_test_data=True (datos semilla de
prueba) y quedan aprobadas en Exam FM para poder probar el examen de
inmediato; el admin puede desaprobarlas o eliminarlas cuando cargue el
banco real.

También crea, si falta, la cuenta local del dueño (ADMIN_EMAIL). El
alumno de prueba solo se crea con SEED_TEST_STUDENT=1 (nunca en
producción por accidente).
"""
import os

import seed_data
from app import (
    Base, Chapter, Materia, Module, Outcome, Question, Session, Skill,
    Topic, User, UserMateria, engine, get_or_create_topic, normalize_text,
)

MATERIA_NOMBRE = "Exam FM (SOA)"
MATERIA_DESCRIPCION = ("Aprende a valorar el dinero en el tiempo con "
                       "problemas prácticos: anualidades, préstamos, "
                       "bonos y tasas de interés. Al dominarlo, "
                       "evaluarás inversiones, créditos e instrumentos "
                       "financieros en cualquier área donde el dinero "
                       "se mueva.")

ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "erick.mier.moreno@gmail.com")
ADMIN_PASSWORD = os.environ.get("SEED_ADMIN_PASSWORD", "Admin123")
STUDENT = ("Alumno de prueba", "alumno.prueba@amat.mx",
           "+525512341003", "Prueba123")


def seed_all(session=None):
    """Siembra catálogos + preguntas semilla. Idempotente.

    Con session=None crea su propia sesión, hace commit y la cierra.
    Si se pasa una sesión, hace commit pero no la cierra (para pruebas).
    Devuelve un dict de conteos.
    """
    Base.metadata.create_all(engine)
    own = session is None
    s = session or Session()
    try:
        counts = {"modulos": 0, "capitulos": 0, "outcomes": 0, "skills": 0,
                  "temas": 0, "preguntas_nuevas": 0,
                  "preguntas_existentes": 0}

        materia = s.query(Materia).filter(
            Materia.nombre == MATERIA_NOMBRE).first()
        if materia is None:
            materia = Materia(nombre=MATERIA_NOMBRE,
                              descripcion=MATERIA_DESCRIPCION, activa=True,
                              exam_preguntas=30, exam_minutos=150, sort=1)
            s.add(materia)
            s.flush()
            counts["materia_creada"] = True

        modules = {}
        for i, (code, title) in enumerate(seed_data.MODULES, start=1):
            module = s.query(Module).filter(
                Module.materia_id == materia.id,
                Module.code == code).first()
            if module is None:
                module = Module(materia_id=materia.id, code=code,
                                title=title, sort=i)
                s.add(module)
                s.flush()
            else:
                module.title = title
                module.sort = i
            modules[code] = module
            counts["modulos"] += 1

        chapters = {}
        sort_by_module = {}
        for module_code, code, title in seed_data.CHAPTERS:
            module = modules[module_code]
            sort_by_module[module_code] = sort_by_module.get(module_code, 0) + 1
            chapter = (s.query(Chapter)
                       .filter(Chapter.module_id == module.id,
                               Chapter.code == code).first())
            if chapter is None:
                chapter = Chapter(module_id=module.id, code=code,
                                  title=title,
                                  sort=sort_by_module[module_code])
                s.add(chapter)
                s.flush()
            else:
                chapter.title = title
                chapter.sort = sort_by_module[module_code]
            chapters[(module_code, code)] = chapter
            counts["capitulos"] += 1

        outcomes = {}
        for data in seed_data.OUTCOMES:
            outcome = (s.query(Outcome)
                       .filter(Outcome.code == data["code"]).first())
            if outcome is None and data.get("workbook_code"):
                outcome = (s.query(Outcome).filter(
                    Outcome.workbook_code == data["workbook_code"]).first())
            if outcome is None:
                outcome = Outcome(code=data["code"], title=data["title"])
                s.add(outcome)
            outcome.workbook_code = data.get("workbook_code")
            outcome.title = data["title"]
            outcome.official_locator = data.get("official_locator")
            s.flush()
            if data.get("workbook_code"):
                outcomes[data["workbook_code"]] = outcome
            counts["outcomes"] += 1

        for data in seed_data.SKILLS:
            skill = s.query(Skill).filter(Skill.code == data["code"]).first()
            if skill is None:
                skill = Skill(code=data["code"], title=data["title"])
                s.add(skill)
                s.flush()
            skill.title = data["title"]
            skill.topic = data.get("topic")
            skill.kind = data.get("kind")
            outcome = outcomes.get(data.get("outcome_workbook_code"))
            skill.outcome_id = outcome.id if outcome else None
            module = modules.get(data.get("module_code"))
            skill.module_id = module.id if module else None
            chapter = chapters.get((data.get("module_code"),
                                    data.get("chapter_code")))
            skill.chapter_id = chapter.id if chapter else None
            counts["skills"] += 1

        existing = {(normalize_text(q.title), normalize_text(q.stem))
                    for q in s.query(Question).filter(
                        Question.materia_id == materia.id).all()}
        for data in seed_data.QUESTIONS:
            key = (normalize_text(data["titulo"]),
                   normalize_text(data["enunciado"]))
            if key in existing:
                counts["preguntas_existentes"] += 1
                continue
            module = modules[data["modulo"]]
            chapter = chapters[(data["modulo"], data["capitulo"])]
            before = s.query(Topic).count()
            topic = get_or_create_topic(s, chapter.id, data["tema"])
            if s.query(Topic).count() > before:
                counts["temas"] += 1
            s.add(Question(
                title=data["titulo"], stem=data["enunciado"],
                option_a=data["opcion_a"], option_b=data["opcion_b"],
                option_c=data["opcion_c"], option_d=data["opcion_d"],
                option_e=data["opcion_e"],
                answer_key=data["clave"].strip().upper(),
                solution=data["solucion"], materia_id=materia.id,
                module_id=module.id, chapter_id=chapter.id,
                topic_id=topic.id, status="aprobada", is_test_data=True))
            existing.add(key)
            counts["preguntas_nuevas"] += 1

        admin = s.query(User).filter(User.email == ADMIN_EMAIL).first()
        if admin is None:
            admin = User(name="Erick Mier (Administrador)",
                         email=ADMIN_EMAIL, is_admin=True)
            admin.set_password(ADMIN_PASSWORD)
            s.add(admin)
            counts["admin_creado"] = True
        name, email, phone, pw = STUDENT
        if os.environ.get("SEED_TEST_STUDENT") == "1":
            student = s.query(User).filter(User.email == email).first()
            if student is None:
                student = User(name=name, email=email, phone=phone,
                               is_test_data=True)
                student.set_password(pw)
                s.add(student)
                s.flush()
                counts["alumno_prueba_creado"] = True
            # El alumno de prueba entra a Exam FM:
            if s.query(UserMateria).filter(
                    UserMateria.user_id == student.id,
                    UserMateria.materia_id == materia.id).first() is None:
                s.add(UserMateria(user_id=student.id,
                                  materia_id=materia.id))

        s.commit()
        return counts
    finally:
        if own:
            s.close()


def main():
    counts = seed_all()
    print("Catálogos: {modulos} módulos, {capitulos} capítulos, "
          "{outcomes} outcomes, {skills} skills.".format(**counts))
    print("Preguntas semilla: {preguntas_nuevas} nueva(s), "
          "{preguntas_existentes} ya existía(n) (aprobadas en Exam FM, "
          "is_test_data=True).".format(**counts))
    if counts.get("admin_creado"):
        print(f"Admin creado: {ADMIN_EMAIL} / contraseña inicial: "
              f"{ADMIN_PASSWORD} (cámbiala al entrar)")
    if counts.get("alumno_prueba_creado"):
        print(f"Alumno de prueba: {STUDENT[1]} / contraseña {STUDENT[3]}")


if __name__ == "__main__":
    main()
