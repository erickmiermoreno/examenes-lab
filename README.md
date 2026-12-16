# Exámenes AMAT (examenes-lab) — exámenes y práctica por materia

Plataforma de exámenes del Laboratorio AMAT. **En vivo desde el
2026-12-12** en **https://examenes.lab.amat.mx** (VPS propio, puerto
8006, repo privado `examenes-lab`). La tarjeta del portal se ve apagada
para todos mientras no se lance a alumnos; el acceso real lo gobierna
el interruptor `app_examenes` del portal y, dentro de la app, las
materias habilitadas por alumno.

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

## Modelo (desde el 2026-12-12)

- **Materias**: cada materia tiene su propio banco y su configuración
  de modo examen (preguntas/minutos). El alumno ve **todas** las
  materias activas en `/mis-examenes`; las que no tiene habilitadas se
  ven apagadas («Sin acceso — Pregunta cómo desbloquearla», sin enlace)
  y la URL directa devuelve 403. Admin/dueño entran a todas. El admin
  crea/edita/activa/desactiva materias en `/admin` (eliminar solo sin
  preguntas ni intentos) y habilita materias por alumno en
  `/admin/alumnos`. Los códigos de módulo son únicos **por materia**;
  módulos/capítulos/temas se crean en `/admin/catalogos`.
- **Aprobación de reactivos**: cada pregunta entra **pendiente** (CSV o
  manual; el admin puede aprobar directo al importar/crear) y solo las
  **aprobadas** entran a examen/práctica. Sin revisión entre creadores:
  cualquier admin aprueba con vista previa (KaTeX + imágenes) y
  clasificación visibles, individual o en lote («Aprobar todas las
  pendientes del filtro»). Estados viejos `borrador`/`publicada` se
  aceptan en formularios y se traducen a pendiente/aprobada.
- **Imágenes** opcionales en enunciado, cada opción (A–E) y solución:
  PNG/JPEG/GIF/WebP validadas por magic bytes, máx. 5 MB, guardadas en
  la base (`question_images`). El CSV no lleva imágenes. Se sirven en
  `/pregunta/<id>/imagen/<slot>` (admin siempre; alumno solo aprobada +
  materia habilitada) y cada intento guarda su foto
  (`attempt_question_images`, servida solo al dueño del intento o
  admin), así los resultados sobreviven a editar/borrar la pregunta.
- **Modo examen** (`/materia/<id>`): selección aleatoria **sin
  reemplazo** (`SystemRandom`) de las aprobadas de la materia;
  preguntas/minutos de la materia (Exam FM: 30/150). Si hay menos
  aprobadas que las configuradas, usa las que haya y **avisa**. Intento
  persistente en servidor con `expires_at` de servidor: temporizador
  visible con auto-entrega a cero, y al consultar/actuar vencido se
  entrega solo.
- **Modo práctica**: el alumno elige **uno o varios temas**
  (checkboxes por capítulo, con conteo de aprobadas), número de
  preguntas y tiempo **ilimitado o cuenta regresiva** (1–600 min).
  Misma mecánica que el examen y **retroalimentación solo al final**,
  en resultados (decisión de Erick 2026-12-12; se eliminó la
  comprobación inmediata).
- **Mecánica del intento** (ambos modos): una pregunta por vez
  (`?q=posición`), responder/cambiar/**desmarcar** («Desmarcar la
  respuesta», deja en blanco), marcar (flag), navegación
  anterior/siguiente y resumen clicable. Entregar con blancos o
  marcadas pide confirmación (JS y, sin JS, pantalla con `confirm=1`).
  Se puede retomar el intento en curso; el tiempo lo manda el servidor.
  `kind` sigue siendo `simulado`/`practica` por dentro; las etiquetas
  visibles son «Modo examen»/«Modo práctica» y el detalle incluye la
  materia. Las rutas viejas `/simulado/iniciar` y `/practica/iniciar`
  quedan como compatibilidad sobre la materia por defecto.
- **Snapshot por intento**: foto de materia/título/enunciado/opciones/
  clave/solución/clasificación e imágenes; editar o eliminar la
  pregunta no altera históricos (`question_id` queda en NULL).
- **Resultados**: total, correctas, %, desglose por módulo/capítulo/
  tema (banda Bajo <60 / Intermedio 60–<80 / Alto ≥80, muestra pequeña
  <5) y revisión pregunta por pregunta con tu respuesta, la clave, la
  solución y las imágenes. Desde ahí el alumno puede **reportar un
  error** por pregunta; el admin los ve en `/admin/reportes`
  (pendientes primero, enlace a editar, «Marcar atendido»).
  Historial propio; nadie ve intentos ajenos (404), salvo el admin.
- **Acompañamiento (2026-12-14)**: por pregunta, traducción al español
  (`traduccion_enunciado`, `traduccion_opcion_a..e`), 3 hints en orden
  (`hint_1..3`) y solución extendida (`solucion_extendida`), todo
  opcional (NULL = sin cargar; el CSV de 12 columnas no los lleva, se
  cargan por el formulario admin o por script SQL) y con snapshot en
  `attempt_questions` (`snap_*`). Traducción («Traducir al español»,
  inglés primero) e hints («Pedir hint», uno por uno sin saltar, uso
  registrado en `hint_usos`) SOLO en modo práctica: el modo
  examen/simulacro va limpio. La solución extendida («Ver solución
  explicada») y el asesor IA van en resultados, tras entregar, en
  ambos modos. Todo pasa por el interruptor `users.acompanamiento`
  (default True, hoy para todos; panel → alumno para apagarlo: es la
  palanca para restringirlo a paga después; admin/dueño siempre lo
  tienen). Ver `tiene_acompanamiento()` en `app.py`.
- **Asesor IA**: chat por pregunta ya entregada
  (`/intento/<id>/pregunta/<aq>/asesor`) con contexto (enunciado,
  opciones, clave, solución corta/extendida, respuesta del alumno) y
  reglas/notación editables en `/admin/asesor` (setting
  `asesor_ia_reglas`); conversaciones en `asesor_conversaciones` /
  `asesor_mensajes`, revisables en el panel. Llama a un endpoint
  compatible con OpenAI solo si el entorno trae `ASESOR_IA_API_KEY` y
  `ASESOR_IA_MODELO` (`ASESOR_IA_URL` opcional); sin eso la UI dice
  «asesor en preparación» y no inventa respuestas. Máx. 30 preguntas
  del alumno por conversación.
- **Correo de materia habilitada (2026-12-16)**: al habilitar a mano
  una materia a un alumno sin acceso efectivo se le manda una sola
  vez «Ya puedes practicar [materia] en Campus AMAT» vía Resend
  (`RESEND_API_KEY`; remitente avisos@envios.amat.mx, respuestas a
  info@amat.mx, WhatsApp AMAT en la ayuda). Sin clave no se envía y
  la habilitación sigue igual. Exam P abierta por default en
  lanzamiento no genera correo retroactivo.
- **Estadística por reactivo** en lista y detalle admin: veces que
  salió en intentos entregados y % de acierto («—» sin datos).
- **KaTeX**: fórmulas en LaTeX entre `$...$` o `$$...$$` (también
  `\(...\)` y `\[...\]`), renderizadas en el navegador con el CDN
  oficial. El contenido de preguntas **nunca** se marca como HTML
  seguro: Jinja escapa todo y la vista previa en vivo usa
  `textContent` + KaTeX.
- **Importación CSV** (`/admin/importar`): se elige la **materia
  destino**; 12 columnas exactas
  `titulo,enunciado,opcion_a,opcion_b,opcion_c,opcion_d,opcion_e,clave,solucion,modulo,capitulo,tema`.
  Hasta 25 MB, **sin tope de 100 filas**, `utf-8-sig`; módulo/capítulo
  se resuelven dentro de la materia, crea el tema si falta, errores por
  fila sin frenar el lote, duplicados por título+enunciado normalizados
  **dentro de la materia**, estado destino pendiente/aprobada.
  Plantilla descargable con solo encabezados. **Exportación**
  (`/admin/exportar.csv?materia_id=<id>[&estado=...]`): mismas 12
  columnas, UTF-8 con BOM para Excel.
- **Admin alumnos** (`/admin/alumnos`): lista con materias habilitadas,
  intentos y promedio; detalle con toggle de materias, historial con
  enlace a resultados y reportes que ha hecho.
- **Auditoría** (`/admin/movimientos`, recientes primero): materias,
  catálogos, crear/editar/eliminar/aprobar/desaprobar pregunta,
  aprobación en lote (con conteo), importar CSV, acceso a materias,
  atender reportes y dar/quitar administradores.
- Entrada única por el portal (lab.amat.mx) con sesión compartida
  `*.lab.amat.mx` (12 h); guardia por app con clave **`examenes`**
  (`apps["examenes"]`; apagado = 403 salvo dueño/admin y rutas
  necesarias). Login local solo como respaldo de emergencia colapsado;
  `/registro` redirige al portal. Teléfonos en E.164 con el bloque
  canónico de Academia.
- Erick (`ADMIN_EMAIL`) es dueño único: solo él da/quita
  administradores, y es administrador efectivo aunque su `is_admin`
  local sea False.
- Endpoints internos para el portal (`X-Internal-Token`, mismo patrón
  que Academia): `GET /internal/cuenta/resumen` (intentos, entregados,
  respuestas, mejor/promedio puntaje, materias habilitadas, reportes)
  y `POST /internal/cuenta/eliminar` (borra cuenta local + intentos/
  respuestas/imágenes snapshot + materias habilitadas + reportes;
  nunca preguntas ni catálogos; la auditoría se conserva).
- Fechas guardadas en UTC y mostradas en hora de México (CDMX). Diseño
  AMAT: Inter, encabezado blanco con línea roja de 3px, #1A1A1A /
  #F45355 / #F6F6F7. La tabla `settings` ya no configura el examen
  (cada materia trae lo suyo); sus valores viejos solo sirven como
  defaults de materia nueva.

## Datos semilla de prueba

`seed_data.py` trae los catálogos reales (3 módulos, 7 capítulos,
14 outcomes, 72 skills) y las 12 preguntas reales del CSV de ejemplo.
`python seed.py` es **idempotente**: crea la materia **Exam FM (SOA)**
(30 preguntas/150 min) si falta, asigna módulos y preguntas a esa
materia, actualiza catálogos por código y no duplica preguntas. Los
catálogos no son dato de prueba; las 12 preguntas quedan **aprobadas**
pero marcadas `is_test_data=True` (semilla de prueba:
desaprobar/eliminar cuando se cargue el banco real). También crea la
cuenta local del dueño; el alumno de prueba
(`alumno.prueba@amat.mx` / `Prueba123`, con Exam FM habilitada) solo
con `SEED_TEST_STUDENT=1`. Con solo 12 aprobadas, el examen avisa que
trae 12 de 30.

## Migración de producción

`migracion.sql`: pasar del esquema anterior (sin materias, estados
borrador/publicada, `modules.code` único global) al actual. Crea
`materias`, `user_materias`, `question_images`,
`attempt_question_images`, `question_reports`; agrega
`modules.materia_id`, `questions.materia_id`, `attempts.materia_id`,
`attempts.snap_materia`; crea Exam FM (respetando la configuración
vieja de `settings` si existía) y asigna módulos/preguntas/intentos;
convierte estados; deja el único de módulos en `(materia_id, code)`.
Se corre **una vez**, con el servicio detenido. `user_materias` queda
vacía a propósito: el admin habilita Exam FM a cada alumno.

## Correr en local

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python seed.py     # materia + catálogos + 12 preguntas (una vez)
.venv/bin/python app.py      # http://localhost:5000
```

SQLite local (`examenes.db`); en producción PostgreSQL vía
`DATABASE_URL`. `Base.metadata.create_all` corre al arrancar: crea
tablas nuevas, pero no agrega columnas a tablas existentes (para eso
está `migracion.sql`).

## Configuración

Variables de entorno (ver `.env.example`; nunca en git): `DATABASE_URL`,
`SECRET_KEY` (la misma del portal y las demás apps de lab.amat.mx),
`SESSION_COOKIE_DOMAIN=.lab.amat.mx`, `SESSION_COOKIE_SECURE=true`,
`ADMIN_EMAIL`, `ASESOR_IA_API_KEY` / `ASESOR_IA_MODELO` / `ASESOR_IA_URL` (opcionales,
asesor IA; sin ellas queda «en preparación»), `RESEND_API_KEY` (opcional,
correo de materia habilitada; sin ella no se envía), `INTERNAL_DELETE_TOKEN`
(el mismo del portal, para
`/internal/cuenta/*`), `PORT` (opcional, default 5000 en local).

## Pruebas

```bash
python -m pytest tests/ -v
```

## Despliegue

En vivo en el VPS (DigitalOcean `amat-lab`, servicio `amat-examenes`,
puerto 8006, Nginx + Let's Encrypt para examenes.lab.amat.mx).
Desplegar = sincronizar archivos al VPS por rsync, `chmod 644`,
reiniciar el servicio y verificar 200; el push a GitHub es respaldo
(snapshot), no despliega. `render.yaml` queda solo como referencia
alternativa (Render ya no es el destino; plan `basic-256mb` para bases
nuevas).


## Sesión única (validación contra el portal)

La sesión compartida del portal trae `session_token` y `session_exempt`.
En cada petición con `central_id` y sin exención (dueño, administrativos
aprobados vía `session_exempt`, o admin local de esta app), el
`before_request` de vinculación SSO valida el token contra
`GET {PORTAL_INTERNAL_URL}/internal/sesion/validar` (env
`PORTAL_INTERNAL_URL`, default `http://127.0.0.1:8001`; header
`X-Internal-Token` con `INTERNAL_DELETE_TOKEN`), con caché en memoria
de 20 s por (central_id, hash del token) y timeout de 1.5 s. Si el
portal responde `valid=false` (se inició sesión en otro dispositivo),
se limpia la sesión, se avisa «Tu sesión se cerró porque iniciaste
sesión en otro dispositivo» y se redirige a https://lab.amat.mx/login
(en `/login` local solo se limpia y se deja ver el formulario;
`/salud`, `/static` e `/internal/*` nunca se bloquean). **Fail-open:**
si el portal no responde (red, timeout, 5xx, 403), la petición pasa;
una caída del portal no tumba la app y el candado se reanuda al volver.
El login local queda de emergencia solo para admin/dueño locales: un
alumno ya vinculado al portal (`central_id`) es rechazado y mandado a
lab.amat.mx. Pruebas: `tests/test_sesion_unica.py`.
