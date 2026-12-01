"""Pruebas del Agente de Capacidad y Cuellos de Botella (174578).

Ejecutar desde la raíz del repositorio:
    python -m pytest Rutas/174578-IARutas -v

La prueba de Neo4j solo corre si existe la variable NEO4J_URI.
"""
import copy
import importlib.util
import json
import os
import sys
from datetime import date
from pathlib import Path

import pytest

AQUI = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("agente_174578", AQUI / "agente_capacidad_174578.py")
ag = importlib.util.module_from_spec(_spec)
sys.modules["agente_174578"] = ag
_spec.loader.exec_module(ag)

DATOS = json.loads((AQUI / "datos_rutas_174578.json").read_text(encoding="utf-8"))


def correr(datos=None):
    datos = datos or copy.deepcopy(DATOS)
    filas, centros = ag.leer_local(datos)
    return ag.ejecutar(datos, filas, centros)


def por_centro(tabla):
    return {c["centro"]: c for c in tabla}


# --- Fechas ---------------------------------------------------------------
def test_dias_habiles_semana_completa():
    assert ag.dias_habiles(date(2026, 12, 7), date(2026, 12, 11)) == 5


def test_dias_habiles_excluye_fin_de_semana():
    assert ag.dias_habiles(date(2026, 12, 11), date(2026, 12, 14)) == 2


def test_sumar_dias_habiles_salta_fin_de_semana():
    assert ag.sumar_dias_habiles(date(2026, 12, 11), 2) == date(2026, 12, 14)


# --- Sistema experto: clasificación ----------------------------------------
@pytest.mark.parametrize("util,estado", [
    (123.5, "CRITICO"), (100.0, "ALERTA"), (85.0, "ALERTA"),
    (84.9, "OK"), (40.0, "OK"), (39.9, "SUBUTILIZADO"),
])
def test_clasificar(util, estado):
    assert ag.clasificar(util, DATOS["umbrales"]) == estado


# --- Carga por centro -----------------------------------------------------
def test_ignora_ordenes_canceladas():
    filas, _ = ag.leer_local(DATOS)
    assert "OP-104" not in {f["folio"] for f in filas}


def test_carga_inicial_ensamble():
    # OP-101: 15 + 90*20 = 1815 min; OP-102: 10 + 45*15 = 685; OP-103: 15 + 90*5 = 465
    ens = por_centro(correr()["carga_inicial"])["CT-ENS-01"]
    assert ens["carga_horas"] == round((1815 + 685 + 465) / 60, 2)
    assert ens["capacidad_horas"] == 40.0
    assert ens["estado"] == "CRITICO"


def test_cuello_de_botella_es_ensamble():
    r = correr()
    r1 = [a for a in r["acciones"] if a["regla"] == "R1"][0]
    assert r1["objetivo"] == "CT-ENS-01"


# --- Planeación: reasignación ---------------------------------------------
def test_reasigna_orden_planificada_al_alterno():
    r = correr()
    assert len(r["reasignaciones"]) == 1
    m = r["reasignaciones"][0]
    assert (m["folio"], m["de"], m["a"], m["aprobacion"]) == ("OP-102", "CT-ENS-01", "CT-ENS-02", "AUTOMATICA")


def test_plan_propuesto_quita_la_sobrecarga():
    final = por_centro(correr()["carga_propuesta"])
    assert all(c["estado"] != "CRITICO" for c in final.values())
    assert final["CT-ENS-02"]["carga_horas"] <= final["CT-ENS-02"]["capacidad_horas"]


def test_orden_liberada_requiere_aprobacion():
    datos = copy.deepcopy(DATOS)
    for o in datos["ordenes_produccion"]:
        if o["folio"] in ("OP-102", "OP-103"):
            o["estatus"] = "LIBERADA"
    m = correr(datos)["reasignaciones"][0]
    assert m["aprobacion"] == "REQUIERE_APROBACION_JEFE_PRODUCCION"


def test_sin_alterno_escala_horas_extra():
    datos = copy.deepcopy(DATOS)
    datos["alternos"] = []
    r = correr(datos)
    esc = [a for a in r["acciones"] if a["regla"] == "R5"]
    assert esc and esc[0]["objetivo"] == "CT-ENS-01"
    assert esc[0]["responsable"] == "JEFE_PRODUCCION"


def test_sin_sobrecarga_no_reasigna():
    datos = copy.deepcopy(DATOS)
    datos["ordenes_produccion"] = [o for o in datos["ordenes_produccion"] if o["folio"] == "OP-101"]
    assert correr(datos)["reasignaciones"] == []


# --- Horizonte de las órdenes ---------------------------------------------
def test_tiempo_flujo_op101():
    # primera unidad: 105/480 + 70/480 + 70/330; ritmo: 90/480 por unidad extra
    esperado = round(105 / 480 + 70 / 480 + 70 / 330 + 19 * (90 / 480), 2)
    o = {x["folio"]: x for x in correr()["ordenes"]}["OP-101"]
    assert o["tiempo_flujo_dias"] == esperado
    assert o["cumple_horizonte"]


def test_orden_fuera_de_horizonte_se_escala():
    r = correr()
    op103 = {x["folio"]: x for x in r["ordenes"]}["OP-103"]
    assert not op103["cumple_horizonte"]
    assert op103["fecha_fin_sugerida"] == "2026-12-11"
    esc = [a for a in r["acciones"] if a["regla"] == "R8"]
    assert [a["objetivo"] for a in esc] == ["OP-103"]


def test_dias_espera_alargan_el_flujo():
    datos = copy.deepcopy(DATOS)
    datos["hojas_ruta"][0]["operaciones"][2]["dias_espera"] = 1
    antes = {x["folio"]: x for x in correr()["ordenes"]}["OP-101"]["tiempo_flujo_dias"]
    despues = {x["folio"]: x for x in correr(datos)["ordenes"]}["OP-101"]["tiempo_flujo_dias"]
    assert round(despues - antes, 2) == 1.0


# --- Evidencias -----------------------------------------------------------
def test_main_genera_evidencias(tmp_path):
    assert ag.main(["--modo", "local", "--salida", str(tmp_path)]) == 0
    assert (tmp_path / "resultado_174578.json").exists()
    assert "Cuello de botella" in (tmp_path / "reporte_174578.md").read_text(encoding="utf-8")


# --- Neo4j: el grafo debe dar exactamente lo mismo que el modo local ------
@pytest.mark.skipif(not os.getenv("NEO4J_URI"), reason="Sin NEO4J_URI")
def test_neo4j_coincide_con_local():
    driver = ag.conectar_neo4j()
    try:
        ag.cargar_grafo(driver, DATOS)
        filas_n, centros_n = ag.leer_de_neo4j(driver)
        with driver.session() as s:
            siguientes = s.run("MATCH (:Operacion {modulo:$m})-[r:SIGUIENTE]->() RETURN count(r) AS n",
                               m=ag.MODULO).single()["n"]
    finally:
        driver.close()
    filas_l, centros_l = ag.leer_local(DATOS)
    r_n = ag.ejecutar(DATOS, filas_n, centros_n)
    r_l = ag.ejecutar(DATOS, filas_l, centros_l)
    for clave in ("carga_inicial", "reasignaciones", "carga_propuesta", "ordenes", "acciones"):
        assert r_n[clave] == r_l[clave], clave
    assert siguientes == 3   # Gaming PC: 1->2->3, Office PC: 1->2
