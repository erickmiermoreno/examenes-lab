# Exámenes AMAT (examenes-lab) — simuladores y práctica SOA

Simulador de exámenes SOA (piloto: Exam FM) y práctica por capítulo/tema
del Laboratorio AMAT. **Construido en local el 2026-12-11; todavía NO
está desplegado** (sin repo, sin DNS, sin servicio en el VPS). Destino
previsto: **examenes.lab.amat.mx**.

## Origen: rescate híbrido

Auditoría previa: `~/workspace/proactivity/auditoria-simulador-soa.md`
(repo `erickmiermoreno/amat-exam-platform`, solo lectura). Veredicto
**híbrido — rescatar datos y modelo, rehacer la aplicación**:

- Se rescataron: el modelo módulo → capítulo → tema (+ outcomes/skills),
  el formato CSV de 12 columnas, los catálogos curados (3 módulos,
  7 capítulos, 14 outcomes, 72 skills) y las 12 preguntas reales del CSV
  de ejemplo, las bandas de resultados (Bajo <60%, Intermedio 60–<80%,
  Alto ≥80%, muestra pequeña <5) y la idea de muestreo aleatorio seguro.
- Se rehizo en Flask + PostgreSQL + SSO siguiendo el molde exacto de
  Academia (sin Node ni Supabase), incluyendo lo que el original no
  tenía: el simulador del alumno con temporizador, marcar preguntas,
  dejar en blanco, resumen de avance, resultados por tema y render
  LaTeX con KaTeX.
- Pendiente de datos: la matriz Excel de 461 reactivos clasificados
  sigue fuera del repo; cuando Erick la pase se audita (enunciado,
  opciones, clave, solución, clasificación) y se carga por el CSV de
  esta app en un solo archivo.

## Reglas

- **Banco clasificado**: cada pregunta lleva módulo/capítulo/tema, clave
  A–E, solución, estado `borrador`/`publicada`, dificultad opcional y
  outcome/skill opcionales. Solo las **publicadas** entran a simulados
  y prácticas.
- **Simulado FM**: selección aleatoria **sin reemplazo** (`SystemRandom`)
  de las publicadas; por defecto **30 preguntas / 150 minutos**,
  configurable por el admin en `/admin` (tabla `settings`). Si hay menos
  publicadas que las configuradas, usa las que haya y **avisa** antes y
  en el examen. El intento es persistente en servidor con `expires_at`
  de servidor: temporizador visible con auto-entrega al llegar a cero, y
  al consultar/actuar sobre un intento vencido se entrega solo. Una
  pregunta por vez (`?q=posición`), responder/cambiar/dejar en blanco,
  marcar (flag), navegación anterior/siguiente y resumen clicable
  (contestadas/marcadas/blanco). Entregar con blancos o marcadas pide
  confirmación (JS y, sin JS, pantalla de confirmación con `confirm=1`).
  Se puede retomar el mismo intento en curso; el tiempo lo manda el
  servidor, no el navegador.
- **Práctica** por capítulo o tema, sin temporizador, con número de
  preguntas validado contra las publicadas disponibles.
  **Retroalimentación inmediata (decisión documentada)**: al comprobar
  una pregunta, esa respuesta **se bloquea** y se muestra
  correcta/incorrecta con la solución; puede seguir navegando a las
  demás. Terminar con preguntas sin comprobar pide confirmación.
- **Snapshot por intento**: cada intento guarda foto de
  título/enunciado/opciones/clave/solución/módulo/capítulo/tema, así los
  resultados sobreviven a que la pregunta se edite o se elimine
  (`question_id` queda en NULL).
- **Resultados**: total, correctas, %, desglose por módulo/capítulo/tema
  (correctas/total, %, banda Bajo <60 / Intermedio 60–<80 / Alto ≥80,
  aviso de muestra pequeña con menos de 5) y revisión pregunta por
  pregunta con tu respuesta, la clave y la solución. Historial propio;
  nadie ve intentos ajenos (404), salvo el admin en `/admin/intentos`.
- **KaTeX**: fórmulas en LaTeX entre `$...$` o `$$...$$` (también
  `\(...\)` y `\[...\]`), renderizadas en el navegador con el CDN
  oficial de KaTeX + auto-render. El contenido de preguntas **nunca** se
  marca como HTML seguro: Jinja escapa todo (el HTML crudo se ve como
  texto) y la vista previa en vivo del admin usa `textContent` + KaTeX.
- **Importación CSV** (`/admin/importar`): 12 columnas exactas
  `titulo,enunciado,opcion_a,opcion_b,opcion_c,opcion_d,opcion_e,clave,solucion,modulo,capitulo,tema`.
  Acepta archivos grandes (hasta 25 MB, **sin tope de 100 filas**),
  `utf-8-sig`, valida encabezados/fila/campos/clave y que
  módulo/capítulo existan, crea el tema si falta, reporta errores por
  fila sin frenar el lote, detecta duplicados por título+enunciado
  normalizados contra la BD y dentro del lote, y deja elegir el estado
  destino (publicada/borrador). Plantilla descargable con solo los
  encabezados.
- **Auditoría** (`/admin/movimientos`, recientes primero): crear/editar/
  eliminar/publicar/despublicar pregunta, importar CSV, ajustes del
  simulado y dar/quitar administradores.
- Entrada única por el portal (lab.amat.mx) con sesión compartida
  `*.lab.amat.mx` (12 h); guardia por app con clave **`examenes`**
  (`apps["examenes"]` en la sesión; apagado = 403 salvo dueño/admin y
  rutas necesarias: login/registro/salir/salud/static/internos). Login
  local solo como respaldo de emergencia colapsado; `/registro` redirige
  al portal. Teléfonos en E.164 con el bloque canónico de Academia.
- Erick (`ADMIN_EMAIL`) es dueño único: solo él da/quita
  administradores, y es administrador efectivo aunque su `is_admin`
  local sea False.
- Endpoints internos para el portal (`X-Internal-Token`, mismo patrón
  que Academia): `GET /internal/cuenta/resumen` (intentos, entregados,
  respuestas, mejor/promedio puntaje) y `POST /internal/cuenta/eliminar`
  (borra cuenta local + intentos/respuestas; nunca preguntas ni
  catálogos; la auditoría se conserva).
- Fechas guardadas en UTC y mostradas en hora de México (CDMX). Diseño
  AMAT: Inter, encabezado blanco con línea roja de 3px, #1A1A1A /
  #F45355 / #F6F6F7.

## Datos semilla de prueba

`seed_data.py` trae los catálogos reales (3 módulos, 7 capítulos,
14 outcomes, 72 skills) y las 12 preguntas reales del CSV de ejemplo del
repo original. `python seed.py` es **idempotente**: actualiza catálogos
por código y no duplica preguntas. Los catálogos no son dato de prueba;
las 12 preguntas quedan **publicadas** pero marcadas
`is_test_data=True` (semilla de prueba: despublicar/eliminar cuando se
cargue el banco real). También crea la cuenta local del dueño y un
alumno de prueba (`alumno.prueba@amat.mx` / `Prueba123`), como en
Academia. Con solo 12 publicadas, el simulado avisa que trae 12 de 30.

## Correr en local

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python seed.py     # catálogos + 12 preguntas semilla (una vez)
.venv/bin/python app.py      # http://localhost:5000
```

SQLite local (`examenes.db`); en producción PostgreSQL vía
`DATABASE_URL`. `Base.metadata.create_all` corre al arrancar: crea
tablas nuevas, pero no agrega columnas a tablas existentes.

## Configuración

Variables de entorno (ver `.env.example`; nunca en git): `DATABASE_URL`,
`SECRET_KEY` (la misma del portal y las demás apps de lab.amat.mx),
`SESSION_COOKIE_DOMAIN=.lab.amat.mx`, `SESSION_COOKIE_SECURE=true`,
`ADMIN_EMAIL`, `INTERNAL_DELETE_TOKEN` (el mismo del portal, para
`/internal/cuenta/*`), `PORT` (opcional, default 5000 en local).

## Pruebas

```bash
python -m pytest tests/ -v
```

## Despliegue (pendiente, no hacer sin aprobación de Erick)

1. Crear el repo nuevo (p. ej. `examenes-lab`) y subir este directorio.
2. VPS: base PostgreSQL y usuario propios, servicio systemd sugerido en
   el **puerto 8006** (8001–8004 las primeras apps, 8005 Academia),
   Nginx + HTTPS para **examenes.lab.amat.mx**, variables en
   `/etc/amat/*.env`, `chmod 644` a los archivos sincronizados antes de
   reiniciar (lección de despliegue al VPS).
3. DNS: registro A `examenes.lab` → IP del VPS en Wix.
4. Portal: la tarjeta ya tiene el interruptor `app_examenes`; verificar
   que la sesión ponga `apps["examenes"]` y que la tarjeta enlace a
   https://examenes.lab.amat.mx.
5. Correr `python seed.py` **una sola vez** a mano al crear la base
   (nunca en el startCommand), verificar login SSO/guardia y cargar el
   banco real por CSV cuando esté auditada la matriz de 461.
6. `render.yaml` queda solo como referencia alternativa (Render ya no
   es el destino; plan `basic-256mb` para bases nuevas).
