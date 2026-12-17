from pathlib import Path

BASE = Path(__file__).resolve().parents[1] / "templates" / "base.html"


def test_listas_largas_con_scroll_y_buscador_alumnos():
    html = BASE.read_text(encoding="utf-8")
    assert ".lista-scroll{max-height:min(58vh,520px);overflow:auto" in html
    assert "Buscar alumno por nombre, correo o clave" in html
    assert 'select[name="user_id"],select[name="alumno"]' in html
    assert "tabla.rows.length>9" in html
