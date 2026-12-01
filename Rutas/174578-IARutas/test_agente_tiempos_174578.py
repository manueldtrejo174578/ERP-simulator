"""Pruebas del Agente de Desviación de Tiempos Reales vs Estándar (174578).

Unitarias: siempre corren (modo local, sin base de datos).
Integración: corren si existe NEO4J_URI (en GitHub Actions hay un servicio Neo4j).
"""
import copy
import json
import os
import sys
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI))

import agente_tiempos_174578 as ag  # noqa: E402

DATOS = json.loads((AQUI / "datos_tiempos_174578.json").read_text(encoding="utf-8"))
P = DATOS["parametros"]


@pytest.fixture(scope="module")
def local():
    return ag.ejecutar(copy.deepcopy(DATOS), modo="local")


def _op(res, oid):
    return next(o for o in res["operaciones"] if o["operacion"] == oid)


def _est(**kw):
    base = dict(operacion="R-v1-1", hoja_ruta="R", version=1, secuencia=1, etapa="E", centro="C",
                costo_hora=100.0, std_prep_min=10.0, std_ejec_min=20.0, n_reportes=5, n_validos=5,
                real_ejec_media=20.0, real_ejec_mediana=20.0, cv=0.05, proporcion_arriba=0.5,
                proporcion_abajo=0.5, real_prep_mediana=10.0, piezas_validas=50)
    base.update(kw)
    return ag.EstadisticaOperacion(**base)


# --------------------------- lectura ISA-95 -------------------------------
def test_aplanar_reportes_isa95():
    filas = ag.aplanar_reportes(DATOS["reportes_isa95"])
    assert len(filas) == 28                      # 6x3 + 4x2 + 1x2 segmentos
    f = next(x for x in filas if x["folio"] == "OP-201" and x["secuencia"] == 1)
    # 24 min de preparación + round(10 * 30 * 1.03) = 309 min de ejecución
    assert f["prep_real_min"] == 24 and f["ejec_real_min"] == 309 and f["cantidad"] == 10


def test_ignora_segmentos_no_completados():
    r = copy.deepcopy(DATOS["reportes_isa95"][0])
    r["OperationsResponse"]["SegmentResponse"][0]["State"] = "Aborted"
    assert len(ag.aplanar_reportes([r])) == 2


# --------------------------- estadística ----------------------------------
def test_reporte_anomalo_se_excluye(local):
    o = _op(local, "RUTA-GAMING-PC-v1-1")
    assert o["n_reportes"] == 6 and o["n_validos"] == 5
    assert [a["folio"] for a in o["anomalias"]] == ["OP-204"]
    assert abs(o["desviacion_pct"]) <= P["tolerancia_pct"]


def test_impacto_costo_signo(local):
    assert _op(local, "RUTA-GAMING-PC-v1-3")["impacto_costo"] > 0     # más lento: sobrecosto
    assert _op(local, "RUTA-GAMING-PC-v1-2")["impacto_costo"] < 0     # más rápido: ahorro


# --------------------------- reglas individuales --------------------------
def test_r01_datos_insuficientes():
    h = ag.inferir(_est(n_validos=1, n_reportes=1, real_ejec_media=30, real_ejec_mediana=30), P)
    assert h["traza"] == ["R01"] and not h["cambios"]


def test_r03_inestable_bloquea_cambio():
    h = ag.inferir(_est(cv=0.40, real_ejec_media=26, real_ejec_mediana=26, proporcion_arriba=1.0), P)
    assert "R03" in h["traza"] and "R04" not in h["traza"] and not h["cambios"]


def test_r04_lenta_propone_mediana_redondeada():
    h = ag.inferir(_est(real_ejec_media=23.1, real_ejec_mediana=22.8, proporcion_arriba=1.0), P)
    assert "R04" in h["traza"]
    assert h["cambios"][0]["propuesto"] == 23.0


def test_r04_no_dispara_si_no_es_sistematica():
    h = ag.inferir(_est(real_ejec_media=23.1, real_ejec_mediana=20.5, proporcion_arriba=0.4), P)
    assert "R04" not in h["traza"]


def test_r05_rapida():
    h = ag.inferir(_est(real_ejec_media=16.0, real_ejec_mediana=16.1, proporcion_abajo=1.0), P)
    assert "R05" in h["traza"] and h["cambios"][0]["propuesto"] == 16.0


def test_r07_confirma_estandar():
    h = ag.inferir(_est(real_ejec_media=20.8), P)
    assert h["traza"] == ["R07"]


def test_r08_niveles_de_aprobacion():
    auto = ag.inferir(_est(real_ejec_media=22.4, real_ejec_mediana=22.5, proporcion_arriba=1.0), P)
    ing = ag.inferir(_est(real_ejec_media=25.0, real_ejec_mediana=25.0, proporcion_arriba=1.0), P)
    jefe = ag.inferir(_est(real_ejec_media=30.0, real_ejec_mediana=30.0, proporcion_arriba=1.0), P)
    assert (auto["aprobador"], ing["aprobador"], jefe["aprobador"]) == (ag.AGENTE, ag.ING, ag.JEFE)


def test_r09_impacto_costo():
    h = ag.inferir(_est(real_ejec_media=30.0, real_ejec_mediana=30.0, proporcion_arriba=1.0,
                        piezas_validas=200), P)
    assert "R09" in h["traza"]


def test_prioridad_ordena_la_traza():
    h = ag.inferir(_est(real_ejec_media=30.0, real_ejec_mediana=30.0, proporcion_arriba=1.0,
                        real_prep_mediana=20.0, piezas_validas=200), P)
    assert h["traza"] == ["R04", "R06", "R08", "R09"]


# --------------------------- escenario completo ---------------------------
def test_escenario_reglas_por_operacion(local):
    esperado = {
        "RUTA-GAMING-PC-v1-1": ["R02", "R06", "R07", "R08"],
        "RUTA-GAMING-PC-v1-2": ["R05", "R08"],
        "RUTA-GAMING-PC-v1-3": ["R04", "R08", "R09"],
        "RUTA-OFFICE-PC-v1-1": ["R03"],
        "RUTA-OFFICE-PC-v1-2": ["R04", "R08"],
        "RUTA-WORKSTATION-v1-1": ["R01"],
        "RUTA-WORKSTATION-v1-2": ["R01"],
    }
    assert {o["operacion"]: o["reglas_disparadas"] for o in local["operaciones"]} == esperado


def test_planificador_propone_nueva_version(local):
    props = {p["hoja_ruta"]: p for p in local["propuestas_version"]}
    assert set(props) == {"RUTA-GAMING-PC", "RUTA-OFFICE-PC"}       # inestable/insuficiente no
    g = props["RUTA-GAMING-PC"]
    assert g["version_propuesta"] == 2 and g["estatus"] == "BORRADOR"
    assert g["aprobador_requerido"] == ag.JEFE                       # el mayor nivel manda
    # Total Run Time lote 10: (15+300)+(10+200)+(10+250)=785 -> (25+300)+(10+160)+(10+340)=845
    assert (g["total_run_time_actual"], g["total_run_time_propuesto"]) == (785.0, 845.0)
    assert props["RUTA-OFFICE-PC"]["aprobador_requerido"] == ag.AGENTE
    # RN-12: quien crea no es quien aprueba cuando se requiere aprobación humana
    assert g["creado_por"] != g["aprobador_requerido"]


def test_plan_de_acciones_ordenado(local):
    plan = local["plan_acciones"]
    assert plan[0].startswith("Revisar 1 reporte")
    assert "RUTA-OFFICE-PC-v1-1" in plan[1]
    assert "RUTA-GAMING-PC v2" in plan[2]


def test_cli_genera_evidencias(tmp_path):
    assert ag.main(["--modo", "local", "--salida", str(tmp_path)]) == 0
    assert (tmp_path / "reporte_174578_local.md").exists()
    res = json.loads((tmp_path / "resultado_174578_local.json").read_text(encoding="utf-8"))
    assert res["resumen"]["ESCALAMIENTO"] >= 1


# --------------------------- integración con Neo4j ------------------------
neo4j = pytest.mark.skipif(not os.getenv("NEO4J_URI"), reason="Requiere NEO4J_URI")


@pytest.fixture(scope="module")
def con_neo4j():
    fuente = ag.FuenteNeo4j(os.environ["NEO4J_URI"], os.getenv("NEO4J_USERNAME", "neo4j"),
                            os.environ["NEO4J_PASSWORD"])
    res = ag.ejecutar(copy.deepcopy(DATOS), modo="neo4j", fuente=fuente)
    yield fuente, res
    fuente.cerrar()


@neo4j
def test_neo4j_igual_a_calculo_local(con_neo4j, local):
    _, res = con_neo4j
    campos = ["operacion", "n_reportes", "n_validos", "real_ejec_media", "real_ejec_mediana", "cv",
              "real_prep_mediana", "impacto_costo", "reglas_disparadas", "aprobador"]
    a = [{k: o[k] for k in campos} for o in res["operaciones"]]
    b = [{k: o[k] for k in campos} for o in local["operaciones"]]
    assert a == b
    assert res["propuestas_version"] == local["propuestas_version"]


@neo4j
def test_neo4j_guarda_decisiones_y_propuestas(con_neo4j):
    fuente, res = con_neo4j
    conteo = fuente.contar()
    assert conteo["DecisionTiempo"] == len(res["acciones"])
    assert conteo["PropuestaVersion"] == 2
    assert conteo["ReporteEjecucion"] == 28


@neo4j
def test_neo4j_carga_idempotente(con_neo4j):
    fuente, _ = con_neo4j
    ag.ejecutar(copy.deepcopy(DATOS), modo="neo4j", fuente=fuente)
    conteo = fuente.contar()
    assert conteo["Operacion"] == 7 and conteo["PropuestaVersion"] == 2
