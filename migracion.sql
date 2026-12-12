-- Migración Exámenes 2026-12-12: materias, aprobación de reactivos,
-- imágenes, reportes de error.
-- Producción: PostgreSQL. Correr UNA vez, con el servicio detenido:
--   systemctl stop amat-examenes
--   sudo -u postgres psql -d examenes -f migracion.sql   (o como aplique)
--   systemctl start amat-examenes
-- Es idempotente en lo razonable (IF NOT EXISTS / DO blocks), pero está
-- pensada para correrse una sola vez sobre el esquema anterior
-- (sin materias, estados borrador/publicada, modules.code único global).

BEGIN;

-- 1) Tablas nuevas -------------------------------------------------------
CREATE TABLE IF NOT EXISTS materias (
    id SERIAL PRIMARY KEY,
    nombre VARCHAR(200) NOT NULL,
    descripcion TEXT NOT NULL DEFAULT '',
    activa BOOLEAN NOT NULL DEFAULT TRUE,
    exam_preguntas INTEGER NOT NULL DEFAULT 30,
    exam_minutos INTEGER NOT NULL DEFAULT 150,
    sort INTEGER DEFAULT 0,
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now()
);

CREATE TABLE IF NOT EXISTS user_materias (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    materia_id INTEGER NOT NULL REFERENCES materias(id),
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE (user_id, materia_id)
);

CREATE TABLE IF NOT EXISTS question_images (
    id SERIAL PRIMARY KEY,
    question_id INTEGER NOT NULL REFERENCES questions(id),
    slot VARCHAR(20) NOT NULL,
    mime VARCHAR(60) NOT NULL,
    data BYTEA NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE (question_id, slot)
);

CREATE TABLE IF NOT EXISTS attempt_question_images (
    id SERIAL PRIMARY KEY,
    attempt_question_id INTEGER NOT NULL REFERENCES attempt_questions(id),
    slot VARCHAR(20) NOT NULL,
    mime VARCHAR(60) NOT NULL,
    data BYTEA NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE (attempt_question_id, slot)
);

CREATE TABLE IF NOT EXISTS question_reports (
    id SERIAL PRIMARY KEY,
    question_id INTEGER REFERENCES questions(id),
    attempt_question_id INTEGER REFERENCES attempt_questions(id),
    user_id INTEGER NOT NULL REFERENCES users(id),
    snap_title VARCHAR(300) NOT NULL DEFAULT '',
    comentario TEXT NOT NULL DEFAULT '',
    estado VARCHAR(20) NOT NULL DEFAULT 'pendiente',
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now()
);

-- 2) Columnas nuevas (nullable primero; NOT NULL al final) ---------------
ALTER TABLE modules   ADD COLUMN IF NOT EXISTS materia_id INTEGER REFERENCES materias(id);
ALTER TABLE questions ADD COLUMN IF NOT EXISTS materia_id INTEGER REFERENCES materias(id);
ALTER TABLE attempts  ADD COLUMN IF NOT EXISTS materia_id INTEGER REFERENCES materias(id);
ALTER TABLE attempts  ADD COLUMN IF NOT EXISTS snap_materia VARCHAR(200) NOT NULL DEFAULT '';

-- 3) Materia Exam FM y asignación de lo existente -------------------------
INSERT INTO materias (nombre, descripcion, activa, exam_preguntas,
                      exam_minutos, sort)
SELECT 'Exam FM (SOA)',
       'Matemáticas financieras del examen FM de la SOA: valor del dinero, anualidades, amortización, bonos, tasas spot/forward, duración, convexidad e inmunización.',
       TRUE, 30, 150, 1
WHERE NOT EXISTS (SELECT 1 FROM materias WHERE nombre = 'Exam FM (SOA)');

-- Si en settings había configuración del simulado, respétala en la materia:
UPDATE materias m SET
    exam_preguntas = COALESCE(
        (SELECT NULLIF(value, '')::INTEGER FROM settings
          WHERE key = 'simulado_preguntas'), m.exam_preguntas),
    exam_minutos = COALESCE(
        (SELECT NULLIF(value, '')::INTEGER FROM settings
          WHERE key = 'simulado_minutos'), m.exam_minutos)
WHERE m.nombre = 'Exam FM (SOA)';

UPDATE modules   SET materia_id = (SELECT id FROM materias WHERE nombre = 'Exam FM (SOA)')
 WHERE materia_id IS NULL;
UPDATE questions SET materia_id = (SELECT id FROM materias WHERE nombre = 'Exam FM (SOA)')
 WHERE materia_id IS NULL;
UPDATE attempts  SET materia_id = (SELECT id FROM materias WHERE nombre = 'Exam FM (SOA)'),
                     snap_materia = 'Exam FM (SOA)'
 WHERE materia_id IS NULL;

-- 4) Estados: publicada -> aprobada, borrador -> pendiente ----------------
UPDATE questions SET status = 'aprobada'  WHERE status = 'publicada';
UPDATE questions SET status = 'pendiente' WHERE status = 'borrador';
ALTER TABLE questions ALTER COLUMN status SET DEFAULT 'pendiente';

-- 5) modules.code: único global -> único por materia ----------------------
-- El nombre del constraint único original depende de cómo creó SQLAlchemy
-- la tabla; en Postgres suele ser "modules_code_key". Este bloque busca
-- cualquier UNIQUE de una sola columna sobre modules.code y lo quita.
DO $$
DECLARE
    c RECORD;
BEGIN
    FOR c IN
        SELECT con.conname
        FROM pg_constraint con
        JOIN pg_class rel ON rel.oid = con.conrelid
        JOIN pg_attribute att ON att.attrelid = rel.oid
             AND att.attnum = ANY (con.conkey)
        WHERE rel.relname = 'modules'
          AND con.contype = 'u'
          AND array_length(con.conkey, 1) = 1
          AND att.attname = 'code'
    LOOP
        EXECUTE format('ALTER TABLE modules DROP CONSTRAINT %I', c.conname);
    END LOOP;
END $$;

-- Alternativa manual si el bloque anterior no quitara nada (revisar con
-- \d modules):  ALTER TABLE modules DROP CONSTRAINT modules_code_key;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'uq_modules_materia_code'
    ) THEN
        ALTER TABLE modules
            ADD CONSTRAINT uq_modules_materia_code UNIQUE (materia_id, code);
    END IF;
END $$;

-- 6) NOT NULL donde el modelo lo exige ------------------------------------
ALTER TABLE modules   ALTER COLUMN materia_id SET NOT NULL;
ALTER TABLE questions ALTER COLUMN materia_id SET NOT NULL;

COMMIT;

-- Verificación rápida (fuera de la transacción):
--   SELECT nombre, exam_preguntas, exam_minutos FROM materias;
--   SELECT status, count(*) FROM questions GROUP BY status;
--   SELECT count(*) FROM modules WHERE materia_id IS NULL;   -- 0
--   SELECT count(*) FROM questions WHERE materia_id IS NULL; -- 0
-- Nota: user_materias queda vacía a propósito: el admin habilita Exam FM
-- a cada alumno desde /admin/alumnos (el dueño/admin entran a todo).
