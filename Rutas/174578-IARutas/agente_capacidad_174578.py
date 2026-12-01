"""Agente de Capacidad y Cuellos de Botella en Rutas (matrícula 174578).

Módulo Rutas del ERP-simulator (TechAssembly S.A.).

Qué hace el agente:
  1. Carga en Neo4j un Knowledge Graph con hojas de ruta, operaciones,
     centros de trabajo, centros alternos y órdenes de producción.
  2. Con Cypher calcula las horas que cada orden activa le pide a cada
     centro de trabajo dentro del horizonte de planeación.
  3. Un sistema experto (reglas SI-ENTONCES) clasifica cada centro:
     CRITICO (>100 %), ALERTA (>=85 %), OK o SUBUTILIZADO (<40 %).
  4. Un planificador propone reasignar órdenes a un centro alterno
     con capacidad libre, recalcula la carga y verifica si cada orden
     cabe en su horizonte de fechas (tiempo de flujo).
  5. Emite alertas, recomendaciones, aprobaciones y escalamientos, y
     deja evidencia en JSON, Markdown y nodos :RecomendacionCapacidad.

Modos de ejecución:
  --modo neo4j  usa Neo4j (variables NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD)
  --modo local  calcula lo mismo en Python sin base de datos (para pruebas)
  --modo auto   usa Neo4j si existe NEO4J_URI; si no, modo local (por defecto)
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
import time
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

AQUI = Path(__file__).resolve().parent
DATOS_POR_DEFECTO = AQUI / "datos_rutas_174578.json"
SALIDA_POR_DEFECTO = AQUI / "evidencias"

MODULO = "RUTAS_174578"          # etiqueta para no tocar datos de otros equipos
ESTATUS_ACTIVOS = ["PLANIFICADA", "LIBERADA"]
ROL_ESCALAMIENTO = "JEFE_PRODUCCION"   # rol definido en Rutas/Scheme.sql


# ---------------------------------------------------------------------------
# Utilidades de fechas
# ---------------------------------------------------------------------------
def _fecha(valor) -> date:
    if isinstance(valor, date):
        return valor
    if hasattr(valor, "to_native"):          # neo4j.time.Date
        return valor.to_native()
    return date.fromisoformat(str(valor))


def dias_habiles(inicio: date, fin: date) -> int:
    """Días de lunes a viernes entre dos fechas, ambas incluidas."""
    if fin < inicio:
        return 0
    total, dia = 0, inicio
    while dia <= fin:
        if dia.weekday() < 5:
            total += 1
        dia += timedelta(days=1)
    return total


def sumar_dias_habiles(inicio: date, dias: int) -> date:
    """Fecha del último día hábil si una tarea de `dias` días empieza en `inicio`."""
    dia, contados = inicio, 0
    while True:
        if dia.weekday() < 5:
            contados += 1
            if contados >= dias:
                return dia
        dia += timedelta(days=1)


# ---------------------------------------------------------------------------
# Estructuras de resultado
# ---------------------------------------------------------------------------
@dataclass
class CargaCentro:
    centro: str
    nombre: str
    capacidad_horas: float
    carga_horas: float
    ordenes: dict[str, float] = field(default_factory=dict)

    @property
    def utilizacion_pct(self) -> float:
        return round(100 * self.carga_horas / self.capacidad_horas, 1) if self.capacidad_horas else 0.0

    @property
    def horas_libres(self) -> float:
        return round(self.capacidad_horas - self.carga_horas, 2)


@dataclass
class Accion:
    tipo: str          # ALERTA | RECOMENDACION | APROBACION | ESCALAMIENTO
    severidad: str     # CRITICO | ALTA | MEDIA | INFO
    objetivo: str      # centro u orden
    mensaje: str
    regla: str
    responsable: str = ""


# ---------------------------------------------------------------------------
# Fuente de datos: Neo4j
# ---------------------------------------------------------------------------
CYPHER_LIMPIAR = """
MATCH (n {modulo: $modulo}) DETACH DELETE n
"""

CYPHER_CENTROS = """
UNWIND $centros AS c
MERGE (ct:CentroTrabajo {codigo: c.codigo, modulo: $modulo})
SET ct.nombre = c.nombre,
    ct.capacidad_horas_dia = toFloat(c.capacidad_horas_dia),
    ct.costo_hora = toFloat(c.costo_hora)
"""

CYPHER_ALTERNOS = """
UNWIND $alternos AS a
MATCH (x:CentroTrabajo {codigo: a.centro, modulo: $modulo})
MATCH (y:CentroTrabajo {codigo: a.alterno, modulo: $modulo})
MERGE (x)-[:TIENE_ALTERNO]->(y)
"""

CYPHER_RUTAS = """
UNWIND $rutas AS r
MERGE (h:HojaRuta {numero: r.numero, version: r.version, modulo: $modulo})
SET h.estatus = r.estatus, h.material = r.material
WITH h, r
UNWIND r.operaciones AS op
MERGE (o:Operacion {id: r.numero + '-v' + toString(r.version) + '-' + toString(op.secuencia),
                    modulo: $modulo})
SET o.secuencia = op.secuencia,
    o.etapa = op.etapa,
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
MATCH (h)-[:TIENE_OPERACION]->(b:Operacion)
WHERE b.secuencia = a.secuencia + 1
MERGE (a)-[:SIGUIENTE]->(b)
"""

CYPHER_ORDENES = """
UNWIND $ordenes AS op
MERGE (o:OrdenProduccion {folio: op.folio, modulo: $modulo})
SET o.material = op.material,
    o.cantidad = toFloat(op.cantidad),
    o.estatus = op.estatus,
    o.fecha_inicio = date(op.fecha_inicio),
    o.fecha_fin = date(op.fecha_fin)
WITH o, op
MATCH (h:HojaRuta {numero: op.hoja_ruta, version: op.version, modulo: $modulo})
MERGE (o)-[:USA_RUTA]->(h)
"""

# Horas que cada orden activa le pide a cada centro: preparación + ejecución x cantidad
CYPHER_CARGA = """
MATCH (o:OrdenProduccion {modulo: $modulo})-[:USA_RUTA]->(:HojaRuta)
      -[:TIENE_OPERACION]->(op:Operacion)-[:SE_REALIZA_EN]->(ct:CentroTrabajo)
WHERE o.estatus IN $estatus
RETURN ct.codigo AS centro, o.folio AS folio, o.estatus AS estatus,
       op.secuencia AS secuencia, op.etapa AS etapa,
       op.tiempo_preparacion_min AS prep_min,
       op.tiempo_ejecucion_min AS ejec_min,
       op.dias_espera AS dias_espera,
       o.cantidad AS cantidad,
       o.fecha_inicio AS fecha_inicio, o.fecha_fin AS fecha_fin,
       (op.tiempo_preparacion_min + op.tiempo_ejecucion_min * o.cantidad) / 60.0 AS horas
ORDER BY centro, folio, secuencia
"""

CYPHER_CENTROS_LEER = """
MATCH (ct:CentroTrabajo {modulo: $modulo})
OPTIONAL MATCH (ct)-[:TIENE_ALTERNO]->(alt:CentroTrabajo)
RETURN ct.codigo AS codigo, ct.nombre AS nombre,
       ct.capacidad_horas_dia AS capacidad_horas_dia,
       collect(alt.codigo) AS alternos
ORDER BY codigo
"""

CYPHER_BORRAR_ACCIONES = """
MATCH (r:RecomendacionCapacidad {modulo: $modulo}) DETACH DELETE r
"""

CYPHER_GUARDAR_ACCIONES = """
UNWIND $acciones AS a
CREATE (r:RecomendacionCapacidad {modulo: $modulo, tipo: a.tipo, severidad: a.severidad,
        objetivo: a.objetivo, mensaje: a.mensaje, regla: a.regla,
        responsable: a.responsable, generado_en: datetime()})
WITH r, a
OPTIONAL MATCH (ct:CentroTrabajo {codigo: a.objetivo, modulo: $modulo})
OPTIONAL MATCH (o:OrdenProduccion {folio: a.objetivo, modulo: $modulo})
FOREACH (x IN CASE WHEN ct IS NULL THEN [] ELSE [1] END | MERGE (r)-[:SOBRE]->(ct))
FOREACH (x IN CASE WHEN o IS NULL THEN [] ELSE [1] END | MERGE (r)-[:SOBRE]->(o))
"""


def conectar_neo4j(reintentos: int = 30, espera_s: float = 2.0):
    from neo4j import GraphDatabase

    uri = os.environ["NEO4J_URI"]
    usuario = os.getenv("NEO4J_USERNAME") or os.getenv("NEO4J_USER") or "neo4j"
    clave = os.environ["NEO4J_PASSWORD"]
    driver = GraphDatabase.driver(uri, auth=(usuario, clave))
    for intento in range(1, reintentos + 1):
        try:
            driver.verify_connectivity()
            return driver
        except Exception as exc:  # el contenedor de Neo4j puede tardar en arrancar
            if intento == reintentos:
                raise
            print(f"Esperando a Neo4j ({intento}/{reintentos}): {exc.__class__.__name__}")
            time.sleep(espera_s)
    return driver


def cargar_grafo(driver, datos: dict) -> None:
    with driver.session() as s:
        s.run(CYPHER_LIMPIAR, modulo=MODULO).consume()
        s.run(CYPHER_CENTROS, centros=datos["centros_trabajo"], modulo=MODULO).consume()
        s.run(CYPHER_ALTERNOS, alternos=datos.get("alternos", []), modulo=MODULO).consume()
        s.run(CYPHER_RUTAS, rutas=datos["hojas_ruta"], modulo=MODULO).consume()
        s.run(CYPHER_SIGUIENTE, modulo=MODULO).consume()
        s.run(CYPHER_ORDENES, ordenes=datos["ordenes_produccion"], modulo=MODULO).consume()


def leer_de_neo4j(driver) -> tuple[list[dict], list[dict]]:
    with driver.session() as s:
        filas = s.run(CYPHER_CARGA, modulo=MODULO, estatus=ESTATUS_ACTIVOS).data()
        centros = s.run(CYPHER_CENTROS_LEER, modulo=MODULO).data()
    for f in filas:
        f["fecha_inicio"] = _fecha(f["fecha_inicio"])
        f["fecha_fin"] = _fecha(f["fecha_fin"])
    return filas, centros


def guardar_acciones_neo4j(driver, acciones: list[Accion]) -> None:
    with driver.session() as s:
        s.run(CYPHER_BORRAR_ACCIONES, modulo=MODULO).consume()
        s.run(CYPHER_GUARDAR_ACCIONES, modulo=MODULO,
              acciones=[asdict(a) for a in acciones]).consume()


# ---------------------------------------------------------------------------
# Fuente de datos: local (misma información que devuelve CYPHER_CARGA)
# ---------------------------------------------------------------------------
def leer_local(datos: dict) -> tuple[list[dict], list[dict]]:
    rutas = {(r["numero"], r["version"]): r for r in datos["hojas_ruta"]}
    filas = []
    for o in datos["ordenes_produccion"]:
        if o["estatus"] not in ESTATUS_ACTIVOS:
            continue
        ruta = rutas[(o["hoja_ruta"], o["version"])]
        for op in ruta["operaciones"]:
            filas.append({
                "centro": op["centro_trabajo"], "folio": o["folio"], "estatus": o["estatus"],
                "secuencia": op["secuencia"], "etapa": op["etapa"],
                "prep_min": float(op["tiempo_preparacion_min"]),
                "ejec_min": float(op["tiempo_ejecucion_min"]),
                "dias_espera": op.get("dias_espera", 0),
                "cantidad": float(o["cantidad"]),
                "fecha_inicio": _fecha(o["fecha_inicio"]), "fecha_fin": _fecha(o["fecha_fin"]),
                "horas": (op["tiempo_preparacion_min"] + op["tiempo_ejecucion_min"] * o["cantidad"]) / 60.0,
            })
    filas.sort(key=lambda f: (f["centro"], f["folio"], f["secuencia"]))
    alternos: dict[str, list[str]] = {}
    for a in datos.get("alternos", []):
        alternos.setdefault(a["centro"], []).append(a["alterno"])
    centros = [{"codigo": c["codigo"], "nombre": c["nombre"],
                "capacidad_horas_dia": float(c["capacidad_horas_dia"]),
                "alternos": alternos.get(c["codigo"], [])}
               for c in sorted(datos["centros_trabajo"], key=lambda c: c["codigo"])]
    return filas, centros


# ---------------------------------------------------------------------------
# Cálculo de carga (común a ambos modos)
# ---------------------------------------------------------------------------
def calcular_cargas(filas: list[dict], centros: list[dict], dias: int,
                    asignacion: dict[tuple[str, int], str] | None = None) -> dict[str, CargaCentro]:
    """Suma horas por centro. `asignacion` permite mover (folio, secuencia) a otro centro."""
    asignacion = asignacion or {}
    cargas = {c["codigo"]: CargaCentro(c["codigo"], c["nombre"],
                                       round(c["capacidad_horas_dia"] * dias, 2), 0.0)
              for c in centros}
    for f in filas:
        centro = asignacion.get((f["folio"], f["secuencia"]), f["centro"])
        c = cargas[centro]
        c.carga_horas = round(c.carga_horas + f["horas"], 4)
        c.ordenes[f["folio"]] = round(c.ordenes.get(f["folio"], 0) + f["horas"], 4)
    for c in cargas.values():
        c.carga_horas = round(c.carga_horas, 2)
    return cargas


def clasificar(util_pct: float, umbrales: dict) -> str:
    """Sistema experto: estado del centro según su utilización."""
    if util_pct > umbrales["critico_pct"]:
        return "CRITICO"
    if util_pct >= umbrales["alerta_pct"]:
        return "ALERTA"
    if util_pct < umbrales["subutilizado_pct"]:
        return "SUBUTILIZADO"
    return "OK"


# ---------------------------------------------------------------------------
# Planificador: reasignación a centros alternos
# ---------------------------------------------------------------------------
def planear_reasignaciones(filas, centros, dias, umbrales):
    """Para cada centro CRITICO busca mover órdenes a un alterno con capacidad libre.

    Estrategia (búsqueda voraz):
      - Exceso = carga - capacidad.
      - Primero intenta mover UNA orden cuyo tiempo cubra todo el exceso y quepa
        en el alterno, prefiriendo órdenes PLANIFICADAS y luego la más pequeña.
      - Si no existe, mueve órdenes de mayor a menor mientras quepan.
    """
    info = {c["codigo"]: c for c in centros}
    asignacion: dict[tuple[str, int], str] = {}
    movimientos = []
    cargas = calcular_cargas(filas, centros, dias)

    for centro in sorted(cargas, key=lambda k: -cargas[k].utilizacion_pct):
        c = cargas[centro]
        if clasificar(c.utilizacion_pct, umbrales) != "CRITICO":
            continue
        for alterno in info[centro]["alternos"]:
            exceso = c.carga_horas - c.capacidad_horas
            if exceso <= 0:
                break
            libres = cargas[alterno].capacidad_horas - cargas[alterno].carga_horas
            candidatos = [f for f in filas
                          if asignacion.get((f["folio"], f["secuencia"]), f["centro"]) == centro]
            prioridad = lambda f: (f["estatus"] != "PLANIFICADA", f["horas"])
            cubre = sorted([f for f in candidatos if f["horas"] >= exceso and f["horas"] <= libres],
                           key=prioridad)
            elegidos = cubre[:1]
            if not elegidos:
                for f in sorted(candidatos, key=lambda f: -f["horas"]):
                    if exceso <= 0:
                        break
                    if f["horas"] <= libres:
                        elegidos.append(f)
                        libres -= f["horas"]
                        exceso -= f["horas"]
            for f in elegidos:
                asignacion[(f["folio"], f["secuencia"])] = alterno
                movimientos.append({
                    "folio": f["folio"], "estatus": f["estatus"], "etapa": f["etapa"],
                    "secuencia": f["secuencia"], "de": centro, "a": alterno,
                    "horas": round(f["horas"], 2),
                    "aprobacion": "AUTOMATICA" if f["estatus"] == "PLANIFICADA"
                                  else f"REQUIERE_APROBACION_{ROL_ESCALAMIENTO}",
                })
            cargas = calcular_cargas(filas, centros, dias, asignacion)
            c = cargas[centro]
    return asignacion, movimientos, cargas


# ---------------------------------------------------------------------------
# Tiempo de flujo por orden (¿cabe en su horizonte?)
# ---------------------------------------------------------------------------
def tiempo_flujo_dias(ops: list[dict], capacidad_dia: dict[str, float]) -> float:
    """Días hábiles mínimos para terminar la orden con transferencia unitaria.

    primera unidad recorre todas las etapas (preparación + ejecución) y las
    demás unidades salen al ritmo de la etapa más lenta. No considera la
    competencia con otras órdenes por el mismo centro.
    """
    ops = sorted(ops, key=lambda o: o["secuencia"])
    cantidad = ops[0]["cantidad"]
    primera = sum((o["prep_min"] + o["ejec_min"]) / (capacidad_dia[o["centro"]] * 60) for o in ops)
    ritmo = max(o["ejec_min"] / (capacidad_dia[o["centro"]] * 60) for o in ops)
    espera = sum(o.get("dias_espera", 0) or 0 for o in ops)
    return round(primera + (cantidad - 1) * ritmo + espera, 2)


def evaluar_ordenes(filas, centros, asignacion):
    cap = {c["codigo"]: c["capacidad_horas_dia"] for c in centros}
    por_orden: dict[str, list[dict]] = {}
    for f in filas:
        g = dict(f)
        g["centro"] = asignacion.get((f["folio"], f["secuencia"]), f["centro"])
        por_orden.setdefault(f["folio"], []).append(g)
    resultado = []
    for folio, ops in sorted(por_orden.items()):
        disponibles = dias_habiles(ops[0]["fecha_inicio"], ops[0]["fecha_fin"])
        flujo = tiempo_flujo_dias(ops, cap)
        necesarios = math.ceil(flujo)
        resultado.append({
            "folio": folio, "estatus": ops[0]["estatus"], "cantidad": ops[0]["cantidad"],
            "fecha_inicio": ops[0]["fecha_inicio"].isoformat(),
            "fecha_fin": ops[0]["fecha_fin"].isoformat(),
            "dias_disponibles": disponibles, "tiempo_flujo_dias": flujo,
            "cumple_horizonte": flujo <= disponibles,
            "fecha_fin_sugerida": sumar_dias_habiles(ops[0]["fecha_inicio"], necesarios).isoformat(),
        })
    return resultado


# ---------------------------------------------------------------------------
# Sistema experto: de los hechos a las acciones
# ---------------------------------------------------------------------------
def generar_acciones(cargas_ini, cargas_fin, movimientos, ordenes, centros, umbrales):
    acciones: list[Accion] = []
    info = {c["codigo"]: c for c in centros}
    cuello = max(cargas_ini.values(), key=lambda c: c.utilizacion_pct)

    # R1. Detectar el cuello de botella actual
    acciones.append(Accion("ALERTA", "ALTA" if cuello.utilizacion_pct >= umbrales["alerta_pct"] else "INFO",
                           cuello.centro,
                           f"Cuello de botella: {cuello.centro} ({cuello.nombre}) al {cuello.utilizacion_pct} % "
                           f"({cuello.carga_horas} h de {cuello.capacidad_horas} h).", "R1"))

    # R2. Centro sobrecargado -> alerta crítica
    for c in cargas_ini.values():
        if clasificar(c.utilizacion_pct, umbrales) == "CRITICO":
            acciones.append(Accion("ALERTA", "CRITICO", c.centro,
                                   f"Sobrecarga de {round(c.carga_horas - c.capacidad_horas, 2)} h "
                                   f"({c.utilizacion_pct} %).", "R2"))

    # R3/R4. Reasignaciones propuestas y su aprobación
    for m in movimientos:
        acciones.append(Accion("RECOMENDACION", "ALTA", m["folio"],
                               f"Mover {m['etapa']} de {m['folio']} ({m['horas']} h) de {m['de']} "
                               f"a su alterno {m['a']}.", "R3"))
        if m["aprobacion"] == "AUTOMATICA":
            acciones.append(Accion("APROBACION", "MEDIA", m["folio"],
                                   f"Reasignación aprobada automáticamente: la orden está PLANIFICADA.",
                                   "R4", "AGENTE"))
        else:
            acciones.append(Accion("APROBACION", "ALTA", m["folio"],
                                   f"La orden está LIBERADA: la reasignación requiere aprobación.",
                                   "R4", ROL_ESCALAMIENTO))

    # R5/R6/R7. Estado final por centro
    for c in cargas_fin.values():
        estado = clasificar(c.utilizacion_pct, umbrales)
        if estado == "CRITICO":
            horas_extra = round(c.carga_horas - c.capacidad_horas, 2)
            acciones.append(Accion("ESCALAMIENTO", "CRITICO", c.centro,
                                   f"Sigue sobrecargado tras reasignar ({c.utilizacion_pct} %). "
                                   f"Faltan {horas_extra} h: autorizar horas extra o reprogramar órdenes.",
                                   "R5", ROL_ESCALAMIENTO))
        elif estado == "ALERTA":
            sin_alterno = "" if info[c.centro]["alternos"] else " No tiene centro alterno."
            acciones.append(Accion("ALERTA", "MEDIA", c.centro,
                                   f"Margen bajo: {c.utilizacion_pct} %, quedan {c.horas_libres} h libres.{sin_alterno} "
                                   f"No aceptar más órdenes en este centro sin revisar.", "R6"))
        elif estado == "SUBUTILIZADO":
            acciones.append(Accion("RECOMENDACION", "INFO", c.centro,
                                   f"Subutilizado ({c.utilizacion_pct} %): {c.horas_libres} h disponibles "
                                   f"para adelantar órdenes.", "R7"))

    # R8. Orden que no cabe en su horizonte -> escalamiento
    for o in ordenes:
        if not o["cumple_horizonte"]:
            acciones.append(Accion("ESCALAMIENTO", "ALTA", o["folio"],
                                   f"Necesita {o['tiempo_flujo_dias']} días hábiles y tiene "
                                   f"{o['dias_disponibles']}. Sugerencia: mover fecha_fin a "
                                   f"{o['fecha_fin_sugerida']} o dividir el lote.", "R8", ROL_ESCALAMIENTO))
    return acciones


# ---------------------------------------------------------------------------
# Orquestación
# ---------------------------------------------------------------------------
def ejecutar(datos: dict, filas: list[dict], centros: list[dict]) -> dict:
    umbrales = datos.get("umbrales", {"critico_pct": 100, "alerta_pct": 85, "subutilizado_pct": 40})
    inicio = _fecha(datos["horizonte"]["inicio"])
    fin = _fecha(datos["horizonte"]["fin"])
    dias = dias_habiles(inicio, fin)

    cargas_ini = calcular_cargas(filas, centros, dias)
    asignacion, movimientos, cargas_fin = planear_reasignaciones(filas, centros, dias, umbrales)
    ordenes = evaluar_ordenes(filas, centros, asignacion)
    acciones = generar_acciones(cargas_ini, cargas_fin, movimientos, ordenes, centros, umbrales)

    def tabla(cargas):
        return [{"centro": c.centro, "nombre": c.nombre, "capacidad_horas": c.capacidad_horas,
                 "carga_horas": c.carga_horas, "utilizacion_pct": c.utilizacion_pct,
                 "estado": clasificar(c.utilizacion_pct, umbrales),
                 "ordenes": {k: round(v, 2) for k, v in c.ordenes.items()}}
                for c in sorted(cargas.values(), key=lambda c: c.centro)]

    return {
        "agente": "Agente de Capacidad y Cuellos de Botella en Rutas",
        "matricula": "174578",
        "generado_en": datetime.now().isoformat(timespec="seconds"),
        "horizonte": {"inicio": inicio.isoformat(), "fin": fin.isoformat(), "dias_habiles": dias},
        "umbrales": umbrales,
        "carga_inicial": tabla(cargas_ini),
        "reasignaciones": movimientos,
        "carga_propuesta": tabla(cargas_fin),
        "ordenes": ordenes,
        "acciones": [asdict(a) for a in acciones],
    }


def reporte_markdown(r: dict, modo: str) -> str:
    l = [f"# Reporte del {r['agente']} ({r['matricula']})", "",
         f"- Generado: {r['generado_en']}  ",
         f"- Modo: **{modo}**  ",
         f"- Horizonte: {r['horizonte']['inicio']} a {r['horizonte']['fin']} "
         f"({r['horizonte']['dias_habiles']} días hábiles)", ""]
    for titulo, clave in (("Carga inicial por centro de trabajo", "carga_inicial"),
                          ("Carga con el plan propuesto", "carga_propuesta")):
        l += [f"## {titulo}", "", "| Centro | Capacidad (h) | Carga (h) | Utilización | Estado |",
              "|---|---:|---:|---:|---|"]
        for c in r[clave]:
            l.append(f"| {c['centro']} | {c['capacidad_horas']} | {c['carga_horas']} | "
                     f"{c['utilizacion_pct']} % | {c['estado']} |")
        l.append("")
    l += ["## Reasignaciones propuestas", ""]
    if r["reasignaciones"]:
        l += ["| Orden | Etapa | De | A | Horas | Aprobación |", "|---|---|---|---|---:|---|"]
        for m in r["reasignaciones"]:
            l.append(f"| {m['folio']} | {m['etapa']} | {m['de']} | {m['a']} | {m['horas']} | {m['aprobacion']} |")
    else:
        l.append("No se requieren reasignaciones.")
    l += ["", "## Órdenes contra su horizonte", "",
          "| Orden | Estatus | Cantidad | Días disponibles | Tiempo de flujo (días) | ¿Cumple? |",
          "|---|---|---:|---:|---:|---|"]
    for o in r["ordenes"]:
        l.append(f"| {o['folio']} | {o['estatus']} | {o['cantidad']:g} | {o['dias_disponibles']} | "
                 f"{o['tiempo_flujo_dias']} | {'Sí' if o['cumple_horizonte'] else 'No'} |")
    l += ["", "## Acciones del agente", "", "| Regla | Tipo | Severidad | Objetivo | Responsable | Mensaje |",
          "|---|---|---|---|---|---|"]
    for a in r["acciones"]:
        l.append(f"| {a['regla']} | {a['tipo']} | {a['severidad']} | {a['objetivo']} | "
                 f"{a['responsable'] or '-'} | {a['mensaje']} |")
    return "\n".join(l) + "\n"


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--modo", choices=["auto", "neo4j", "local"], default="auto")
    p.add_argument("--datos", default=str(DATOS_POR_DEFECTO))
    p.add_argument("--salida", default=str(SALIDA_POR_DEFECTO))
    args = p.parse_args(argv)

    datos = json.loads(Path(args.datos).read_text(encoding="utf-8"))
    modo = args.modo
    if modo == "auto":
        modo = "neo4j" if os.getenv("NEO4J_URI") else "local"

    if modo == "neo4j":
        driver = conectar_neo4j()
        try:
            cargar_grafo(driver, datos)
            filas, centros = leer_de_neo4j(driver)
            resultado = ejecutar(datos, filas, centros)
            guardar_acciones_neo4j(driver, [Accion(**a) for a in resultado["acciones"]])
        finally:
            driver.close()
    else:
        filas, centros = leer_local(datos)
        resultado = ejecutar(datos, filas, centros)

    resultado["modo"] = modo
    salida = Path(args.salida)
    salida.mkdir(parents=True, exist_ok=True)
    sufijo = "" if modo == "local" else "_neo4j"
    (salida / f"resultado_174578{sufijo}.json").write_text(
        json.dumps(resultado, ensure_ascii=False, indent=2), encoding="utf-8")
    md = reporte_markdown(resultado, modo)
    (salida / f"reporte_174578{sufijo}.md").write_text(md, encoding="utf-8")
    print(md)

    criticos = [a for a in resultado["acciones"] if a["tipo"] == "ESCALAMIENTO"]
    print(f"Acciones: {len(resultado['acciones'])} | Escalamientos: {len(criticos)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
