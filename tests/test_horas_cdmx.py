"""Auditoría de horas 2026-12-16: sin doble conversión CDMX/UTC."""
import os, sys
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
os.environ.setdefault("DATABASE_URL", "sqlite:////tmp/test-horas-examenes-lab.db")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app as appmod  # noqa

CDMX = ZoneInfo("America/Mexico_City")
# 19:28 CDMX del 16 = 01:28 UTC del 17.
INSTANTE_CDMX = datetime(2026, 12, 16, 19, 28, 30, tzinfo=CDMX)
INSTANTE_UTC = datetime(2026, 12, 17, 1, 28, 30, tzinfo=timezone.utc)

def test_naive_convierte_antes_de_quitar_zona():
    if hasattr(appmod, "_naive"):
        assert appmod._naive(INSTANTE_CDMX) == INSTANTE_UTC.replace(tzinfo=None)
        assert appmod._naive(INSTANTE_UTC.replace(tzinfo=None)) == INSTANTE_UTC.replace(tzinfo=None)

def test_aware_y_formato_cdmx():
    if hasattr(appmod, "_aware"):
        assert appmod._aware(INSTANTE_CDMX) == INSTANTE_UTC
    if hasattr(appmod, "to_cdmx"):
        assert appmod.to_cdmx(INSTANTE_UTC) == INSTANTE_CDMX
        assert appmod.to_cdmx(INSTANTE_UTC.replace(tzinfo=None)) == INSTANTE_CDMX
    if hasattr(appmod, "formatear_fecha_cdmx"):
        assert appmod.formatear_fecha_cdmx(INSTANTE_UTC) == "16/12/2026 19:28:30"
        assert appmod.formatear_fecha_cdmx(INSTANTE_CDMX) == "16/12/2026 19:28:30"
