-- Migración 2026-12-14 (acompañamiento): traducción ES, hints,
-- solución extendida, asesor IA e interruptor por usuario.
-- Correr en producción como postgres, con respaldo previo
-- (pg_dump de la base examenes), y DESPUÉS dar GRANT al usuario de la
-- app sobre las tablas nuevas (hint_usos, asesor_conversaciones,
-- asesor_mensajes) y sus secuencias: sin eso la app truena con
-- "permission denied" solo en las rutas que las tocan (lección
-- 2026-12-12). Idempotente: se puede correr dos veces.

-- Interruptor: hoy encendido para todos; palanca de paga después.
ALTER TABLE users ADD COLUMN IF NOT EXISTS acompanamiento
    BOOLEAN NOT NULL DEFAULT TRUE;

-- Contenido de acompañamiento por pregunta (NULL = sin cargar aún).
ALTER TABLE questions ADD COLUMN IF NOT EXISTS traduccion_enunciado TEXT;
ALTER TABLE questions ADD COLUMN IF NOT EXISTS traduccion_opcion_a TEXT;
ALTER TABLE questions ADD COLUMN IF NOT EXISTS traduccion_opcion_b TEXT;
ALTER TABLE questions ADD COLUMN IF NOT EXISTS traduccion_opcion_c TEXT;
ALTER TABLE questions ADD COLUMN IF NOT EXISTS traduccion_opcion_d TEXT;
ALTER TABLE questions ADD COLUMN IF NOT EXISTS traduccion_opcion_e TEXT;
ALTER TABLE questions ADD COLUMN IF NOT EXISTS hint_1 TEXT;
ALTER TABLE questions ADD COLUMN IF NOT EXISTS hint_2 TEXT;
ALTER TABLE questions ADD COLUMN IF NOT EXISTS hint_3 TEXT;
ALTER TABLE questions ADD COLUMN IF NOT EXISTS solucion_extendida TEXT;

-- Snapshot del acompañamiento en cada pregunta de intento.
ALTER TABLE attempt_questions ADD COLUMN IF NOT EXISTS snap_traduccion_enunciado TEXT;
ALTER TABLE attempt_questions ADD COLUMN IF NOT EXISTS snap_traduccion_opcion_a TEXT;
ALTER TABLE attempt_questions ADD COLUMN IF NOT EXISTS snap_traduccion_opcion_b TEXT;
ALTER TABLE attempt_questions ADD COLUMN IF NOT EXISTS snap_traduccion_opcion_c TEXT;
ALTER TABLE attempt_questions ADD COLUMN IF NOT EXISTS snap_traduccion_opcion_d TEXT;
ALTER TABLE attempt_questions ADD COLUMN IF NOT EXISTS snap_traduccion_opcion_e TEXT;
ALTER TABLE attempt_questions ADD COLUMN IF NOT EXISTS snap_hint_1 TEXT;
ALTER TABLE attempt_questions ADD COLUMN IF NOT EXISTS snap_hint_2 TEXT;
ALTER TABLE attempt_questions ADD COLUMN IF NOT EXISTS snap_hint_3 TEXT;
ALTER TABLE attempt_questions ADD COLUMN IF NOT EXISTS snap_solucion_extendida TEXT;

-- Las reglas del asesor IA no caben en VARCHAR(200).
ALTER TABLE settings ALTER COLUMN value TYPE TEXT;

-- Uso de hints (uno por nivel y pregunta de intento, en orden).
CREATE TABLE IF NOT EXISTS hint_usos (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    attempt_question_id INTEGER NOT NULL REFERENCES attempt_questions(id),
    nivel INTEGER NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE (attempt_question_id, nivel)
);

-- Conversaciones del asesor IA (una por pregunta de intento).
CREATE TABLE IF NOT EXISTS asesor_conversaciones (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id),
    attempt_question_id INTEGER NOT NULL REFERENCES attempt_questions(id),
    created_at TIMESTAMPTZ DEFAULT now(),
    updated_at TIMESTAMPTZ DEFAULT now(),
    UNIQUE (attempt_question_id)
);

CREATE TABLE IF NOT EXISTS asesor_mensajes (
    id SERIAL PRIMARY KEY,
    conversacion_id INTEGER NOT NULL REFERENCES asesor_conversaciones(id),
    rol VARCHAR(20) NOT NULL,
    contenido TEXT NOT NULL,
    created_at TIMESTAMPTZ DEFAULT now()
);

-- Permisos para el usuario de la app (tablas nuevas y secuencias).
GRANT ALL PRIVILEGES ON hint_usos, asesor_conversaciones,
    asesor_mensajes TO examenes;
GRANT USAGE, SELECT ON SEQUENCE hint_usos_id_seq,
    asesor_conversaciones_id_seq, asesor_mensajes_id_seq TO examenes;
