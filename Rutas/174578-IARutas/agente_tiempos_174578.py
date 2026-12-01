"""Agente de Desviación de Tiempos Reales vs Estándar en Hojas de Ruta (174578).

Módulo Rutas del ERP-simulator (TechAssembly S.A.).

Problema: los tiempos estándar de una hoja de ruta (tiempo_preparacion_min y
tiempo_ejecucion_min en Rutas/Scheme.sql) se capturan una vez y nadie los
compara contra lo que la planta realmente tarda. Si el estándar está mal, el
Total Run Time, las fechas, la capacidad y el costo planificado de todas las
órdenes futuras también lo están.

Qué hace el agente:
  1. Carga en Neo4j un Knowledge Graph con hojas de ruta, operaciones, centros
     de trabajo, órdenes de producción y los reportes reales de planta
     (ISA-95 OperationsResponse / SegmentResponse).
  2. Con Cypher calcula, por operación, el tiempo real por pieza, la
     desviación contra el estándar, la variabilidad y el impacto en costo, y
     separa los reportes anómalos (paros o errores de captura).
  3. Un sistema experto con encadenamiento hacia adelante (reglas R01 a R09
     con prioridad) decide si el estándar se confirma, se ajusta o si el
     proceso es inestable, y qué nivel de aprobación necesita el cambio.
  4. Un planificador arma la propuesta de nueva versión de cada hoja de ruta
     (versión + 1 en BORRADOR, RN-13) con los tiempos corregidos, el nuevo
     Total Run Time y el plan de acciones ordenado.
  5. Deja evidencia en JSON, Markdown y nodos :DecisionTiempo y
     :PropuestaVersion dentro de Neo4j.

Modos:
  --modo neo4j  usa Neo4j (NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD)
  --modo local  calcula lo mismo en Python sin base de datos
  --modo auto   Neo4j si existe NEO4J_URI; si no, local (por defecto)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

AQUI = Path(__file__).resolve().parent
DATOS_POR_DEFECTO = AQUI / "datos_tiempos_174578.json"
SALIDA_POR_DEFECTO = AQUI / "evidencias"

MODULO = "RUTAS_TIEMPOS_174578"   # etiqueta para no tocar datos de otros equipos
AGENTE = "AGENTE_TIEMPOS_174578"
# Roles definidos en Rutas/Scheme.sql
ING = "INGENIERO_PROCESOS"
JEFE = "JEFE_PRODUCCION"
PLANEADOR = "PLANEADOR"


# ---------------------------------------------------------------------------
# Lectura de reportes ISA-95
# ---------------------------------------------------------------------------
def _ts(valor: str) -> datetime:
    return datetime.fromisoformat(valor.replace("Z", "+00:00"))


def aplanar_reportes(reportes: list[dict]) -> list[dict]:
    """Convierte cada SegmentResponse en una fila: orden, secuencia, minutos reales.

    Minutos de ejecución real = (fin - inicio) - preparación reportada en
    SegmentData 'SetupTimeMin'. Cantidad = MaterialProducedActual.
    """
    filas = []
    for r in reportes:
        resp = r["OperationsResponse"]
        if resp.get("ResponseState") != "Completed":
            continue
        cantidad = float(resp["MaterialProducedActual"][0]["Quantity"]["Value"])
        for seg in resp["SegmentResponse"]:
            if seg.get("State") != "Completed":
                continue
            total = (_ts(seg["ActualEndTime"]) - _ts(seg["ActualStartTime"])).total_seconds() / 60
            prep = 0.0
            for dato in seg.get("SegmentData", []):
                if dato["ID"] == "SetupTimeMin":
                    prep = float(dato["Value"]["ValueString"])
            filas.append({
                "id": f"{resp['ID']}-{seg['Sequence']}",
                "folio": resp["OperationsRequestID"],
                "hoja_ruta": resp["OperationsDefinitionID"],
                "secuencia": int(seg["Sequence"]),
                "centro_real": (seg.get("EquipmentActual") or [{}])[0].get("EquipmentID"),
                "cantidad": cantidad,
                "prep_real_min": prep,
                "ejec_real_min": round(total - prep, 2),
                "fecha": seg["ActualStartTime"][:10],
            })
    return filas


# ---------------------------------------------------------------------------
# Estructuras
# ---------------------------------------------------------------------------
@dataclass
class EstadisticaOperacion:
    """Hechos que el sistema experto usa para una operación de una hoja de ruta."""
    operacion: str           # RUTA-v1-2
    hoja_ruta: str
    version: int
    secuencia: int
    etapa: str
    centro: str
    costo_hora: float
    std_prep_min: float
    std_ejec_min: float      # minutos por pieza
    n_reportes: int
    n_validos: int
    anomalias: list[dict] = field(default_factory=list)
    real_ejec_media: float = 0.0     # min por pieza (solo reportes válidos)
    real_ejec_mediana: float = 0.0
    cv: float = 0.0                  # coeficiente de variación
    proporcion_arriba: float = 0.0   # reportes válidos más lentos que el estándar
    proporcion_abajo: float = 0.0
    real_prep_mediana: float = 0.0
    piezas_validas: float = 0.0

    @property
    def desviacion_pct(self) -> float:
        if not self.n_validos:
            return 0.0
        return round(100 * (self.real_ejec_media - self.std_ejec_min) / self.std_ejec_min, 1)

    @property
    def desviacion_prep_pct(self) -> float:
        if not self.n_validos or not self.std_prep_min:
            return 0.0
        return round(100 * (self.real_prep_mediana - self.std_prep_min) / self.std_prep_min, 1)

    @property
    def impacto_costo(self) -> float:
        """Costo de las horas reales por encima (+) o por debajo (-) del estándar."""
        minutos = (self.real_ejec_media - self.std_ejec_min) * self.piezas_validas
        return round(minutos / 60 * self.costo_hora, 2)


@dataclass
class Accion:
    tipo: str          # ALERTA | RECOMENDACION | APROBACION | ESCALAMIENTO | INFO
    severidad: str     # CRITICO | ALTA | MEDIA | INFO
    operacion: str
    mensaje: str
    regla: str
    responsable: str = ""


def _redondear_medio(x: float) -> float:
    return math.floor(x * 2 + 0.5) / 2


def calcular_estadisticas(datos: dict, filas: list[dict]) -> list[EstadisticaOperacion]:
    """Cálculo de referencia en Python (el mismo que hace Cypher en Neo4j)."""
    p = datos["parametros"]
    costo = {c["codigo"]: float(c["costo_hora"]) for c in datos["centros_trabajo"]}
    resultado = []
    for h in datos["hojas_ruta"]:
        for op in h["operaciones"]:
            oid = f"{h['numero']}-v{h['version']}-{op['secuencia']}"
            std_e = float(op["tiempo_ejecucion_min"])
            mias = [f for f in filas if f["hoja_ruta"] == h["numero"] and f["secuencia"] == op["secuencia"]]
            est = EstadisticaOperacion(
                operacion=oid, hoja_ruta=h["numero"], version=h["version"],
                secuencia=op["secuencia"], etapa=op["etapa"], centro=op["centro_trabajo"],
                costo_hora=costo[op["centro_trabajo"]],
                std_prep_min=float(op["tiempo_preparacion_min"]), std_ejec_min=std_e,
                n_reportes=len(mias), n_validos=0)
            validos = []
            for f in mias:
                unidad = f["ejec_real_min"] / f["cantidad"] if f["cantidad"] > 0 else 0.0
                factor = unidad / std_e
                if f["cantidad"] <= 0 or factor > p["factor_anomalia_alto"] or factor < p["factor_anomalia_bajo"]:
                    est.anomalias.append({"folio": f["folio"], "min_por_pieza": round(unidad, 2),
                                          "factor": round(factor, 2)})
                else:
                    validos.append((f, unidad))
            est.n_validos = len(validos)
            if validos:
                u = [x for _, x in validos]
                est.real_ejec_media = round(statistics.fmean(u), 2)
                est.real_ejec_mediana = round(statistics.median(u), 2)
                est.cv = round(statistics.pstdev(u) / statistics.fmean(u), 3)
                est.proporcion_arriba = round(sum(x > std_e for x in u) / len(u), 2)
                est.proporcion_abajo = round(sum(x < std_e for x in u) / len(u), 2)
                est.real_prep_mediana = round(statistics.median([f["prep_real_min"] for f, _ in validos]), 2)
                est.piezas_validas = sum(f["cantidad"] for f, _ in validos)
            resultado.append(est)
    return resultado


# ---------------------------------------------------------------------------
# Neo4j
# ---------------------------------------------------------------------------
CYPHER_LIMPIAR = "MATCH (n {modulo: $modulo}) DETACH DELETE n"

CYPHER_CENTROS = """
UNWIND $centros AS c
MERGE (ct:CentroTrabajo {codigo: c.codigo, modulo: $modulo})
SET ct.nombre = c.nombre, ct.capacidad_horas_dia = toFloat(c.capacidad_horas_dia),
    ct.costo_hora = toFloat(c.costo_hora)
"""

CYPHER_RUTAS = """
UNWIND $rutas AS r
MERGE (h:HojaRuta {numero: r.numero, version: r.version, modulo: $modulo})
SET h.estatus = r.estatus, h.material = r.material
WITH h, r
UNWIND r.operaciones AS op
MERGE (o:Operacion {id: r.numero + '-v' + toString(r.version) + '-' + toString(op.secuencia), modulo: $modulo})
SET o.secuencia = op.secuencia, o.etapa = op.etapa,
    o.tiempo_preparacion_min = toFloat(op.tiempo_preparacion_min),
    o.tiempo_ejecucion_min = toFloat(op.tiempo_ejecucion_min),
    o.dias_espera = op.dias_espera
MERGE (h)-[:TIENE_OPERACION]->(o)
WITH o, op
MATCH (ct:CentroTrabajo {codigo: op.centro_trabajo, modulo: $modulo})
MERGE (o)-[:SE_REALIZA_EN]->(ct)
"""

CYPHER_SIGUIENTE = """
MATCH (h:HojaRuta {modulo: $modulo})-[:TIENE_OPERACION]->(a:Operacion)
MATCH (h)-[:TIENE_OPERACION]->(b:Operacion) WHERE b.secuencia = a.secuencia + 1
MERGE (a)-[:SIGUIENTE]->(b)
"""

CYPHER_ORDENES = """
UNWIND $ordenes AS op
MERGE (o:OrdenProduccion {folio: op.folio, modulo: $modulo})
SET o.material = op.material, o.cantidad = toFloat(op.cantidad), o.estatus = op.estatus,
    o.fecha_inicio = date(op.fecha_inicio), o.fecha_fin = date(op.fecha_fin)
WITH o, op
MATCH (h:HojaRuta {numero: op.hoja_ruta, version: op.version, modulo: $modulo})
MERGE (o)-[:USA_RUTA]->(h)
"""

CYPHER_REPORTES = """
UNWIND $filas AS f
MATCH (o:OrdenProduccion {folio: f.folio, modulo: $modulo})-[:USA_RUTA]->(h:HojaRuta)
      -[:TIENE_OPERACION]->(op:Operacion {secuencia: f.secuencia})
MERGE (r:ReporteEjecucion {id: f.id, modulo: $modulo})
SET r.cantidad = toFloat(f.cantidad), r.prep_real_min = toFloat(f.prep_real_min),
    r.ejec_real_min = toFloat(f.ejec_real_min), r.fecha = date(f.fecha),
    r.centro_real = f.centro_real
MERGE (r)-[:DE_ORDEN]->(o)
MERGE (r)-[:REPORTA]->(op)
"""

# Estadística por operación: separa anomalías y agrega solo reportes válidos.
CYPHER_ESTADISTICAS = """
MATCH (h:HojaRuta {modulo: $modulo})-[:TIENE_OPERACION]->(op:Operacion)-[:SE_REALIZA_EN]->(ct:CentroTrabajo)
OPTIONAL MATCH (r:ReporteEjecucion)-[:REPORTA]->(op)
OPTIONAL MATCH (r)-[:DE_ORDEN]->(o:OrdenProduccion)
WITH h, op, ct, r, o,
     CASE WHEN r IS NULL OR r.cantidad <= 0 THEN null ELSE r.ejec_real_min / r.cantidad END AS unidad
WITH h, op, ct, r, o, unidad,
     CASE WHEN unidad IS NULL THEN null ELSE unidad / op.tiempo_ejecucion_min END AS factor
WITH h, op, ct, r, o, unidad, factor,
     (r IS NOT NULL AND (factor IS NULL OR factor > $alto OR factor < $bajo)) AS anomalo
WITH h, op, ct,
     count(r) AS n_reportes,
     collect(CASE WHEN anomalo THEN {folio: o.folio, min_por_pieza: round(coalesce(unidad, 0.0), 2),
                                     factor: round(coalesce(factor, 0.0), 2)} END) AS anomalias,
     collect(CASE WHEN r IS NOT NULL AND NOT anomalo THEN unidad END) AS u,
     collect(CASE WHEN r IS NOT NULL AND NOT anomalo THEN r.prep_real_min END) AS preps,
     sum(CASE WHEN r IS NOT NULL AND NOT anomalo THEN r.cantidad ELSE 0 END) AS piezas
RETURN op.id AS operacion, h.numero AS hoja_ruta, h.version AS version,
       op.secuencia AS secuencia, op.etapa AS etapa, ct.codigo AS centro, ct.costo_hora AS costo_hora,
       op.tiempo_preparacion_min AS std_prep_min, op.tiempo_ejecucion_min AS std_ejec_min,
       n_reportes, anomalias, u, preps, piezas
ORDER BY hoja_ruta, secuencia
"""

CYPHER_GUARDAR_DECISIONES = """
UNWIND $acciones AS a
MATCH (op:Operacion {id: a.operacion, modulo: $modulo})
CREATE (d:DecisionTiempo {modulo: $modulo, tipo: a.tipo, severidad: a.severidad, regla: a.regla,
                          mensaje: a.mensaje, responsable: a.responsable, creado_por: $agente,
                          creado_en: datetime()})
CREATE (d)-[:SOBRE]->(op)
"""

CYPHER_GUARDAR_PROPUESTAS = """
UNWIND $propuestas AS p
MATCH (h:HojaRuta {numero: p.hoja_ruta, version: p.version_actual, modulo: $modulo})
CREATE (n:PropuestaVersion {modulo: $modulo, hoja_ruta: p.hoja_ruta, version: p.version_propuesta,
                            estatus: 'BORRADOR', aprobador_requerido: p.aprobador_requerido,
                            total_run_time_actual: p.total_run_time_actual,
                            total_run_time_propuesto: p.total_run_time_propuesto,
                            creado_por: $agente, creado_en: datetime()})
CREATE (n)-[:VERSION_DE]->(h)
WITH n, p
UNWIND p.cambios AS c
MATCH (op:Operacion {id: c.operacion, modulo: $modulo})
CREATE (n)-[:CAMBIA {campo: c.campo, actual: c.actual, propuesto: c.propuesto,
                     cambio_pct: c.cambio_pct}]->(op)
"""


def _estadistica_desde_registro(rec: dict, p: dict) -> EstadisticaOperacion:
    """Convierte un renglón de CYPHER_ESTADISTICAS en hechos para el sistema experto."""
    u = [x for x in rec["u"] if x is not None]
    preps = [x for x in rec["preps"] if x is not None]
    std = rec["std_ejec_min"]
    est = EstadisticaOperacion(
        operacion=rec["operacion"], hoja_ruta=rec["hoja_ruta"], version=rec["version"],
        secuencia=rec["secuencia"], etapa=rec["etapa"], centro=rec["centro"],
        costo_hora=rec["costo_hora"], std_prep_min=rec["std_prep_min"], std_ejec_min=std,
        n_reportes=rec["n_reportes"], n_validos=len(u),
        anomalias=[a for a in rec["anomalias"] if a is not None])
    if u:
        est.real_ejec_media = round(statistics.fmean(u), 2)
        est.real_ejec_mediana = round(statistics.median(u), 2)
        est.cv = round(statistics.pstdev(u) / statistics.fmean(u), 3)
        est.proporcion_arriba = round(sum(x > std for x in u) / len(u), 2)
        est.proporcion_abajo = round(sum(x < std for x in u) / len(u), 2)
        est.real_prep_mediana = round(statistics.median(preps), 2)
        est.piezas_validas = float(rec["piezas"])
    return est


class FuenteNeo4j:
    def __init__(self, uri: str, usuario: str, password: str):
        from neo4j import GraphDatabase
        self.driver = GraphDatabase.driver(uri, auth=(usuario, password))
        for intento in range(20):
            try:
                self.driver.verify_connectivity()
                break
            except Exception:
                if intento == 19:
                    raise
                time.sleep(3)

    def cerrar(self):
        self.driver.close()

    def _run(self, cypher: str, **params):
        with self.driver.session() as s:
            return [r.data() for r in s.run(cypher, modulo=MODULO, **params)]

    def cargar(self, datos: dict, filas: list[dict]) -> None:
        self._run(CYPHER_LIMPIAR)
        self._run(CYPHER_CENTROS, centros=datos["centros_trabajo"])
        self._run(CYPHER_RUTAS, rutas=datos["hojas_ruta"])
        self._run(CYPHER_SIGUIENTE)
        self._run(CYPHER_ORDENES, ordenes=datos["ordenes_produccion"])
        self._run(CYPHER_REPORTES, filas=filas)

    def estadisticas(self, datos: dict) -> list[EstadisticaOperacion]:
        p = datos["parametros"]
        regs = self._run(CYPHER_ESTADISTICAS, alto=p["factor_anomalia_alto"], bajo=p["factor_anomalia_bajo"])
        return [_estadistica_desde_registro(r, p) for r in regs]

    def guardar(self, acciones: list[Accion], propuestas: list[dict]) -> None:
        self._run(CYPHER_GUARDAR_DECISIONES, acciones=[asdict(a) for a in acciones], agente=AGENTE)
        self._run(CYPHER_GUARDAR_PROPUESTAS, propuestas=propuestas, agente=AGENTE)

    def contar(self) -> dict:
        regs = self._run("""
            MATCH (n {modulo: $modulo}) RETURN labels(n)[0] AS etiqueta, count(*) AS total
            ORDER BY etiqueta""")
        return {r["etiqueta"]: r["total"] for r in regs}


# ---------------------------------------------------------------------------
# Sistema experto (encadenamiento hacia adelante con prioridad)
# ---------------------------------------------------------------------------
@dataclass
class Regla:
    id: str
    prioridad: int
    descripcion: str
    condicion: object   # callable(hechos, p) -> bool
    accion: object      # callable(hechos, p) -> list[Accion]


def _cambio(h: dict, campo: str, propuesto: float) -> None:
    actual = h["est"].std_ejec_min if campo == "tiempo_ejecucion_min" else h["est"].std_prep_min
    h["cambios"].append({"operacion": h["est"].operacion, "campo": campo, "actual": actual,
                         "propuesto": propuesto,
                         "cambio_pct": round(100 * (propuesto - actual) / actual, 1)})


def _r01(h, p):
    h["flags"].add("INSUFICIENTE")
    e = h["est"]
    return [Accion("INFO", "INFO", e.operacion,
                   f"Solo {e.n_validos} reporte(s) válido(s); se necesitan {p['min_muestras']}. "
                   "Se mantiene el estándar y se sigue recolectando.", "R01", PLANEADOR)]


def _r02(h, p):
    e = h["est"]
    h["flags"].add("ANOMALIAS_REVISADAS")
    return [Accion("ALERTA", "MEDIA", e.operacion,
                   f"Reporte anómalo de {a['folio']}: {a['min_por_pieza']} min/pieza "
                   f"({a['factor']}x el estándar). Se excluye del cálculo; verificar paro o captura.",
                   "R02", PLANEADOR) for a in e.anomalias]


def _r03(h, p):
    h["flags"].add("INESTABLE")
    e = h["est"]
    return [Accion("ESCALAMIENTO", "ALTA", e.operacion,
                   f"Proceso inestable: variación {round(e.cv * 100, 1)} % (máx. {round(p['cv_max'] * 100)} %). "
                   "No se ajusta el estándar; hacer estudio de tiempos y estandarizar el método.",
                   "R03", ING)]


def _r04(h, p):
    e = h["est"]
    nuevo = _redondear_medio(e.real_ejec_mediana)
    _cambio(h, "tiempo_ejecucion_min", nuevo)
    h["flags"].update({"CAMBIO", "CAMBIO_EJEC"})
    return [Accion("RECOMENDACION", "ALTA", e.operacion,
                   f"Desviación sistemática lenta: +{e.desviacion_pct} % ({e.real_ejec_media} vs "
                   f"{e.std_ejec_min} min/pieza). Subir el estándar de ejecución a {nuevo} min/pieza.",
                   "R04", ING)]


def _r05(h, p):
    e = h["est"]
    nuevo = _redondear_medio(e.real_ejec_mediana)
    _cambio(h, "tiempo_ejecucion_min", nuevo)
    h["flags"].update({"CAMBIO", "CAMBIO_EJEC"})
    return [Accion("RECOMENDACION", "MEDIA", e.operacion,
                   f"Desviación sistemática rápida: {e.desviacion_pct} % ({e.real_ejec_media} vs "
                   f"{e.std_ejec_min} min/pieza). Hay capacidad oculta; bajar el estándar a {nuevo} min/pieza.",
                   "R05", ING)]


def _r06(h, p):
    e = h["est"]
    nuevo = _redondear_medio(e.real_prep_mediana)
    _cambio(h, "tiempo_preparacion_min", nuevo)
    h["flags"].add("CAMBIO")
    return [Accion("RECOMENDACION", "MEDIA", e.operacion,
                   f"Preparación desviada {e.desviacion_prep_pct:+} % ({e.real_prep_mediana} vs "
                   f"{e.std_prep_min} min). Ajustar la preparación a {nuevo} min o revisar el cambio de modelo.",
                   "R06", ING)]


def _r07(h, p):
    e = h["est"]
    return [Accion("APROBACION", "INFO", e.operacion,
                   f"Estándar confirmado: desviación {e.desviacion_pct:+} % dentro de ±{p['tolerancia_pct']} %.",
                   "R07", AGENTE)]


def cambio_operacion_pct(est: EstadisticaOperacion, cambios: list[dict], lote: float) -> float:
    """Cambio del tiempo de la operación (preparación + ejecución x lote de referencia)."""
    nuevo = {c["campo"]: c["propuesto"] for c in cambios}
    actual = est.std_prep_min + est.std_ejec_min * lote
    propuesto = (nuevo.get("tiempo_preparacion_min", est.std_prep_min)
                 + nuevo.get("tiempo_ejecucion_min", est.std_ejec_min) * lote)
    return round(100 * (propuesto - actual) / actual, 1)


def _r08(h, p):
    e = h["est"]
    cambio = cambio_operacion_pct(e, h["cambios"], p["lote_referencia"])
    mayor = abs(cambio)
    base = (f"La operación cambia {cambio:+} % (preparación + ejecución de un lote de "
            f"{p['lote_referencia']} piezas)")
    if mayor <= p["aprobacion_automatica_pct"]:
        h["aprobador"] = AGENTE
        return [Accion("APROBACION", "INFO", e.operacion,
                       f"{base}, ≤ {p['aprobacion_automatica_pct']} %: aprobado automáticamente "
                       "para la nueva versión en BORRADOR.", "R08", AGENTE)]
    if mayor <= p["aprobacion_ingenieria_pct"]:
        h["aprobador"] = ING
        return [Accion("APROBACION", "MEDIA", e.operacion,
                       f"{base}: requiere aprobación del Ingeniero de procesos.", "R08", ING)]
    h["aprobador"] = JEFE
    return [Accion("ESCALAMIENTO", "ALTA", e.operacion,
                   f"{base}, > {p['aprobacion_ingenieria_pct']} %: escalar al Jefe de producción.",
                   "R08", JEFE)]


def _r09(h, p):
    e = h["est"]
    tipo = "sobrecosto" if e.impacto_costo > 0 else "ahorro no aprovechado"
    return [Accion("ESCALAMIENTO", "ALTA", e.operacion,
                   f"Impacto en el periodo: {tipo} de ${abs(e.impacto_costo):,.2f} MXN "
                   f"(umbral ${p['impacto_costo_escalar']:,}).", "R09", JEFE)]


def _validos(h, p):
    return "INSUFICIENTE" not in h["flags"]


REGLAS = [
    Regla("R01", 100, "Datos insuficientes",
          lambda h, p: h["est"].n_validos < p["min_muestras"], _r01),
    Regla("R02", 95, "Reportes anómalos excluidos",
          lambda h, p: bool(h["est"].anomalias), _r02),
    Regla("R03", 90, "Proceso inestable",
          lambda h, p: _validos(h, p) and h["est"].cv > p["cv_max"], _r03),
    Regla("R04", 80, "Desviación sistemática lenta",
          lambda h, p: _validos(h, p) and "INESTABLE" not in h["flags"]
          and h["est"].desviacion_pct > p["tolerancia_pct"]
          and h["est"].proporcion_arriba >= p["proporcion_sistematica"], _r04),
    Regla("R05", 80, "Desviación sistemática rápida",
          lambda h, p: _validos(h, p) and "INESTABLE" not in h["flags"]
          and h["est"].desviacion_pct < -p["tolerancia_pct"]
          and h["est"].proporcion_abajo >= p["proporcion_sistematica"], _r05),
    Regla("R06", 75, "Preparación desviada",
          lambda h, p: _validos(h, p) and "INESTABLE" not in h["flags"]
          and abs(h["est"].desviacion_prep_pct) > p["tolerancia_preparacion_pct"], _r06),
    Regla("R07", 60, "Estándar dentro de tolerancia",
          lambda h, p: _validos(h, p) and "INESTABLE" not in h["flags"] and "CAMBIO_EJEC" not in h["flags"]
          and abs(h["est"].desviacion_pct) <= p["tolerancia_pct"], _r07),
    Regla("R08", 50, "Nivel de aprobación del cambio",
          lambda h, p: "CAMBIO" in h["flags"], _r08),
    Regla("R09", 40, "Impacto en costo",
          lambda h, p: _validos(h, p) and abs(h["est"].impacto_costo) > p["impacto_costo_escalar"], _r09),
]


def inferir(est: EstadisticaOperacion, p: dict) -> dict:
    """Ciclo reconocer-actuar: en cada vuelta dispara la regla de mayor prioridad
    cuya condición se cumple y que no ha disparado; termina cuando ninguna aplica."""
    hechos = {"est": est, "flags": set(), "cambios": [], "aprobador": None,
              "acciones": [], "traza": []}
    disparadas: set[str] = set()
    while True:
        agenda = [r for r in REGLAS if r.id not in disparadas and r.condicion(hechos, p)]
        if not agenda:
            break
        regla = max(agenda, key=lambda r: r.prioridad)
        disparadas.add(regla.id)
        hechos["traza"].append(regla.id)
        hechos["acciones"].extend(regla.accion(hechos, p))
    return hechos


# ---------------------------------------------------------------------------
# Planificador: propuesta de nueva versión de la hoja de ruta
# ---------------------------------------------------------------------------
NIVEL = {AGENTE: 0, ING: 1, JEFE: 2}


def planificar(datos: dict, resultados: list[dict]) -> tuple[list[dict], list[str]]:
    lote = datos["parametros"]["lote_referencia"]
    propuestas = []
    for h in datos["hojas_ruta"]:
        mios = [r for r in resultados if r["est"].hoja_ruta == h["numero"]]
        cambios = [c for r in mios for c in r["cambios"]]
        if not cambios:
            continue
        nuevos = {(c["operacion"], c["campo"]): c["propuesto"] for c in cambios}
        actual = propuesto = 0.0
        for op in h["operaciones"]:
            oid = f"{h['numero']}-v{h['version']}-{op['secuencia']}"
            prep, ejec = float(op["tiempo_preparacion_min"]), float(op["tiempo_ejecucion_min"])
            actual += prep + ejec * lote
            propuesto += (nuevos.get((oid, "tiempo_preparacion_min"), prep)
                          + nuevos.get((oid, "tiempo_ejecucion_min"), ejec) * lote)
        aprobador = max((r["aprobador"] for r in mios if r["aprobador"]), key=lambda a: NIVEL[a])
        propuestas.append({
            "hoja_ruta": h["numero"], "version_actual": h["version"],
            "version_propuesta": h["version"] + 1, "estatus": "BORRADOR",
            "creado_por": AGENTE, "aprobador_requerido": aprobador,
            "lote_referencia": lote,
            "total_run_time_actual": round(actual, 1),
            "total_run_time_propuesto": round(propuesto, 1),
            "cambio_total_pct": round(100 * (propuesto - actual) / actual, 1),
            "impacto_costo_periodo": round(sum(r["est"].impacto_costo for r in mios
                                               if any(c["campo"] == "tiempo_ejecucion_min" for c in r["cambios"])), 2),
            "cambios": cambios,
        })
    propuestas.sort(key=lambda x: (-NIVEL[x["aprobador_requerido"]], -abs(x["impacto_costo_periodo"])))

    plan = []
    anomalias = [a for r in resultados for a in r["acciones"] if a.regla == "R02"]
    inestables = [r["est"].operacion for r in resultados if "INESTABLE" in r["flags"]]
    if anomalias:
        plan.append(f"Revisar {len(anomalias)} reporte(s) anómalo(s) con el Planeador antes de usarlos.")
    for op in inestables:
        plan.append(f"Estudio de tiempos en {op} (proceso inestable) con el Ingeniero de procesos.")
    for pr in propuestas:
        quien = "aprobación automática" if pr["aprobador_requerido"] == AGENTE else pr["aprobador_requerido"]
        plan.append(f"Crear {pr['hoja_ruta']} v{pr['version_propuesta']} en BORRADOR "
                    f"({len(pr['cambios'])} cambio(s), Total Run Time {pr['total_run_time_actual']} → "
                    f"{pr['total_run_time_propuesto']} min para lote de {pr['lote_referencia']}); liberar con {quien}. "
                    "La versión vigente no se modifica (RN-13) y las órdenes ya liberadas conservan su ruta (F3).")
    return propuestas, plan


# ---------------------------------------------------------------------------
# Ejecución y reporte
# ---------------------------------------------------------------------------
def ejecutar(datos: dict, modo: str = "auto", fuente=None) -> dict:
    filas = aplanar_reportes(datos["reportes_isa95"])
    p = datos["parametros"]
    usar_neo4j = modo == "neo4j" or (modo == "auto" and os.getenv("NEO4J_URI"))
    conteo = {}
    if usar_neo4j:
        fuente = fuente or FuenteNeo4j(os.environ["NEO4J_URI"],
                                       os.getenv("NEO4J_USERNAME", "neo4j"),
                                       os.environ["NEO4J_PASSWORD"])
        fuente.cargar(datos, filas)
        estadisticas = fuente.estadisticas(datos)
    else:
        estadisticas = calcular_estadisticas(datos, filas)

    resultados = [inferir(e, p) for e in estadisticas]
    propuestas, plan = planificar(datos, resultados)
    acciones = [a for r in resultados for a in r["acciones"]]
    if usar_neo4j:
        fuente.guardar(acciones, propuestas)
        conteo = fuente.contar()

    return {
        "agente": AGENTE, "modo": "neo4j" if usar_neo4j else "local",
        "periodo": datos["periodo"], "parametros": p,
        "reportes_procesados": len(filas),
        "operaciones": [{**asdict(r["est"]), "desviacion_pct": r["est"].desviacion_pct,
                         "desviacion_prep_pct": r["est"].desviacion_prep_pct,
                         "impacto_costo": r["est"].impacto_costo,
                         "reglas_disparadas": r["traza"], "aprobador": r["aprobador"]}
                        for r in resultados],
        "acciones": [asdict(a) for a in acciones],
        "propuestas_version": propuestas,
        "plan_acciones": plan,
        "resumen": {t: sum(a.tipo == t for a in acciones)
                    for t in ["ALERTA", "RECOMENDACION", "APROBACION", "ESCALAMIENTO", "INFO"]},
        "nodos_neo4j": conteo,
    }


def reporte_markdown(res: dict) -> str:
    L = [f"# Agente de Desviación de Tiempos Reales vs Estándar (174578) — modo `{res['modo']}`", "",
         f"Periodo analizado: {res['periodo']['inicio']} a {res['periodo']['fin']} · "
         f"segmentos ISA-95 procesados: {res['reportes_procesados']}", "",
         "## Tiempos por operación", "",
         "| Operación | Centro | Estándar min/pza | Real min/pza | Desv. | CV | Prep. std→real | Válidos/Total | Impacto $ | Reglas |",
         "|---|---|---|---|---|---|---|---|---|---|"]
    for o in res["operaciones"]:
        L.append(f"| {o['operacion']} ({o['etapa']}) | {o['centro']} | {o['std_ejec_min']} | "
                 f"{o['real_ejec_media']} | {o['desviacion_pct']:+} % | {round(o['cv'] * 100, 1)} % | "
                 f"{o['std_prep_min']}→{o['real_prep_mediana']} | {o['n_validos']}/{o['n_reportes']} | "
                 f"{o['impacto_costo']:,.2f} | {', '.join(o['reglas_disparadas'])} |")
    L += ["", "## Decisiones del sistema experto", "", "| Tipo | Severidad | Operación | Regla | Responsable | Mensaje |",
          "|---|---|---|---|---|---|"]
    for a in res["acciones"]:
        L.append(f"| {a['tipo']} | {a['severidad']} | {a['operacion']} | {a['regla']} | {a['responsable']} | {a['mensaje']} |")
    L += ["", "## Propuestas de nueva versión de hoja de ruta", ""]
    for pr in res["propuestas_version"]:
        L.append(f"### {pr['hoja_ruta']} v{pr['version_actual']} → v{pr['version_propuesta']} (BORRADOR)")
        L.append(f"- Aprobador requerido: **{pr['aprobador_requerido']}**")
        L.append(f"- Total Run Time (lote {pr['lote_referencia']}): {pr['total_run_time_actual']} → "
                 f"{pr['total_run_time_propuesto']} min ({pr['cambio_total_pct']:+} %)")
        for c in pr["cambios"]:
            L.append(f"- {c['operacion']} · {c['campo']}: {c['actual']} → {c['propuesto']} ({c['cambio_pct']:+} %)")
        L.append("")
    L += ["## Plan de acciones", ""] + [f"{i}. {x}" for i, x in enumerate(res["plan_acciones"], 1)]
    L += ["", "## Resumen", "", ", ".join(f"{k}: {v}" for k, v in res["resumen"].items())]
    if res["nodos_neo4j"]:
        L += ["", "Nodos del módulo en Neo4j: " + ", ".join(f"{k}={v}" for k, v in res["nodos_neo4j"].items())]
    return "\n".join(L) + "\n"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--datos", default=str(DATOS_POR_DEFECTO))
    ap.add_argument("--modo", choices=["auto", "neo4j", "local"], default="auto")
    ap.add_argument("--salida", default=str(SALIDA_POR_DEFECTO))
    args = ap.parse_args(argv)

    datos = json.loads(Path(args.datos).read_text(encoding="utf-8"))
    res = ejecutar(datos, args.modo)
    salida = Path(args.salida)
    salida.mkdir(parents=True, exist_ok=True)
    (salida / f"resultado_174578_{res['modo']}.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    md = reporte_markdown(res)
    (salida / f"reporte_174578_{res['modo']}.md").write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
