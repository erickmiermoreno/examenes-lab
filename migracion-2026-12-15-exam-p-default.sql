-- Migración 2026-12-15: Exam P habilitada por default hasta
-- 2027-01-31; apagado manual del admin se guarda como acceso=FALSE.
ALTER TABLE user_materias ADD COLUMN IF NOT EXISTS acceso
    BOOLEAN NOT NULL DEFAULT TRUE;
