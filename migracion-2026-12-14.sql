-- Migración 2026-12-14: lote de 8 observaciones de Erick.
-- 7) PDF de tablas por materia; 8) peso SOA por módulo en modo examen.
-- Correr en producción como postgres y después dar GRANT al usuario de
-- la app (columnas nuevas en tablas existentes heredan permisos de la
-- tabla, pero se verifica de todos modos).
ALTER TABLE materias ADD COLUMN IF NOT EXISTS tablas_pdf BYTEA;
ALTER TABLE materias ADD COLUMN IF NOT EXISTS tablas_nombre VARCHAR(200);
ALTER TABLE modules ADD COLUMN IF NOT EXISTS peso_examen DOUBLE PRECISION;

-- Pesos Exam P (syllabus SOA ene 2027, puntos medios de los rangos:
-- M1 23-30% -> 26.5, M2 44-50% -> 47, M3 23-30% -> 26.5; suman 100).
-- FM/SRM quedan sin peso (NULL) hasta que Erick pase sus rangos.
UPDATE modules SET peso_examen = 26.5
 WHERE code = 'M1'
   AND materia_id IN (SELECT id FROM materias WHERE nombre LIKE 'Exam P%');
UPDATE modules SET peso_examen = 47.0
 WHERE code = 'M2'
   AND materia_id IN (SELECT id FROM materias WHERE nombre LIKE 'Exam P%');
UPDATE modules SET peso_examen = 26.5
 WHERE code = 'M3'
   AND materia_id IN (SELECT id FROM materias WHERE nombre LIKE 'Exam P%');
